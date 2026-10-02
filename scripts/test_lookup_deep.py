"""Offline regression/benchmark fixtures. Never contact providers or the website."""
import contextlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time
import types
import unittest
from unittest.mock import Mock, patch
from urllib.error import HTTPError

from free_sources import FreeSources
from lookup_state import LookupState, retry_delay
from paper_core import cached_crossref, parallel_metadata
from platform_runtime import private_file


def metadata():
    return dict(doi='10.1234/test',title='Reliable research evidence',authors=['Smith'],
                creators=[],url='https://example.org/paper',publisher='Example',resource_type='journal-article',
                licenses=[],metadata_schema=2,metadata_source='Crossref',links=[])


def pdf_bytes():
    from reportlab.pdfgen import canvas
    out=io.BytesIO(); c=canvas.Canvas(out)
    for _ in range(2):
        text=c.beginText(40,750)
        for line in [metadata()['title'],'10.1234/test','Smith']+['Research evidence '*12]*20:
            text.textLine(line)
        c.drawText(text); c.showPage()
    c.save()
    return out.getvalue()


def race(engine, delay=.8):
    """The first good file arrives quickly; discovery/another transfer are slow."""
    meta=metadata()
    meta['links']=[{'URL':'https://example.org/'+s+'.pdf','content-type':'application/pdf'} for s in ('fast','slow')]
    pdf=pdf_bytes()
    def provider(*_):
        time.sleep(delay)
        return [],[]
    def fetch(source,url,*args,**kwargs):
        time.sleep(.04 if 'fast' in url else delay)
        return pdf,url
    with patch.object(engine,'provider',side_effect=provider), patch.object(engine,'fetch',side_effect=fetch):
        started=time.monotonic()
        result=engine.acquire(meta)
        elapsed=time.monotonic()-started
    return result,elapsed


