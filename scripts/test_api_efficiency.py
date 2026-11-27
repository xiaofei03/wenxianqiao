"""Isolated API reuse, quota recovery and log semantics. Never real uploads."""
import json
import os
from pathlib import Path
import tempfile
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch

from candidate_cache import cache_key, publish
from free_sources import FreeSources
from lookup_evidence import brief, summarize
from lookup_state import LookupState
from paper_core import fallback_metadata


class CandidateReuseTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ,{'BOOKBRIDGE_LOOKUP_STATE':str(self.root/'state')},clear=True))
        self.state = LookupState(self.root/'state')
        self.engine = FreeSources(self.root/'pdf',{})
        self.meta = dict(doi='10.1234/test',title='Test paper',url='https://example.org/paper')
        self.record = dict(doi=self.meta['doi'],title=self.meta['title'],locations=[
            dict(is_oa=True,pdf_url='https://example.org/file.pdf',version='publishedVersion')])

    def seed(self,record=None):
        with patch('paper_core.http',return_value=(json.dumps(record or self.record).encode(),'',200)):
            return fallback_metadata(self.meta['doi'],LookupError(),only='OpenAlex')

    def test_metadata_response_eliminates_duplicate_discovery(self):
        self.seed()
        with patch.object(self.engine,'provider',side_effect=AssertionError('no duplicate HTTP')):
            found,events = self.engine.cached_provider('openalex',self.meta,time.monotonic()+1)
        self.assertEqual(len(found),1)
        self.assertEqual(events[0]['status'],'candidate_cache_hit')

    def test_content_candidate_requires_open_access_and_exact_official_work_url(self):
        from candidate_cache import openalex_candidates
        official='https://content.openalex.org/works/W123.pdf'
        record=dict(id='https://openalex.org/W123',open_access={'is_oa':True},
                    has_content={'pdf':True},content_urls={'pdf':official},locations=[])
        self.assertEqual(openalex_candidates(record),[dict(source='openalex_content',url=official,version='unknown')])
        self.assertEqual(openalex_candidates(dict(record,open_access={'is_oa':False})),[])
        self.assertEqual(openalex_candidates(dict(record,content_urls={'pdf':'https://example.org/wrong'})),[])

    def test_pmc_landing_keeps_official_repository_discovery(self):
        self.record['locations']=[dict(is_oa=True,landing_page_url='https://pmc.ncbi.nlm.nih.gov/articles/PMC1234567/')]
        self.seed()
        found,_=self.engine.cached_provider('openalex',self.meta,time.monotonic()+1)
        self.assertEqual(found,[dict(source='pmc_cloud',pmcid='PMC1234567',version='unknown')])

    def test_conflicting_title_cannot_hide_primary_lookup(self):
        self.seed()
        with patch.object(self.engine,'provider',return_value=([],[])) as provider:
            self.engine.cached_provider('openalex',{**self.meta,'title':'Different paper'},time.monotonic()+1)
        provider.assert_called_once()

    def test_missing_locations_not_cached_as_no_pdf(self):
        self.record.pop('locations')
        self.seed()
        self.assertIsNone(self.state.get(cache_key('openalex',self.meta)))

    def test_malformed_location_does_not_hide_usable_metadata(self):
        self.record['locations']=[dict(is_oa=True,pdf_url='https://example.org/file.pdf'),'bad']
        self.assertEqual(self.seed()['doi'],self.meta['doi'])
        self.assertIsNone(self.state.get(cache_key('openalex',self.meta)))

    def test_explicit_empty_expires_without_hiding_future_fulltext(self):
        self.record['locations']=[]
        with patch('lookup_state.time.time',return_value=1000): self.seed()
        with patch('lookup_state.time.time',return_value=1899):
            self.assertIsNotNone(self.state.get(cache_key('openalex',self.meta)))
        with patch('lookup_state.time.time',return_value=1900):
            self.assertIsNone(self.state.get(cache_key('openalex',self.meta)))

    def test_signed_url_never_persisted_or_replaced_with_empty(self):
        self.record['locations'][0]['pdf_url']+='?access_token=PRIVATE'
        self.seed()
        self.assertIsNone(self.state.get(cache_key('openalex',self.meta)))
        self.assertNotIn(b'PRIVATE',self.state.path.read_bytes())

    def test_only_public_candidate_fields_persist(self):
        publish(self.state,'fixture',self.meta['doi'],[dict(source='publisher',
            url='https://example.org/a.pdf',version='unknown',headers='PRIVATE')])
        self.assertNotIn(b'PRIVATE',self.state.path.read_bytes())

    def test_parallel_same_doi_one_query_across_instances(self):
        engines=[FreeSources(self.root/str(i),{}) for i in range(6)]
        barrier=threading.Barrier(6)
        calls=[]
        def provider(*args):
            calls.append(1);time.sleep(.08)
            return [],[dict(source='unpaywall',status='candidates',count=0)]
        for engine in engines: self.enterContext(patch.object(engine,'provider',side_effect=provider))
        def run(engine):
            barrier.wait();return engine.cached_provider('unpaywall',self.meta,time.monotonic()+2)
        with ThreadPoolExecutor(max_workers=6) as pool: results=list(pool.map(run,engines))
        self.assertEqual(len(calls),1)
        self.assertTrue(all(result[0]==[] for result in results))
        self.assertEqual(sum(result[1][0]['status']=='candidate_cache_hit' for result in results),5)

    def test_no_response_waiter_bounded_and_not_negative_cached(self):
        token=self.state.claim(cache_key('openalex',self.meta),30)
        with patch.object(self.engine,'provider') as provider:
            start=time.monotonic()
            _,events=self.engine.cached_provider('openalex',self.meta,start+.06)
        provider.assert_not_called()
        self.assertLess(time.monotonic()-start,.25)
        self.assertTrue(summarize(events)['transient_failure'])
        self.assertIsNone(self.state.get(cache_key('openalex',self.meta)))
        self.state.release(token)

    def test_failed_owner_releases_claim_without_poisoning_cache(self):
        with patch.object(self.engine,'provider',side_effect=ValueError):
            with self.assertRaises(ValueError): self.engine.cached_provider('openalex',self.meta,time.monotonic()+1)
        self.assertIsNotNone(self.state.claim(cache_key('openalex',self.meta)))

    def test_quota_auth_and_identity_errors_never_cached_as_empty(self):
        for status in ('rate_limited','authentication_required','invalid_metadata_or_identity','timeout'):
            with patch.object(self.engine,'provider',return_value=([],[dict(status=status)])) as provider:
                for _ in range(2): self.engine.cached_provider('openalex',self.meta,time.monotonic()+1)
                self.assertEqual(provider.call_count,2)


