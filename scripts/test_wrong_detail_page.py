"""Exact wrong-view recovery, including pre-upload and readback, without live writes."""
import hashlib
import json
from pathlib import Path
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import assist_bot as bot
from test_assist_bot import detail_html

WRONG = '''<html><head><title>期刊详情 - 科研通</title></head><body>
<div class="layui-container able-container-body journal-detail-page">
期刊查询 / 期刊详情 期刊全称 期刊ISSN 影响因子</div></body></html>'''


class WrongDetailPageTests(unittest.TestCase):
    def setUp(self):
        bot.STOP.clear()
        self.events = self.enterContext(patch.object(bot, 'log_event'))
        self.wait = self.enterContext(patch.object(bot.STOP, 'wait', return_value=False))

    def tearDown(self):
        bot.STOP.clear()

    def site(self, *pages):
        site = bot.Site(interval=0)
        site.call = Mock(side_effect=pages)
        return site

    def test_observed_template_is_distinguished_without_logging_content(self):
        self.assertEqual(bot.detail_diagnostic(WRONG)['page_kind'], 'wrong_journal_page')
        site = self.site(WRONG.replace('</head>', '<meta name="csrf-token" content="PRIVATE_SECRET"></head>'), detail_html())
        self.assertEqual(site.detail('ABC123')['id'], 'ABC123')
        self.assertEqual(site.call.call_count, 2)
        self.wait.assert_called_once_with(3)
        events = [call.args[0] for call in self.events.call_args_list]
        self.assertEqual(events[-1]['stage'], 'detail_page_recovered')
        self.assertNotIn('PRIVATE_SECRET', json.dumps(events))
        self.assertNotIn('期刊详情', json.dumps(events, ensure_ascii=False))

    def test_second_retry_recovers_same_id_and_normal_page_has_no_extra_reads(self):
        for pages in ((detail_html(),), (WRONG, detail_html()), (WRONG, WRONG, detail_html())):
            with self.subTest(count=len(pages)):
                site = self.site(*pages)
                self.assertEqual(site.detail('ABC123')['id'], 'ABC123')
                self.assertEqual(site.call.call_count, len(pages))
                self.assertTrue(all(c.args == ('/assist/detail?id=ABC123',) for c in site.call.call_args_list))

    def test_exhaustion_is_bounded_and_not_a_missing_identifier_error(self):
        site = self.site(WRONG, WRONG, WRONG, detail_html())
        with self.assertRaisesRegex(bot.Halt, '^site_wrong_detail_page$'):
            site.detail('ABC123')
        self.assertEqual(site.call.call_count, 3)
        self.assertEqual(self.wait.call_count, 2)

    def test_stop_during_delay_does_not_request_again(self):
        self.wait.return_value = True
        site = self.site(WRONG, detail_html())
        with self.assertRaises(bot.StopRequested):
            site.detail('ABC123')
        self.assertEqual(site.call.call_count, 1)

    def test_unknown_views_and_identity_conflicts_are_not_retried(self):
        variants = ('<html>unknown</html>', WRONG.replace('journal-detail-page', 'other-page'),
                    WRONG.replace('期刊详情 - 科研通', 'Other title'),
                    WRONG + '<input class="assist-id-val" value="WRONG1">',
                    detail_html().replace('ABC123', 'WRONG1'),
                    detail_html() + '<input class="assist-id-val" value="ABC123">')
        for html in variants:
            with self.subTest(html=html):
                site = self.site(html, detail_html())
                with self.assertRaises(bot.Halt):
                    site.detail('ABC123')
                self.assertEqual(site.call.call_count, 1)

    def test_access_guards_take_precedence_even_after_one_wrong_page(self):
        for extra, reason in (('<form id="login-form"></form>', 'login_required'),
                              ('<div class="cf-turnstile"></div>', 'browser_verification_required'),
                              ('<div class="site-error">请求过于频繁</div>', 'site_rate_limited')):
            for prefix in ((), (WRONG,)):
                with self.subTest(reason=reason, prefix=len(prefix)):
                    site = self.site(*prefix, WRONG+extra, detail_html())
                    with self.assertRaisesRegex(bot.Halt, '^'+reason+'$'):
                        site.detail('ABC123')
                    self.assertEqual(site.call.call_count, len(prefix)+1)

    def test_http_denial_after_wrong_page_is_not_retried(self):
        site = self.site(WRONG, bot.Halt('site_http_403'), detail_html())
        with self.assertRaisesRegex(bot.Halt, '^site_http_403$'):
            site.detail('ABC123')
        self.assertEqual(site.call.call_count, 2)

    def test_readback_observation_uses_recovered_html_without_post(self):
        site = self.site(WRONG, detail_html())
        with patch.object(bot, 'upload_observation', return_value={'acceptance':'pending'}) as observe:
            result = site.detail('ABC123', owner='ME', filename='fixture.pdf')
        observe.assert_called_once_with(detail_html(), 'ME', 'fixture.pdf')
        self.assertEqual(result['upload_observation']['acceptance'], 'pending')
        self.assertTrue(all(len(c.args) == 1 for c in site.call.call_args_list))

    def test_precheck_exhaustion_never_reserves_or_posts(self):
        site = self.site(WRONG, WRONG, WRONG)
        with tempfile.TemporaryDirectory() as folder:
            ledger = bot.Ledger(folder)
            try:
                with self.assertRaisesRegex(bot.Halt, '^site_wrong_detail_page$'):
                    bot.upload(site, ledger, {'id':'ABC123'}, {}, 'ME', [])
                self.assertIsNone(ledger.state('ABC123'))
                self.assertEqual(ledger.attempted_today(), 0)
                self.assertTrue(all(len(c.args) == 1 for c in site.call.call_args_list))
            finally:
                ledger.db.close()

    def test_complete_pipeline_recovers_before_lookup_and_post_in_both_license_modes(self):
        for sharing in (False, True):
            with self.subTest(sharing=sharing), tempfile.TemporaryDirectory() as folder:
                bot.STOP.clear()
                ledger = bot.Ledger(folder)
                pdf = Path(folder)/'fixture.pdf'
                pdf.write_bytes(b'%PDF-fixture-no-live-upload')
                artifact = dict(status='ready', doi='10.1000/test', pdf=str(pdf),
                    sha256=hashlib.sha256(pdf.read_bytes()).hexdigest(), metadata={'title':'Example Study'},
                    license={} if sharing else {'license_url':'https://creativecommons.org/licenses/by/4.0/'},
                    sharing_policy='user_requested_unverified' if sharing else 'verified_license')
                pages = iter((WRONG, detail_html(), WRONG, detail_html()))
                posts = []
                site = bot.Site(interval=0)
                def call(path, fields=None):
                    if fields is None:
                        self.assertEqual(path, '/assist/detail?id=ABC123')
                        return next(pages)
                    self.assertTrue(path.startswith('/assist/upload-request?'))
                    self.assertEqual(ledger.state('ABC123')[0], 'posting_uncertain')
                    posts.append(fields)
                    return {'code':10}
                site.call = Mock(side_effect=call)
                options = SimpleNamespace(lookup_workers=1,lookup_seconds=1,allow_upload=True,
                    max_daily_uploads=10,own_user_id='ME',upload_host=[],unverified_sharing=sharing,
                    isolate_detail_errors=True,isolate_missing_detail_ids=True)
                try:
                    with patch.object(bot, 'lookup_child', return_value=artifact) as lookup, \
                         patch('paper_core.validate_pdf', return_value={'status':'verified'}):
                        bot.process_candidates(site,ledger,[{'id':'ABC123','title':'Example Study'}],time.monotonic()+10,options)
                    lookup.assert_called_once()
                    self.assertEqual(len(posts),1)
                    self.assertEqual(ledger.state('ABC123')[0],'uploaded')
                    self.assertEqual(ledger.attempted_today(),1)
                    self.assertFalse(bot.STOP.is_set())
                    with self.assertRaisesRegex(bot.Halt,'duplicate_or_uncertain_write'):
                        bot.upload(site,ledger,{'id':'ABC123'},artifact,'ME',[])
                    self.assertEqual(len(posts),1)
                finally:
                    ledger.db.close()


if __name__ == '__main__':
    unittest.main()
