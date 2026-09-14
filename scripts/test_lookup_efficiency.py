"""Local acquisition/control tests; no real site or upload."""
import hashlib
import json
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import MagicMock,patch

import assist_bot as bot
from desktop_worker import DesktopWorker
from paper_core import cached_crossref


class LookupEfficiencyTests(unittest.TestCase):
    def setUp(self): bot.STOP.clear()
    def tearDown(self): bot.STOP.clear()

    def meta(self):
        return dict(doi='10.1234/test',metadata_source='Crossref',title='Test',licenses=[])

    def test_cache_hit_skips_query_and_expiration_fetches(self):
        with tempfile.TemporaryDirectory() as folder, patch('paper_core.crossref',return_value=self.meta()) as query:
            with patch('paper_core.time.time',return_value=100):
                self.assertFalse(cached_crossref(folder,'10.1234/test')[1])
            with patch('paper_core.time.time',return_value=150):
                self.assertTrue(cached_crossref(folder,'10.1234/test')[1])
            self.assertEqual(query.call_count,1)
            with patch('paper_core.time.time',return_value=86501):
                self.assertFalse(cached_crossref(folder,'10.1234/test')[1])
            self.assertEqual(query.call_count,2)

    def test_cache_wrong_doi_corrupt_or_future_never_trusted(self):
        with tempfile.TemporaryDirectory() as folder, patch('paper_core.crossref',return_value=self.meta()) as query:
            cached_crossref(folder,'10.1234/test')
            path=next((Path(folder)/'metadata-cache').glob('*.json'))
            for contents in ('{bad', json.dumps(dict(at=time.time(),metadata={**self.meta(),'doi':'10.1234/other'})),
                             json.dumps(dict(at=time.time()+1000,metadata=self.meta()))):
                path.write_text(contents)
                self.assertFalse(cached_crossref(folder,'10.1234/test')[1])
            self.assertEqual(query.call_count,4)

    def test_failed_metadata_not_cached_or_classified_as_no_permission(self):
        with tempfile.TemporaryDirectory() as folder, patch('paper_core.crossref',side_effect=TimeoutError('private-url')), \
             patch('paper_core.fallback_metadata',side_effect=TimeoutError('private-url')):
            result=bot.resolve(folder,'10.1234/test',25)
            self.assertEqual(result['status'],'metadata_lookup_failed')
            self.assertEqual(result['reason'],'TimeoutError')
            self.assertNotIn('private-url',json.dumps(result))
            self.assertFalse(list(Path(folder).rglob('*.json')))

    def test_missing_license_has_no_download_and_keeps_reason(self):
        with tempfile.TemporaryDirectory() as folder, patch('paper_core.crossref',return_value=self.meta()), \
             patch('free_sources.FreeSources') as engine:
            result=bot.resolve(folder,'10.1234/test',25)
            self.assertEqual(result['status'],'license_metadata_missing')
            self.assertEqual(result['reason'],'crossref_has_no_license_records')
            engine.assert_not_called()

    def test_backlog_uses_short_wait_but_empty_queue_uses_normal_wait(self):
        for fresh,expected in (([{'id':f'NEW{i}'} for i in range(7)],3),([],30)):
            with tempfile.TemporaryDirectory() as folder:
                worker=DesktopWorker(folder,lambda _:None)
                worker.site,worker.owner=MagicMock(),'ME'
                worker.ledger=bot.Ledger(Path(folder)/'account')
                with patch('assist_bot.scan_filtered',return_value=fresh), patch('assist_bot.process_candidates'), \
                     patch.object(bot.STOP,'wait',side_effect=lambda *_:bot.STOP.set()) as wait:
                    worker.run(dict(hours=1))
                self.assertEqual(wait.call_args.args[0],expected)
                self.assertEqual(worker.attempts(),0)
                worker.close_account(); bot.STOP.clear()

    def test_acquisition_proof_is_reused_only_when_hash_matches(self):
        # Full synthetic PDF containing sufficient DOI/title/author/CC evidence.
        from reportlab.pdfgen import canvas
        from paper_core import validate_pdf
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/'fixture.pdf'
            c=canvas.Canvas(str(path))
            for _ in range(2):
                t=c.beginText(40,750)
                for text in ['Test','10.1234/test','Smith','https://creativecommons.org/licenses/by/4.0/']+['Research evidence '*12]*20:
                    t.textLine(text)
                c.drawText(t); c.showPage()
            c.save()
            meta={**self.meta(),'authors':['Smith'],'licenses':[{'URL':'https://creativecommons.org/licenses/by/4.0/',
                'content-version':'vor','start':{'date-parts':[[2020,1,1]]}}]}
            check=validate_pdf(path,meta)
            self.assertEqual(check['status'],'verified')
            for changed in (False,True):
                proof={**check,'sha256':'mismatch'} if changed else check
                with patch('paper_core.cached_crossref',return_value=(meta,True)), \
                     patch('free_sources.FreeSources') as engine, patch('paper_core.validate_pdf',wraps=validate_pdf) as validate:
                    engine.return_value.acquire.return_value=dict(status='verified',pdf=str(path),validation=proof)
                    self.assertEqual(bot.resolve(folder,'10.1234/test',25)['status'],'ready')
                    self.assertEqual(validate.call_count,1 if changed else 0)
