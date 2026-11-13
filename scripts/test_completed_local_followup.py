"""Verified free completions need no website history; write receipts still do."""
import copy
import hashlib
from pathlib import Path
import threading
import unittest

import personal_download as pd
import request_download as rd
import test_library_tasks as fixtures
from test_library_tasks import make_pdf
from test_request_download import DOI, META
import test_task_followup as followup_fixtures


class CompletedLocalFollowupTests(unittest.TestCase):
    setUp = fixtures.TasksTests.setUp
    tearDown = fixtures.TasksTests.tearDown
    job = fixtures.TasksTests.job
    observe = followup_fixtures.FollowupTests.observe
    ledger = followup_fixtures.FollowupTests.ledger

    def completed_pdf(self):
        destination=self.root/'original-destination'
        destination.mkdir()
        file=destination/'verified-free.pdf'
        make_pdf(file)
        file=file.resolve()
        self.q.submit(dict(self.command,destination_mode='local',destination=str(destination)),
                      'owner1',1200)
        task=self.job()
        task.update(metadata=META,title=META['title'],state='complete',path=str(file),
                    source_sha256=hashlib.sha256(file.read_bytes()).hexdigest(),
                    pending_action='download_filesystem_error',delivery_missing=True,
                    last_error={'reason':'download_filesystem_error','at':500},reserved=0)
        self.q.store.save(task)
        self.q.request_index.complete=False
        self.q.request_index.error='request_history_incomplete'
        self.q.request_index.list_complete=True
        return task

    def test_verified_free_pdf_clears_stale_blocker_without_waiting_for_complete_website_history(self):
        task=self.completed_pdf()
        original=copy.deepcopy(task)
        self.assertTrue(task['paid'])  # Permission to seek help is not a POST receipt.
        self.observe(task,True)
        result=self.job()
        self.assertEqual(result['state'],'complete')
        self.assertFalse(result.get('delivery_missing'))
        self.assertFalse(result.get('pending_action'))
        self.assertFalse(self.q.current(result))
        self.assertEqual([r['id'] for r in self.q.list_tasks('owner1','history')],[task['id']])
        self.assertEqual(self.q.list_tasks('owner1','current'),[])
        self.assertEqual(result['check_status'],'checked')
        self.assertIn('check_completed_at',result)
        for key in ('destination','mode','account','doi','settings','batch','batch_cap',
                    'reserved','source_sha256','last_error'):
            self.assertEqual(result.get(key),original.get(key),key)
        self.assertTrue(Path(result['path']).is_file())
        self.assertEqual(self.site.calls,[])

    def test_verified_local_completion_does_not_require_a_logged_in_website(self):
        task=self.completed_pdf()
        for _ in range(20):
            result=self.q._observe(task,None,'owner1',threading.Event(),True)
            if result is not False:break
            if self.q.file_index.thread:self.q.file_index.thread.join(timeout=1)
        else:self.fail('bounded local PDF scan did not complete')
        self.assertEqual(self.job()['state'],'complete')
        self.assertFalse(self.q.current(self.job()))
        self.assertEqual(self.site.calls,[])

    def test_uncertain_post_in_local_journal_is_never_hidden_by_a_verified_pdf(self):
        task=self.completed_pdf()
        original=copy.deepcopy(task)
        receipts=({'state':'posting_uncertain','reserved':10,'actual_reward':10},
                  {'reserved':10}, {'reserved':0,'actual_reward':10},
                  {'reserved':0,'files':{'FILE12':{'token_uncertain':True}}},
                  {'reserved':0,'acceptance':{'state':'confirming','file_id':'FILE12'}},
                  {'reserved':0,'state':'waiting'})
        for receipt in receipts:
            with self.subTest(receipt=receipt):
                candidate=copy.deepcopy(original)
                self.q.store.save(candidate)
                journal=self.ledger(candidate,**receipt)
                with self.assertRaisesRegex(pd.DownloadError,'request_history_incomplete'):
                    self.observe(candidate,True)
                requests=rd.Requests(self.root/'accounts/owner1/personal-requests',None,
                                     'owner1',threading.Event())
                try:self.assertEqual(requests.load(DOI),journal)
                finally:requests.close()
                self.assertTrue(self.q.current(self.job()))
        self.assertEqual(self.site.calls,[])

    def test_original_request_receipt_is_observed_even_with_a_complete_local_pdf(self):
        task=self.completed_pdf()
        task.update(request_id='REQ123')
        self.q.store.save(task)
        self.ledger(task,request_id='REQ123',state='waiting')
        self.observe(task,True)
        self.assertIn(('/assist/detail?id=REQ123',None),self.site.calls)
        self.assertEqual(self.job()['request_id'],'REQ123')
        self.assertGreaterEqual(self.job()['reserved'],10)
        self.assertFalse(any(fields for _,fields in self.site.calls))

    def test_task_unknown_writes_and_acceptance_are_not_treated_as_a_free_completion(self):
        task=self.completed_pdf()
        original=copy.deepcopy(task)
        for values in ({'write_uncertain':True}, {'source_file_id':'FILE12'},
                       {'acceptance':'pending'}, {'acceptance':'confirming'},
                       {'acceptance':'review'}, {'pending_action':'resolve_receipt'},
                       {'reason':'request_post_uncertain'}, {'reason':'request_token_uncertain'},
                       {'reason':'request_acceptance_uncertain'}, {'external_cost_unknown':True},
                       {'reserved':10}, {'external_download_untracked':True}):
            with self.subTest(values=values):
                candidate=dict(original,**values)
                self.q.store.save(candidate)
                with self.assertRaisesRegex(pd.DownloadError,'request_history_incomplete'):
                    self.observe(candidate,True)
                for key,value in values.items():self.assertEqual(self.job()[key],value)
        self.assertEqual(self.site.calls,[])


if __name__=='__main__':unittest.main()
