import unittest
import tempfile
import os
import http.cookiejar
from unittest.mock import Mock, patch
from account_points import balance, pending_page, AccountPoints


def table(rows, following=''):
    return '<table><tr><th>题名</th><th>状态</th><th>积分</th></tr>' + ''.join(
        f'<tr><td><a href="/assist/detail?id={i}">Paper</a></td><td>{s}</td><td>{v}</td></tr>'
        for i, s, v in rows) + '</table>' + following


class PointsTests(unittest.TestCase):
    def test_expiry_ends_session_without_crashing_idle_worker(self):
        from desktop_worker import DesktopWorker
        from assist_bot import Halt
        with tempfile.TemporaryDirectory() as root:
            events=[]; worker=DesktopWorker(root,events.append)
            worker.invitation.active=True  # Licensed fixture; this test concerns session expiry.
            worker.site=Mock(); worker.owner='ME'
            worker.points=Mock(); worker.points.tick.side_effect=Halt('login_required')
            worker.maintenance_tick()
            self.assertIsNone(worker.site)
            self.assertEqual(worker.state,'signed_out')
            self.assertTrue(any(e['type']=='session_expired' for e in events))

    def test_busy_expiry_is_handed_to_run_without_forcing_stop(self):
        from desktop_worker import DesktopWorker
        from assist_bot import Halt, STOP
        with tempfile.TemporaryDirectory() as root:
            events=[]; worker=DesktopWorker(root,events.append)
            worker.invitation.active=True
            worker.site=Mock(); worker.owner='ME'; worker.busy.set()
            worker.points=Mock(); worker.points.tick.side_effect=Halt('login_required')
            with self.assertRaisesRegex(Halt,'login_required'):
                worker.maintenance_tick()
            self.assertFalse(worker.requested_stop.is_set())
            self.assertFalse(STOP.is_set())
            self.assertIsNotNone(worker.site)
            self.assertFalse(any(e['type']=='session_expired' for e in events))

    def test_account_refresh_other_failure_does_not_log_out_or_crash_idle(self):
        from desktop_worker import DesktopWorker
        from assist_bot import Halt
        with tempfile.TemporaryDirectory() as root:
            events=[]; worker=DesktopWorker(root,events.append)
            worker.invitation.active=True
            worker.site=Mock(); worker.owner='ME'
            worker.points=Mock(); worker.points.tick.side_effect=Halt('site_http_503')
            worker.maintenance_tick()
            self.assertIsNotNone(worker.site)
            self.assertFalse(any(e['type']=='session_expired' for e in events))
            self.assertTrue(any(e['type']=='points' and e.get('ok') is False for e in events))

    def test_worker_email_gate(self):
        from desktop_worker import DesktopWorker
        from assist_bot import Halt
        with tempfile.TemporaryDirectory() as root, patch.dict(os.environ, {}, clear=True):
            worker=DesktopWorker(root,emit=lambda _:None)
            worker.invitation_check=Mock(return_value=True)
            for action in ('start','personal_download'):
                with self.assertRaisesRegex(Halt,'contact_email_required'):
                    worker.dispatch(dict(action=action,require_contact_email=True))
            worker.dispatch(dict(action='configure',SCANSCI_EMAIL='reader@example.org'))
            self.assertEqual(os.environ['SCANSCI_EMAIL'],'reader@example.org')
            self.assertNotIn('OPENALEX_API_KEY',os.environ)

    def test_session_roundtrip_private_and_restored_without_password(self):
        from desktop_worker import DesktopWorker
        site=Mock(); site.jar=http.cookiejar.CookieJar()
        cookie=http.cookiejar.Cookie(0,'session','TEST-SECRET',None,False,'.ablesci.com',True,True,
                                     '/',True,True,None,True,None,None,{},False)
        site.jar.set_cookie(cookie)
        site.call.return_value='<a href="/user/home?id=ME">Me</a>'
        events=[]
        with tempfile.TemporaryDirectory() as root:
            worker=DesktopWorker(root,events.append,lambda:site)
            worker.login(dict(username='u',password='p',remember_login=True))
            saved=next(e['session'] for e in events if e['type']=='saved_session')
            self.assertNotIn('TEST-SECRET',worker.log_path.read_text())
            worker.close_account(); site.login.reset_mock(); events.clear()
            worker.login(dict(session=saved,remember_login=True))
            site.login.assert_not_called()
            self.assertEqual(worker.owner,'ME')
            worker.close_account()

    def test_balance(self):
        self.assertEqual(balance('<span id="point-has">0</span>'), 0)
        self.assertEqual(balance('<span id="point-has">671</span>可获得10积分'), 671)
        for html in ('可获得10积分', '<span id="point-has">?</span>', '<span id="point-has">1</span><span id="point-has">2</span>'):
            with self.assertRaises(ValueError): balance(html)

    def test_saved_session_expiry_only_on_explicit_login_form(self):
        from desktop_worker import DesktopWorker
        from assist_bot import Halt
        cookie=http.cookiejar.Cookie(0,'session','FIXTURE',None,False,'.ablesci.com',True,True,
                                     '/',True,True,None,True,None,None,{},False)
        # Build records via the same export path as a real session, without live requests.
        with tempfile.TemporaryDirectory() as root:
            events=[]; site=Mock(); site.jar=http.cookiejar.CookieJar(); site.jar.set_cookie(cookie)
            site.call.return_value='<a href="/user/home?id=ME">Me</a>'
            worker=DesktopWorker(root,events.append,lambda:site)
            worker.login(dict(username='u',password='p',remember_login=True))
            saved=next(e['session'] for e in events if e['type']=='saved_session')
            worker.close_account()
            for html,reason in [('<form><input type="password"></form>','saved_login_expired'),
                                ('<html>verify your identity</html>','logged_in_account_id_not_confirmed')]:
                site.call.return_value=html
                with self.assertRaisesRegex(Halt,reason): worker.login(dict(session=saved))
                worker.close_account()

    def test_dedup_and_paid_excluded(self):
        rows, nxt = pending_page(table([('A','待审核',10),('A','待审核',10),('B','已采纳',50)]))
        self.assertEqual(rows, {'A':10})
        self.assertIsNone(nxt)

    def test_unknown_is_not_zero(self):
        for html in ('<html>请登录</html>', table([('A','待审核','?')]), table([('A','待确认',10)]),
                     table([('A','待审核',10),('A','待审核',20)])):
            with self.assertRaises(ValueError): pending_page(html)

    def test_pagination(self):
        html = table([('A','待审核',10)], '<a href="/my/assist-give?page=2">下页</a>')
        self.assertEqual(pending_page(html)[1], '/my/assist-give?page=2')
        with self.assertRaises(ValueError):
            pending_page(table([], '<a href="https://evil.example/">下页</a>'))

    def test_atomic_refresh_and_throttle(self):
        poll=AccountPoints(); site=Mock(); emit=Mock()
        site.call.side_effect=['<span id="point-has">20</span>',
            table([('A','待审核',10)], '<a href="/my/assist-give?page=2">下页</a>'),
            table([('A','待审核',10),('B','待审核',30)])]
        with patch('account_points.time.monotonic',return_value=100): poll.tick(site,emit)
        with patch('account_points.time.monotonic',return_value=101): poll.tick(site,emit)
        self.assertEqual(emit.call_count,1)
        with patch('account_points.time.monotonic',return_value=104): poll.tick(site,emit)
        self.assertEqual(site.call.call_count,2)
        with patch('account_points.time.monotonic',return_value=116): poll.tick(site,emit)
        with patch('account_points.time.monotonic',return_value=117): poll.tick(site,emit)
        emit.assert_called_with('points',field='pending',value=40,ok=True)

    def test_failure_not_zero_or_stop(self):
        poll=AccountPoints(); site=Mock(); emit=Mock()
        site.call.side_effect=TimeoutError()
        poll.tick(site,emit)
        emit.assert_called_with('points',field='current',ok=False)
