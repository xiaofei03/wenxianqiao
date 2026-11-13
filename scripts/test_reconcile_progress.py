"""Observable, automatic follow-up; synthetic accounts and no external writes."""
import threading
import unittest
from unittest.mock import patch

import personal_download as pd
from task_followup import OwnRequestIndex
import test_library_tasks as fixtures
import test_task_followup as followup
from test_request_download import DOI,AUTH


class ProgressTests(unittest.TestCase):
    setUp=fixtures.TasksTests.setUp
    tearDown=fixtures.TasksTests.tearDown
    seed=fixtures.TasksTests.seed
    submit=fixtures.TasksTests.submit
    job=fixtures.TasksTests.job
    observe=followup.FollowupTests.observe
    ledger=followup.FollowupTests.ledger

    def test_scheduling_publishes_queue_without_changing_business_activity(self):
        task=self.seed('review');before=task['last_activity_at']
        result=self.q.reconcile([task['id']],'owner1')
        self.assertEqual(result['scheduled'],[task['id']])
        shown=self.q.list_tasks('owner1')[0]
        self.assertEqual(shown['check_status'],'queued')
        self.assertEqual(shown['display_state'],'等待核对')
        self.assertEqual(self.job()['last_activity_at'],before)

    def test_selected_task_runs_before_older_background_task_and_reports_result(self):
        old=self.seed('review')
        chosen=dict(old,id='f'*32,doi='10.1234/second',created=self.clock+1)
        self.q.store.save(chosen)
        self.q.request_index.owner='owner1';self.q.request_index.complete=True
        self.q.request_index.started=self.clock
        self.q.reconcile([chosen['id']],'owner1')
        with patch.object(self.q,'_observe',side_effect=pd.DownloadError('request_history_incomplete')) as observe:
            self.q._followup_tick(self.site,'owner1',threading.Event())
        self.assertEqual(observe.call_args.args[0]['id'],chosen['id'])
        row=self.q.store.get(chosen['id'])
        self.assertEqual(row['check_status'],'queued')
        self.assertTrue(row['free_recovery_only'])
        self.assertEqual(row['check_completed_at'],self.clock)
        self.assertFalse(self.q.needs_user_action(row))
        result=[kw['task'] for args,kw in self.events if args==('library_check_result',)]
        self.assertEqual(result[-1]['id'],chosen['id'])
        self.assertEqual(result[-1]['check_result_reason'],'request_history_incomplete')
        self.assertEqual(result[-1]['next_action'],'none')
        self.assertFalse(result[-1]['requires_user_action'])

    def test_automatic_retry_does_not_present_an_instruction_to_check_manually(self):
        task=self.seed('review')
        task.update(check_status='waiting',pending_action='request_history_incomplete')
        row=self.q._presentation(task)
        self.assertEqual(row['display_state'],'等待自动核对')
        self.assertEqual(row['next_action'],'none')
        self.assertFalse(row['requires_user_action'])

    def test_incomplete_history_can_link_positive_original_without_claiming_absence(self):
        task=self.seed('review')
        self.q.request_index.error='request_history_incomplete'
        self.q.request_index.list_complete=True
        self.q.request_index.ids=['REQ123','OLD123']
        self.q.request_index.details={'REQ123':dict(id='REQ123',doi=DOI),'OLD123':dict(id='OLD123',doi='')}
        self.observe(task,True)
        self.assertEqual(self.job()['request_id'],'REQ123')
        self.assertFalse(self.q.request_index.complete)
        self.assertFalse(any(fields is not None for path,fields in self.site.calls))

    def test_early_history_hit_waits_for_possible_duplicate_original(self):
        task=self.seed('review')
        index=self.q.request_index
        index.owner='owner1';index.list_complete=True;index.ids=['REQ123','REQ456']
        index.details={'REQ123':dict(id='REQ123',doi=DOI)}
        self.q.file_index.candidates=lambda *a,**kw:([],False)
        self.assertFalse(self.q._observe(task,self.site,'owner1',threading.Event(),True))
        self.assertNotIn('request_id',self.job())
        index.details['REQ456']=dict(id='REQ456',doi=DOI);index.complete=True
        with self.assertRaisesRegex(pd.DownloadError,'request_duplicate_review'):
            self.q._observe(self.job(),self.site,'owner1',threading.Event(),True)
        self.assertFalse(any(fields is not None for path,fields in self.site.calls))

    def test_saved_file_is_optional_detail_action_and_not_an_instruction_to_verify(self):
        task=self.seed('complete')
        task.update(mode='local',path='/fixture/verified.pdf',reason='',acceptance='confirmed')
        shown=self.q._presentation(task)
        self.assertEqual(shown['next_action'],'details')
        self.assertFalse(self.q.needs_user_action(task))


class PartialHistoryTests(unittest.TestCase):
    def test_missing_doi_does_not_stop_later_positive_matches(self):
        index=OwnRequestIndex();index.owner='owner1';index.started=1000
        index.ids=['OLD123','REQ123'];index.list_complete=True
        from unittest.mock import Mock
        site=Mock();site.call.return_value=AUTH
        records=[dict(id='OLD123',owner='owner1',doi='',title='Legacy request'),
                 dict(id='REQ123',owner='owner1',doi=DOI,title='Changed title')]
        with patch('task_followup.bot.detail_page',side_effect=records):
            index.step(site,'owner1',1000,threading.Event())
            self.assertFalse(index.error)
            index.step(site,'owner1',1001,threading.Event())
        self.assertEqual(index.matches(DOI)[0]['id'],'REQ123')
        self.assertFalse(index.complete)
        self.assertEqual(index.error,'request_history_incomplete')


if __name__=='__main__':unittest.main()
