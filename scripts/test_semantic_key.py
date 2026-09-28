"""Semantic Scholar keyed access, quota isolation and credential boundaries."""
import json
import os
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import Mock, patch
from urllib.request import Request
from urllib.error import HTTPError

from free_sources import FreeSources, SafeRedirect
from lookup_state import LookupState


class SemanticKeyTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ,{},clear=True))
        self.engine = FreeSources(self.root,config={'semantic_scholar_api_key':'synthetic-s2-key'})
        self.meta = dict(doi='10.1234/test',title='Test',url='https://example.org/paper')
        self.record = dict(externalIds={'DOI':self.meta['doi']},openAccessPdf={'url':'https://example.org/test.pdf'})
        self.scope = 's2-key:'+LookupState.key('synthetic-s2-key')

    def test_key_is_only_in_official_header_and_diagnostics_preserved(self):
        with patch('free_sources.download_bytes',return_value=(json.dumps(self.record).encode(),'')) as call:
            found,events = self.engine.provider('semantic_scholar',self.meta,time.monotonic()+10)
        self.assertEqual(call.call_args.args[1]['x-api-key'],'synthetic-s2-key')
        self.assertEqual(call.call_args.kwargs['allowed_hosts'],{'api.semanticscholar.org'})
        self.assertNotIn('synthetic-s2-key',call.call_args.args[0])
        self.assertEqual([e['status'] for e in events],['api_key_configured','received','candidates'])
        self.assertEqual(len(found),1)
        self.assertNotIn('synthetic-s2-key',json.dumps(events))

    def test_no_key_keeps_existing_anonymous_channel(self):
        engine = FreeSources(self.root/'anonymous',config={})
        with patch('free_sources.download_bytes',return_value=(json.dumps(self.record).encode(),'')) as call:
            found,events = engine.provider('semantic_scholar',self.meta,time.monotonic()+10)
        self.assertNotIn('x-api-key',call.call_args.args[1])
        self.assertEqual(len(found),1)

    def test_key_removed_on_cross_origin_redirect(self):
        redirect = SafeRedirect()
        req = Request('https://api.semanticscholar.org/graph/v1/paper/X',headers={'x-api-key':'synthetic-s2-key'})
        redirected = redirect.redirect_request(req,None,302,'Found',{},'https://example.org/file.pdf')
        self.assertIsNone(redirected.get_header('X-api-key'))
        same = redirect.redirect_request(req,None,302,'Found',{},'https://api.semanticscholar.org/graph/v1/paper/Y')
        self.assertEqual(same.get_header('X-api-key'),'synthetic-s2-key')

    def test_keyed_api_rejects_cross_host_redirect(self):
        redirect = SafeRedirect({'api.semanticscholar.org'})
        req = Request('https://api.semanticscholar.org/graph/v1/paper/X',headers={'x-api-key':'synthetic-s2-key'})
        with self.assertRaises(ValueError):
            redirect.redirect_request(req,None,302,'Found',{},'https://example.org/file.pdf')

    def test_other_provider_does_not_receive_s2_key(self):
        with patch.object(self.engine,'fetch',return_value=None) as fetch:
            self.engine.provider('publisher_metadata',self.meta,time.monotonic()+10)
        self.assertNotIn('x-api-key',fetch.call_args.args[2])

    def test_separate_process_objects_share_two_second_gap(self):
        state = self.engine.semantic_state
        with patch('lookup_state.time.time',return_value=100):
            token,reason = state.admit(self.scope)
            self.assertIsNone(reason)
            state.release(token)
            self.assertEqual(LookupState(state.path.parent).admit(self.scope)[1],'shared_host_busy')
        with patch('lookup_state.time.time',return_value=101.999):
            self.assertEqual(state.admit(self.scope)[1],'shared_host_busy')
        with patch('lookup_state.time.time',return_value=102):
            self.assertIsNotNone(state.admit(self.scope)[0])
        self.assertNotIn(b'synthetic-s2-key',state.path.read_bytes())

    def test_anonymous_cooldown_does_not_disable_authorized_quota(self):
        state = self.engine.semantic_state
        state.cooldown('api.semanticscholar.org',600)
        self.assertIsNotNone(state.admit(self.scope)[0])
        other_scope = 's2-key:'+LookupState.key('other-synthetic-key')
        state.cooldown(self.scope,600)
        self.assertIsNotNone(state.admit(other_scope)[0])

    def test_429_persists_across_keyed_engines_without_post_retry(self):
        url = 'https://api.semanticscholar.org/graph/v1/paper/DOI:test'
        with patch('free_sources.download_bytes',side_effect=HTTPError(url,429,'',{'Retry-After':'900'},None)) as call:
            self.engine.fetch('semantic_scholar',url,{},time.monotonic()+10,[])
            other = FreeSources(self.root,config={'semantic_scholar_api_key':'synthetic-s2-key'})
            events = []
            other.fetch('semantic_scholar',url,{},time.monotonic()+10,events)
        self.assertEqual(call.call_count,1)
        self.assertEqual(events[-1]['status'],'shared_host_cooldown')

    def test_keyed_cache_ignores_old_anonymous_empty_and_reuses_public_result(self):
        self.engine.shared = self.engine.semantic_state
        self.engine.shared.put('candidates-v1:semantic_scholar:'+self.meta['doi'],dict(doi=self.meta['doi'],candidates=[]),900)
        with patch('free_sources.download_bytes',return_value=(json.dumps(self.record).encode(),'')) as call:
            a,_ = self.engine.cached_provider('semantic_scholar',self.meta,time.monotonic()+10)
            b,events = self.engine.cached_provider('semantic_scholar',self.meta,time.monotonic()+10)
        self.assertEqual(a,b)
        self.assertEqual(len(a),1)
        self.assertEqual(call.call_count,1)
        self.assertEqual(events[0]['status'],'candidate_cache_hit')

    def test_doi_mismatch_never_becomes_candidate(self):
        self.record['externalIds']['DOI'] = '10.1234/other'
        with patch.object(self.engine,'fetch',return_value=(json.dumps(self.record).encode(),'')):
            found,events = self.engine.provider('semantic_scholar',self.meta,time.monotonic()+10)
        self.assertFalse(found)
        self.assertEqual(events[-1]['status'],'invalid_metadata_or_identity')

    def test_invalid_key_never_sent(self):
        self.engine.config['semantic_scholar_api_key'] = 'bad\r\nheader'
        with patch.object(self.engine,'fetch') as fetch:
            _,events = self.engine.provider('semantic_scholar',self.meta,time.monotonic()+10)
        fetch.assert_not_called()
        self.assertEqual(events[-1]['status'],'invalid_configuration')

    def test_worker_configuration_atomic_restored_and_not_logged(self):
        from desktop_worker import DesktopWorker
        from assist_bot import Halt
        events = []
        worker = DesktopWorker(self.root/'worker',events.append)
        worker.dispatch(dict(action='configure',SCANSCI_EMAIL='reader@example.org',SEMANTIC_SCHOLAR_API_KEY='synthetic-s2-key'))
        self.assertEqual(os.environ['SEMANTIC_SCHOLAR_API_KEY'],'synthetic-s2-key')
        with self.assertRaises(Halt):
            worker.dispatch(dict(action='configure',OPENALEX_API_KEY='must-not-apply',SEMANTIC_SCHOLAR_API_KEY='invalid\nvalue'))
        self.assertNotIn('OPENALEX_API_KEY',os.environ)
        self.assertEqual(os.environ['SEMANTIC_SCHOLAR_API_KEY'],'synthetic-s2-key')
        worker.dispatch(dict(action='configure',SCANSCI_EMAIL='reader@example.org'))
        self.assertNotIn('SEMANTIC_SCHOLAR_API_KEY',os.environ)
        self.assertNotIn('synthetic-s2-key',json.dumps(events))


if __name__ == '__main__': unittest.main()