class SharedStateTests(unittest.TestCase):
    def test_cache_expiry_bound_and_private_permissions(self):
        with tempfile.TemporaryDirectory() as root:
            state=LookupState(root)
            with patch('lookup_state.time.time',return_value=100):
                state.put('one',{'value':1},10)
                self.assertEqual(state.get('one'),{'value':1})
            with patch('lookup_state.time.time',return_value=111):
                self.assertIsNone(state.get('one'))
            for i in range(520): state.put(str(i),{'value':i},100)
            with state.connect() as db:
                self.assertEqual(db.execute('SELECT COUNT(*) FROM cache').fetchone()[0],512)
            self.assertTrue(private_file(state.path))

    def test_shared_slots_cooldown_and_expiring_dead_child_lease(self):
        with tempfile.TemporaryDirectory() as root:
            a,b=LookupState(root),LookupState(root)
            with patch('lookup_state.time.time',return_value=100):
                first,_=a.admit('example.org',30); second,_=b.admit('example.org',30)
                self.assertIsNotNone(first); self.assertIsNotNone(second)
                self.assertEqual(b.admit('example.org')[1],'shared_host_busy')
                a.release(first)
                self.assertIsNotNone(b.admit('example.org')[0])
                a.cooldown('api.semanticscholar.org',60)
                self.assertEqual(b.admit('api.semanticscholar.org')[1],'shared_host_cooldown')
            with patch('lookup_state.time.time',return_value=161):
                self.assertIsNotNone(b.admit('example.org')[0])
                self.assertIsNotNone(b.admit('api.semanticscholar.org')[0])

    def test_retry_after_date_and_long_delay_not_shortened(self):
        self.assertEqual(retry_delay('7200'),7200)
        self.assertEqual(retry_delay('Thu, 01 Jan 1970 00:02:00 GMT',now=60),60)
        self.assertEqual(retry_delay('invalid'),60)

    def test_429_applies_to_a_new_engine_and_different_doi(self):
        with tempfile.TemporaryDirectory() as root, patch.dict(os.environ,{'BOOKBRIDGE_LOOKUP_STATE':root+'/state'}):
            a,b=FreeSources(root+'/a',{}),FreeSources(root+'/b',{})
            error=HTTPError('https://api.semanticscholar.org/a',429,'',{'Retry-After':'180'},None)
            with patch('free_sources.download_bytes',side_effect=error) as download:
                a.fetch('semantic_scholar',error.url,{},time.monotonic()+2,[])
                events=[]
                b.fetch('semantic_scholar','https://api.semanticscholar.org/b',{},time.monotonic()+2,events)
                self.assertEqual(download.call_count,1)
                self.assertEqual(events[0]['status'],'shared_host_cooldown')

    def test_metadata_reused_across_private_roots_without_signed_urls(self):
        meta={**metadata(),'links':[{'URL':'https://example.org/a.pdf?token=PRIVATE'}]}
        with tempfile.TemporaryDirectory() as root, patch.dict(os.environ,{'BOOKBRIDGE_LOOKUP_STATE':root+'/shared'}), \
                patch('paper_core.crossref',return_value=meta) as remote:
            self.assertFalse(cached_crossref(root+'/first',meta['doi'])[1])
            result,cached=cached_crossref(root+'/second',meta['doi'])
            self.assertTrue(cached); self.assertEqual(remote.call_count,1)
            self.assertEqual(result['links'],[])
            self.assertNotIn(b'PRIVATE',Path(root+'/shared/lookup.sqlite').read_bytes())

    def test_candidates_cached_not_transient_failures(self):
        with tempfile.TemporaryDirectory() as root, patch.dict(os.environ,{'BOOKBRIDGE_LOOKUP_STATE':root+'/state'}):
            a,b=FreeSources(root+'/a',{}),FreeSources(root+'/b',{})
            found=[dict(source='openalex',url='https://example.org/a.pdf',version='unknown')]
            with patch.object(a,'provider',return_value=(found,[dict(status='candidates',count=1)])), \
                    patch.object(b,'provider',side_effect=AssertionError('must reuse')):
                a.cached_provider('openalex',metadata(),time.monotonic()+1)
                self.assertEqual(b.cached_provider('openalex',metadata(),time.monotonic()+1)[0],found)
            with patch.object(a,'provider',return_value=([],[dict(status='rate_limited')])) as provider:
                a.cached_provider('unpaywall',metadata(),time.monotonic()+1)
                a.cached_provider('unpaywall',metadata(),time.monotonic()+1)
                self.assertEqual(provider.call_count,2)

    def test_metadata_agreement_seeds_oa_and_preserves_primary_values(self):
        primary={**metadata(),'volume':'10','page_range':''}
        secondary={**metadata(),'metadata_source':'OpenAlex','volume':'WRONG','page_range':'12-20',
                   'links':[{'URL':'https://repo.example/oa.pdf','content-type':'application/pdf','source':'openalex'}]}
        with patch('paper_core.crossref',return_value=primary), patch('paper_core.fallback_metadata',return_value=secondary):
            result=parallel_metadata(primary['doi'])
        self.assertEqual(result['volume'],'10'); self.assertEqual(result['page_range'],'12-20')
        self.assertEqual(len(result['links']),1)
        self.assertEqual(result['metadata_source'],'Crossref')

    def test_conflicting_title_never_seeds_pdf_or_bibliography(self):
        secondary={**metadata(),'title':'Completely different paper','volume':'30',
                   'links':[{'URL':'https://example.org/wrong.pdf'}]}
        with patch('paper_core.crossref',side_effect=lambda _:metadata()), patch('paper_core.fallback_metadata',return_value=secondary):
            result=parallel_metadata(metadata()['doi'])
        self.assertFalse(result.get('volume')); self.assertEqual(result['links'],[])

    def test_transient_failure_retries_after_five_minutes_not_six_hours(self):
        import assist_bot as bot
        with tempfile.TemporaryDirectory() as root:
            ledger=bot.Ledger(root)
            try:
                with patch('assist_bot.time.time',return_value=100):
                    ledger.save('transient','no_verified_pdf',dict(artifact={'diagnostics':{'transient_failure':True}}))
                    ledger.save('empty','no_verified_pdf',dict(artifact={'diagnostics':{'transient_failure':False}}))
                self.assertFalse(ledger.runnable('transient',False,now=399))
                self.assertTrue(ledger.runnable('transient',False,now=401))
                self.assertFalse(ledger.runnable('empty',False,now=401))
                self.assertEqual(ledger.candidates([],False,10,now=401),[{'id':'transient'}])
            finally:
                ledger.db.close()