class AdaptivePacingTests(unittest.TestCase):
    def setUp(self):
        self.root=self.enterContext(tempfile.TemporaryDirectory())
        self.now=1000.0
        self.enterContext(patch('lookup_state.time.time',side_effect=lambda:self.now))
        self.state=LookupState(self.root)
        self.host='s2-key:'+self.state.key('fixture-not-real')

    def throttle(self):
        token,_=self.state.admit(self.host)
        self.state.observe_host(self.host,'rate_limited','60')
        self.state.release(token)
        self.now+=60

    def test_429_recovery_uses_wider_gap_after_restart(self):
        self.throttle()
        other=LookupState(self.root)
        token,reason=other.admit(self.host);self.assertIsNone(reason)
        other.observe_host(self.host,'received');other.release(token)
        self.now+=3.99
        self.assertEqual(other.admit(self.host)[1],'shared_host_busy')
        self.now+=.01
        self.assertIsNotNone(other.admit(self.host)[0])

    def test_twenty_healthy_responses_restore_gradually_never_under_floor(self):
        self.throttle()
        for _ in range(20):
            self.state.observe_host(self.host,'received');self.now+=4
        with self.state.connect() as db:
            self.assertAlmostEqual(db.execute('SELECT gap FROM api_pacing').fetchone()[0],3.6)
        for _ in range(1000):
            self.state.observe_host(self.host,'received');self.now+=4
        with self.state.connect() as db:
            self.assertEqual(db.execute('SELECT gap FROM api_pacing').fetchone()[0],2)

    def test_rate_response_backoff_bounded_and_server_cooldown_never_shortened(self):
        for _ in range(8):
            self.state.observe_host(self.host,'rate_limited','3600');self.now+=3600
        with self.state.connect() as db:
            self.assertEqual(db.execute('SELECT gap FROM api_pacing').fetchone()[0],30)
        self.state.observe_host(self.host,'rate_limited','3600')
        for _ in range(20): self.state.observe_host(self.host,'received')
        self.now+=3599
        self.assertEqual(self.state.admit(self.host)[1],'shared_host_cooldown')

    def test_quota_scope_isolated_from_other_channels_not_multikey_retry(self):
        self.state.observe_host(self.host,'rate_limited','3600')
        self.assertIsNotNone(self.state.admit('api.openalex.org')[0])
        self.assertIsNotNone(self.state.admit('api.unpaywall.org')[0])
        self.assertNotIn(b'fixture-not-real',self.state.path.read_bytes())

    def test_core_known_slot_outside_window_yields_without_sleep_or_request(self):
        with patch.dict(os.environ,{},clear=True):
            engine=FreeSources(self.root,{'core_api_key':'fixture-not-real'})
        token,_=engine.core_state.admit_core('fixture-not-real')
        engine.core_state.release(token)
        with patch('free_sources.download_bytes') as download,patch('free_sources.time.sleep') as sleep:
            events=[]
            engine.fetch('core','https://api.core.ac.uk/v3/search/outputs',{},time.monotonic()+8,events)
        sleep.assert_not_called();download.assert_not_called()
        self.assertEqual(events[-1]['status'],'core_rate_deferred')
        self.assertGreater(engine.core_state.scheduled_delay('api.core.ac.uk','fixture-not-real'),6)

    def test_short_busy_slot_still_waits_then_obtains_atomic_admission(self):
        with patch.dict(os.environ,{},clear=True):
            engine=FreeSources(self.root,{'semantic_scholar_api_key':'fixture-not-real'})
        token,_=engine.semantic_state.admit(self.host)
        engine.semantic_state.release(token)
        def advance(_): self.now+=1
        with patch('free_sources.download_bytes',return_value=(b'{}','')) as download,patch('free_sources.time.sleep',side_effect=advance):
            events=[]
            engine.fetch('semantic_scholar','https://api.semanticscholar.org/graph/v1/paper/test',{},time.monotonic()+8,events)
        download.assert_called_once()
        self.assertEqual(events[-1]['status'],'received')


