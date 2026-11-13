"""Free-only rescue can progress past partial history without new site writes."""
import copy
from pathlib import Path
import threading
import unittest
from unittest.mock import Mock,patch

import personal_download as pd
import test_library_tasks as fixtures
import test_task_followup as followup_fixtures
from test_library_tasks import make_pdf
from test_request_download import META


class FreeRecoveryTests(unittest.TestCase):
    setUp=fixtures.TasksTests.setUp
    tearDown=fixtures.TasksTests.tearDown
    job=fixtures.TasksTests.job
    submit=fixtures.TasksTests.submit
    seed=fixtures.TasksTests.seed
    tick=fixtures.TasksTests.tick
    ledger=followup_fixtures.FollowupTests.ledger
    observe=followup_fixtures.FollowupTests.observe

    def partial_history(self):
        index=self.q.request_index
        index.owner='owner1';index.started=self.clock
        index.complete=False;index.list_complete=True;index.error='request_history_incomplete'

    def review(self,local=False):
        if local:
            destination=self.root/'original-local';destination.mkdir()
            self.submit(destination_mode='local',destination=str(destination))
            task=self.job();task.update(metadata=META,title=META['title'],state='review')
        else:task=self.seed('review')
        task.update(reason='request_history_incomplete',pending_action='request_history_incomplete')
        self.q.store.save(task);self.partial_history()
        return task

    def settle(self,predicate):
        for _ in range(20):
            self.tick()
            for future,_ in tuple(self.q.futures.values()):
                try:future.result(timeout=2)
                except pd.DownloadError:pass
            if predicate(self.job()):return
        self.fail('bounded automatic recovery did not settle')

    def provide_pdf(self,cache,doi,stop):
        file=cache/'free-recovery.pdf';make_pdf(file,doi)
        return dict(pdf=str(file),metadata=META)

    def test_partial_history_does_not_prevent_free_pdf_local_delivery(self):
        task=self.review(local=True);original=copy.deepcopy(task)
        self.q.lookup=Mock(side_effect=self.provide_pdf)
        self.settle(lambda task:task['state']=='complete')
        result=self.job()
        self.assertTrue(Path(result['path']).is_file())
        self.assertEqual(Path(result['path']).parent,Path(original['destination']))
        self.assertFalse(result.get('free_recovery_only'))
        self.assertFalse(result.get('pending_action'))
        self.assertEqual(result['check_status'],'checked')
        for key in ('paid','settings','destination','batch_cap','reserved','id'):
            self.assertEqual(result[key],original[key],key)
        self.assertEqual(self.site.calls,[])
        self.q.lookup.assert_called_once()
        reports=[values['task'] for stage,values in self.events if stage==('library_check_result',)]
        self.assertEqual(reports[-1]['id'],result['id'])
        self.assertEqual(reports[-1]['state'],'complete')
        self.assertEqual(reports[-1]['check_status'],'checked')

    def test_partial_history_does_not_prevent_free_pdf_original_zotero_delivery(self):
        task=self.review();self.q.lookup=Mock(side_effect=self.provide_pdf)
        self.settle(lambda task:task['state']=='complete')
        result=self.job()
        self.assertEqual(result['collection'],task['collection'])
        self.assertEqual(result['binding'],task['binding'])
        self.assertEqual(result['item_key'],'ITEMKEY1')
        self.assertEqual(result['attachment_key'],'ATTACH01')
        self.assertEqual(len(self.bridge.attached),1)
        self.assertFalse(result.get('free_recovery_only'))
        self.assertEqual(result['reserved'],0)
        self.assertEqual(self.site.calls,[])

    def test_missing_completed_free_pdf_is_retrieved_to_original_destination_without_site_write(self):
        task=self.review(local=True)
        task.update(state='complete',delivery_missing=True,
                    path=str(Path(task['destination'])/'previously-saved.pdf'),source_sha256='a'*64)
        self.q.store.save(task)
        self.q.lookup=Mock(side_effect=self.provide_pdf)
        self.settle(lambda task:task['state']=='complete' and not task.get('delivery_missing'))
        result=self.job()
        self.assertTrue(Path(result['path']).is_file())
        self.assertEqual(Path(result['path']).parent,Path(task['destination']))
        self.assertFalse(self.q.current(result))
        self.assertEqual(result['reserved'],0)
        self.assertEqual(result['settings'],task['settings'])
        self.assertEqual(self.site.calls,[])

    def test_free_miss_stays_in_review_and_direct_site_step_cannot_start_paid_fallback(self):
        self.review(local=True)
        self.q.lookup=Mock(side_effect=pd.DownloadError('no_verified_pdf'))
        with patch('library_tasks.cached_crossref',return_value=(META,True)):
            self.settle(lambda task:self.q.lookup.called and not self.q.futures and task['state']=='review')
        result=self.job()
        self.assertTrue(result['free_recovery_only'])
        self.assertEqual(result['reason'],'request_history_incomplete')
        self.assertGreater(result['reconcile_next_check'],self.clock)
        result['state']='free_miss'
        self.q._site_step(result,self.site,'owner1',threading.Event())
        self.assertEqual(self.job()['state'],'review')
        self.assertEqual(self.site.calls,[])
        self.assertEqual(self.job()['reserved'],0)
        reports=[values['task'] for stage,values in self.events if stage==('library_check_result',)]
        self.assertEqual(reports[-1]['state'],'review')
        self.assertEqual(reports[-1]['check_status'],'waiting')

    def test_unknown_fee_or_write_and_observation_only_do_not_enqueue_free_recovery(self):
        task=self.review(local=True);original=copy.deepcopy(task)
        for values in ({'write_uncertain':True},{'reserved':10},{'request_id':'REQ123'},
                       {'source_file_id':'FILE12'},{'acceptance':'pending'},
                       {'pending_action':'resolve_receipt'},{'external_cost_unknown':True}):
            with self.subTest(values=values):
                self.assertFalse(self.q._queue_free_recovery(dict(original,**values),threading.Event()))
        self.ledger(task,state='posting_uncertain',reserved=10)
        self.assertFalse(self.q._queue_free_recovery(task,threading.Event()))
        self.ledger(task,reserved=0)
        self.q.reconcile([task['id']],'owner1',True)
        for _ in range(3):self.tick()
        self.assertEqual(self.job()['state'],'review')
        self.assertFalse(self.job().get('free_recovery_only'))
        self.assertFalse(self.q.futures)
        self.assertEqual(self.site.calls,[])

    def test_only_complete_own_history_can_clear_free_only_gate(self):
        task=self.review(local=True);task['free_recovery_only']=True;self.q.store.save(task)
        self.q.request_index.complete=True;self.q.request_index.error=''
        self.observe(task)
        self.assertFalse(self.job().get('free_recovery_only'))
        self.assertEqual(self.job()['state'],'queued')
        self.assertEqual(self.job()['reserved'],0)
        self.assertEqual(self.site.calls,[])


if __name__=='__main__':unittest.main()
