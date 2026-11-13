"""Idle assistance readback never acquires new upload authority."""
import tempfile
import time
import unittest
from unittest.mock import Mock,patch
import assist_bot as bot
from desktop_worker import DesktopWorker


class UploadFollowupTests(unittest.TestCase):
    def setUp(self):
        bot.STOP.clear()
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.addCleanup(bot.STOP.clear)
        self.w=DesktopWorker(self.temp.name,lambda _:None)
        self.w.invitation.active=True;self.w.site=Mock();self.w.ledger=Mock();self.w.owner='ME'
        self.w.invitation_check=Mock(return_value=True)
        self.w.state='ready';self.w.snapshot=Mock();self.w.log=Mock()

    def test_idle_readback_preserves_help_run_and_uses_one_bounded_helper(self):
        with patch('desktop_worker.bot.reconcile_background',return_value=1234) as check:
            self.w.upload_followup_tick()
        check.assert_called_once_with(self.w.site,self.w.ledger,'ME',0,5)
        self.assertEqual(self.w.state,'ready');self.assertIsNone(self.w.run_started)
        self.assertIsNone(self.w.run_initial_attempts);self.assertFalse(self.w.busy.is_set())
        self.w.snapshot.assert_called_once();self.w.site.call.assert_not_called()

    def test_busy_paused_stopped_or_exiting_never_starts_readback(self):
        with patch('desktop_worker.bot.reconcile_background') as check:
            self.w.busy.set();self.w.upload_followup_tick();self.w.busy.clear()
            self.w.library=Mock();self.w.library.cached_summary.return_value={'paused':True}
            self.w.upload_followup_tick();self.w.library=None
            self.w.closing.set();self.w.upload_followup_tick();self.w.closing.clear()
            self.w.requested_stop.set();self.w.upload_followup_tick();self.w.requested_stop.clear()
            bot.STOP.set();self.w.upload_followup_tick()
        check.assert_not_called();self.assertTrue(bot.STOP.is_set())

    def test_failed_readback_backs_off_without_stopping_other_work(self):
        before=time.monotonic()
        with patch('desktop_worker.bot.reconcile_background',side_effect=bot.Halt('site_timeout')):
            self.w.upload_followup_tick()
        self.assertGreaterEqual(self.w.upload_reconcile_next,before+60)
        self.assertEqual(self.w.state,'ready');self.assertIsNotNone(self.w.site)
        self.w.log.assert_called_once()

    def test_rate_limit_applies_to_whole_upload_readback_queue_and_honors_server_delay(self):
        error=bot.Halt('site_http_429'); error.retry_after=1800
        with patch('desktop_worker.time.monotonic',return_value=1000), \
             patch('desktop_worker.bot.reconcile_background',side_effect=error):
            self.w.upload_followup_tick()
        self.assertEqual(self.w.upload_reconcile_next,2800)
        with patch('desktop_worker.time.monotonic',return_value=1005), \
             patch('desktop_worker.bot.reconcile_background') as check:
            self.w.upload_followup_tick()
        check.assert_not_called(); self.w.site.call.assert_not_called()

    def test_manual_card_readback_targets_only_selected_request(self):
        self.w.status=Mock();self.w.has_uncertain=Mock(return_value=True)
        with patch('desktop_worker.bot.reconcile') as check:
            self.w.dispatch({'action':'reconcile','request_id':'ID49'})
        check.assert_called_once_with(self.w.site,self.w.ledger,limit=1,own_id='ME',
                                      uncertain_only=True,request_ids=['ID49'])
        self.assertIsNone(self.w.run_started)

    def test_invalid_selected_id_never_falls_back_to_global_readback(self):
        with patch('desktop_worker.bot.reconcile') as check:
            for value in ('../other','',[],True):
                with self.assertRaisesRegex(bot.Halt,'invalid_command'):
                    self.w.check_pending(value)
        check.assert_not_called()

    def test_manual_global_readback_remains_compatible(self):
        self.w.status=Mock();self.w.has_uncertain=Mock(return_value=False)
        with patch('desktop_worker.bot.reconcile') as check:
            self.w.check_pending()
        check.assert_called_once_with(self.w.site,self.w.ledger,limit=3,own_id='ME',uncertain_only=True)

    def test_explicit_new_check_can_resume_reads_after_cancelling_previous_check(self):
        self.w.status=Mock();self.w.has_uncertain=Mock(return_value=False)
        bot.STOP.set();self.w.requested_stop.set()
        with patch('desktop_worker.bot.reconcile') as check:
            self.w.check_pending('ID49')
        self.assertFalse(bot.STOP.is_set());self.assertFalse(self.w.requested_stop.is_set())
        self.assertIsNone(self.w.run_started);self.assertFalse(self.w.busy.is_set())
        self.w.site.call.assert_not_called();check.assert_called_once()

    def test_snapshot_shows_actual_readback_reason_without_changing_unknown_upload(self):
        ledger=bot.Ledger(self.w.root/'fixture-ledger');self.addCleanup(ledger.db.close)
        self.w.ledger=ledger;self.w.emit=Mock()
        record={'item':{'id':'ID49','doi':'10.1234/test','title':'Fixture'},
                'artifact':{},'remote_observation':{'acceptance':'not_verified'}}
        ledger.save('ID49','upload_quarantined',record)
        DesktopWorker.snapshot(self.w)
        shown=self.w.emit.call_args.kwargs['jobs'][0]
        self.assertEqual(shown['state'],'upload_quarantined')
        self.assertEqual(shown['reason_code'],'upload_attribution_unconfirmed')
        self.assertEqual(shown['reason'],'尚未找到与本人和准确文件名对应的上传记录。')
        self.assertEqual(ledger.state('ID49')[0],'upload_quarantined')


if __name__=='__main__':unittest.main()
