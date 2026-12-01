import hashlib
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import Mock, patch

from reportlab.pdfgen import canvas
import library_tasks as lt
import request_download as rd
import personal_download as pd
from test_request_download import FakeSite, CREATE, META, DOI, detail


class Bridge:
    def __init__(self):
        self.items = {}
        self.attached = {}
        self.instance = 'isolated-library'
        self.fail_after_attach = False
    def probe(self, collection):
        if collection != 'TESTKEY1':
            raise pd.DownloadError('zotero_collection_changed')
        return dict(instance=self.instance)
    def ensure(self, meta, collection, item_key=None):
        if item_key and self.items.get(meta['doi']) != item_key:
            raise pd.DownloadError('zotero_item_changed')
        return self.items.setdefault(meta['doi'], 'ITEMKEY1')
    def inspect_doi(self, doi, item_key=None):
        return None
    def attach(self, file, meta, collection, item_key):
        digest = hashlib.sha256(file.read_bytes()).hexdigest()
        self.attached[(item_key,digest)] = 'ATTACH01'
        if self.fail_after_attach:
            self.fail_after_attach = False
            raise pd.DownloadError('zotero_connection_failed')
        return dict(zotero_attachment='ATTACH01',path='/mock-zotero/storage/paper.pdf')


def make_pdf(path, doi=DOI):
    c = canvas.Canvas(str(path))
    c.drawString(20,800,META['title'] + ' Smith ' + doi)
    for _ in range(2):
        for y in range(40,750,20):
            c.drawString(20,y,'Methods results discussion references. '*3)
        c.showPage()
    c.save()


