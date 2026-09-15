"""Read-side missing-ID recovery without weakening upload or access checks."""
import json
from pathlib import Path
import tempfile
import time
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

import assist_bot as bot
from desktop_worker import DesktopWorker
from test_assist_bot import detail_html


class MissingDetailTests(unittest.TestCase):
    def setUp(self):
        bot.STOP.clear()
        self.logger = patch.object(bot, 'log_event')
        self.events = self.logger.start()

    def tearDown(self):
        self.logger.stop()
        bot.STOP.clear()

    def options(self, **extra):
        return SimpleNamespace(**dict(dict(lookup_workers=2, lookup_seconds=1,
            allow_upload=True, max_daily_uploads=10, own_user_id='ME', upload_host=[],
            isolate_detail_errors=True, isolate_missing_detail_ids=True), **extra))

    def site(self, html='<html>Temporary unknown response</html>'):
        site = Mock()
        site.detail.side_effect = lambda ident: bot.detail_page(html, ident)
        return site

    def run_items(self, site, ledger, ids, options=None):
        bot.process_candidates(site, ledger, [{'id':i, 'title':'List title'} for i in ids],
                               time.monotonic()+10, options or self.options())

    def test_missing_id_is_shelved_under_both_license_modes_no_lookup_or_upload(self):
        for sharing in (False, True):
            with self.subTest(sharing=sharing), tempfile.TemporaryDirectory() as folder:
                site, ledger = self.site(), bot.Ledger(folder)
                try:
                    with patch.object(bot, 'lookup_child') as lookup, patch.object(bot, 'upload') as upload:
                        self.run_items(site, ledger, ['BAD123'], self.options(unverified_sharing=sharing))
                    site.confirm_account.assert_called_once_with('ME')
                    lookup.assert_not_called()
                    upload.assert_not_called()
                    self.assertEqual(ledger.state('BAD123')[0], 'detail_schema_review')
                    record = json.loads(ledger.db.execute('SELECT data FROM jobs').fetchone()[0])
                    self.assertFalse(record['artifact']['detail_identity_verified'])
                    self.assertEqual(ledger.attempted_today(), 0)
                    self.assertFalse(bot.STOP.is_set())
                finally:
                    ledger.db.close()

    def test_account_health_failure_stops_without_guessing_or_saving_success(self):
        for reason in ('login_required', 'browser_verification_required',
                       'logged_in_account_id_not_confirmed', 'site_rate_limited', 'site_timeout'):
            bot.STOP.clear()
            with self.subTest(reason=reason), tempfile.TemporaryDirectory() as folder:
                ledger, site = bot.Ledger(folder), self.site()
                site.confirm_account.side_effect = bot.Halt(reason)
                try:
                    with self.assertRaisesRegex(bot.Halt, '^'+reason+'$'):
                        self.run_items(site, ledger, ['BAD123'])
                    self.assertIsNone(ledger.state('BAD123'))
                finally:
                    ledger.db.close()

    def test_missing_middle_request_does_not_block_following_closed_request(self):
        site = self.site()
        def detail(ident):
            if ident == 'BAD123':
                return bot.detail_page('<html>Unknown</html>', ident)
            return bot.detail_page(detail_html(state='closed').replace('求助中', '已关闭').replace('ABC123', ident), ident)
        site.detail.side_effect = detail
        with tempfile.TemporaryDirectory() as folder:
            ledger = bot.Ledger(folder)
            try:
                self.run_items(site, ledger, ['FIRST1', 'BAD123', 'LAST12'])
                self.assertEqual(ledger.summary(), {'detail_schema_review':1, 'skip_closed':2})
            finally:
                ledger.db.close()

    def test_cooldown_restart_cap_and_title_survive_license_toggle(self):
        site = self.site()
        with tempfile.TemporaryDirectory() as folder:
            for attempt in range(1, 4):
                ledger = bot.Ledger(folder)
                try:
                    self.run_items(site, ledger, ['BAD123'], self.options(unverified_sharing=attempt%2==0))
                    self.assertEqual(site.detail.call_count, attempt)
                    state, updated = ledger.state('BAD123')
                    self.assertFalse(ledger.runnable('BAD123', True, now=updated+299))
                    self.assertEqual(ledger.runnable('BAD123', True, now=updated+301), attempt<3)
                    self.run_items(site, ledger, ['BAD123'], self.options(unverified_sharing=attempt%2!=0))
                    self.assertEqual(site.detail.call_count, attempt)
                    self.assertEqual(ledger.candidates([{'id':'BAD123'}], True, 10,
                        now=updated+299, retry_failed=True), [])
                    ledger.db.execute('UPDATE jobs SET updated=?', (time.time()-301,))
                    ledger.db.commit()
                finally:
                    ledger.db.close()
        self.assertEqual(site.confirm_account.call_count, 3)

    def test_health_cache_is_short_and_three_distinct_failures_stop(self):
        site = self.site()
        with tempfile.TemporaryDirectory() as folder:
            ledger = bot.Ledger(folder)
            try:
                options = self.options()
                self.run_items(site, ledger, ['BAD001', 'BAD002'], options)
                site.confirm_account.assert_called_once_with('ME')
                options.detail_health_checked_at = time.monotonic()-31
                with self.assertRaisesRegex(bot.Halt, '^detail_schema_repeated$'):
                    self.run_items(site, ledger, ['BAD003', 'BAD004'], options)
                self.assertEqual(site.confirm_account.call_count, 2)
                self.assertEqual(site.detail.call_count, 3)
                self.assertEqual(ledger.summary(), {'detail_schema_review':3})
            finally:
                ledger.db.close()

    def test_duplicate_and_mismatched_identity_still_stop_without_health_fallback(self):
        for html in (detail_html().replace('ABC123', 'WRONG1'),
                     detail_html()+'<input class="assist-id-val" value="ABC123">'):
            bot.STOP.clear()
            with tempfile.TemporaryDirectory() as folder:
                site, ledger = self.site(html), bot.Ledger(folder)
                try:
                    with self.assertRaises(bot.Halt):
                        self.run_items(site, ledger, ['ABC123'])
                    site.confirm_account.assert_not_called()
                finally:
                    ledger.db.close()

    def test_system_verification_and_rate_errors_stop_before_health_fallback(self):
        for html, reason in (('<title>安全验证 - 科研通</title>', 'browser_verification_required'),
            ('<div class="site-error">请求过于频繁</div>', 'site_rate_limited'),
            ('<form id="login-form"></form>', 'login_required')):
            bot.STOP.clear()
            with tempfile.TemporaryDirectory() as folder:
                site, ledger = self.site(html), bot.Ledger(folder)
                try:
                    with self.assertRaisesRegex(bot.Halt, '^'+reason+'$'):
                        self.run_items(site, ledger, ['ABC123'])
                    site.confirm_account.assert_not_called()
                finally:
                    ledger.db.close()
        # User-request text is not a system message.
        self.assertEqual(bot.detail_page(detail_html(note='验证码 请求过于频繁'), 'ABC123')['id'], 'ABC123')
        self.assertEqual(bot.detail_page('<title>A study of security verification</title>'+detail_html(), 'ABC123')['id'], 'ABC123')

    def test_uninitialized_health_timestamp_never_skips_first_check(self):
        site = self.site()
        with tempfile.TemporaryDirectory() as folder:
            ledger = bot.Ledger(folder)
            try:
                with patch.object(bot.time, 'monotonic', return_value=10):
                    self.run_items(site, ledger, ['BAD123'])
                site.confirm_account.assert_called_once_with('ME')
            finally:
                ledger.db.close()

    def test_direct_upload_precheck_missing_id_is_never_isolated(self):
        site = self.site()
        with tempfile.TemporaryDirectory() as folder:
            ledger = bot.Ledger(folder)
            try:
                with self.assertRaisesRegex(bot.Halt, 'detail_schema_changed:request_id:0'):
                    bot.upload(site, ledger, {'id':'ABC123'}, {}, 'ME', [])
                site.confirm_account.assert_not_called()
                site.call.assert_not_called()
                self.assertEqual(ledger.attempted_today(), 0)
            finally:
                ledger.db.close()

    def test_response_diagnostic_is_bounded_and_secret_free(self):
        site = bot.Site(interval=0)
        response = Mock()
        response.read.return_value = b'<html><title>PRIVATE_TOKEN</title><meta name="csrf-token" content="SECRET"></html>'
        response.headers = {'Content-Type':'text/html; PRIVATE_HEADER=secret'}
        response.getcode.return_value = 200
        site.opener = Mock()
        site.opener.open.return_value.__enter__ = Mock(return_value=response)
        site.opener.open.return_value.__exit__ = Mock(return_value=False)
        with self.assertRaises(bot.DetailSchemaError):
            site.detail('BAD123')
        event = self.events.call_args.args[0]
        self.assertEqual(event['http_status'], 200)
        self.assertEqual(event['identity_count'], 0)
        self.assertEqual(event['content_type'], 'text/html')
        self.assertEqual(event['response_bytes'], len(response.read.return_value))
        self.assertNotIn('SECRET', json.dumps(event))
        self.assertNotIn('PRIVATE', json.dumps(event))

    def test_detail_isolated_immediately_refreshes_snapshot_and_sanitizes_log(self):
        with tempfile.TemporaryDirectory() as folder:
            worker = DesktopWorker(folder, lambda _:None)
            with patch.object(worker, 'snapshot') as snapshot:
                worker.log(dict(stage='detail_isolated', request_id='BAD123', identity_count=0,
                                page_kind='unrecognized_detail', html='PRIVATE_HTML', cookie='PRIVATE_COOKIE'))
                snapshot.assert_called_once()
            text = (Path(folder)/'desktop.log').read_text()
            self.assertNotIn('PRIVATE', text)
            self.assertIn('unrecognized_detail', text)


if __name__ == '__main__':
    unittest.main()