class LogMeaningTests(unittest.TestCase):
    def summary(self, *events): return brief(summarize(events))

    def test_zero_candidates_does_not_mean_bad_key(self):
        out=self.summary(dict(source='semantic_scholar',status='api_key_configured'),
            dict(source='semantic_scholar',status='received'),dict(source='semantic_scholar',status='candidates',count=0))
        self.assertIn('未提供全文地址',out)
        self.assertNotIn('失效',out);self.assertNotIn('认证',out)

    def test_401_is_not_403_or_429(self):
        for status,code,text in [('authentication_required',401,'认证被拒'),
                                 ('browser_verification_required',403,'浏览器验证'),
                                 ('rate_limited',429,'触发限流')]:
            self.assertIn(text,self.summary(dict(source='publisher',status=status,http_status=code)))

    def test_identity_rejection_not_api_expiry_and_raw_secret_never_echoed(self):
        out=self.summary(dict(source='core',status='invalid_metadata_or_identity',reason_code='identity_mismatch',url='PRIVATE'))
        self.assertIn('核验未通过',out);self.assertNotIn('PRIVATE',out);self.assertNotIn('失效',out)

    def test_key_configured_alone_is_not_authentication_success(self):
        self.assertEqual(self.summary(dict(source='semantic_scholar',status='api_key_configured')),'')

    def test_partial_identity_proof_is_not_ready_for_upload(self):
        self.assertIn('不能直接应助',self.summary(dict(source='publisher',status='validation',result='probably_correct')))

    def test_desktop_forwards_summary_without_extra_secret_fields(self):
        from desktop_worker import DesktopWorker
        with tempfile.TemporaryDirectory() as folder:
            events=[];worker=DesktopWorker(folder,events.append)
            worker.log(dict(stage='fixture',summary='渠道冷却中',secret='PRIVATE'))
        self.assertEqual(events[-1]['event']['summary'],'渠道冷却中')
        self.assertNotIn('PRIVATE',json.dumps(events))


class MetadataCircuitTests(unittest.TestCase):
    def test_metadata_and_discovery_share_failure_and_recovery_state(self):
        from paper_core import http
        from unittest.mock import MagicMock
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ,{'BOOKBRIDGE_LOOKUP_STATE':folder},clear=True):
            state=LookupState(folder)
            host='api.openalex.org'
            now=[1000.0]
            with patch('lookup_state.time.time',side_effect=lambda:now[0]),patch('paper_core.urllib.request.urlopen',side_effect=TimeoutError):
                for _ in range(3):
                    with self.assertRaises(TimeoutError): http('https://api.openalex.org/works/fixture',timeout=1)
                self.assertEqual(state.admit(host)[1],'shared_host_cooldown')
            now[0]+=60
            response=MagicMock();response.__enter__.return_value=response
            response.read.return_value=b'{}';response.status=200;response.geturl.return_value='https://api.openalex.org/works/fixture'
            with patch('lookup_state.time.time',side_effect=lambda:now[0]),patch('paper_core.urllib.request.urlopen',return_value=response):
                http('https://api.openalex.org/works/fixture',timeout=1)
                self.assertIsNotNone(state.admit(host)[0])
                self.assertIsNotNone(state.admit(host)[0])


if __name__ == '__main__': unittest.main()
