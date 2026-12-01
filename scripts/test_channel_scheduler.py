"""Deterministic safety and latency guards. All network activity is mocked."""
import json, tempfile, time, unittest
from pathlib import Path
from unittest.mock import patch
from free_sources import FreeSources, candidate_key
from paper_core import opening_doi_tokens
from test_lookup_deep import metadata,pdf_bytes

class ChannelSchedulerTests(unittest.TestCase):
    def test_precise_paired_doi_delimiters(self):
        self.assertIn('10.1257/mic.20200309',opening_doi_tokens('⟨10.1257/mic.20200309⟩.'))
        self.assertNotIn('10.1257/mic.20200309',opening_doi_tokens('⟨10.1257/mic.20200309x⟩.'))
        self.assertNotIn('10.1257/mic.20200309',opening_doi_tokens('10.1257/mic.20200309⟩'))
        self.assertNotIn('10.1257/mic.20200309',opening_doi_tokens('⟨10.1257/mic.20200309⟩evil'))
        self.assertIn('10.1234/foo(bar)',opening_doi_tokens('(10.1234/foo(bar)).'))
        self.assertIn('10.1234/test',opening_doi_tokens('10.1234/test).'))
        self.assertIn('10.1234/test',opening_doi_tokens('10.1234/test)]}.'))

    def test_only_equivalent_urls_deduplicated(self):
        self.assertEqual(candidate_key('https://EXAMPLE.org:443/a.pdf#p1'),candidate_key('https://example.org/a.pdf'))
        for other in ('http://example.org/a.pdf','https://example.org/A.pdf',
                      'https://example.org/a.pdf?version=2','https://example.org:444/a.pdf'):
            self.assertNotEqual(candidate_key(other),candidate_key('https://example.org/a.pdf'))
        self.assertNotEqual(candidate_key('https://example.org/a?x=1&x=2'),candidate_key('https://example.org/a?x=2&x=1'))

    def fixture(self,delay,direct=True,good=True):
        meta=metadata();data=pdf_bytes();calls=[];fetches=[]
        if direct:meta['links']=[{'URL':'https://example.org/fast.pdf','content-type':'application/pdf'}]
        def provider(source,*_):
            calls.append((source,time.monotonic()))
            return [],[]
        def fetch(source,url,*_,**__):
            fetches.append(url);time.sleep(delay)
            return (data if good else b'not a PDF'),url
        return meta,provider,fetch,calls,fetches

    def test_direct_winner_keeps_all_discovery_parallel(self):
        meta,provider,fetch,calls,_=self.fixture(.015)
        with tempfile.TemporaryDirectory() as folder:
            e=FreeSources(folder,{'core_api_key':'fixture'},seconds=2,require_verified=True)
            with patch.object(e,'cached_provider',side_effect=provider),patch.object(e,'fetch',side_effect=fetch):
                at=time.monotonic();out=e.acquire(meta);elapsed=time.monotonic()-at
            self.assertEqual(out['validation']['status'],'verified')
            self.assertLess(elapsed,.25)
            self.assertIn('core',[s for s,t in calls]);self.assertIn('publisher_metadata',[s for s,t in calls])
            self.assertIn('semantic_scholar',[s for s,t in calls])

    def test_failed_direct_keeps_other_channels_available(self):
        meta,provider,fetch,calls,_=self.fixture(.015,good=False)
        with tempfile.TemporaryDirectory() as folder:
            e=FreeSources(folder,{},seconds=2)
            with patch.object(e,'cached_provider',side_effect=provider),patch.object(e,'fetch',side_effect=fetch):
                at=time.monotonic();out=e.acquire(meta)
            self.assertEqual(out['status'],'unresolved')
            self.assertLess(next(t for s,t in calls if s=='publisher_metadata')-at,.25)

    def test_discovery_never_waits_for_direct_download(self):
        for direct in (False,True):
            meta,provider,fetch,calls,_=self.fixture(.2,direct=direct)
            with tempfile.TemporaryDirectory() as folder:
                e=FreeSources(folder,{},seconds=2)
                with patch.object(e,'cached_provider',side_effect=provider),patch.object(e,'fetch',side_effect=fetch):
                    at=time.monotonic();e.acquire(meta)
                dt=next(t for s,t in calls if s=='publisher_metadata')-at
                self.assertLess(dt,.15)

    def test_equivalent_candidates_download_once(self):
        meta,_,fetch,_,fetches=self.fixture(.01,good=False)
        meta['links'].append({'URL':'https://EXAMPLE.org:443/fast.pdf#page=1','content-type':'application/pdf'})
        with tempfile.TemporaryDirectory() as folder:
            e=FreeSources(folder,{},seconds=1)
            with patch.object(e,'cached_provider',return_value=([],[])),patch.object(e,'fetch',side_effect=fetch):
                e.acquire(meta)
            self.assertEqual(len(fetches),1)

    def test_identical_rejected_bytes_parse_once_without_acceptance(self):
        meta,_,fetch,_,fetches=self.fixture(.01)
        meta['links'].append({'URL':'https://other.example/copy.pdf','content-type':'application/pdf'})
        with tempfile.TemporaryDirectory() as folder:
            e=FreeSources(folder,{},seconds=1,require_verified=True)
            def reject(_path, _meta, *, data):
                self.assertTrue(data.startswith(b'%PDF-'))
                time.sleep(.03)
                return {'status':'needs_review','reason':'opening_doi_conflicts'}
            with patch.object(e,'cached_provider',return_value=([],[])),patch.object(e,'fetch',side_effect=fetch),\
                    patch('paper_core.validate_pdf',side_effect=reject) as validate:
                out=e.acquire(meta)
            self.assertEqual(out['status'],'unresolved')
            self.assertEqual(validate.call_count,1)
            self.assertEqual(len(fetches),2)
            self.assertEqual(list((Path(folder)/'free_sources').rglob('*.pdf')),[])

    def test_failed_validator_releases_waiter(self):
        meta,_,fetch,_,_=self.fixture(.01)
        meta['links'].append({'URL':'https://other.example/copy.pdf','content-type':'application/pdf'})
        with tempfile.TemporaryDirectory() as folder:
            e=FreeSources(folder,{},seconds=1,require_verified=True)
            with patch.object(e,'cached_provider',return_value=([],[])),patch.object(e,'fetch',side_effect=fetch),\
                    patch('paper_core.validate_pdf',side_effect=ValueError('invalid PDF')) as validate:
                out=e.acquire(meta)
            self.assertEqual(out['status'],'unresolved')
            self.assertEqual(validate.call_count,1)

    def test_fallback_waits_for_equivalent_origin_and_invalid_is_local(self):
        meta,_,fetch,_,fetches=self.fixture(.01,good=False)
        candidates=[dict(source='core',url='https://core.example/copy.pdf',version='unknown',
                        fallback_only=True,fallback_after=['https://EXAMPLE.org:443/fast.pdf']),
                    dict(source='core',url='https://core.example/unsafe.pdf',version='unknown',
                        fallback_only=True,fallback_after=['http://localhost/file'])]
        with tempfile.TemporaryDirectory() as folder:
            e=FreeSources(folder,{'core_api_key':'fixture'},seconds=1,require_verified=True)
            with patch.object(e,'cached_provider',side_effect=lambda s,*_: (candidates,[]) if s=='core' else ([],[])),\
                    patch.object(e,'fetch',side_effect=fetch):
                out=e.acquire(meta)
            self.assertEqual(out['status'],'unresolved')
            self.assertEqual(fetches,['https://example.org/fast.pdf','https://core.example/copy.pdf'])
            self.assertTrue(any(x['status']=='invalid_fallback_candidate' for x in out['events']))

    def test_winner_provenance_is_consistent_and_metadata_rechecked(self):
        meta,_,fetch,_,_=self.fixture(.01)
        meta['links'].append({'URL':'https://other.example/copy.pdf','content-type':'application/pdf'})
        with tempfile.TemporaryDirectory() as folder:
            e=FreeSources(folder,{},seconds=1,require_verified=True)
            with patch.object(e,'cached_provider',return_value=([],[])),patch.object(e,'fetch',side_effect=fetch):
                out=e.acquire(meta)
                info=json.loads(Path(out['pdf']).with_suffix('.json').read_text())
                self.assertEqual(info['source_url'],out['source_url'])
                other={**meta,'title':'A different unrelated research title'}
                self.assertEqual(e.acquire(other)['status'],'unresolved')