class PipelineTests(unittest.TestCase):
    def test_race_early_result_but_standalone_still_joins_cleanup(self):
        with tempfile.TemporaryDirectory() as root:
            with patch.dict(os.environ,{},clear=True):
                old,joined=race(FreeSources(root+'/joined',{}))
            with patch.dict(os.environ,{'BOOKBRIDGE_RESULT_FILE':root+'/protocol.json'}):
                new,early=race(FreeSources(root+'/early',{}))
                # Test caller emulates the child lifetime; let fixture threads
                # unwind before TemporaryDirectory removes their private files.
                time.sleep(.9)
            self.assertEqual(new['validation']['status'],'verified')
            self.assertLess(early,joined*.65)
            print('RACE_JOINED_VS_CHILD_SECONDS='+json.dumps({'joined':round(joined,3),'child':round(early,3)}))

    def test_actual_parent_reaps_child_after_published_final_result(self):
        import assist_bot as bot
        original=subprocess.Popen; children=[]
        def spawn(command,**kwargs):
            root=command[command.index('--work-dir')+1]
            child=original([sys.executable,__file__,'--child',root],**kwargs)
            children.append(child)
            return child
        with tempfile.TemporaryDirectory() as root, patch('assist_bot.subprocess.Popen',side_effect=spawn), \
                patch.dict(os.environ,{'BOOKBRIDGE_LOOKUP_STATE':root+'/shared'}):
            bot.STOP.clear(); start=time.monotonic()
            result=bot.lookup_child(Path(root),metadata()['doi'],start+10,5,True)
            elapsed=time.monotonic()-start
            self.assertEqual(result['status'],'ready')
            self.assertTrue(Path(result['pdf']).is_file())
            # Windows process startup and AV scanning add measurable overhead
            # on hosted runners; still require early publication well before
            # the 10-second lookup deadline and a fully reaped child.
            self.assertLess(elapsed,4.5 if os.name == 'nt' else 2)
            self.assertIsNotNone(children[0].poll())
            with LookupState(root+'/shared').connect() as db:
                self.assertEqual(db.execute('SELECT COUNT(*) FROM leases').fetchone()[0],0)
            print('PARENT_FINAL_RESULT_AND_REAP_SECONDS='+str(round(elapsed,3)))

    def test_busy_points_poll_every_two_minutes(self):
        from account_points import AccountPoints
        points=AccountPoints(); site=Mock(); site.call.return_value='<span id="point-has">1000</span>'
        for now in range(0,241):
            with patch('account_points.time.monotonic',return_value=now):
                points.tick(site,Mock(),busy=True)
        self.assertEqual(site.call.call_count,3)
        with patch('account_points.time.monotonic',return_value=361):
            points.tick(site,Mock(),busy=True)
        self.assertEqual(site.call.call_count,4)

    def test_invalid_fast_response_does_not_cancel_valid_slow_pdf(self):
        with tempfile.TemporaryDirectory() as root:
            engine=FreeSources(root,{},require_verified=True)
            meta=metadata(); meta['links']=[{'URL':'https://example.org/'+s+'.pdf','content-type':'application/pdf'} for s in ('bad','good')]
            pdf=pdf_bytes()
            def fetch(source,url,*args,**kwargs):
                if 'good' in url: time.sleep(.05)
                return (b'<html>Login</html>' if 'bad' in url else pdf),url
            with patch.object(engine,'provider',return_value=([],[])), patch.object(engine,'fetch',side_effect=fetch):
                result=engine.acquire(meta)
            self.assertEqual(result['validation']['status'],'verified')
            self.assertIn('good.pdf',result['source_url'])

    def test_generic_publisher_icon_text_does_not_affect_weights(self):
        from publisher_priority import publisher_key
        for value in ('DOI','该求助拥有DOI，您可精准应助','unknown'):
            self.assertEqual(publisher_key(value),'')
        self.assertEqual(publisher_key('Elsevier BV'),'elsevier bv')

    def test_oa_metadata_seed_succeeds_when_other_discovery_channels_fail(self):
        with tempfile.TemporaryDirectory() as root:
            meta=metadata(); meta['links']=[dict(URL='https://repo.example/oa.pdf',source='openalex',**{'content-type':'application/pdf'})]
            engine=FreeSources(root,{},require_verified=True)
            with patch.object(engine,'provider',return_value=([],[dict(source='discovery',status='timeout')])), \
                 patch.object(engine,'fetch',return_value=(pdf_bytes(),'https://repo.example/oa.pdf')):
                result=engine.acquire(meta)
            self.assertEqual(result['source'],'openalex')
            self.assertEqual(result['validation']['status'],'verified')

    def test_untrusted_metadata_cannot_request_elsevier_credentials(self):
        with tempfile.TemporaryDirectory() as root:
            meta=metadata(); meta['links']=[dict(URL='https://example.org/a.pdf',source='elsevier_api',**{'content-type':'application/pdf'})]
            engine=FreeSources(root,{'elsevier_api_key':'PRIVATE'})
            with patch.object(engine,'provider',return_value=([],[])), \
                 patch.object(engine,'fetch',return_value=(pdf_bytes(),'https://example.org/a.pdf')) as fetch:
                engine.acquire(meta)
            self.assertNotIn('PRIVATE',repr(fetch.call_args))


if __name__ == '__main__':
    if '--child' in sys.argv:
        from lookup_protocol import publish
        from lookup_state import configured_state
        configured_state().admit('fixture.example')
        result,elapsed=race(FreeSources(sys.argv[-1],{}),delay=3)
        publish(dict(status='ready',doi=metadata()['doi'],pdf=result['pdf'],fixture_seconds=elapsed))
    else:
        unittest.main()
