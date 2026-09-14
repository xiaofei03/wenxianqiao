import json
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError
import assist_bot as bot
from paper_core import fallback_metadata, MetadataLookupError
from lookup_evidence import summarize, describe, EvidenceEvents
from test_partial_resume import PartialTests
from types import SimpleNamespace


class MetadataUpgradeTests(unittest.TestCase):
    def test_metadata_queries_parallel_and_primary_wins_conflict(self):
        import threading
        from paper_core import parallel_metadata
        barrier=threading.Barrier(3)
        def primary(doi):
            barrier.wait(timeout=2)
            return dict(title='Primary title',resource_type='journal-article',metadata_source='Crossref')
        def secondary(doi,error,source):
            barrier.wait(timeout=2)
            return dict(title='Other title',resource_type='article',metadata_source=source)
        with patch('paper_core.crossref',side_effect=primary), patch('paper_core.fallback_metadata',side_effect=secondary):
            result=parallel_metadata('10.1234/test')
        self.assertEqual(result['metadata_source'],'Crossref')
        self.assertEqual(set(result['metadata_conflicts']),{'DataCite','OpenAlex'})
    def test_datacite_dataset_identified_before_download(self):
        payload = {'data': {'attributes': {'doi':'10.5281/zenodo.22274102',
            'titles':[{'title':'Calibration dataset'}], 'creators':[],
            'types':{'resourceTypeGeneral':'Dataset'}, 'publicationYear':2026}}}
        with patch('paper_core.http', return_value=(json.dumps(payload).encode(), '', 200)):
            meta = fallback_metadata('10.5281/zenodo.22274102', HTTPError('',404,'',{},None))
        self.assertEqual(meta['resource_type'], 'Dataset')
        with patch('paper_core.cached_crossref', return_value=(meta,False)), patch('free_sources.FreeSources') as download:
            result=bot.resolve('.',meta['doi'],25)
        self.assertEqual(result['status'],'unsupported_resource')
        download.assert_not_called()

    def test_wrong_doi_is_not_used_and_openalex_falls_back(self):
        bad={'data':{'attributes':{'doi':'10.1234/wrong','titles':[{'title':'Wrong'}]}}}
        good={'doi':'https://doi.org/10.1234/right','title':'Right','authorships':[], 'type':'article'}
        with patch('paper_core.http',side_effect=[(json.dumps(bad).encode(),'',200),(json.dumps(good).encode(),'',200)]):
            result=fallback_metadata('10.1234/right',TimeoutError())
        self.assertEqual(result['metadata_source'],'OpenAlex')
        self.assertEqual(len(result['metadata_failures']),2)

    def test_all_failed_retains_codes_not_urls(self):
        with patch('paper_core.http',side_effect=HTTPError('https://secret',429,'',{},None)):
            with self.assertRaises(MetadataLookupError) as e:
                fallback_metadata('10.1234/right',TimeoutError('secret'))
        self.assertEqual(e.exception.failures[-1]['http_status'],429)
        self.assertNotIn('secret',json.dumps(e.exception.failures))

    def test_summary_bounded_and_no_response_secrets(self):
        with tempfile.TemporaryDirectory() as root:
            events=EvidenceEvents(root)
            events.extend([dict(source='publisher',status='candidates',count=2,url='secret'),
                dict(source='publisher',status='access_denied',http_status=403,body='secret'),
                dict(source='publisher',status='validation',reason='not_pdf')])
            result=json.loads(Path(root,'lookup-summary.json').read_text())
            self.assertFalse(result['slow_eligible'])
            self.assertIn('403',describe(result))
            self.assertNotIn('secret',json.dumps(result))
            self.assertEqual(result['channels'][0]['validation'],'not_pdf')
        self.assertTrue(summarize([dict(source='pmc',status='parts_checkpoint',completed=1)])['slow_eligible'])
        self.assertTrue(summarize([dict(source='publisher',status='timeout',phase='pdf')])['slow_eligible'])


class SlowLaneTests(PartialTests):
    def test_promising_result_receives_one_longer_attempt(self):
        budgets=[]
        def lookup(root,doi,end,seconds):
            budgets.append(seconds)
            return dict(status='no_verified_pdf', diagnostics={'slow_eligible':True})
        args=SimpleNamespace(scheduler=self.s,ephemeral_papers=True,lookup_workers=3,
            allow_upload=False,lookup_seconds=25,own_user_id='ME')
        with patch('assist_bot.lookup_child',side_effect=lookup):
            bot.process_candidates(self.site,self.ledger,[{'id':'A'}],time.monotonic()+100,args)
            self.assertEqual(self.ledger.state('A')[0],'slow_lookup_pending')
            bot.process_candidates(self.site,self.ledger,[{'id':'A'}],time.monotonic()+100,args)
        self.assertEqual(budgets,[25,75])
        self.assertEqual(self.ledger.state('A')[0],'no_verified_pdf')
