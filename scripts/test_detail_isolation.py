"""No live site calls: detail parsing, isolation, restart cooldown and safety."""
import json
import tempfile
import threading
import time
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

import assist_bot as bot
from test_assist_bot import detail_html


def broken(ident='ABC123'):
    return detail_html().replace('ABC123', ident).replace('title="复制标题"', 'title="other"')


class DetailIsolationTests(unittest.TestCase):
    def setUp(self):
        bot.STOP.clear()
        self.log = patch.object(bot, 'log_event')
        self.events = self.log.start()

    def tearDown(self):
        self.log.stop()
        bot.STOP.clear()

    def options(self, **extra):
        return SimpleNamespace(**dict(dict(lookup_workers=2, lookup_seconds=1, allow_upload=True,
            max_daily_uploads=10, own_user_id='ME', upload_host=[], isolate_detail_errors=True), **extra))

    def test_explicit_copy_buttons_and_identical_duplicates_supported(self):
        html = detail_html().replace('<a title="复制标题"', '<button title="复制标题"').replace('copy</a>', 'copy</button>')
        self.assertEqual(bot.detail_page(html, 'ABC123')['title'], 'Example Study')
        html = detail_html().replace('</td></tr>', '<button title="复制标题" data-clipboard-text="Example Study">Copy</button></td></tr>', 1)
        self.assertEqual(bot.detail_page(html, 'ABC123')['title'], 'Example Study')

    def test_conflicting_or_missing_title_is_not_guessed(self):
        html = detail_html().replace('</td></tr>', '<button title="复制标题" data-clipboard-text="Other Study">Copy</button></td></tr>', 1)
        for page, count in ((html, 2), (broken(), 0)):
            with self.assertRaises(bot.DetailSchemaError) as caught:
                bot.detail_page(page, 'ABC123')
            self.assertTrue(caught.exception.isolatable)
            self.assertEqual(caught.exception.field, 'title_copy')
            self.assertEqual(caught.exception.count, count)

    def test_identity_errors_never_isolated(self):
        for page in (broken().replace('class="assist-id-val"', 'class="other"'),
                     broken() + '<input class="assist-id-val" value="ABC123">',
                     broken().replace('ABC123', 'WRONG1')):
            with self.assertRaises(bot.Halt) as caught:
                bot.detail_page(page, 'ABC123')
            self.assertFalse(getattr(caught.exception, 'isolatable', False))

    def test_ambiguous_owner_or_rows_never_isolated(self):
        for page in (broken().replace('data-id="OTHER"', 'data-other="OTHER"'),
                     broken() + '<table class="stable"><tr><td>标题</td><td>Other</td></tr></table>'):
            with self.assertRaises(bot.DetailSchemaError) as caught:
                bot.detail_page(page, 'ABC123')
            self.assertFalse(caught.exception.isolatable)

    def test_auth_and_challenge_take_precedence_even_with_valid_page_identity(self):
        for addition, reason in (('<form id="login-form"></form>', 'login_required'),
                                  ('<input type="password">', 'login_required'),
                                  ('<span class="need-login-tips"></span>', 'login_required'),
                                  ('<script src="/cf-chl-test"></script>', 'browser_verification_required'),
                                  ('<div class="cf-turnstile extra"></div>', 'browser_verification_required')):
            with self.assertRaisesRegex(bot.Halt, '^' + reason + '$'):
                bot.detail_page(broken() + addition, 'ABC123')

    def test_parse_diagnostic_has_id_field_count_without_page_secrets(self):
        site = bot.Site(interval=0)
        site.call = Mock(return_value=broken() + '<p>PRIVATE_TEST_SECRET</p>')
        with self.assertRaises(bot.DetailSchemaError):
            site.detail('ABC123')
        event = self.events.call_args.args[0]
        self.assertEqual(event['request_id'], 'ABC123')
        self.assertEqual(event['reason'], 'detail_schema_changed:title_copy:0')
        self.assertNotIn('PRIVATE_TEST_SECRET', json.dumps(event))
        self.assertNotIn('secret-token', json.dumps(event))

    def test_bad_middle_item_does_not_stop_pending_or_next_good_item(self):
        started, release = threading.Event(), threading.Event()
        site = Mock()
        def detail(ident):
            if ident == 'BAD123':
                self.assertTrue(started.wait(2))
                release.set()
                return bot.detail_page(broken(ident), ident)
            return bot.detail_page(detail_html(doi='10.1000/'+ident).replace('ABC123', ident), ident)
        site.detail.side_effect = detail
        def lookup(root, doi, *args):
            started.set()
            if doi.endswith('FIRST1'):
                self.assertTrue(release.wait(2))
            self.assertFalse(bot.STOP.is_set())
            return dict(status='ready', doi=doi)
        uploaded = []
        def upload(site, ledger, item, *args):
            uploaded.append(item['id'])
            ledger.save(item['id'], 'uploaded', {'item':item})
        with tempfile.TemporaryDirectory() as root:
            ledger = bot.Ledger(root)
            try:
                with patch.object(bot, 'lookup_child', side_effect=lookup), patch.object(bot, 'upload', side_effect=upload):
                    bot.process_candidates(site, ledger, [{'id':i} for i in ('FIRST1','BAD123','LAST12')], time.monotonic()+15, self.options())
                self.assertEqual(set(uploaded), {'FIRST1','LAST12'})
                self.assertEqual(ledger.state('BAD123')[0], 'detail_schema_review')
                self.assertFalse(bot.STOP.is_set())
            finally:
                ledger.db.close()

    def test_isolation_cooldown_and_three_attempt_cap_survive_restart(self):
        site = Mock()
        site.detail.side_effect = lambda ident: bot.detail_page(broken(ident), ident)
        with tempfile.TemporaryDirectory() as root:
            options = self.options()
            for attempt in range(1, 4):
                ledger = bot.Ledger(root)
                try:
                    bot.process_candidates(site, ledger, [{'id':'BAD123','title':'Known list title'}], time.monotonic()+10, options)
                    self.assertEqual(site.detail.call_count, attempt)
                    state, at = ledger.state('BAD123')
                    self.assertFalse(ledger.runnable('BAD123', True, now=at+299))
                    self.assertEqual(ledger.runnable('BAD123', True, now=at+301), attempt<3)
                    self.assertEqual(ledger.candidates([],True,10,now=at+301), [{'id':'BAD123'}] if attempt<3 else [])
                    self.assertEqual(ledger.candidates([{'id':'BAD123'}],True,10,now=at+299,retry_failed=True), [])
                    bot.process_candidates(site, ledger, [{'id':'BAD123'}], time.monotonic()+10, self.options())
                    self.assertEqual(site.detail.call_count, attempt)
                    ledger.db.execute('UPDATE jobs SET updated=? WHERE id=?', (time.time()-301,'BAD123'))
                    ledger.db.commit()
                finally:
                    ledger.db.close()

    def test_three_consecutive_known_detail_failures_stop_as_possible_site_change(self):
        site = Mock()
        site.detail.side_effect = lambda ident: bot.detail_page(broken(ident), ident)
        with tempfile.TemporaryDirectory() as root:
            ledger = bot.Ledger(root)
            try:
                with self.assertRaisesRegex(bot.Halt, 'detail_schema_repeated'):
                    bot.process_candidates(site, ledger, [{'id':i} for i in ('BAD001','BAD002','BAD003','BAD004')], time.monotonic()+10, self.options())
                self.assertEqual(site.detail.call_count, 3)
                self.assertEqual(ledger.summary(), {'detail_schema_review':3})
            finally:
                ledger.db.close()

    def test_cli_and_unidentified_pages_still_stop(self):
        for isolated, page in ((False, broken()), (True, '<html>Unknown page</html>')):
            bot.STOP.clear()
            site = Mock()
            site.detail.side_effect = lambda ident: bot.detail_page(page, ident)
            with tempfile.TemporaryDirectory() as root:
                ledger = bot.Ledger(root)
                try:
                    with self.assertRaises(bot.DetailSchemaError):
                        bot.process_candidates(site, ledger, [{'id':'ABC123'}], time.monotonic()+10, self.options(isolate_detail_errors=isolated))
                    self.assertIsNone(ledger.state('ABC123'))
                finally:
                    ledger.db.close()


if __name__ == '__main__':
    unittest.main()
