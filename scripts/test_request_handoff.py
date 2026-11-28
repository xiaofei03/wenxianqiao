import tempfile
import unittest
from unittest.mock import patch, MagicMock
import assist_bot as bot
from desktop_worker import DesktopWorker
from account_points import AccountPoints


class HandoffTests(unittest.TestCase):
    def tearDown(self):
        bot.STOP.clear()

    def test_same_worker_handoff_scopes_events_and_preserves_run(self):
        with tempfile.TemporaryDirectory() as root:
            events = []
            w = DesktopWorker(root, events.append)
            w.state = 'running'
            w.busy.set()
            w.run_started = 123
            w.run_initial_attempts = 7
            w.accept(dict(action='queue_request', doi='10.1234/example'))
            def dispatch(command):
                self.assertEqual(command['action'], 'personal_download')
                w.status('downloading')
                w.log(dict(stage='site_request'))
                w.status('download_complete')
            with patch.object(w, 'dispatch', side_effect=dispatch):
                w.service_request()
            self.assertEqual(w.state, 'running')
            self.assertEqual((w.run_started, w.run_initial_attempts), (123, 7))
            self.assertFalse(w.request_pending.is_set())
            self.assertTrue(all(e.get('scope') == 'request' for e in events if e['type'] in ('state', 'log')))

    def test_expired_handoff_rejoins_original_request_only_after_same_account_login(self):
        with tempfile.TemporaryDirectory() as root:
            w = DesktopWorker(root,lambda _:None)
            w.invitation.active=True
            w.site,w.owner=MagicMock(last=0),'ME'
            candidate=MagicMock(last=0)
            candidate.call.return_value='<a href="/user/home?id=ME">Me</a>'
            w.site_factory=lambda:candidate
            w.login_credentials=('fixture','private')
            w.accept(dict(action='queue_request',doi='10.1234/example'))
            seen=[]
            def dispatch(command):
                seen.append((command['doi'],w.owner,w.site))
                if len(seen)==1:
                    raise bot.Halt('request_login_required')
            with patch.object(w,'dispatch',side_effect=dispatch):
                w.service_request()
                self.assertTrue(w.request_pending.is_set())
                w.service_request()
            self.assertEqual(len(seen),2)
            self.assertEqual(seen[0][:2],seen[1][:2])
            self.assertIs(seen[1][2],candidate)
            self.assertFalse(w.request_pending.is_set())
            self.assertFalse(w.requested_stop.is_set())

    def test_request_cancel_does_not_stop_help(self):
        with tempfile.TemporaryDirectory() as root:
            w = DesktopWorker(root, lambda e: None)
            w.accept(dict(action='queue_request'))
            w.accept(dict(action='stop_request'))
            with patch.object(w, 'dispatch') as dispatch:
                w.service_request()
                dispatch.assert_not_called()
            self.assertFalse(bot.STOP.is_set())
            self.assertFalse(w.requested_stop.is_set())

    def test_help_stop_during_request_does_not_cancel_request(self):
        with tempfile.TemporaryDirectory() as root:
            w = DesktopWorker(root, lambda e: None)
            w.state = 'running'
            w.invitation.active = True
            w.busy.set()
            w.accept(dict(action='queue_request'))
            def dispatch(command):
                w.accept(dict(action='stop'))
                self.assertFalse(w.request_stop.is_set())
                self.assertFalse(bot.STOP.is_set())
            with patch.object(w, 'dispatch', side_effect=dispatch):
                w.service_request()
            self.assertTrue(bot.STOP.is_set())

    def test_busy_login_cannot_accept_request(self):
        with tempfile.TemporaryDirectory() as root:
            w = DesktopWorker(root, lambda e: None)
            w.state = 'signing_in'
            w.busy.set()
            w.accept(dict(action='queue_request'))
            self.assertFalse(w.request_pending.is_set())

    def test_points_one_minute_and_failure_backoff(self):
        points = AccountPoints()
        site = MagicMock()
        site.call.return_value = '<span id="point-has">801</span>'
        with patch('account_points.time.monotonic', return_value=100):
            points.tick(site, lambda *a, **kw: None)
        self.assertEqual(points.next_balance, 160)
        site.call.side_effect = TimeoutError()
        with patch('account_points.time.monotonic', return_value=160):
            points.tick(site, lambda *a, **kw: None)
        self.assertEqual(points.next_balance, 220)
