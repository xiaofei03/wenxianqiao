"""Offline regression for login redirects, rejection diagnostics and privacy."""
from email.message import Message
import io
import json
import unittest
from unittest.mock import Mock, patch
from urllib import request

import assist_bot as bot


class LoginDiagnosticsTests(unittest.TestCase):
    def setUp(self):
        bot.STOP.clear()

    def tearDown(self):
        bot.STOP.clear()

    def redirect(self, location, path='/my/home', fields=None, status=302):
        site = bot.Site(interval=0)
        headers = Message()
        headers['Location'] = location
        body = io.BytesIO(b'not followed')

        def fail(req, **kwargs):
            # Exercise urllib's real redirect error handler, not just a mocked
            # login_required result. It must not send a second HTTP request.
            return request.build_opener(bot.NoRedirect()).error('http', req, body, status, 'Found', headers)

        site.opener = Mock()
        site.opener.open.side_effect = fail
        with patch.object(bot, 'log_event') as logger:
            with self.assertRaises(bot.Halt) as caught:
                site.call(path, fields)
        site.opener.open.assert_called_once()
        self.assertTrue(body.closed)
        events = [call.args[0] for call in logger.call_args_list]
        return str(caught.exception), events

    def test_same_origin_read_login_redirect_is_expired_session(self):
        for target in ('/site/login', bot.BASE + '/site/login?return=PRIVATE_TOKEN',
                       'https://www.ablesci.com:443/site/login',
                       'http://www.ablesci.com/site/login', 'http://www.ablesci.com:80/site/login'):
            for code in (301, 302, 303, 307, 308):
                with self.subTest(target=target, code=code):
                    reason, events = self.redirect(target, status=code)
                    self.assertEqual(reason, 'login_required')
                    self.assertEqual(events[-1]['http_status'], code)
                    self.assertNotIn('PRIVATE_TOKEN', json.dumps(events))

    def test_unknown_or_untrusted_redirect_does_not_trigger_login(self):
        for target in ('https://other.example/site/login', 'http://other.example/site/login',
                       'http://www.ablesci.com:443/site/login', 'http://www.ablesci.com:81/site/login',
                       'https://www.ablesci.com:444/site/login', '/site/login/extra', '/verify',
                       'https://user:secret@www.ablesci.com/site/login', '/site/login#verify',
                       'https://www.ablesci.com:bad/site/login', 'https://[bad', ''):
            with self.subTest(target=target):
                reason, events = self.redirect(target)
                self.assertEqual(reason, 'unexpected_redirect')
                self.assertNotIn('secret', json.dumps(events))

    def test_login_page_redirect_is_not_session_expiry(self):
        self.assertEqual(self.redirect('/site/login', path='/site/login')[0], 'unexpected_redirect')

    def test_post_redirect_never_replays_or_triggers_password_fallback(self):
        for code in (301, 302, 303, 307, 308):
            for path in ('/site/login', '/assist/upload-request'):
                with self.subTest(code=code, path=path):
                    reason, events = self.redirect('/site/login', path, {'password':'PRIVATE_PASSWORD'}, code)
                    self.assertEqual(reason, 'unexpected_redirect')
                    self.assertNotIn('PRIVATE_PASSWORD', json.dumps(events))

    def test_downgrade_location_on_post_or_login_page_is_never_recovered(self):
        for code in (301,302,303,307,308):
            for path,fields in (('/site/login',None),('/site/login',{'password':'PRIVATE_PASSWORD'}),
                                ('/assist/upload-request',{'_csrf':'PRIVATE_CSRF'})):
                with self.subTest(code=code,path=path,post=fields is not None):
                    reason,events=self.redirect('http://www.ablesci.com/site/login',path,fields,code)
                    self.assertEqual(reason,'unexpected_redirect')
                    self.assertNotIn('PRIVATE',json.dumps(events))

    def test_rejection_diagnostics_are_fixed_and_secret_free(self):
        for message, expected in (
                ('验证码错误', 'login_verification_required'),
                ('密码错误，请完成安全验证', 'login_verification_required'),
                ('登录过于频繁', 'login_rate_limited'),
                ('账户已锁定', 'login_account_restricted'),
                ('Invalid CSRF token', 'login_form_expired'),
                ('账号或密码错误', 'login_credentials_rejected'),
                ('Incorrect password', 'login_credentials_rejected'),
                ('请填写密码', 'login_rejected_unknown'),
                ('unrecognized failure', 'login_rejected_unknown')):
            with self.subTest(message=message):
                site = bot.Site(interval=0)
                site.call = Mock(side_effect=[
                    '<meta name="csrf-token" content="PRIVATE_CSRF">',
                    {'code':17, 'msg':message + ' PRIVATE_PASSWORD PRIVATE_COOKIE user@example.org'}])
                with patch.object(bot, 'log_event') as logger:
                    with self.assertRaisesRegex(bot.Halt, '^' + expected + '$'):
                        site.login('user@example.org', 'PRIVATE_PASSWORD')
                self.assertEqual(site.call.call_count, 2)
                event = logger.call_args.args[0]
                self.assertEqual(event['response_code'], 17)
                self.assertEqual(event['reason'], expected)
                self.assertNotIn('PRIVATE', json.dumps(event))
                self.assertNotIn('user@example.org', json.dumps(event))

    def test_response_codes_do_not_imply_password_error(self):
        for result in ({'code':2}, {'code':403, 'msg':None}, {'code':1, 'message':{}},
                       {'code':100, 'error':['密码错误']}):
            self.assertEqual(bot.login_rejection_reason(result), 'login_rejected_unknown')
        self.assertEqual(bot.login_rejection_reason({'message':'Too many attempts'}), 'login_rate_limited')

    def test_invalid_form_does_not_submit_password(self):
        for html in ('<html>unknown page</html>', '<meta name="csrf-token" content="">',
                     '<meta name="csrf-token" content="a"><meta name="csrf-token" content="b">'):
            site = bot.Site(interval=0)
            site.call = Mock(return_value=html)
            with self.assertRaisesRegex(bot.Halt, 'login_form_unrecognized'):
                site.login('fixture-user', 'fixture-password')
            site.call.assert_called_once_with('/site/login')

    def test_success_still_requires_account_readback(self):
        site = bot.Site(interval=0)
        site.call = Mock(side_effect=['<meta name="csrf-token" content="fixture">', {'code':0},
                                     '<a href="/site/logout">Logout</a>'])
        site.login('fixture-user', 'fixture-password')
        self.assertEqual(site.call.call_args.args, ('/my/assist-give',))

    def test_http_challenge_is_not_password_error(self):
        from urllib.error import HTTPError
        site = bot.Site(interval=0)
        site.opener = Mock()
        site.opener.open.side_effect = HTTPError(bot.BASE, 403, 'Forbidden', {'cf-mitigated':'challenge'}, io.BytesIO())
        with patch.object(bot, 'log_event'):
            with self.assertRaisesRegex(bot.Halt, 'browser_verification_required'):
                site.call('/site/login')
        site.opener.open.assert_called_once()


if __name__ == '__main__':
    unittest.main()
