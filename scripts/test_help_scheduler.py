import json
from pathlib import Path
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch

import assist_bot as bot
from help_scheduler import Scheduler, next_page


class SchedulingTests(unittest.TestCase):
    def setUp(self):
        bot.STOP.clear()
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.ledger = bot.Ledger(self.tmp.name)
        self.addCleanup(self.ledger.db.close)
        self.addCleanup(bot.STOP.clear)
        self.site = MagicMock()
        self.clock = [0.0]
        self.s = Scheduler(self.site, self.ledger, True, lambda: self.clock[0])

    def test_four_new_one_old_and_idle_fallback(self):
        self.s.add([{'id':str(i)} for i in range(10)], 'new')
        self.s.add([{'id':'old'}], 'old')
        self.assertEqual([r['id'] for r in self.s.take(5)], ['0','1','2','3','old'])
        self.assertEqual(len(self.s.take(100)), 6)

    def test_queue_caps_and_duplicate_promotion(self):
        rows = [{'id':str(i)} for i in range(2000)]
        self.s.add(rows, 'old')
        self.s.add(rows, 'new')
        self.assertEqual(len(self.s.old), 0)
        self.assertEqual(len(self.s.new), 200)
        self.s.add(rows[-1:], 'new')
        self.assertEqual(len(self.s.new), 200)

    def test_closed_and_uncertain_never_reenter(self):
        for state in ('uploaded','upload_quarantined','posting_uncertain','skipped'):
            self.ledger.save(state, state, {})
        self.s.add([{'id':x} for x in ('uploaded','upload_quarantined','posting_uncertain','skipped')], 'new')
        self.assertEqual(self.s.take(), [])

    def test_status_rechecked_after_enqueue(self):
        self.s.add([{'id':'A'}], 'new')
        self.ledger.save('A','uploaded',{})
        self.assertEqual(self.s.take(), [])

    def test_discovery_period_and_advertised_history(self):
        def scan(*_):
            self.site.waiting_next = '/assist/index?status=waiting&page=2'
            return [{'id':'new'}]
        self.site.call.return_value = '<a href="/assist/index?status=waiting&amp;page=3">3</a>'
        with patch('assist_bot.scan_filtered', side_effect=scan) as fetch:
            self.s.tick(history=True)
            self.assertEqual(self.s.page, 1)
            self.site.call.assert_not_called()
            self.s.take(1)
            self.s.tick(history=True)
            self.assertEqual(self.s.page, 2)
            self.clock[0] = 29
            self.s.tick(history=True)
            self.assertEqual(fetch.call_count, 1)
            self.assertEqual(self.site.call.call_count, 1)
            self.clock[0] = 30
            self.s.tick()
            self.assertEqual(fetch.call_count, 2)
            self.s.take(1)
            self.clock[0] = 120
            self.s.tick(history=True)
            self.s.take(1)
            self.s.tick(history=True)
            self.assertEqual(self.site.call.call_args.args[0], '/assist/index?status=waiting&page=3')

    def test_history_read_waits_for_fresh_candidates(self):
        self.clock[0] = 120
        self.s.latest_at = 120
        self.s.history_at = 0
        self.s.cursor = '/assist/index?status=waiting&page=2'
        self.s.add([{'id': 'fresh'}], 'new')
        self.s.tick(history=True)
        self.site.call.assert_not_called()
        self.assertEqual(self.s.take(1)[0]['id'], 'fresh')
        self.s.tick(history=True)
        self.site.call.assert_called_once_with('/assist/index?status=waiting&page=2')

    def test_history_read_eventually_runs_under_continuous_fresh_load(self):
        self.clock[0] = 180
        self.s.latest_at = 180
        self.s.history_at = 0
        self.s.cursor = '/assist/index?status=waiting&page=2'
        self.s.add([{'id': 'fresh'}], 'new')
        self.s.tick(history=True)
        self.site.call.assert_called_once_with('/assist/index?status=waiting&page=2')

    def test_no_guessed_or_offsite_pagination(self):
        for href in ('https://evil.test/assist/index?status=waiting&page=2',
                     '/assist/index?status=waiting&page=99',
                     '/assist/create?status=waiting&page=2',
                     '/assist/index?status=waiting&page=2&secret=x'):
            self.assertIsNone(next_page(f'<a href="{href}">next</a>'))

    def test_negative_cache_bounded_expires_and_is_not_permission(self):
        for i in range(2000):
            self.s.remember(str(i), {'status':'lookup_timeout'})
        self.assertEqual(len(self.s.negative), 512)
        self.assertIsNotNone(self.s.cached_failure('1999'))
        self.clock[0] = 301
        self.assertIsNone(self.s.cached_failure('1999'))
        self.s.remember('ready', {'status':'ready'})
        self.assertIsNone(self.s.cached_failure('ready'))

    def test_resume_query_does_not_revive_terminal_fresh(self):
        self.ledger.save('done','uploaded',{})
        self.ledger.save('retry','run_deadline',{})
        self.assertEqual(self.ledger.candidates([{'id':'done'}], True, 5), [{'id':'retry'}])

    def test_polling_occurs_during_slow_lookup_and_scratch_removed(self):
        self.site.detail.return_value = dict(id='A', title='Fixture', doi='10.1234/a', owner='OTHER', state='waiting', special=False)
        calls = []
        def slow(root, *args):
            Path(root, 'partial.pdf').write_bytes(b'partial')
            calls.append(Path(root))
            time.sleep(0.65)
            return {'status':'no_verified_pdf', 'doi':'10.1234/a'}
        args = SimpleNamespace(lookup_workers=2, lookup_seconds=25, allow_upload=False,
            own_user_id='ME', upload_host=[], scheduler=self.s, ephemeral_papers=True)
        with patch('assist_bot.lookup_child', side_effect=slow), patch.object(self.s,'tick') as tick:
            bot.process_candidates(self.site,self.ledger,[{'id':'A'}],time.monotonic()+10,args)
            self.assertGreaterEqual(tick.call_count, 2)
        self.assertTrue(calls)
        self.assertFalse(any(p.exists() for p in calls))
        self.assertTrue(Path(self.tmp.name,'assist.sqlite').exists())

    def test_failure_cleans_scratch_without_touching_personal_pdf(self):
        personal = Path(self.tmp.name,'user.pdf')
        personal.write_bytes(b'keep')
        self.site.detail.return_value = dict(id='A',title='Fixture',doi='10.1234/a',owner='OTHER',state='waiting',special=False)
        def broken(root,*_):
            Path(root,'partial').write_bytes(b'x')
            raise RuntimeError('fixture')
        args = SimpleNamespace(lookup_workers=2,lookup_seconds=25,allow_upload=False,
            own_user_id='ME',upload_host=[],ephemeral_papers=True)
        with patch('assist_bot.lookup_child',side_effect=broken), self.assertRaises(RuntimeError):
            bot.process_candidates(self.site,self.ledger,[{'id':'A'}],time.monotonic()+10,args)
        self.assertEqual(list(Path(self.tmp.name).glob('help-run-*')), [])
        self.assertEqual(personal.read_bytes(), b'keep')

    def test_compact_records_keep_identity_and_attempt_without_repeated_events(self):
        self.ledger.compact_records = True
        artifact = dict(doi='10.1234/a',sha256='abc',metadata={'large':'x'*10000},events=['x']*100)
        self.ledger.save('A','posting_uncertain',dict(filename='a.pdf',uploader_id='ME',artifact=artifact))
        for _ in range(100):
            self.ledger.save('A','posting_uncertain',dict(filename='a.pdf',uploader_id='ME',artifact=artifact))
        record = json.loads(self.ledger.db.execute('SELECT data FROM jobs').fetchone()[0])
        self.assertEqual(record['artifact'],dict(doi='10.1234/a',sha256='abc'))
        self.assertEqual(record['filename'],'a.pdf')
        self.assertEqual(self.ledger.attempted_today(),1)
        self.assertEqual(self.ledger.db.execute('SELECT COUNT(*) FROM events').fetchone()[0],1)
        self.assertIn('metadata',artifact)  # Never mutate the live upload proof.

    def test_stop_drains_child_before_cleaning_its_scratch(self):
        self.site.detail.return_value = dict(id='A',title='Fixture',doi='10.1234/a',owner='OTHER',state='waiting',special=False)
        paths = []
        def stopped(root,*_):
            paths.append(Path(root))
            Path(root,'partial.pdf').write_bytes(b'x')
            bot.STOP.set()
            raise bot.StopRequested('stopped')
        args=SimpleNamespace(lookup_workers=2,lookup_seconds=25,allow_upload=False,
            own_user_id='ME',upload_host=[],ephemeral_papers=True)
        with patch('assist_bot.lookup_child',side_effect=stopped):
            bot.process_candidates(self.site,self.ledger,[{'id':'A'}],time.monotonic()+10,args)
        self.assertEqual(self.ledger.state('A')[0],'run_deadline')
        self.assertFalse(any(p.exists() for p in paths))
