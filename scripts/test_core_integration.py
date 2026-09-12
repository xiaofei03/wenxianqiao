import io
import os
import json
import tempfile
import threading
import time
import subprocess
import sys
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request

from reportlab.pdfgen import canvas
from free_sources import FreeSources,SafeRedirect
from lookup_state import LookupState
from lookup_evidence import summarize


class CoreIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name)
        self.meta=dict(doi='10.1234/example',title='A Research Article',authors=['Smith'],url='https://publisher.example/article',links=[],page_range='1-2')
        self.record=dict(id=123,doi=self.meta['doi'],title=self.meta['title'],
                         downloadUrl='https://core.ac.uk/download/123.pdf',sourceFulltextUrls=['https://archive.example/paper.pdf'])
        self.engine=FreeSources(self.root,config={'core_api_key':'synthetic-core-secret'},seconds=2,require_verified=True)

    def pdf(self,doi=True):
        stream=io.BytesIO();c=canvas.Canvas(stream)
        for page in range(2):
            c.drawString(20,800,'A Research Article Smith '+(self.meta['doi'] if doi else ''))
            for y in range(40,750,20):c.drawString(20,y,'Methods results discussion conclusions evidence. '*2)
            c.showPage()
        c.save();return stream.getvalue()

    def test_shared_quota_and_gradual_acceleration(self):
        state=LookupState(self.root/'quota');other=LookupState(self.root/'quota')
        with patch('lookup_state.time.time',return_value=1000):
            token,reason=state.admit_core('synthetic-core-secret')
            self.assertIsNone(reason)
            state.release(token)
            self.assertEqual(other.admit_core('synthetic-core-secret')[1],'core_rate_deferred')
        for n in range(8):
            with patch('lookup_state.time.time',return_value=1010+n*10):
                state.observe_core('synthetic-core-secret',200,{'X-RateLimit-Limit':'500','X-RateLimit-Remaining':'400'})
        with state.connect() as db:
            gap=db.execute('SELECT gap FROM core_policy').fetchone()[0]
        self.assertGreaterEqual(gap,2);self.assertLess(gap,6.2)
        self.assertNotIn(b'synthetic-core-secret',state.path.read_bytes())

    def test_low_quota_iso_cooldown_is_shared(self):
        with patch('lookup_state.time.time',return_value=0):
            self.engine.core_state.observe_core('synthetic-core-secret',200,
                {'X-RateLimit-Remaining':'0','X-RateLimit-Retry-After':'1970-01-01T02:00:00+0000'})
        other=LookupState(self.engine.core_state.path.parent)
        with patch('lookup_state.time.time',return_value=7100):
            self.assertEqual(other.admit_core('synthetic-core-secret')[1],'core_quota_cooldown')
            token,reason=other.admit_core('different-synthetic-key');self.assertIsNone(reason);other.release(token)
        with patch('lookup_state.time.time',return_value=7201):
            token,reason=other.admit_core('synthetic-core-secret');self.assertIsNone(reason);other.release(token)

    def test_fallback_waits_for_original_and_auth_only_to_core(self):
        calls=[];data=self.pdf()
        def fetch(source,url,headers,deadline,events,pdf=False):
            calls.append((url,headers))
            if not pdf:
                return ((json.dumps({'results':[self.record]}).encode(),url) if source=='core' else None)
            if url=='https://archive.example/paper.pdf':return None
            return data,url
        with patch.object(self.engine,'fetch',side_effect=fetch):result=self.engine.acquire(self.meta)
        self.assertEqual(result['status'],'verified')
        urls=[u for u,h in calls]
        self.assertLess(urls.index('https://archive.example/paper.pdf'),urls.index('https://api.core.ac.uk/v3/outputs/123/download'))
        for url,headers in calls:
            if url=='https://archive.example/paper.pdf':self.assertNotIn('Authorization',headers)
            if url=='https://api.core.ac.uk/v3/outputs/123/download':self.assertEqual(headers['Authorization'],'Bearer synthetic-core-secret')
        self.assertNotIn('synthetic-core-secret',json.dumps(result))

    def test_original_success_avoids_api_download_tokens(self):
        calls=[];data=self.pdf()
        def fetch(source,url,headers,deadline,events,pdf=False):
            calls.append(url)
            if pdf:return data,url
            return ((json.dumps({'results':[self.record]}).encode(),url) if source=='core' else None)
        with patch.object(self.engine,'fetch',side_effect=fetch):self.engine.acquire(self.meta)
        self.assertNotIn('https://api.core.ac.uk/v3/outputs/123/download',calls)

    def test_probably_correct_does_not_win_helping_race(self):
        weak,strong=self.pdf(False),self.pdf(True);calls=[]
        def fetch(source,url,headers,deadline,events,pdf=False):
            calls.append(url)
            if pdf:return (weak if 'archive.example' in url else strong),url
            return ((json.dumps({'results':[self.record]}).encode(),url) if source=='core' else None)
        with patch.object(self.engine,'fetch',side_effect=fetch):result=self.engine.acquire(self.meta)
        self.assertEqual(result['validation']['status'],'verified')
        self.assertIn('https://api.core.ac.uk/v3/outputs/123/download',calls)

    def test_cached_candidates_reused_and_singleflight(self):
        other=FreeSources(self.root,config={'core_api_key':'synthetic-core-secret'})
        started=threading.Event();calls=[]
        def fetch(*args,**kwargs):
            calls.append(1);started.set();time.sleep(.1)
            return json.dumps({'results':[self.record]}).encode(),'https://api.core.ac.uk'
        with patch.object(self.engine,'fetch',side_effect=fetch),patch.object(other,'fetch',side_effect=AssertionError('duplicate network')):
            with ThreadPoolExecutor(max_workers=2) as pool:
                first=pool.submit(self.engine.cached_provider,'core',self.meta,time.monotonic()+3)
                started.wait(1)
                second=pool.submit(other.cached_provider,'core',self.meta,time.monotonic()+3)
                self.assertTrue(first.result()[0]);self.assertTrue(second.result()[0])
        self.assertEqual(len(calls),1)

    def test_429_not_cached_as_no_pdf(self):
        error=HTTPError('https://api.core.ac.uk',429,'limit',{'Retry-After':'120'},None)
        with patch('free_sources.download_bytes',side_effect=error):
            candidates,events=self.engine.cached_provider('core',self.meta,time.monotonic()+2)
        self.assertFalse(candidates);self.assertTrue(summarize(events)['transient_failure'])
        with self.engine.core_state.connect() as db:self.assertEqual(db.execute('SELECT COUNT(*) FROM cache').fetchone()[0],0)
        begin=time.monotonic()
        with patch('free_sources.download_bytes',side_effect=AssertionError('must honor cooldown')):
            _,events=self.engine.cached_provider('core',self.meta,time.monotonic()+2)
        self.assertLess(time.monotonic()-begin,.3)
        self.assertIn('core_quota_cooldown',[e['status'] for e in events])

    def test_redirect_removes_key_and_reports_initial_quota(self):
        observed=[]
        redirect=SafeRedirect(on_response=lambda url,status,headers:observed.append(status))
        req=Request('https://api.core.ac.uk/v3/outputs/123/download',headers={'Authorization':'Bearer synthetic-core-secret'})
        new=redirect.redirect_request(req,None,302,'Found',{'X-RateLimit-Remaining':'0'},'https://pdf.core.ac.uk/document.pdf?sig=temporary')
        self.assertIsNone(new.get_header('Authorization'));self.assertEqual(observed,[302])

    def test_separate_process_respects_quota_after_lease_release(self):
        token,_=self.engine.core_state.admit_core('synthetic-core-secret')
        self.engine.core_state.release(token)
        result=subprocess.check_output([sys.executable,'-c',
            'import sys;sys.path.insert(0,"scripts");from lookup_state import LookupState;'
            'print(LookupState(sys.argv[1]).admit_core("synthetic-core-secret")[1])',
            str(self.engine.core_state.path.parent)],text=True)
        self.assertEqual(result.strip(),'core_rate_deferred')

    def test_worker_config_is_atomic_and_not_logged(self):
        from desktop_worker import DesktopWorker
        from assist_bot import Halt
        with patch.dict(os.environ,{},clear=True):
            events=[];worker=DesktopWorker(self.root/'worker',events.append)
            worker.dispatch(dict(action='configure',SCANSCI_EMAIL='reader@example.org',CORE_API_KEY='synthetic-core-secret'))
            self.assertEqual(os.environ['CORE_API_KEY'],'synthetic-core-secret')
            with self.assertRaises(Halt):worker.dispatch(dict(action='configure',OPENALEX_API_KEY='should-not-apply',CORE_API_KEY='invalid\rheader'))
            self.assertNotIn('OPENALEX_API_KEY',os.environ)
            self.assertEqual(os.environ['CORE_API_KEY'],'synthetic-core-secret')
            worker.dispatch(dict(action='configure',SCANSCI_EMAIL='reader@example.org'))
            self.assertNotIn('CORE_API_KEY',os.environ)
            self.assertNotIn('synthetic-core-secret',json.dumps(events))
            self.assertNotIn('synthetic-core-secret',worker.log_path.read_text() if worker.log_path.exists() else '')

    def test_cached_source_also_found_by_publisher_unblocks_fallback(self):
        self.meta['links']=[{'URL':'https://archive.example/paper.pdf','content-type':'application/pdf'}]
        self.test_fallback_waits_for_original_and_auth_only_to_core()


if __name__=='__main__':unittest.main()