class TasksTests(unittest.TestCase):
    def record(self, pdf=True):
        return dict(item_key='ITEMKEY1',collections=['TESTKEY1'],metadata=META,
                    attachment=dict(path='/managed/article.pdf',pages=3,
                        zotero_attachment='ATTACH01',sha256='a'*64) if pdf else None)

    def test_present_pdfs_skip_network_balance_import_and_staging(self):
        self.bridge.inspect_doi=Mock(return_value=self.record())
        self.bridge.ensure=Mock(side_effect=AssertionError('existing parent changed'))
        self.bridge.attach=Mock(side_effect=AssertionError('duplicate attachment'))
        self.q.lookup=Mock(side_effect=AssertionError('unexpected download'))
        command=dict(self.command,dois=[DOI,'10.1234/second'],_contact_missing=True)
        ids=self.q.submit(command,None,Mock(side_effect=AssertionError('unexpected balance query')))
        self.q.tick()
        for ident in ids:
            task=self.q.store.get(ident)
            self.assertEqual((task['state'],task['attachment_key'],task['reused_pdf']),('complete','ATTACH01',True))
        self.assertFalse(list((self.root/'library-staging').glob('*')))
        self.q.lookup.assert_not_called()

    def test_missing_item_is_pinned_and_new_attachment_wins_before_paid_request(self):
        self.bridge.inspect_doi=Mock(return_value=self.record(False))
        self.bridge.items[DOI]='ITEMKEY1'
        ident,=self.submit()
        task=self.q.store.get(ident)
        self.assertEqual(task['item_key'],'ITEMKEY1')
        task.update(state='free_miss');self.q.store.save(task)
        self.bridge.inspect_doi.return_value=self.record()
        site=Mock()
        self.q._site_step(task,site,'owner1',threading.Event())
        site.call.assert_not_called()
        self.assertEqual(self.q.store.get(ident)['state'],'complete')
        self.bridge.inspect_doi.assert_called_with(DOI,'ITEMKEY1')

    def test_mid_download_local_hit_avoids_a_second_attachment(self):
        self.bridge.inspect_doi=Mock(return_value=self.record(False))
        ident,=self.submit()
        self.bridge.inspect_doi.return_value=self.record()
        self.bridge.attach=Mock(side_effect=AssertionError('duplicate attachment'))
        self.q._deliver(self.q.store.get(ident),{})
        self.assertEqual(self.q.store.get(ident)['attachment_key'],'ATTACH01')
        self.bridge.attach.assert_not_called()

    def test_background_download_to_original_then_resubmit_from_an_empty_queue(self):
        managed=self.root/'storage'/'FILEKEY1'/'paper.pdf'
        managed.parent.mkdir(parents=True)
        downloads=self.root/'Downloads'
        downloads.mkdir()
        self.bridge.items[DOI]='ITEMKEY1'
        def inspect(doi, item_key=None):
            self.assertEqual(doi,DOI)
            self.assertIn(item_key,(None,'ITEMKEY1'))
            record=self.record(False)
            if managed.exists():
                proof=lt.validate_pdf(managed,META)
                record['attachment']=dict(path=str(managed),pages=proof['pages'],sha256=proof['sha256'],
                                           zotero_attachment='FILEKEY1')
            return record
        def lookup(cache,doi,stop):
            self.assertTrue(cache.is_relative_to(self.root/'library-staging'))
            pdf=cache/'provided.pdf'
            make_pdf(pdf,doi)
            return dict(pdf=str(pdf),metadata=META)
        def attach(file,meta,collection,item_key):
            self.assertEqual((item_key,collection),('ITEMKEY1','TESTKEY1'))
            managed.write_bytes(file.read_bytes())
            return inspect(DOI,item_key)['attachment']
        self.bridge.inspect_doi=inspect
        self.bridge.attach=Mock(side_effect=attach)
        self.q.lookup=Mock(side_effect=lookup)
        self.submit(enable_request=False)
        self.tick()
        for future,_ in self.q.futures.values(): future.result(timeout=3)
        self.tick()
        first=self.job()
        self.assertEqual((first['state'],first['item_key'],first['attachment_key']),('complete','ITEMKEY1','FILEKEY1'))
        self.assertFalse(list(self.q.stage(first).rglob('*.pdf')))
        self.assertEqual(lt.validate_pdf(managed,META)['sha256'],first['source_sha256'])
        repeat=lt.LibraryTasks(self.root/'repeat',lambda *a,**kw:None,bridge=self.bridge)
        try:
            repeat.lookup=Mock(side_effect=AssertionError('re-downloaded'))
            ident,=repeat.submit(self.command,None)
            repeat.tick()
            second=repeat.store.get(ident)
            self.assertEqual((second['state'],second['reused_pdf'],second['path']),('complete',True,str(managed)))
            repeat.lookup.assert_not_called()
        finally:
            repeat.close()
        self.q.lookup.assert_called_once()
        self.bridge.attach.assert_called_once()
        self.assertEqual(self.site.calls,[])
        self.assertEqual(list(downloads.iterdir()),[])

    def test_ambiguous_record_does_not_block_missing_member_of_batch(self):
        self.bridge.inspect_doi=Mock(side_effect=[pd.DownloadError('zotero_pdf_needs_review'),None])
        ids=self.q.submit(dict(self.command,dois=[DOI,'10.1234/second']),'owner1',None)
        self.assertEqual([self.q.store.get(i)['state'] for i in ids],['review','queued'])
        self.assertEqual(self.q.store.get(ids[1])['batch_size'],1)

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.clock = 1000.
        self.events = []
        self.bridge = Bridge()
        self.q = lt.LibraryTasks(self.root, lambda *a,**kw:self.events.append((a,kw)), clock=lambda:self.clock, bridge=self.bridge)
        self.site = FakeSite()
        original = self.site.call
        self.site.call = lambda p,f=None: original(p,f).replace('671','1200') if p == '/assist/create' and f is None else original(p,f)
        self.command = dict(doi=DOI, destination_mode='zotero',zotero_collection='TESTKEY1',enable_request=True,
                            reward=10,point_cap=50,batch_cap=200,wait_minutes=5,fast=False)
    def test_cleanup_only_reclaims_unselected_cache_in_registered_task(self):
        import os
        task = self.seed()
        folder = self.q.stage(task) / 'free_sources' / hashlib.sha256(task['doi'].encode()).hexdigest()[:20]
        folder.mkdir(parents=True)
        stale, winner, receipt = [folder/(c*64+'.pdf') for c in 'abc']
        for path in (stale, winner, receipt):
            path.write_bytes(b'pdf'); os.utime(path, (1,1))
        winner.with_suffix('.json').write_text('{}')
        task['pdf'] = str(receipt)
        external = folder.parents[2]/'external'/'my.pdf'
        external.parent.mkdir(); external.write_bytes(b'private')
        self.q.reclaim_lookup_cache([task])
        self.assertFalse(stale.exists())
        self.assertTrue(winner.exists() and receipt.exists() and external.exists())
        self.assertEqual(self.q.recovery_bytes(),6)

    def tearDown(self):
        self.q.close()
        self.temp.cleanup()
    def job(self):
        return self.q.store.rows()[0]
    def submit(self, **updates):
        return self.q.submit(dict(self.command,**updates),'owner1',1200)
    def seed(self, state='free_miss'):
        self.submit()
        task = self.job()
        task.update(metadata=META,state=state,title=META['title'])
        self.q.store.save(task)
        return task
    def test_retry_routes_preserve_authority_and_receipts(self):
        task=self.seed('review')
        for pdf,request,state in [('', '', 'queued'),('', 'REQ123','waiting'),('fixture.pdf','REQ123','importing')]:
            task.update(state='review',pdf=pdf,request_id=request,reserved=32,reason='request_post_uncertain')
            self.q.store.save(task)
            self.q.retry(task['id'],'owner1')
            result=self.job()
            self.assertEqual(result['state'],'review'); self.assertEqual(result['reserved'],32)
            self.assertIn(task['id'],self.q.reconcile_requests)
            self.assertEqual(result['settings'],task['settings']); self.assertEqual(result['paid'],task['paid'])
        task.update(state='review',pdf='',request_id='',paid=False)
        self.q.store.save(task); self.q.retry(task['id'],'owner1')
        self.assertFalse(self.job()['paid']); self.assertEqual(self.job()['state'],'review')
    def tick(self, seconds=1):
        self.clock += seconds
        self.q.tick(self.site,'owner1')
        # Let the real bounded daemon finish between simulated clock ticks.
        if self.q.file_index.thread:self.q.file_index.thread.join(timeout=1)

    def test_complete_pdf_size_mismatch_recovered_without_site_or_new_token(self):
        task = self.seed('waiting')
        task.update(request_id='REQ123', reason='request_file_size_mismatch',
                    wait_until=self.clock+300, reserved=10)
        self.q.store.save(task)
        requests = rd.Requests(self.root/'accounts/owner1/personal-requests', self.site, 'owner1', threading.Event())
        requests.save(dict(doi=DOI, request_id='REQ123', reserved=10,
                           state='waiting', files={'FILE12':dict(token_uncertain=False)}))
        requests.close()
        candidate = self.q.stage(task)/'ablesci-FILE12.pdf'
        make_pdf(candidate)
        self.site.call = Mock(side_effect=AssertionError('local recovery must not call website'))
        self.q._site_step(task, self.site, 'owner1', threading.Event())
        self.assertEqual(task['state'], 'complete')
        self.assertEqual(task['reserved'], 10)
        self.assertEqual(len(self.bridge.attached), 1)
        self.site.call.assert_not_called()

    def test_size_recovery_requires_full_pdf_and_exact_identity(self):
        candidate = self.root/'recover.pdf'
        make_pdf(candidate)
        self.assertTrue(rd.recoverable_size_mismatch(candidate, META))
        self.assertFalse(rd.recoverable_size_mismatch(candidate, dict(META, doi='10.1234/wrong')))
        original = candidate.read_bytes()
        candidate.write_bytes(original[:-40])
        self.assertFalse(rd.recoverable_size_mismatch(candidate, META))
        candidate.write_bytes(b'%PDF-'+b'x'*1500+b'\n%%EOF')
        self.assertFalse(rd.recoverable_size_mismatch(candidate, META))

    def test_compact_metadata_preserves_published_page_count_guard(self):
        self.assertEqual(lt.compact_meta(dict(META, page_range='10-20'), DOI)['page_range'], '10-20')

    def test_old_queued_markup_title_is_normalized_without_resetting_receipts(self):
        task=self.seed('review')
        task.update(title='<scp>AI</scp> washing',
                    metadata=dict(META,title='<scp>AI</scp> washing'),
                    reserved=20,request_id='REQ123',reason='request_form_changed:csrf')
        self.q.store.save(task)
        self.q.close()
        self.q=lt.LibraryTasks(self.root,lambda *a,**kw:None,clock=lambda:self.clock,bridge=self.bridge)
        actual=self.job()
        self.assertEqual(actual['title'],'AI washing')
        self.assertEqual(actual['metadata'],dict(task['metadata'],title='AI washing'))
        for key in ('reserved','request_id','settings','destination','binding','batch'):
            self.assertEqual(actual[key],task[key])
        self.assertEqual(actual['last_error'],{'reason':'request_form_changed:csrf'})
        self.assertNotIn('at',actual['last_error'])
        self.assertEqual(lt.compact_meta(task['metadata'],DOI)['title'],'AI washing')

    def test_dois_deduplicate_and_validate_limits(self):
        self.assertEqual(lt.parse_dois(DOI+'\nhttps://doi.org/'+DOI),[DOI])
        self.assertEqual(lt.parse_dois('https://papers.ssrn.com/sol3/papers.cfm?abstract_id=7541680'),
                         ['10.2139/ssrn.7541680'])
        self.assertEqual(len(lt.parse_dois([f'10.1234/{i}' for i in range(30)])),30)
        for value in ('bad', '', [], [DOI]*101, [f'10.1234/{i}' for i in range(31)]):
            with self.assertRaises(pd.DownloadError): lt.parse_dois(value)

    def test_verified_input_pdf_uses_normal_local_delivery_without_network_or_import(self):
        folder=self.root/'input-staging'; folder.mkdir()
        file=folder/'provided.pdf';make_pdf(file)
        destination=self.root/'local-pdfs';destination.mkdir()
        self.q.lookup=Mock(side_effect=AssertionError('provided PDF must not be fetched again'))
        self.q.submit(dict(self.command,enable_request=False,destination_mode='local',
                          destination=str(destination),zotero_collection='',
                          _resolved_input_pdfs={DOI:dict(pdf=str(file),metadata=META)}),'owner1')
        self.tick()
        for future,_ in self.q.futures.values():future.result(timeout=2)
        self.tick()
        actual=self.job()
        self.assertEqual(actual['state'],'complete')
        self.assertTrue(Path(actual['path']).is_file())
        self.assertEqual(actual['mode'],'local');self.assertNotIn('item_key',actual)
        self.assertEqual(self.site.calls,[]);self.assertEqual(self.bridge.attached,{})
        self.q.lookup.assert_not_called()
    def test_fast_poll_failure_still_backs_off(self):
        task=self.seed('waiting')
        self.q._error(task,pd.DownloadError('site_http_429'))
        self.assertEqual(self.job()['next_check'],self.clock+60)
        self.q._error(self.job(),pd.DownloadError('site_http_429'))
        self.assertEqual(self.job()['next_check'],self.clock+120)

    def test_retry_never_exceeds_five_minutes(self):
        task=self.seed('awaiting_pdf')
        for reason in ('request_login_required', 'site_http_429', 'request_transfer_timeout', 'lookup_failed'):
            task['failures']=0
            for delay in (60,120,240,300,300,300):
                self.q._error(task,pd.DownloadError(reason))
                self.assertEqual(self.job()['next_check'],self.clock+delay)
                self.assertEqual(self.job()['state'],'awaiting_pdf')

    def test_login_wakes_original_poll_and_preserves_binding_budget(self):
        task=self.seed('awaiting_pdf')
        task.update(request_id='REQ123',item_key='ITEMKEY1',reserved=32,
                    failures=12,reason='request_login_required',next_check=self.clock+3600)
        self.q.store.save(task)
        self.q.resume_after_login('owner1')
        expected=dict(task,next_check=self.clock,reason='',failures=0)
        self.assertEqual({k:v for k,v in self.job().items() if k!='history'},
                         {k:v for k,v in expected.items() if k!='history'})
        self.assertEqual(self.job()['history'][-1]['changes'],{'reason':''})
        self.site.call=Mock(side_effect=AssertionError('login wake must not perform IO'))
        self.q.resume_after_login('owner1')
        self.site.call.assert_not_called()

    def test_login_wake_is_account_and_state_scoped(self):
        task=self.seed('waiting')
        task.update(request_id='REQ123',reason='request_login_required',next_check=self.clock+3600)
        self.q.store.save(task)
        self.q.resume_after_login('different-owner')
        self.assertEqual(self.job(),task)
        for state in ('complete','cancelled','closed','review','posting','free_miss','importing'):
            task['state']=state
            self.q.store.save(task)
            self.q.resume_after_login('owner1')
            self.assertEqual(self.job(),task)
        task.update(state='waiting',reason='site_http_429')
        self.q.store.save(task)
        self.q.resume_after_login('owner1')
        self.assertEqual(self.job(),task)

    def test_login_wakes_authorized_prepost_without_clearing_write_receipts(self):
        task = self.seed('free_miss')
        task.update(reason='login_required', next_check=self.clock+300, reserved=27)
        self.q.store.save(task)
        self.q.resume_after_login('owner1')
        self.assertEqual((self.job()['next_check'],self.job()['reserved']), (self.clock,27))
        for guard in ('write_uncertain', 'automation_paused', 'external_cost_unknown'):
            self.q.store.save(dict(task, **{guard:True}))
            self.q.resume_after_login('owner1')
            self.assertEqual(self.job()['next_check'],self.clock+300)

    def test_login_wakes_healthy_waiting_poll_but_not_missing_receipt(self):
        task=self.seed('waiting')
        task.update(reason='',next_check=self.clock+600)
        self.q.store.save(task)
        self.q.resume_after_login('owner1')
        self.assertEqual(self.job(),task)
        task['request_id']='REQ123'
        self.q.store.save(task)
        self.q.resume_after_login('owner1')
        self.assertEqual(self.job(),dict(task,next_check=self.clock))

    def test_thirty_free_jobs_do_not_expand_concurrency(self):
        self.q.submit(dict(self.command,enable_request=False,dois=[f'10.1234/{i}' for i in range(30)]),None)
        self.assertEqual(len(self.q.store.rows()),30)
        self.assertEqual(self.q.pool._max_workers,2)

    def test_submit_idempotent_preserves_budget(self):
        first=self.submit()
        self.assertEqual(self.submit(point_cap=120),first)
        self.assertEqual(len(self.q.store.rows()),1)
        self.assertEqual(self.job()['settings']['cap'],50)
    def test_batch_gate_strict_greater_than_1000(self):
        for balance in (None,0,1000,True):
            with self.assertRaisesRegex(pd.DownloadError,'batch_balance_required'):
                self.q.submit(dict(self.command,dois=[DOI,'10.1234/second']),'owner1',balance)
        self.q.submit(dict(self.command,dois=[DOI,'10.1234/second']),'owner1',1001)
    def test_batch_free_only_works_without_balance_or_login(self):
        self.q.submit(dict(self.command,enable_request=False,dois=[DOI,'10.1234/second']),None)
        self.assertEqual(len(self.q.store.rows('local')),2)
    def test_no_login_paid_no_jobs(self):
        with self.assertRaisesRegex(pd.DownloadError,'login_required'): self.q.submit(self.command,None)
        self.assertEqual(self.q.store.rows(),[])
    def test_missing_extension_before_any_paid_action(self):
        self.bridge.probe=Mock(side_effect=pd.DownloadError('zotero_extension_required'))
        with self.assertRaisesRegex(pd.DownloadError,'extension_required'): self.submit()
        self.assertEqual(self.site.calls,[])
    def test_metadata_after_five_minutes_ten_minute_poll_and_restart(self):
        self.seed()
        self.site.html=detail(files=False)
        self.tick()
        self.assertEqual(self.job()['state'],'waiting')
        self.assertEqual(self.bridge.items,{})
        self.tick()
        self.assertEqual(self.job()['next_check'],self.clock+3)
        calls=len(self.site.calls)
        self.tick(2)
        self.assertEqual(len(self.site.calls),calls)
        self.tick(300)
        self.assertEqual(self.job()['state'],'awaiting_pdf')
        self.assertEqual(self.job()['next_check'],self.clock+600)
        item_key=self.job()['item_key']
        count=len(self.site.calls)
        self.tick(599)
        self.assertEqual(len(self.site.calls),count)
        self.q.close()
        self.q=lt.LibraryTasks(self.root,lambda *a,**kw:None,clock=lambda:self.clock,bridge=self.bridge)
        self.tick()
        self.assertEqual(self.job()['item_key'],item_key)
        self.assertEqual(len([c for c in self.site.calls if c[0]=='/assist/create' and c[1]]),1)
    def test_late_pdf_attaches_original_and_cleans_only_stage(self):
        self.seed()
        self.site.html=detail(files=False)
        self.tick(); self.tick(300)
        original_key=self.job()['item_key']
        user_file=self.root/'keep.pdf'; user_file.write_bytes(b'user-owned')
        def receive(store, cache, path, job, meta, settings):
            pdf=cache/'late.pdf'; make_pdf(pdf)
            return dict(pdf=str(pdf),metadata=meta)
        self.site.html=detail(files=True)
        with patch.object(rd.Requests,'receive',receive): self.tick(600)
        self.assertEqual(self.job()['state'],'complete')
        self.assertEqual(self.job()['item_key'],original_key)
        self.assertEqual(len(self.bridge.items),1)
        self.assertEqual(len(self.bridge.attached),1)
        self.assertEqual(list(self.q.stage(self.job()).rglob('*.pdf')),[])
        self.assertEqual(user_file.read_bytes(),b'user-owned')
    def test_import_ack_lost_reconciles_without_duplicate(self):
        task=self.seed('importing')
        pdf=self.q.stage(task)/'paper.pdf'; make_pdf(pdf)
        task['pdf']=str(pdf); self.q.store.save(task)
        self.bridge.fail_after_attach=True
        self.tick()
        self.assertEqual(self.job()['state'],'importing')
        self.assertTrue(pdf.exists())
        self.q.close()
        self.q=lt.LibraryTasks(self.root,lambda *a,**kw:None,clock=lambda:self.clock,bridge=self.bridge)
        self.tick()
        self.assertEqual(self.job()['state'],'complete')
        self.assertEqual(len(self.bridge.items),1)
        self.assertEqual(len(self.bridge.attached),1)

    def test_login_recovery_receives_late_pdf_without_repost_or_duplicate(self):
        self.seed()
        self.site.html=detail(files=False)
        self.tick(); self.tick(300)
        before=self.job()
        broken=dict(before,reason='request_login_required',failures=12,next_check=self.clock+3600)
        self.q.store.save(broken)
        self.q.resume_after_login('owner1')
        def receive(store,cache,path,job,meta,settings):
            pdf=cache/'late.pdf'; make_pdf(pdf)
            return dict(pdf=str(pdf),metadata=meta)
        self.site.html=detail(files=True)
        with patch.object(rd.Requests,'receive',receive):
            self.tick()
        after=self.job()
        self.assertEqual(after['state'],'complete')
        for key in ('request_id','item_key','reserved','settings','batch_cap','collection'):
            self.assertEqual(after[key],before[key])
        self.assertEqual(len(self.bridge.items),1)
        self.assertEqual(len(self.bridge.attached),1)
        self.assertEqual(len([c for c in self.site.calls if c[0]=='/assist/create' and c[1]]),1)
        self.assertEqual(list(self.q.stage(after).rglob('*.pdf')),[])

    def test_worker_recovers_expired_poll_then_delivers_on_original_zotero_task(self):
        from desktop_worker import DesktopWorker
        from unittest.mock import MagicMock
        self.seed()
        self.site.html=detail(files=False)
        self.tick(); self.tick(300)
        before=self.job()
        expired=MagicMock(last=0)
        expired.call.side_effect=lt.bot.Halt('login_required')
        self.site.last=0
        self.site.login=Mock()
        w=DesktopWorker(self.root,lambda _:None,lambda:self.site)
        w.site,w.owner,w.library=expired,'owner1',self.q
        w.login_credentials=('fixture','private')
        self.site.html=detail(files=True)
        self.clock+=301
        def receive(store,cache,path,job,meta,settings):
            pdf=cache/'answer.pdf'; make_pdf(pdf)
            return dict(pdf=str(pdf),metadata=meta)
        with patch.dict('os.environ',{'SCANSCI_EMAIL':'fixture@example.org'}), \
                patch.object(w,'confirm_account',return_value='owner1'), \
                patch.object(rd.Requests,'receive',receive), patch.object(w,'upload_followup_tick'):
            w.maintenance_tick()
            self.assertIs(w.site,self.site)
            self.site.login.assert_called_once_with('fixture','private')
            w.maintenance_tick()
        after=self.job()
        self.assertEqual(after['state'],'complete')
        for key in ('id','request_id','item_key','settings','reserved','batch_cap','collection'):
            self.assertEqual(after[key],before[key])
        self.assertEqual(len(self.bridge.attached),1)
        self.assertEqual(len([c for c in self.site.calls if c[0]=='/assist/create' and c[1]]),1)
        self.assertEqual(list(self.q.stage(after).rglob('*.pdf')),[])

    def test_successful_poll_resets_failure_streak(self):
        self.seed(); self.site.html=detail(files=False); self.tick()
        task=self.job(); task.update(failures=12,reason='request_login_required')
        self.q.store.save(task)
        self.tick()
        self.assertEqual(self.job()['failures'],0)
        self.assertEqual(self.job()['reason'],'')

    def test_acceptance_only_after_managed_receipt_revalidated(self):
        task=self.seed('complete')
        task.update(request_id='REQ123',item_key='ITEMKEY1',attachment_key='ATTACH01',
                    path='/mock-zotero/paper.pdf',pdf=str(self.q.stage(task)/'ablesci-FILE12.pdf'),reserved=32)
        self.q.store.save(task)
        self.bridge.verify_receipt=Mock(return_value='a'*64)
        with patch.object(lt.ra,'confirm',return_value='confirmed') as confirm:
            self.tick()
            confirm.assert_called_once()
            self.bridge.verify_receipt.assert_called_once()
        self.assertEqual(self.job()['acceptance'],'confirmed')
        self.assertEqual(self.job()['state'],'complete')
        self.assertEqual(self.job()['reserved'],32)

    def test_bad_managed_receipt_blocks_acceptance_but_keeps_complete_pdf_state(self):
        task=self.seed('complete')
        task.update(request_id='REQ123',item_key='ITEMKEY1',attachment_key='ATTACH01',
                    pdf=str(self.q.stage(task)/'ablesci-FILE12.pdf'),reserved=32)
        self.q.store.save(task)
        self.bridge.verify_receipt=Mock(side_effect=pd.DownloadError('download_identity_failed'))
        with patch.object(lt.ra,'confirm') as confirm:
            self.tick();confirm.assert_not_called()
        self.assertEqual(self.job()['state'],'complete')
        self.assertEqual(self.job()['acceptance'],'review')

    def test_local_or_metadata_only_never_accepted(self):
        task=self.seed('awaiting_pdf');task.update(request_id='REQ123',item_key='ITEMKEY1')
        self.assertFalse(self.q.needs_acceptance(task))
        task.update(state='complete',mode='local',attachment_key='ATTACH01')
        self.assertFalse(self.q.needs_acceptance(task))

    def test_confirmed_acceptance_releases_only_pending_acceptance_gate(self):
        task=self.seed('complete')
        task.update(request_id='REQ123',item_key='ITEMKEY1',attachment_key='ATTACH01',
                    path='/mock-zotero/paper.pdf',pdf=str(self.q.stage(task)/'ablesci-FILE12.pdf'),reserved=32)
        self.q.store.save(task)
        blocked=dict(task,id='b'*32,doi='10.1234/blocked',state='review',reason='request_pending_acceptance')
        blocked.pop('request_id')
        manual=dict(blocked,id='c'*32,doi='10.1234/manual',reason='request_post_uncertain')
        self.q.store.save(blocked);self.q.store.save(manual)
        self.bridge.verify_receipt=Mock(return_value='a'*64)
        with patch.object(lt.ra,'confirm',return_value='confirmed'):
            self.q.acceptance_step(task,self.site,'owner1',threading.Event())
        resumed=self.q.store.get(blocked['id'])
        self.assertEqual(resumed['state'],'free_miss')
        self.assertEqual(resumed['reserved'],blocked['reserved'])
        self.assertEqual(resumed['settings'],blocked['settings'])
        self.assertEqual(self.q.store.get(manual['id']),manual)

    def test_stopping_confirmation_preserves_completed_task(self):
        task=self.seed('complete');task.update(request_id='REQ123',attachment_key='ATTACH01',acceptance='pending')
        self.q.store.save(task)
        self.q.cancel(task['id'],'owner1')
        self.assertEqual(self.job()['state'],'complete')
        self.assertFalse(self.q.needs_acceptance(self.job()))
    def test_post_receipt_lost_never_reposts(self):
        self.seed(); self.site.post_error=True; self.tick()
        self.assertEqual(self.job()['state'],'review')
        self.assertEqual(self.job()['reserved'],10)
        self.q.close(); self.q=lt.LibraryTasks(self.root,lambda *a,**kw:None,clock=lambda:self.clock,bridge=self.bridge)
        self.tick(600)
        self.assertEqual(len([c for c in self.site.calls if c[0]=='/assist/create' and c[1]]),1)
    def test_closed_post_does_not_repost(self):
        self.seed(); self.site.html=detail(files=False); self.tick()
        self.site.html=detail(files=False,waiting=False).replace('>status<','>已关闭<'); self.tick()
        self.assertEqual(self.job()['state'],'closed')
        self.assertTrue(self.job()['closure_verified'])
        self.tick(600)
        self.assertEqual(len([c for c in self.site.calls if c[0]=='/assist/create' and c[1]]),1)
    def test_legacy_false_closed_rechecks_original_without_reposting(self):
        self.seed(); self.site.html=detail(files=False); self.tick()
        task=self.job(); task.update(state='closed',reason='request_closed_without_pdf')
        self.q.store.save(task)
        self.q.close(); self.q=lt.LibraryTasks(self.root,lambda *a,**kw:None,clock=lambda:self.clock,bridge=self.bridge)
        self.assertEqual(self.job()['state'],'review')
        self.assertEqual(self.job()['reason'],'request_status_recheck')
        self.assertEqual(self.job()['reserved'],10)
        self.site.html=detail(files=False,waiting=False).replace('>status<','>待确认<')
        self.tick(300);self.tick()
        self.assertEqual(self.job()['state'],'awaiting_pdf')
        self.assertEqual(self.job()['site_status'],'answered')
        self.assertEqual(len(self.bridge.items),1)
        self.assertEqual(len([c for c in self.site.calls if c[0]=='/assist/create' and c[1]]),1)

    def test_confirmed_closed_not_reopened_on_restart(self):
        task=self.seed('closed')
        task.update(reason='request_closed_without_pdf',request_id='REQ123',closure_verified=True)
        self.q.store.save(task)
        self.q.close(); self.q=lt.LibraryTasks(self.root,lambda *a,**kw:None,clock=lambda:self.clock,bridge=self.bridge)
        self.tick(600)
        self.assertEqual(self.job()['state'],'closed')
        self.assertEqual(self.site.calls,[])

    def test_unknown_status_remains_tracked_with_bounded_backoff(self):
        self.seed(); self.site.html=detail(files=False); self.tick()
        self.site.html=detail(files=False,waiting=False)
        self.tick()
        self.assertEqual(self.job()['state'],'waiting')
        self.assertEqual(self.job()['reason'],'request_status_unconfirmed')
        self.assertEqual(self.job()['next_check'],self.clock+15)
        self.assertFalse(self.job()['closure_verified'])
        self.tick(300)
        self.assertEqual(len(self.bridge.items),1)
        self.assertEqual(self.job()['next_check'],self.clock+30)
    def test_account_switch_never_uses_other_session(self):
        self.seed(); self.q.tick(self.site,'another')
        self.assertEqual(self.site.calls,[])
    def test_cancel_preserves_original_request_and_metadata(self):
        self.seed(); self.site.html=detail(files=False); self.tick(); self.tick(300)
        self.q.cancel(self.job()['id'],'owner1'); count=len(self.site.calls)
        self.tick(600)
        self.assertEqual(len(self.site.calls),count)
        self.assertTrue(self.bridge.items)
        self.assertEqual(self.job()['state'],'cancelled')
    def test_changed_library_does_not_create_duplicate(self):
        self.seed(); self.site.html=detail(files=False); self.tick()
        self.bridge.instance='another-library'; self.tick(300)
        self.assertEqual(self.job()['state'],'review')
        self.assertEqual(self.bridge.items,{})
    def test_budget_counts_uncertain_other_posts(self):
        ids=self.submit(dois=[DOI,'10.1234/second'],batch_cap=15)
        task=self.q.store.get(ids[0]); task.update(metadata=META,state='free_miss'); self.q.store.save(task)
        store=rd.Requests(self.root/'accounts/owner1/personal-requests',self.site,'owner1',threading.Event())
        store.save(dict(doi='10.1234/second',reserved=10,files={},state='posting_uncertain')); store.close()
        self.tick()
        self.assertEqual(self.q.store.get(ids[0])['reason'],'request_budget_exceeded')
        self.assertFalse(any(p=='/assist/create' and f for p,f in self.site.calls))
    def test_balance_drop_blocks_new_batch_posts(self):
        self.submit(dois=[DOI,'10.1234/second'])
        task=self.job(); task.update(metadata=META,state='free_miss'); self.q.store.save(task)
        original=self.site.call
        self.site.call=lambda p,f=None: original(p,f).replace('1200','1000') if p=='/assist/create' and f is None else original(p,f)
        self.tick()
        self.assertEqual(self.q.store.get(task['id'])['reason'],'batch_balance_required')
        self.assertFalse(any(p=='/assist/create' and f for p,f in self.site.calls))
    def test_free_pdf_no_website_requests(self):
        def lookup(cache,doi,stop):
            file=cache/'oa.pdf'; make_pdf(file)
            return dict(pdf=str(file),metadata=META)
        self.q.lookup=lookup; self.submit()
        self.tick()
        for f,_ in self.q.futures.values(): f.result(timeout=2)
        self.tick()
        self.assertEqual(self.job()['state'],'complete')
        self.assertEqual(self.site.calls,[])
    def test_lookup_pool_bounded_to_two(self):
        barrier=threading.Event()
        self.q.lookup=lambda *args: barrier.wait(2)
        self.submit(dois=[f'10.1234/p{i}' for i in range(10)])
        self.tick()
        self.assertEqual(len(self.q.futures),2)
        barrier.set()
    def test_snapshot_not_repeated_without_change(self):
        self.submit(); n=len(self.events)
        self.q.snapshot('owner1'); self.q.snapshot('owner1')
        self.assertEqual(len(self.events),n)

    def test_cached_filter_reader_thread_never_reads_db_or_files(self):
        self.seed('waiting'); self.q.snapshot('owner1')
        before=self.q.store.rows()
        outcome=[]
        with patch.object(self.q.store,'rows',side_effect=AssertionError('DB on input reader')), \
             patch.object(self.q,'missing_pdf',side_effect=AssertionError('filesystem on input reader')):
            thread=threading.Thread(target=lambda:outcome.append(self.q.cached_view('owner1','waiting')))
            thread.start(); thread.join(timeout=.5)
        self.assertFalse(thread.is_alive())
        self.assertEqual(outcome,[True])
        self.assertEqual(self.events[-1][1]['filter'],'waiting')
        self.assertEqual(self.q.store.rows(),before)
        self.assertFalse(self.q.cached_view('foreign','all'))

    def test_shutdown_cancellation_is_immediate_without_join(self):
        event=threading.Event()
        self.q.futures['test']=(Mock(),event)
        with patch.object(self.q.pool,'shutdown',side_effect=AssertionError('blocking join')):
            self.q.request_close()
        self.assertTrue(event.is_set())
        self.assertTrue(self.q.repair_stop.is_set())
        self.q.futures.clear()

    def test_shutdown_does_not_cancel_persisted_tracking(self):
        task=self.seed('retrieving')
        stopped=threading.Event(); stopped.set()
        self.q.request_close()
        self.q.tick(self.site,'owner1',stopped)
        self.assertEqual(self.job(),task)

    def test_shutdown_during_live_pickup_preserves_waiting(self):
        task=self.seed('waiting')
        stopped=threading.Event()
        def shutdown(*args):
            stopped.set()
            raise pd.DownloadError('download_cancelled')
        with patch.object(self.q,'_site_step',side_effect=shutdown):
            self.q.tick(self.site,'owner1',stopped)
        self.assertTrue(stopped.is_set())
        self.assertEqual(self.job()['state'],task['state'])

    def test_view_categories_preserve_import_and_acceptance_distinction(self):
        task=self.seed('complete')
        self.assertEqual(self.q.category(task),'complete')
        task.update(request_id='REQ123',attachment_key='ATTACH01')
        self.assertEqual(self.q.category(task),'acceptance')  # legacy import receipt
        for acceptance, expected in [('pending','acceptance'),('confirmed','complete'),('review','review')]:
            task['acceptance']=acceptance
            self.assertEqual(self.q.category(task),expected)
        task.update(acceptance_reason='request_acceptance_stopped',auto_accept=False)
        self.assertEqual(self.q.category(task),'stopped')
        for state, expected in [('waiting','waiting'),('awaiting_pdf','waiting'),('queued','processing'),
                                ('importing','processing'),('review','review'),('closed','closed'),('cancelled','stopped')]:
            self.assertEqual(self.q.category(dict(state=state)),expected)

    def test_filter_counts_all_history_before_paginating_without_mutation(self):
        task=self.seed('complete')
        for i in range(120):
            self.q.store.save(dict(task,id=f'{i:032x}',doi=f'10.1234/history{i}',created=i))
        pending=dict(task,id='p'*32,doi='10.1234/pending',request_id='REQ123',attachment_key='ATTACH01',created=1)
        foreign=dict(pending,id='f'*32,doi='10.1234/foreign',account='other')
        self.q.store.save(pending);self.q.store.save(foreign)
        before=self.q.store.rows()
        self.q.set_view('owner1','acceptance')
        event=self.events[-1][1]
        self.assertEqual(event['counts']['all'],122)
        self.assertEqual(event['counts']['complete'],121)
        self.assertEqual(event['filtered_total'],1)
        self.assertEqual(event['tasks'][0]['id'],pending['id'])
        self.assertTrue(event['tasks'][0]['tracking_acceptance'])
        self.q.set_view('owner1','complete',1)
        event=self.events[-1][1]
        self.assertEqual(event['page'],1)
        self.assertEqual(len(event['tasks']),21)
        self.q.set_view('owner1','waiting',99)
        event=self.events[-1][1]
        self.assertEqual(event['page'],0)
        self.assertEqual(event['tasks'],[])
        self.assertEqual(before,self.q.store.rows())
        self.assertEqual(self.site.calls,[])
        self.assertEqual(self.bridge.attached,{})

    def test_hidden_category_count_change_emits_snapshot(self):
        task=self.seed('complete')
        self.q.set_view('owner1','waiting');count=len(self.events)
        self.q.store.save(dict(task,id='b'*32,doi='10.1234/extra'))
        self.q.snapshot('owner1')
        self.assertEqual(len(self.events),count+1)
        self.assertEqual(self.events[-1][1]['counts']['complete'],2)

    def test_invalid_filter_does_not_change_view(self):
        for category,page in [('unknown',0),('all',-1),('all',True),('all','1')]:
            with self.assertRaisesRegex(pd.DownloadError,'invalid_command'):
                self.q.set_view('owner1',category,page)
        self.assertEqual((self.q.view_filter,self.q.view_page),('current',0))

    def test_missing_pdf_includes_closed_and_waiting_not_just_waiting_category(self):
        task=self.seed('awaiting_pdf')
        self.q.store.save(dict(task,id='c'*32,doi='10.1234/closed',state='closed'))
        pdf=self.root/'managed.pdf';make_pdf(pdf)
        self.q.store.save(dict(task,id='d'*32,doi='10.1234/done',state='complete',attachment_key='ATTACH01',path=str(pdf)))
        self.q.set_view('owner1','missing_pdf')
        event=self.events[-1][1]
        self.assertEqual(event['filtered_total'],2)
        self.assertEqual(event['counts']['waiting'],1)
        self.assertEqual(event['counts']['closed'],1)

    def test_metadata_repair_preserves_pdf_and_budget_and_runs_once(self):
        from concurrent.futures import Future
        task=self.seed('complete')
        task.update(item_key='ITEMKEY1',attachment_key='ATTACH01',reserved=32,metadata_revision=2)
        self.q.store.save(task)
        self.bridge.repair=Mock()
        result=Future();result.set_result(dict(META,volume='15',issue='3',page_range='30-73'))
        self.q.repair_future=(task['id'],result)
        self.q.repair_metadata_tick('owner1')
        after=self.job()
        for key in ('metadata','state','attachment_key','reserved'):
            self.assertEqual(after[key],task[key])
        self.assertEqual(after['metadata_revision'],3)
        self.q.repair_metadata_tick('owner1')
        self.bridge.repair.assert_called_once()
        self.assertIsNone(self.q.repair_future)

    def test_old_extension_repair_retries_without_changing_pdf_completion(self):
        from concurrent.futures import Future
        task=self.seed('complete');task.update(item_key='ITEMKEY1');self.q.store.save(task)
        self.bridge.repair=Mock(side_effect=pd.DownloadError('zotero_metadata_extension_update'))
        result=Future();result.set_result(META);self.q.repair_future=(task['id'],result)
        self.q.repair_metadata_tick('owner1')
        self.assertEqual(self.job()['state'],'complete')
        self.assertEqual(self.job()['metadata_retry'],self.clock+300)
        self.assertNotIn('metadata_revision',self.job())

    def test_legacy_completed_import_resumes_acceptance_after_restart_and_login(self):
        task=self.seed('complete')
        task.update(request_id='REQ123',attachment_key='ATTACH01',item_key='ITEMKEY1',
                    pdf=str(self.q.stage(task)/'ablesci-FILE12.pdf'),path='/mock-zotero/paper.pdf')
        self.q.store.save(task)
        self.q.close()
        self.q=lt.LibraryTasks(self.root,lambda *a,**kw:self.events.append((a,kw)),clock=lambda:self.clock,bridge=self.bridge)
        self.bridge.verify_receipt=Mock(return_value='a'*64)
        self.q.resume_after_login('owner1')
        with patch.object(lt.ra,'confirm',return_value='confirmed') as confirm:
            self.tick(); self.tick()
            confirm.assert_called_once()
        self.assertEqual(self.q.category(self.job()),'complete')
    def test_duplicate_destination_is_not_silently_changed(self):
        self.submit()
        with self.assertRaisesRegex(pd.DownloadError,'destination_conflict'):
            self.submit(destination_mode='local',destination=str(self.root))
    def test_dataset_metadata_rejected(self):
        with self.assertRaisesRegex(pd.DownloadError,'not_article'):
            lt.compact_meta(dict(META,type='dataset'),DOI)

    def test_ten_dois_four_free_only_six_posted(self):
        dois=[f'10.1234/p{i}' for i in range(10)]
        posted=[]
        def lookup(cache,doi,stop):
            meta=dict(META,doi=doi)
            if int(doi.rsplit('p',1)[1]) >= 4:
                raise pd.DownloadError('no_verified_pdf')
            file=cache/'oa.pdf'; make_pdf(file,doi)
            return dict(pdf=str(file),metadata=meta)
        def ensure(store,meta,settings,existing_checked=False):
            posted.append(meta['doi'])
            job=dict(doi=meta['doi'],reserved=10,files={},request_id='REQ'+str(len(posted)),state='waiting')
            store.save(job)
            return job
        self.q.lookup=lookup
        self.submit(dois=dois)
        with patch('library_tasks.cached_crossref',side_effect=lambda cache,doi:(dict(META,doi=doi),False)), \
             patch.object(rd.Requests,'ensure',ensure), patch.object(rd.Requests,'poll_once',return_value=None):
            for _ in range(30):
                self.tick()
                for f,_ in list(self.q.futures.values()): f.result(timeout=2)
        self.assertEqual(set(posted),set(dois[4:]))
        self.assertEqual(len(posted),6)
        self.assertEqual(sum(r['state']=='complete' for r in self.q.store.rows()),4)

    def test_expiry_imports_metadata_even_when_site_poll_fails(self):
        self.seed(); self.site.html=detail(files=False); self.tick()
        with patch.object(rd.Requests,'poll_once',side_effect=pd.DownloadError('request_transfer_failed')):
            self.tick(300)
        self.assertEqual(self.job()['item_key'],'ITEMKEY1')
        self.assertEqual(len(self.bridge.items),1)


if __name__=='__main__': unittest.main()
