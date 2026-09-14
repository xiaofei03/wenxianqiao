import hashlib
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from reportlab.pdfgen import canvas
from assist_bot import resolve
from paper_core import validate_pdf


class UnverifiedSharingTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / 'paper.pdf'
        self.meta = dict(doi='10.1234/test', title='Testing Document Identity',
                         authors=['Smith'], licenses=[], metadata_source='Crossref')
        c = canvas.Canvas(str(self.path))
        for _ in range(2):
            c.drawString(20, 800, 'Testing Document Identity Smith 10.1234/test')
            for y in range(40, 750, 20):
                c.drawString(20, y, 'Methods results references research evidence. ' * 3)
            c.showPage()
        c.save()

    def lookup(self, mode, bad=False):
        check = validate_pdf(self.path, self.meta)
        if bad:
            check = dict(status='needs_review')
        with patch('paper_core.cached_crossref', return_value=(self.meta, False)), \
             patch('rights.supplemental_license', return_value=None) as supplemental, \
             patch('free_sources.FreeSources') as engine, \
             patch('paper_core.validate_pdf', return_value=check):
            engine.return_value.acquire.return_value = dict(status='verified', pdf=str(self.path), validation=check)
            result = resolve(self.temp.name, self.meta['doi'], unverified_sharing=mode)
            return result, engine.called, supplemental.called

    def test_strict_default_still_rejects_missing_license(self):
        result, acquired, _ = self.lookup(False)
        self.assertEqual(result['status'], 'license_metadata_missing')
        self.assertFalse(acquired)

    def test_explicit_mode_finds_pdf_without_fabricating_permission(self):
        result, acquired, supplemental = self.lookup(True)
        self.assertEqual(result['status'], 'ready')
        self.assertTrue(acquired)
        self.assertFalse(supplemental)
        self.assertIsNone(result['license'])
        self.assertIsNone(result['file_license'])
        self.assertEqual(result['license_status'], 'not_checked')
        self.assertEqual(result['sharing_policy'], 'user_requested_unverified')

    def test_pdf_verification_remains_required(self):
        result, _, _ = self.lookup(True, bad=True)
        self.assertEqual(result['status'], 'identity_or_size_needs_review')

    def test_conditional_license_is_skipped_only_in_opt_in_mode(self):
        self.meta['licenses'] = [{'URL':'https://creativecommons.org/licenses/by-nc/4.0/',
                                 'content-version':'vor','start':{'date-parts':[[2020,1,1]]}}]
        self.assertEqual(self.lookup(False)[0]['status'], 'license_conditional')
        result=self.lookup(True)[0]
        self.assertEqual(result['status'], 'ready')
        self.assertEqual(result['license_status'], 'not_checked')

    def test_metadata_failure_is_not_success(self):
        with patch('paper_core.cached_crossref', side_effect=TimeoutError):
            result = resolve(self.temp.name, self.meta['doi'], unverified_sharing=True)
        self.assertEqual(result['status'], 'metadata_lookup_failed')
