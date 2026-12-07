"""Offline state-machine evidence; all sites, accounts and PDFs are fixtures."""
import hashlib
import json
import os
import shutil
from pathlib import Path
import threading
import time
import unittest
from unittest.mock import Mock,patch

import library_tasks as lt
import personal_download as pd
import request_download as rd
import request_acceptance as ra
from task_followup import LocalPDFIndex,OwnRequestIndex
import test_library_tasks as fixtures
from test_library_tasks import make_pdf
from test_request_download import AUTH,DOI,META,detail


class FollowupTests(unittest.TestCase):
    setUp=fixtures.TasksTests.setUp
    tearDown=fixtures.TasksTests.tearDown
    job=fixtures.TasksTests.job
    submit=fixtures.TasksTests.submit
    seed=fixtures.TasksTests.seed
    tick=fixtures.TasksTests.tick

    def ledger(self,task,**values):
        requests=rd.Requests(self.root/'accounts/owner1/personal-requests',self.site,'owner1',threading.Event())
        job=dict(dict(doi=DOI,reserved=10,files={}),**values)
        requests.save(job);requests.close()
        return job

    def observe(self,task,only=False):
        for _ in range(20):
            result=self.q._observe(task,self.site,'owner1',threading.Event(),only)
            if result is not False:return result
            self.q.file_index.thread.join(timeout=1)
        self.fail('bounded fixture scan did not finish')

    def test_resubmitted_free_miss_can_receive_its_answer_without_reposting(self):
        ident,=self.submit(enable_request=False)
        original=self.job()
        original.update(metadata=META,state='review',reason='no_verified_pdf')
        self.q.store.save(original)
        repeated,=self.submit(request_id='REQ123')
        self.assertEqual(ident,repeated)
        self.site.html=detail(files=True)+'悬赏 10 积分'
        self.observe(self.job())
        linked=self.job()
        self.assertEqual((linked['request_id'],linked['state']),('REQ123','waiting'))
        self.assertFalse(linked['paid'])
        self.assertTrue(linked['prior_external_download_unknown'])
        self.assertFalse(linked.get('external_cost_unknown'))
        self.assertFalse(linked['auto_accept'])
        self.site.receive_official_pdf=lambda path,target,stop,free_fast,**options:make_pdf(target)
        site_call=self.site.call
        self.site.call=lambda path,fields=None: ('所有文件均已加密，必须通过科研通官网下载'
            if path.startswith('/assist/download?') else site_call(path,fields))
        self.q._site_step(linked,self.site,'owner1',threading.Event())
        self.assertEqual((self.job()['state'],self.job()['source_file_id']),('complete','FILE12'))
        self.assertFalse(self.q.needs_acceptance(self.job()))
        self.assertFalse(any(fields for _,fields in self.site.calls))

    def test_own_positive_match_is_required_before_a_known_post_is_bound(self):
        self.submit(enable_request=False,request_id='REQ123')
        t=self.job();t['metadata']=META;self.q.store.save(t)
        for page in (detail(owner='someone_else'),detail(doi='10.1234/other')):
            self.site.html=page
            with self.assertRaisesRegex(pd.DownloadError,'request_identity_mismatch'):
                self.observe(t)
            self.assertFalse(self.job().get('request_id'))
        self.assertFalse(any(fields for _,fields in self.site.calls))

    def native_submit(self,values,**options):
        from desktop_worker import DesktopWorker
        events=[]
        worker=DesktopWorker(self.root,emit=events.append)
        worker.library=self.q
        worker.site,worker.owner=self.site,'owner1'
        worker.invitation_check=lambda:True
        self.assertFalse(worker.mcp_enabled)
        worker.controls.put(dict(self.command,action='library_submit',dois=values,**options))
        with patch.dict(os.environ,SCANSCI_EMAIL='contact@example.org'):
            worker.service_controls()
        return events[-1]

    def test_native_original_without_ai_resumes_late_answer_on_the_same_parent(self):
        original='https://www.ablesci.com/assist/detail?id=REQ123'
        managed=self.root/'storage'/'ATTACH01'/'paper.pdf'
        managed.parent.mkdir(parents=True)
        self.bridge.items[DOI]='ITEMKEY1'
        self.bridge.inspect_doi=lambda doi,item_key=None: fixtures.TasksTests.record(self,False)
        def attach(path,meta,collection,parent):
            self.assertEqual((meta['doi'],parent),(DOI,'ITEMKEY1'))
            shutil.copyfile(path,managed)
            return dict(path=str(managed),zotero_attachment='ATTACH01')
        self.bridge.attach=Mock(side_effect=attach)
        self.site.html=detail(owner='someone_else')
        self.assertEqual(self.native_submit([original],enable_request=False)['rejected_inputs'],
                         [dict(number=1,reason='request_identity_mismatch')])
        self.assertFalse(self.q.store.rows())
        self.site.html=detail(files=False)
        self.assertEqual(len(self.native_submit([original],enable_request=False)['task_ids']),1)
        for _ in range(6):self.tick()
        task=self.job()
        self.assertEqual((task['state'],task['request_id'],task['item_key']),('waiting','REQ123','ITEMKEY1'))
        self.tick(601)
        self.assertEqual(self.job()['state'],'awaiting_pdf')
        self.q.close()
        self.q=lt.LibraryTasks(self.root,lambda *a,**kw:None,clock=lambda:self.clock,bridge=self.bridge)
        self.site.html=detail(files=True)
        original_call=self.site.call
        self.site.call=lambda path,fields=None: ('所有文件均已加密，必须通过科研通官网下载'
            if path.startswith('/assist/download?') else original_call(path,fields))
        self.site.receive_official_pdf=lambda path,target,*args,**options:make_pdf(target)
        self.tick()
        delivered=self.job()
        self.assertEqual((delivered['state'],delivered['item_key'],delivered['attachment_key']),('complete','ITEMKEY1','ATTACH01'))
        self.assertEqual(hashlib.sha256(managed.read_bytes()).hexdigest(),delivered['source_sha256'])
        self.assertEqual((delivered['reserved'],delivered['acceptance']),(0,'manual'))
        self.bridge.attach.assert_called_once()
        self.assertFalse(any(fields is not None for _,fields in self.site.calls))

    def test_new_doi_discovers_already_answered_original_without_a_hint(self):
        task=self.seed()
        self.site.listing=AUTH+'<h1>我的文献求助</h1><a href="/assist/detail?id=REQ123">Existing request</a>'
        self.site.html=detail(files=True)
        for _ in range(8):
            self.tick()
            if self.job()['state']=='waiting':break
        tracked=self.job()
        self.assertEqual((tracked['id'],tracked.get('request_id'),tracked['state']),(task['id'],'REQ123','waiting'))
        self.assertTrue(tracked['receive_existing_only'])
        self.assertFalse(tracked['auto_accept'])
        self.assertFalse(tracked.get('external_cost_unknown'))
        self.assertFalse(any(fields is not None for _,fields in self.site.calls))

    def test_history_with_a_doi_less_record_only_permits_a_confirmed_pickup(self):
        task=self.seed()
        index=self.q.request_index
        index.reset('owner1',self.clock)
        index.ids=['OTHER1','REQ123']
        index.details={key:dict(id=key,doi=None) for key in index.ids}
        index.list_complete=True
        index.error='request_history_incomplete'
        with self.assertRaisesRegex(pd.DownloadError,'request_history_incomplete'):
            self.q._site_step(task,self.site,'owner1',threading.Event())
        index.details['REQ123']['doi']=DOI
        for _ in range(5):
            self.tick()
            if self.job()['state']=='waiting':break
        self.assertEqual((self.job()['state'],self.job()['request_id']),('waiting','REQ123'))
        self.assertFalse(any(fields is not None for _,fields in self.site.calls))

    def test_native_doi_posts_once_after_free_miss_then_imports_a_late_answer(self):
        self.bridge.items[DOI]='ITEMKEY1'
        self.bridge.inspect_doi=lambda doi,item_key=None: fixtures.TasksTests.record(self,False)
        self.q.lookup=Mock(side_effect=pd.DownloadError('no_verified_pdf'))
        self.site.html=detail(files=False)
        ident,=self.native_submit([DOI])['task_ids']
        self.tick()
        for future,_ in self.q.futures.values():future.result(timeout=3)
        for _ in range(10):
            self.tick()
            if self.job()['state']=='waiting':break
        self.assertEqual((self.job()['state'],self.job()['request_id']),('waiting','REQ123'))
        self.tick(602)
        self.assertEqual(self.job()['state'],'awaiting_pdf')
        self.site.html=detail(files=True)
        original_call=self.site.call
        self.site.call=lambda path,fields=None: ('所有文件均已加密，必须通过科研通官网下载'
            if path.startswith('/assist/download?') else original_call(path,fields))
        self.site.receive_official_pdf=lambda path,target,*args,**options:make_pdf(target)
        self.tick(601)
        task=self.job()
        self.assertEqual((task['id'],task['state'],task['item_key'],task['attachment_key']),
                         (ident,'complete','ITEMKEY1','ATTACH01'))
        self.assertEqual(task['reserved'],10)
        self.assertEqual(sum(path=='/assist/create' and fields is not None for path,fields in self.site.calls),1)
        self.q.lookup.assert_called_once()

    def test_native_fallback_after_free_only_miss_uses_current_batch_authorization(self):
        ident,=self.native_submit([DOI],enable_request=False)['task_ids']
        old=self.job()
        old.update(state='review',reason='no_verified_pdf',metadata=META)
        self.q.store.save(old)
        ids=self.native_submit([DOI,'10.1234/second'],batch_cap=40)['task_ids']
        self.assertEqual(ids[0],ident)
        revived,new=[self.q.store.get(i) for i in ids]
        self.assertTrue(revived['paid'])
        self.assertEqual((revived['state'],revived['batch'],revived['batch_cap'],revived['batch_size']),
                         ('queued',new['batch'],40,2))
        self.assertNotEqual(old['batch'],new['batch'])
        self.assertFalse(any(fields is not None for _,fields in self.site.calls))

    def test_native_resubmission_preserves_an_uncertain_ledger(self):
        self.native_submit([DOI],enable_request=False)
        task=self.job()
        task.update(state='review',reason='no_verified_pdf')
        self.q.store.save(task)
        self.ledger(task,state='posting_uncertain',reserved=10)
        self.native_submit([DOI])
        self.assertFalse(self.job()['paid'])
        self.assertEqual(self.job()['batch'],task['batch'])
        with patch.object(self.site,'call',side_effect=AssertionError('no new post')):
            self.assertFalse(self.q._unspent_free_miss(self.job()))

    def test_automatic_recovery_checks_history_but_cannot_post_when_absent(self):
        self.submit(enable_request=False)
        t=self.job();t.update(metadata=META,state='review',reason='no_verified_pdf');self.q.store.save(t)
        self.submit()
        self.q.request_index.reset('owner1',self.clock)
        self.q.request_index.complete=True
        self.observe(self.job())
        self.assertEqual(self.job()['pending_action'],'request_existing_post_missing')
        self.assertFalse(any(fields for _,fields in self.site.calls))

    def test_legacy_observes_before_enabling_original_authorization(self):
        task=self.seed('review');task.pop('authorization_version')
        task.update(reason='request_form_changed:csrf',request_id='REQ123')
        self.q.store.save(task);self.ledger(task,request_id='REQ123',state='waiting')
        self.q.close();(self.root/'followup-policy.json').write_text('{}',encoding='utf-8')
        self.q=lt.LibraryTasks(self.root,lambda *a,**k:None,clock=lambda:self.clock,bridge=self.bridge)
        self.assertTrue(self.q.status_summary('owner1')['paused'])
        self.assertTrue(self.q.status_summary('owner1')['observation_pending'])
        self.tick();self.assertEqual(self.job()['state'],'review')
        self.tick();self.tick();self.assertFalse(self.q.status_summary('owner1')['observation_pending'])
        self.assertTrue(self.q.status_summary('owner1')['paused'])
        self.assertFalse(any(fields is not None for _,fields in self.site.calls))
        self.q.pause('owner1',False)
        self.assertFalse(self.q.status_summary('owner1')['paused'])
        self.assertEqual(self.job()['settings'],task['settings'])
        self.assertEqual(self.job()['reserved'],10)

    def test_doi_primary_index_links_manually_posted_changed_title(self):
        task=self.seed('review');task['reason']='request_form_changed:csrf';self.q.store.save(task)
        self.site.listing=AUTH+'<h1>我的文献求助</h1><a href="/assist/detail?id=REQ123">Old preprint title</a>'
        self.site.html=detail(files=False).replace('Request Test Article','Revised publication title')+'悬赏 10 积分'
        for _ in range(4):self.tick()
        self.assertEqual(self.job()['request_id'],'REQ123')
        self.assertEqual(self.job()['reserved'],10)
        self.assertFalse(any(path=='/assist/create' and fields for path,fields in self.site.calls))
        self.assertEqual(sum(path=='/my/assist-my' for path,_ in self.site.calls),1)

    def test_unknown_external_cost_blocks_new_spending_account_wide(self):
        task=self.seed('review');self.q.request_index.complete=True
        self.q.request_index.details={'REQ123':dict(id='REQ123',doi=DOI)}
        self.observe(task)
        self.assertTrue(self.job()['external_cost_unknown'])
        requests=rd.Requests(self.root/'accounts/owner1/personal-requests',self.site,'owner1',threading.Event())
        try:
            with self.assertRaisesRegex(pd.DownloadError,'request_external_cost_unknown'):
                self.q._settings(dict(task,id='b'*32),requests)
        finally:requests.close()
        self.assertFalse(any(fields for _,fields in self.site.calls))

    def test_recovered_external_fee_clears_old_block(self):
        task=self.seed('review');task.update(request_id='REQ123',external_cost_unknown=True)
        self.q.store.save(task);self.ledger(task,request_id='REQ123',state='waiting')
        self.site.html=detail(files=False)+'悬赏 20 积分'
        self.observe(task,True)
        self.assertNotIn('external_cost_unknown',self.job())
        self.assertEqual(self.job()['reserved'],20)

    def test_known_reward_cannot_clear_untracked_external_download_cost(self):
        task=self.seed('review');self.q.request_index.complete=True
        self.q.request_index.details={'REQ123':dict(id='REQ123',doi=DOI)}
        self.site.html=detail(files=True)+'悬赏 10 积分'
        self.observe(task,True)
        self.assertTrue(self.job()['external_cost_unknown'])
        self.assertTrue(self.job()['external_download_untracked'])
        # A later page hiding the file does not erase an unresolved past fee.
        self.site.html=detail(files=False)+'悬赏 10 积分'
        self.observe(self.job(),True)
        self.assertTrue(self.job()['external_cost_unknown'])
        self.assertFalse(any(fields for _,fields in self.site.calls))

    def test_multiple_original_posts_never_infers_absence_or_posts(self):
        task=self.seed('review');self.q.request_index.complete=True
        self.q.request_index.details={i:dict(id=i,doi=DOI) for i in ('REQ123','REQ456')}
        with self.assertRaisesRegex(pd.DownloadError,'request_duplicate_review'):self.observe(task)
        self.assertFalse(any(fields for _,fields in self.site.calls))

    def test_unknown_token_stays_get_only_and_does_not_replay(self):
        task=self.seed('review');task['request_id']='REQ123';self.q.store.save(task)
        self.ledger(task,request_id='REQ123',state='waiting',files={'FILE12':dict(token_uncertain=True)})
        for _ in range(3):self.tick(600)
        self.assertTrue(self.job()['write_uncertain'])
        self.assertEqual(self.job()['state'],'review')
        self.assertFalse(any(fields for _,fields in self.site.calls))

    def test_legacy_unknown_write_without_ledger_is_not_reset_by_empty_history(self):
        task=self.seed('review');task.update(reason='request_post_uncertain',reserved=10)
        self.q.store.save(task)
        for _ in range(4):self.tick()
        self.assertTrue(self.job()['write_uncertain'])
        self.assertEqual(self.job()['state'],'review')
        self.assertFalse(any(fields for _,fields in self.site.calls))

    def test_finished_post_with_other_file_accepted_does_not_settle_receipt(self):
        task=self.seed('review');task.update(request_id='REQ123',source_file_id='FILE12',source_sha256='a'*64)
        self.q.store.save(task)
        self.ledger(task,request_id='REQ123',state='waiting',files={'FILE12':{}},
                    acceptance=dict(state='confirming',file_id='FILE12',sha256='a'*64))
        self.site.html=detail(files=False,waiting=False).replace('>status<','>已完结<')+'''<li>
          <input class="assist-file-id" value="OTHER12"><span class="assistfile-badge">已采纳</span></li>'''
        self.tick()
        self.assertNotEqual(self.job().get('acceptance'),'confirmed')
        self.assertFalse(any(fields for _,fields in self.site.calls))

    def test_cancel_review_returns_actual_change_and_is_not_revived(self):
        task=self.seed('review');task['reason']='request_form_changed:csrf';self.q.store.save(task)
        self.assertEqual(self.q.cancel(task['id'],'owner1')['changed'],[task['id']])
        for _ in range(3):self.tick(600)
        self.assertEqual(self.job()['state'],'cancelled');self.assertEqual(self.site.calls,[])
        self.assertEqual(self.q.cancel(task['id'],'owner1')['changed'],[])

    def test_pause_stops_continuation_and_archiving_keeps_receipts_and_pdf(self):
        task=self.seed('review');self.q.pause('owner1',True);self.tick(600)
        self.assertEqual(self.site.calls,[])
        self.assertEqual(self.q.archive([task['id']],'owner1')['skipped'],[task['id']])
        file=self.root/'saved.pdf';make_pdf(file)
        task.update(state='complete',path=str(file),request_id='REQ123',reserved=32)
        self.q.store.save(task)
        self.assertEqual(self.q.archive([task['id']],'owner1')['changed'],[task['id']])
        self.assertTrue(file.exists());self.assertEqual(self.job()['reserved'],32)
        self.assertEqual(self.q.restore([task['id']],'owner1')['changed'],[task['id']])
        self.assertEqual(self.job()['request_id'],'REQ123')

    def test_pending_acceptance_and_unknown_writes_cannot_be_hidden(self):
        task=self.seed('complete');task.update(request_id='REQ123',attachment_key='ATTACH01',acceptance='pending')
        self.q.store.save(task)
        self.assertTrue(self.q.current(task));self.assertFalse(self.q.can_archive(task))
        self.assertEqual(len(self.q.list_tasks('owner1','current')),1)
        task.update(state='cancelled',write_uncertain=True);self.q.store.save(task)
        self.assertFalse(self.q.can_archive(task));self.assertTrue(self.q.current(task))

    def test_explicit_archive_can_end_completed_delivery_review_without_restarting(self):
        task=self.seed('complete');task.update(delivery_missing=True,
            pending_action='download_filesystem_error',reserved=32)
        self.q.store.save(task)
        self.assertTrue(self.q.current(task))
        self.assertEqual(self.q.archive([task['id']],'owner1')['changed'],[task['id']])
        self.assertFalse(self.q.current(self.job()))
        self.assertEqual(self.q.restore([task['id']],'owner1')['changed'],[task['id']])
        self.assertTrue(self.q.current(self.job()))
        self.assertEqual(self.job()['state'],'complete')
        self.assertEqual(self.job()['reserved'],32)
        self.assertEqual(self.site.calls,[])

    def test_presentation_uses_current_blocker_and_keeps_old_error_in_details(self):
        task=self.seed('review');task.update(reason='request_form_changed:csrf',
            last_error={'reason':'request_form_changed:csrf'},pending_action='request_history_incomplete')
        self.q.store.save(task)
        shown=self.q.list_tasks('owner1')[0]
        self.assertEqual(shown['reason'],'request_history_incomplete')
        self.assertEqual(shown['last_error'],{'reason':'request_form_changed:csrf'})
        self.assertEqual(self.job()['reason'],'request_form_changed:csrf')
        task.update(state='complete',mode='local',delivery_missing=True,path='/missing.pdf',pending_action='')
        self.q.store.save(task)
        self.assertEqual(self.q.list_tasks('owner1')[0]['next_action'],'none')
        task['pending_action']='invalid_download_directory'
        self.q.store.save(task)
        self.assertEqual(self.q.list_tasks('owner1')[0]['next_action'],'choose_destination')

    def test_poll_does_not_move_activity_sort_or_invent_legacy_error_time(self):
        task=self.seed('review');task.update(reason='old_failure',last_error={'reason':'old_failure'})
        self.q.store.save(task);before=self.job()['last_activity_at']
        task=self.job();task['last_checked_at']=self.clock+600;self.q.store.save(task)
        self.assertEqual(self.job()['last_activity_at'],before)
        self.assertEqual(self.job()['last_error'],{'reason':'old_failure'})
        presented=self.q.list_tasks('owner1')[0]
        self.assertNotIn('settings',presented);self.assertNotIn('account',presented)
        self.assertEqual(presented['point_cap'],50);self.assertEqual(presented['batch_cap'],200)

    def test_recovered_connection_clears_acceptance_review_with_exact_evidence(self):
        task=self.seed('complete');file=self.root/'managed.pdf';make_pdf(file)
        digest=hashlib.sha256(file.read_bytes()).hexdigest()
        task.update(path=str(file),source_sha256=digest,source_file_id='FILE12',request_id='REQ123',
                    item_key='ITEMKEY1',attachment_key='ATTACH01',acceptance='review',
                    acceptance_reason='zotero_extension_required')
        self.q.store.save(task);self.ledger(task,request_id='REQ123',state='waiting',files={'FILE12':{'sha256':digest}})
        self.bridge.verify_receipt=Mock(return_value=digest)
        self.observe(task,True)
        self.assertEqual(self.job()['acceptance'],'pending')
        self.assertEqual(self.job()['acceptance_reason'],'')
        self.bridge.verify_receipt.assert_called_once()

    def test_manual_reconcile_of_paused_task_observes_without_continuation(self):
        task=self.seed('review');task.update(request_id='REQ123',automation_paused=True)
        self.q.store.save(task);self.ledger(task,request_id='REQ123',state='waiting')
        result=self.q.reconcile([task['id']],'owner1',True)
        self.assertEqual(result['scheduled'],[task['id']])
        self.tick();self.tick();self.assertIn('last_checked_at',self.job())
        self.assertEqual(self.job()['state'],'review')
        self.assertFalse(any(fields for _,fields in self.site.calls))

    def test_local_delivery_records_exact_hash_and_requires_exact_ledger_file(self):
        destination=self.root/'本地论文';destination.mkdir()
        self.q.submit(dict(self.command,destination_mode='local',destination=str(destination)),'owner1',1200)
        task=self.job();task.update(metadata=META,request_id='REQ123')
        self.ledger(task,request_id='REQ123',state='waiting',files={'FILE12':{}})
        source=self.q.stage(task)/'ablesci-FILE12.pdf';make_pdf(source)
        self.q._deliver(task,dict(pdf=str(source),metadata=META))
        task=self.job();self.assertTrue(self.q.needs_acceptance(task))
        with patch.object(lt.ra,'confirm',return_value='confirmed') as confirm:
            self.q.acceptance_step(task,self.site,'owner1',threading.Event())
        self.assertEqual(self.job()['acceptance'],'confirmed');confirm.assert_called_once()
        digest=hashlib.sha256(Path(task['path']).read_bytes()).hexdigest()
        requests=rd.Requests(self.root/'accounts/owner1/personal-requests',self.site,'owner1',threading.Event())
        try:self.assertEqual(requests.load(DOI)['files']['FILE12']['sha256'],digest)
        finally:requests.close()

    def test_arbitrary_same_paper_pdf_cannot_prove_local_acceptance(self):
        destination=self.root/'local';destination.mkdir()
        self.q.submit(dict(self.command,destination_mode='local',destination=str(destination)),'owner1',1200)
        task=self.job();task.update(state='review',metadata=META,request_id='REQ123')
        make_pdf(destination/'manual.pdf');self.ledger(task,request_id='REQ123',state='waiting',files={'FILE12':{}})
        self.observe(task,True)
        self.assertEqual(self.job()['state'],'complete')
        self.assertEqual(self.job()['pending_action'],'confirm_request')
        self.assertFalse(self.q.needs_acceptance(self.job()))
        self.assertFalse(any(fields for _,fields in self.site.calls))

    def test_missing_completed_local_delivery_returns_to_current_without_reposting(self):
        task=self.seed('complete');task.update(mode='local',paid=False,destination=str(self.root/'missing'),
                                             path=str(self.root/'missing'/'saved.pdf'))
        self.q.store.save(task);self.observe(task,True)
        result=self.job()
        self.assertEqual(result['state'],'complete')
        self.assertEqual(self.q.category(result),'review');self.assertTrue(self.q.current(result))
        self.assertFalse(self.q.needs_acceptance(result))
        self.assertEqual(result['pending_action'],'download_filesystem_error')
        self.assertTrue(self.q.list_tasks('owner1','current')[0]['delivery_missing'])
        self.assertEqual(self.site.calls,[])

    def test_exact_local_delivery_restoration_clears_missing_marker(self):
        destination=self.root/'saved';destination.mkdir()
        path=destination/'paper.pdf'
        task=self.seed('complete');task.update(mode='local',paid=False,destination=str(destination),
                                             path=str(path),delivery_missing=True)
        make_pdf(path);task['source_sha256']=hashlib.sha256(path.read_bytes()).hexdigest()
        self.q.store.save(task);self.observe(task,True)
        self.assertNotIn('delivery_missing',self.job())
        self.assertEqual(self.q.category(self.job()),'complete')
        self.assertFalse(self.q.current(self.job()))
        self.assertEqual(self.site.calls,[])

    def test_closed_original_with_missing_delivery_is_visible_without_new_post(self):
        task=self.seed('complete');task.update(mode='local',destination=str(self.root/'missing'),
                         path=str(self.root/'missing'/'paper.pdf'),request_id='REQ123',acceptance='confirmed')
        self.q.store.save(task);self.ledger(task,request_id='REQ123',state='waiting')
        self.site.html=detail(files=False,waiting=False).replace('>status<','>已关闭<')
        self.observe(task,True)
        for _ in range(3):self.tick(600)
        self.assertEqual(self.job()['state'],'complete')
        self.assertTrue(self.q.current(self.job()));self.assertTrue(self.job()['delivery_missing'])
        self.assertFalse(any(fields for _,fields in self.site.calls))

    def test_offline_zotero_keeps_original_task_and_rechecks_after_reconnect(self):
        task=self.seed('review')
        task.update(item_key='ITEMKEY1',reason='no_verified_pdf',reserved=10,
                    pending_action='zotero_extension_required',check_status='needs_action')
        self.q.store.save(task)
        original_probe=self.bridge.probe
        self.bridge.probe=Mock(side_effect=pd.DownloadError('zotero_service_unavailable'))
        for _ in range(3): self.tick()
        row=self.q._presentation(self.job())
        self.assertEqual((row['display_state'],row['next_action']),('等待 Zotero 连接','reconcile'))
        self.assertFalse(row['requires_user_action'])
        self.assertEqual(self.q.status_summary('owner1')['needs_action'],0)
        self.bridge.probe=Mock(side_effect=original_probe)
        for _ in range(3): self.tick(125)
        self.assertTrue(self.bridge.probe.called)
        restored=self.job()
        self.assertEqual((restored['id'],restored['collection'],restored['reserved']),
                         (task['id'],task['collection'],10))
        self.assertNotEqual(restored.get('pending_action'),'zotero_service_unavailable')
        self.assertFalse(restored.get('archived_at'))

    def test_unverified_pdf_after_reconnect_does_not_suggest_manual_review(self):
        row=self.q._presentation(dict(id='TEST',state='review',reason='no_verified_pdf',
                                      mode='zotero',check_status='checked'))
        self.assertEqual(row['display_state'],'暂无已核验全文')
        self.assertFalse(row['requires_user_action'])
        self.assertEqual(row['next_action'],'none')

    def test_connector_unavailable_is_actionable_without_claiming_pdf_missing(self):
        task=self.seed('complete');task.update(item_key='ITEMKEY1',attachment_key='ATTACH01',
                                              path='/fixture/missing.pdf',delivery_missing=True)
        self.q.store.save(task)
        self.bridge.probe=Mock(side_effect=pd.DownloadError('zotero_extension_required'))
        self.tick();self.tick();self.tick()
        self.assertNotIn('delivery_missing',self.job())
        self.assertEqual(self.job()['pending_action'],'zotero_extension_required')
        self.assertTrue(self.q.current(self.job()))

    def test_cached_mcp_reads_never_touch_database_filesystem_or_filter(self):
        self.seed('review');self.q.snapshot('owner1');before=self.q.view_filter
        output=[]
        with patch.object(self.q.store,'rows',side_effect=AssertionError('database reader')), \
             patch.object(Path,'is_file',side_effect=AssertionError('filesystem reader')), \
             patch.object(self.q,'_policy',side_effect=AssertionError('policy mutation')):
            def read():output.append((self.q.cached_tasks('owner1'),self.q.cached_summary('owner1')))
            thread=threading.Thread(target=read);thread.start();thread.join(timeout=1)
        self.assertEqual(len(output[0][0]),1);self.assertEqual(output[0][1]['current'],1)
        self.assertEqual(self.q.view_filter,before)
        self.assertIsNone(self.q.cached_tasks('other'));self.assertIsNone(self.q.cached_summary('other'))

    def test_tick_pause_and_shutdown_do_not_wait_for_directory_permission_prompt(self):
        import sys
        task=self.seed('review');task.update(mode='local',paid=False,destination=str(self.root))
        self.q.store.save(task)
        # A kernel/cloud-volume read is isolated in a child now. Patches to
        # this interpreter's Path methods must not stand in for that boundary.
        with patch.object(self.q.file_index,'_command',return_value=[
                sys.executable,'-c','import time;time.sleep(20)']):
            before=time.monotonic();self.q.tick(self.site,'owner1')
            self.assertLess(time.monotonic()-before,.2)
            deadline=time.monotonic()+1
            while self.q.file_index.child is None and time.monotonic()<deadline:time.sleep(.005)
            child=self.q.file_index.child;self.assertIsNotNone(child)
            before=time.monotonic();self.q.pause('owner1',True)
            self.assertLess(time.monotonic()-before,.2)
            self.assertTrue(self.q.cached_summary('owner1')['paused'])
            before=time.monotonic();self.q.close();self.assertLess(time.monotonic()-before,.2)
            self.q.file_index.thread.join(timeout=2)
            self.assertFalse(self.q.file_index.thread.is_alive())
            self.assertIsNotNone(child.poll())


