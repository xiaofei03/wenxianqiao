"""Deterministic offline tests: one scheduled GET recovery, never a POST replay."""
from pathlib import Path
import threading
import time
import unittest
from unittest.mock import Mock, patch

import assist_bot as bot
from help_scheduler import Scheduler
from test_assist_bot import detail_html
import test_wrong_page_isolation as isolation
from test_wrong_detail_page import WRONG


class FastRetryTests(unittest.TestCase):
    record = isolation.IsolationTests.record
    run_ids = isolation.IsolationTests.run_ids
    artifact = isolation.IsolationTests.artifact
    due = isolation.IsolationTests.due

    def setUp(self):
        isolation.IsolationTests.setUp(self)
        self.now = 0
        self.s.clock = lambda: self.now

    def prime(self):
        self.site.call.side_effect = [detail_html(), WRONG]
        with patch.object(bot, 'lookup_child', side_effect=self.artifact) as lookup:
            self.run_ids('ABC123')
            lookup.assert_called_once()
        self.site.call.reset_mock(side_effect=True)
        self.assertEqual(self.record('ABC123')['detail_page_attempts'], 1)
        self.assertTrue(self.record('ABC123')['detail_fast_retry_pending'])
        self.assertTrue(self.record('ABC123')['item']['_detail_fast_retry_used'])

    def test_five_second_boundary_without_sleep_or_worker(self):
        self.prime()
        with patch.object(bot.STOP, 'wait') as sleep:
            self.assertEqual(self.s.next_fast_delay(), 5)
            self.now = 4.999
            self.assertIsNone(self.s.take_fast_retry(False))
            self.now = 5
            cached = self.s.take_fast_retry(False)
            self.assertIsNotNone(cached)
            cached[1].cleanup()
            sleep.assert_not_called()
        self.site.call.assert_not_called()
        self.assertIsNone(self.s.take_fast_retry(False))

    def test_one_fresh_get_then_single_post_no_lookup_or_duplicate_detail(self):
        self.prime()
        self.now = 5
        self.site.call.side_effect = [detail_html(), {'code': 10}]
        with patch.object(bot, 'lookup_child') as lookup, \
             patch('paper_core.validate_pdf', return_value={'status': 'verified'}) as validate:
            self.run_ids()
        lookup.assert_not_called()
        validate.assert_called_once()
        self.assertEqual(self.site.call.call_count, 2)
        self.assertEqual(self.ledger.state('ABC123')[0], 'uploaded')
        self.assertEqual(self.ledger.attempted_today(), 1)
        self.run_ids()
        self.assertEqual(self.site.call.call_count, 2)

    def test_second_wrong_falls_back_to_300_seconds_preserves_attempt_count(self):
        self.prime()
        self.now = 5
        self.site.call.return_value = WRONG
        with patch.object(bot, 'lookup_child') as lookup:
            self.run_ids()
        lookup.assert_not_called()
        self.site.call.assert_called_once()
        record = self.record('ABC123')
        self.assertEqual(record['detail_page_attempts'], 2)
        self.assertEqual(record['item']['_detail_page_attempts'], 2)
        self.assertFalse(record['detail_fast_retry_pending'])
        self.assertIsNone(self.s.next_fast_delay())
        self.now = 100
        self.run_ids('ABC123')
        self.site.call.assert_called_once()
        self.assertFalse(self.ledger.runnable('ABC123', True))
        self.due('ABC123')
        self.assertTrue(self.ledger.runnable('ABC123', True))

    def test_restart_cannot_regenerate_fast_allowance(self):
        self.prime()
        self.s.close()
        self.assertIsNone(self.s.next_fast_delay())
        self.due('ABC123')
        self.site.call.side_effect = [detail_html(), WRONG]
        with patch.object(bot, 'lookup_child', side_effect=self.artifact):
            self.run_ids('ABC123')
        self.assertEqual(self.record('ABC123')['detail_page_attempts'], 2)
        self.assertFalse(self.record('ABC123')['detail_fast_retry_pending'])
        self.assertIsNone(self.s.next_fast_delay())

    def test_no_pdf_initial_wrong_does_not_get_fast_lane(self):
        self.site.call.return_value = WRONG
        self.run_ids('ABC123')
        self.assertFalse(self.record('ABC123')['detail_fast_retry_pending'])
        self.assertIsNone(self.s.next_fast_delay())

    def test_other_queued_papers_progress_during_countdown(self):
        self.prime()
        self.now = 1
        page = detail_html().replace('ABC123', 'NEXT01').replace('10.1000/test', '10.1000/other')
        self.site.call.return_value = page
        with patch.object(bot, 'lookup_child', return_value={'status': 'no_verified_pdf'}):
            self.run_ids('NEXT01')
        self.assertEqual(self.ledger.state('NEXT01')[0], 'no_verified_pdf')
        self.site.call.assert_called_once_with('/assist/detail?id=NEXT01')
        self.assertEqual(self.s.next_fast_delay(), 4)

    def test_upcoming_retry_reserves_site_slot_and_returns_batch_to_queue(self):
        self.prime()
        self.now = 2.1
        with patch.object(bot,'lookup_child') as lookup:
            self.run_ids('NEXT01')
        self.site.call.assert_not_called()
        lookup.assert_not_called()
        self.assertIn('NEXT01',self.s.new)
        self.assertAlmostEqual(self.s.next_fast_delay(),2.9)

    def test_cache_recovery_preserves_original_lookup_measurement(self):
        self.prime()
        artifact = self.s.verified['ABC123']
        artifact['original_lookup_seconds'] = 14.54
        self.now = 5
        self.site.call.side_effect = [detail_html(), {'code':10}]
        with patch('paper_core.validate_pdf',return_value={'status':'verified'}):
            self.run_ids()
        timings = self.record('ABC123')['timings']
        self.assertEqual(timings['lookup_seconds'],0)
        self.assertEqual(timings['original_lookup_seconds'],14.54)
        self.assertTrue(timings['lookup_reused'])

    def test_stopped_drain_uses_bounded_wait_not_due_timer_spin(self):
        self.prime()
        self.args.lookup_workers = 1
        release = threading.Event()
        real_wait = bot.wait
        observed = []
        def lookup(*args,**kwargs):
            self.now = 5
            bot.STOP.set()
            release.wait(1)
            return {'status':'no_verified_pdf'}
        def wait(futures,timeout,**kwargs):
            observed.append(timeout)
            release.set()
            return real_wait(futures,timeout=timeout,**kwargs)
        page = detail_html().replace('ABC123','NEXT01').replace('10.1000/test','10.1000/other')
        self.site.call.return_value = page
        with patch.object(bot,'lookup_child',side_effect=lookup),patch.object(bot,'wait',side_effect=wait):
            self.run_ids('NEXT01')
        self.assertTrue(observed)
        self.assertEqual(observed[0],.5)

    def test_due_pdf_precedes_next_new_detail(self):
        self.prime()
        self.now = 5
        page = detail_html().replace('ABC123', 'NEXT01').replace('10.1000/test', '10.1000/other')
        self.site.call.side_effect = [detail_html(), {'code': 10}, page]
        with patch.object(bot, 'lookup_child', return_value={'status': 'no_verified_pdf'}), \
             patch('paper_core.validate_pdf', return_value={'status': 'verified'}):
            self.run_ids('NEXT01')
        self.assertEqual(self.site.call.call_args_list[0].args[0], '/assist/detail?id=ABC123')
        self.assertEqual(self.site.call.call_args_list[2].args[0], '/assist/detail?id=NEXT01')

    def test_full_download_pool_does_not_block_priority_recheck(self):
        self.prime()
        self.args.lookup_workers = 3
        release = threading.Event()
        started = []
        real_upload = bot.upload
        def lookup(*args, **kwargs):
            started.append(args[1])
            if len(started) == 3:
                self.now = 5
            if not release.wait(3):
                raise AssertionError('Fast recheck waited for download pool')
            return {'status': 'no_verified_pdf'}
        def upload(*args, **kwargs):
            try:
                return real_upload(*args, **kwargs)
            finally:
                release.set()
        def response(path, fields=None):
            if fields is not None:
                return {'code': 10}
            ident = path.split('=')[-1]
            return detail_html().replace('ABC123', ident).replace('10.1000/test',
                '10.1000/test' if ident == 'ABC123' else '10.1000/'+ident)
        self.site.call.side_effect = response
        with patch.object(bot, 'lookup_child', side_effect=lookup), \
             patch.object(bot, 'upload', side_effect=upload), \
             patch('paper_core.validate_pdf', return_value={'status': 'verified'}):
            self.run_ids('NEXT01', 'NEXT02', 'NEXT03')
        self.assertTrue(release.is_set())
        self.assertEqual(len(started), 3)
        self.assertEqual(self.ledger.state('ABC123')[0], 'uploaded')

    def test_list_and_history_do_not_start_ahead_of_pending_fast_retry(self):
        self.prime()
        with patch.object(bot, 'scan_filtered') as scan:
            Scheduler.tick(self.s, history=True)
        scan.assert_not_called()
        self.site.call.assert_not_called()

    def test_stopped_deadline_readonly_and_limit_do_not_consume_pending_retry(self):
        self.prime()
        self.now = 5
        bot.STOP.set()
        self.assertIsNone(self.s.take_fast_retry(False))
        self.run_ids()
        bot.STOP.clear()
        bot.process_candidates(self.site,self.ledger,[],time.monotonic()-1,self.args)
        self.args.allow_upload = False
        self.run_ids()
        self.args.allow_upload = True
        self.args.max_daily_uploads = 0
        self.run_ids()
        self.site.call.assert_not_called()
        self.assertTrue(self.record('ABC123')['detail_fast_retry_pending'])

    def test_closed_current_request_cannot_post(self):
        self.prime()
        self.now = 5
        self.site.call.return_value = detail_html(state='closed')
        self.run_ids()
        self.site.call.assert_called_once()
        self.assertTrue(self.ledger.state('ABC123')[0].startswith('skip_'))
        self.assertEqual(self.ledger.attempted_today(), 0)

    def test_tampered_pdf_rejected_before_reservation(self):
        self.prime()
        Path(self.s.verified['ABC123']['pdf']).write_bytes(b'%PDF-tampered')
        self.now = 5
        self.site.call.return_value = detail_html()
        with patch('paper_core.validate_pdf', return_value={'status': 'verified'}), \
             self.assertRaisesRegex(bot.Halt, 'pdf_changed_since_verification'):
            self.run_ids()
        self.site.call.assert_called_once()
        self.assertEqual(self.ledger.attempted_today(), 0)

    def test_expired_cache_no_fast_retry(self):
        self.prime()
        self.now = 1801
        self.assertIsNone(self.s.take_fast_retry(False))
        self.assertFalse(self.s.fast_due)
        self.site.call.assert_not_called()

    def test_permission_tightening_cancels_fast_reuse(self):
        self.prime()
        self.s.verified['ABC123']['sharing_policy'] = 'user_requested_unverified'
        self.now = 5
        self.run_ids()
        self.site.call.assert_not_called()
        self.assertIsNone(self.s.next_fast_delay())
        self.assertFalse(self.record('ABC123')['detail_fast_retry_pending'])

    def test_mismatched_cached_item_never_posts(self):
        self.prime()
        self.s.verified['ABC123']['doi'] = '10.1000/other'
        self.now = 5
        self.run_ids()
        self.site.call.assert_not_called()

    def test_six_attempt_cap_rejects_fast_queue(self):
        self.prime()
        record = self.record('ABC123')
        record['detail_page_attempts'] = 6
        self.ledger.save('ABC123', 'detail_page_deferred', record)
        self.now = 5
        self.run_ids()
        self.site.call.assert_not_called()
        self.assertIsNone(self.s.next_fast_delay())

    def test_duplicate_doi_in_flight_excludes_fast_claim(self):
        self.prime()
        self.now = 5
        self.assertIsNone(self.s.next_fast_delay({'10.1000/test'}))
        self.assertIsNone(self.s.take_fast_retry(False, {'10.1000/test'}))
        self.assertEqual(self.s.next_fast_delay(), 0)

    def test_recovered_precheck_and_post_still_share_global_spacing(self):
        self.prime()
        self.now = 5
        self.site.call = bot.Site.call.__get__(self.site)
        self.site.interval = 3
        self.site.last = 104
        clock = [105]
        starts = []
        def opened(req, **kwargs):
            starts.append(clock[0])
            response = Mock()
            response.headers = {'Content-Type': 'application/json' if req.data else 'text/html'}
            response.getcode.return_value = 200
            response.read.return_value = b'{"code":10}' if req.data else detail_html().encode()
            context = Mock()
            context.__enter__ = Mock(return_value=response)
            context.__exit__ = Mock(return_value=False)
            return context
        def delay(seconds):
            clock[0] += seconds
            return False
        self.site.opener.open = Mock(side_effect=opened)
        with patch.object(bot.time, 'monotonic', side_effect=lambda: clock[0]), \
             patch.object(bot.STOP, 'wait', side_effect=delay), \
             patch('paper_core.validate_pdf', return_value={'status': 'verified'}):
            self.run_ids()
        self.assertEqual(starts, [107, 110])
        self.assertEqual(self.ledger.state('ABC123')[0], 'uploaded')


if __name__ == '__main__':
    unittest.main()
