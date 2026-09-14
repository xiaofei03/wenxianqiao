import json
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import Mock, patch
from types import SimpleNamespace
import assist_bot as bot
from help_scheduler import Scheduler


class PartialTests(unittest.TestCase):
    def setUp(self):
        bot.STOP.clear()
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.ledger = bot.Ledger(self.tmp.name)
        self.addCleanup(self.ledger.db.close)
        self.site = Mock()
        self.site.detail.return_value = dict(id='A', doi='10.1000/test', title='Test',
                                             owner='OTHER', state='waiting', special=False)
        self.s = Scheduler(self.site, self.ledger, False)
        self.s.tick = Mock()
        self.addCleanup(self.s.close)

    def test_resume_same_directory_and_stop_after_three(self):
        roots = []
        def lookup(root, doi, *args):
            root = Path(root)
            if roots:
                self.assertEqual(root, roots[0])
                self.assertTrue((root/'chunk.part').exists())
            roots.append(root)
            (root/'chunk.part').write_bytes(b'part')
            return dict(status='download_incomplete', completed_parts=1, total_parts=2)
        args = SimpleNamespace(scheduler=self.s, ephemeral_papers=True, lookup_workers=1,
            allow_upload=False, lookup_seconds=25, own_user_id='ME')
        with patch('assist_bot.lookup_child', side_effect=lookup):
            for attempt in range(3):
                bot.process_candidates(self.site, self.ledger, [{'id':'A'}], time.monotonic()+10, args)
        self.assertEqual(self.ledger.state('A')[0], 'download_retry_exhausted')
        self.assertFalse(roots[0].exists())
        self.assertFalse(self.ledger.runnable('A', True, now=time.time()+99999))

    def test_cooldown_applies_to_saved_and_fresh(self):
        self.ledger.save('A', 'download_incomplete', {})
        updated = self.ledger.state('A')[1]
        self.assertFalse(self.ledger.runnable('A', True, updated+119))
        self.assertEqual(self.ledger.candidates([{'id':'A'}], True, 10, now=updated+119), [])
        self.assertTrue(self.ledger.runnable('A', True, updated+121))
        self.assertEqual(len(self.ledger.candidates([], True, 10, now=updated+121)), 1)

    def test_expiration_and_invalidation_release_only_owned_scratch(self):
        folder = tempfile.TemporaryDirectory(dir=self.tmp.name)
        self.s.clock = lambda: 0
        self.s.keep_partial('A', folder)
        self.s.clock = lambda: 1801
        self.s.prune_partials()
        self.assertFalse(Path(folder.name).exists())
        folder = tempfile.TemporaryDirectory(dir=self.tmp.name)
        self.s.keep_partial('A', folder)
        self.s.invalidate('A')
        self.assertFalse(Path(folder.name).exists())

    def test_cache_size_limit(self):
        folder = tempfile.TemporaryDirectory(dir=self.tmp.name)
        self.s.partial['A'] = (folder, self.s.clock()+100, 201*1024*1024)
        self.s.prune_partials()
        self.assertFalse(Path(folder.name).exists())

    def test_success_cleans_resumed_files(self):
        folder = tempfile.TemporaryDirectory(dir=self.tmp.name)
        self.s.keep_partial('A', folder)
        args = SimpleNamespace(scheduler=self.s, ephemeral_papers=True, lookup_workers=1,
            allow_upload=False, lookup_seconds=25, own_user_id='ME')
        with patch('assist_bot.lookup_child', return_value={'status':'ready'}):
            bot.process_candidates(self.site, self.ledger, [{'id':'A'}], time.monotonic()+10, args)
        self.assertFalse(Path(folder.name).exists())