class IndexTests(unittest.TestCase):
    def test_blocked_directory_does_not_block_owner_and_has_one_daemon_and_timeout(self):
        import tempfile,sys
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);index=LocalPDFIndex(timeout=.2)
            with patch.object(index,'_command',return_value=[
                    sys.executable,'-c','import time;time.sleep(20)']):
                before=time.monotonic();self.assertEqual(index.candidates([root],DOI),([],True))
                self.assertLess(time.monotonic()-before,.2)
                deadline=time.monotonic()+1
                while index.child is None and time.monotonic()<deadline:time.sleep(.005)
                child=index.child;self.assertIsNotNone(child)
                daemon=index.thread;self.assertTrue(daemon.daemon)
                for _ in range(5):self.assertEqual(index.candidates([root],DOI),([],True))
                self.assertIs(index.thread,daemon)
                daemon.join(timeout=2)
                self.assertFalse(daemon.is_alive());self.assertIsNotNone(child.poll())
                with self.assertRaisesRegex(pd.DownloadError,'local_pdf_check_timeout'):
                    index.candidates([root],DOI)
                before=time.monotonic();index.close();self.assertLess(time.monotonic()-before,.2)
                self.assertIsNone(index.child)

    def test_signed_in_wrong_page_is_not_empty_history(self):
        site=Mock();site.call.return_value=AUTH+'<h1>首页</h1>'
        index=OwnRequestIndex()
        with self.assertRaisesRegex(pd.DownloadError,'request_history_incomplete'):
            index.step(site,'owner1',1000,threading.Event())
        self.assertFalse(index.complete)

    def test_detail_without_doi_prevents_absence_even_with_changed_title(self):
        site=Mock();site.call.side_effect=[AUTH+'<h1>我的文献求助</h1><a href="/assist/detail?id=REQ123">Changed title</a>',
                                          detail(files=False).replace(DOI,'')]
        index=OwnRequestIndex();index.step(site,'owner1',1000,threading.Event())
        index.step(site,'owner1',1001,threading.Event())
        self.assertFalse(index.complete);self.assertEqual(index.error,'request_history_incomplete')

    def test_unknown_numeric_pagination_cannot_prove_absence_and_recovers_after_backoff(self):
        site=Mock();site.call.return_value=AUTH+'<h1>我的文献求助</h1><a href="/my/assist-my?page=2">2</a>'
        index=OwnRequestIndex()
        with self.assertRaisesRegex(pd.DownloadError,'request_history_incomplete'):
            index.step(site,'owner1',1000,threading.Event())
        index.error='request_history_incomplete'
        self.assertEqual(index.error,'request_history_incomplete');self.assertFalse(index.complete)
        site.call.return_value=AUTH+'<h1>我的文献求助</h1><div class="empty">暂无文献求助</div>'
        from task_followup import RECONCILE_SECONDS
        index.step(site,'owner1',1000+RECONCILE_SECONDS-1,threading.Event());self.assertEqual(site.call.call_count,1)
        index.step(site,'owner1',1000+RECONCILE_SECONDS,threading.Event());self.assertTrue(index.complete)
        self.assertEqual(site.call.call_count,2)

    def test_incremental_index_only_reads_explicit_directory(self):
        import tempfile
        with tempfile.TemporaryDirectory() as root:
            root=Path(root);bound=root/'bound';bound.mkdir();other=root/'unrelated';other.mkdir()
            for n in range(5):make_pdf(bound/f'{n}.pdf')
            make_pdf(other/'secret.pdf')
            index=LocalPDFIndex();index.candidates([bound],DOI,budget=2);index.thread.join(timeout=1)
            found,pending=index.candidates([bound],DOI,budget=2)
            self.assertEqual(len(found),2);self.assertTrue(pending)
            index.candidates([bound],DOI,budget=4);index.thread.join(timeout=1)
            found,pending=index.candidates([bound],DOI,budget=4)
            self.assertEqual(len(found),5);self.assertFalse(pending)
            self.assertTrue(all(Path(path).parent==bound for path in index.entries))


if __name__=='__main__':unittest.main()
