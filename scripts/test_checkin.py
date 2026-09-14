import json
import tempfile
import unittest
from pathlib import Path
from datetime import datetime
from unittest.mock import Mock
from checkin import DailyCheckin, BEIJING, page_state, credit_record_today
from desktop_worker import DesktopWorker

NEEDED='<div class="fly-signin"><span>已连续签到2天</span><button class="btn-sign">今日打卡签到</button></div>'
DONE='<div class="fly-signin">今日已签到</div>'


class CheckinTests(unittest.TestCase):
    def test_live_markup_removed_button_confirmed_by_dated_credit(self):
        home='<div class="fly-signin">当前拥有711积分 已连续签到3天</div>'
        ledger='<table><tr><th>时间</th><th>积分</th><th>说明</th></tr><tr><td>2026-09-10 10:03:01</td><td>+10</td><td>签到</td></tr></table>'
        self.site.call.side_effect=[home,ledger]
        self.assertEqual(self.runner.run(self.site)['status'],'already_checked_in')
        self.site._call_once.assert_not_called()
        self.assertFalse(credit_record_today(ledger,'2026-09-11'))
        self.assertFalse(credit_record_today(ledger.replace('签到','应助被采纳'),'2026-09-10'))
        self.assertFalse(credit_record_today(ledger.replace('+10','-10'),'2026-09-10'))

    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.now=datetime(2026,9,10,7,59,tzinfo=BEIJING)
        self.runner=DailyCheckin(self.temp.name,clock=lambda:self.now)
        self.site=Mock()
        self.site.call.return_value=NEEDED
        self.site._call_once.return_value=json.dumps(dict(code=0,data=dict(signpoint=10,signcount=2)))

    def test_login_before_eight_and_next_day_schedule(self):
        self.assertFalse(self.runner.due())
        self.assertTrue(self.runner.due(immediate=True))
        self.assertEqual(self.runner.run(self.site)['status'],'checked_in')
        self.now=self.now.replace(hour=8)
        self.assertFalse(self.runner.due())
        self.now=self.now.replace(day=11,hour=7)
        self.assertFalse(self.runner.due())
        self.now=self.now.replace(hour=8)
        self.assertTrue(self.runner.due())

    def test_wake_after_eight_runs_once(self):
        self.now=self.now.replace(hour=10)
        self.assertTrue(self.runner.due())
        self.runner.run(self.site)
        self.assertFalse(self.runner.due())

    def test_done_does_not_submit(self):
        self.site.call.return_value=DONE
        self.assertEqual(self.runner.run(self.site)['status'],'already_checked_in')
        self.site._call_once.assert_not_called()

    def test_missing_panel_and_continuous_days_not_done(self):
        for html in ('', '<div>其他人今日已签到</div>', '<div class="fly-signin">已连续签到2天</div>'):
            self.assertEqual(page_state(html),'page_review')
        self.assertEqual(page_state(NEEDED),'needed')

    def test_cancel_before_submit(self):
        self.assertEqual(self.runner.run(self.site,lambda:False)['status'],'disabled')
        self.site._call_once.assert_not_called()

    def test_uncertain_no_replay_after_restart(self):
        self.site._call_once.side_effect=TimeoutError()
        self.assertEqual(self.runner.run(self.site)['status'],'uncertain')
        again=DailyCheckin(self.temp.name,clock=lambda:self.now)
        self.assertEqual(again.run(self.site)['status'],'uncertain')
        self.site._call_once.assert_called_once_with('/user/sign')
        self.site.call.return_value=DONE
        self.assertEqual(again.run(self.site)['status'],'already_checked_in')

    def test_invalid_reply_never_claims_success(self):
        self.site._call_once.return_value='{"code":0}'
        self.assertEqual(self.runner.run(self.site)['status'],'uncertain')

    def test_state_written_before_mutating_get(self):
        def reply(*args):
            prior=json.loads(self.runner.path.read_text())
            self.assertTrue(prior['attempted'])
            return json.dumps(dict(code=0,data=dict(signpoint=0,signcount=1)))
        self.site._call_once.side_effect=reply
        self.runner.run(self.site)

    def test_corrupt_state_fails_closed(self):
        self.runner.path.write_text('{')
        self.assertEqual(self.runner.run(self.site)['status'],'state_review')
        self.site.call.assert_not_called()

    def test_worker_switch_without_interrupting_job(self):
        worker=DesktopWorker(self.temp.name,emit=lambda _:None)
        worker.busy.set()
        worker.accept(dict(action='auto_checkin',enabled=True))
        self.assertTrue(worker.auto_checkin)
        self.assertTrue(worker.busy.is_set())
        worker.accept(dict(action='auto_checkin',enabled=False))
        self.assertFalse(worker.auto_checkin)

    def test_disabled_or_logged_out_never_accesses_site(self):
        worker=DesktopWorker(self.temp.name,emit=lambda _:None)
        worker.site=self.site
        worker.checkin=self.runner
        worker.checkin_tick()
        self.site.call.assert_not_called()
