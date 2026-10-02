import hashlib
import json
import os
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import Mock, patch

from reportlab.pdfgen import canvas
import personal_download as pd
from desktop_worker import DesktopWorker


class PersonalDownloadTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.cache = self.root/'private'
        self.cache.mkdir()
        self.destination = self.root/'论文 下载'
        self.destination.mkdir()
        self.stop = threading.Event()
        self.meta = dict(doi='10.1234/example', title='Example Study', authors=['Smith'], licenses=[])
        self.source = self.cache/'source.pdf'
        c = canvas.Canvas(str(self.source))
        c.drawString(20, 800, 'Example Study Smith 10.1234/example')
        for _ in range(2):
            for y in range(40, 750, 20):
                c.drawString(20, y, 'Results methods discussion reference evidence. '*2)
            c.showPage()
        c.save()
        self.resolver = Mock(return_value=dict(pdf=str(self.source), metadata=self.meta, source='publisher'))

    def tearDown(self):
        self.temp.cleanup()

    def run_download(self, doi='https://doi.org/10.1234/example'):
        return pd.download(self.cache, doi, str(self.destination), self.stop, resolver=self.resolver)

    def test_valid_pdf_no_sharing_license_saves_to_chinese_directory(self):
        result = self.run_download()
        self.assertEqual(result['validation'], 'verified')
        self.assertEqual(result['pages'], 2)
        self.assertEqual(Path(result['path']).parent, self.destination.resolve())
        self.assertEqual(Path(result['path']).read_bytes(), self.source.read_bytes())
        self.assertEqual(len(list(self.destination.iterdir())), 1)

    def test_existing_identical_file_is_reused(self):
        a = self.run_download()
        b = self.run_download()
        self.assertTrue(b['reused'])
        self.assertEqual(a['path'], b['path'])
        self.assertEqual(len(list(self.destination.iterdir())), 1)

    def test_different_existing_file_is_never_overwritten(self):
        existing = self.destination/'10.1234_example.pdf'
        existing.write_bytes(b'USER FILE')
        result = self.run_download()
        self.assertEqual(Path(result['path']).name, '10.1234_example (1).pdf')
        self.assertEqual(existing.read_bytes(), b'USER FILE')

    def test_atomic_rename_refuses_existing_destination(self):
        existing = self.destination/'already.pdf'
        existing.write_bytes(b'USER FILE')
        with self.assertRaises(FileExistsError):
            pd.rename_exclusive(self.source, existing)
        self.assertEqual(existing.read_bytes(), b'USER FILE')
        self.assertTrue(self.source.exists())

    def test_symlink_not_followed_or_replaced(self):
        link = self.destination/'10.1234_example.pdf'
        link.symlink_to(self.source)
        result = self.run_download()
        self.assertTrue(link.is_symlink())
        self.assertNotEqual(result['path'], str(link))

    def test_bad_doi_does_not_query(self):
        for value in ('', 'not-doi', None, '10.1234/has space'):
            with self.assertRaisesRegex(pd.DownloadError, 'invalid_doi'):
                self.run_download(value)
        self.resolver.assert_not_called()

    def test_bad_directory_does_not_query(self):
        for value in ('', 'relative', str(self.root/'missing'), str(self.source)):
            with self.assertRaisesRegex(pd.DownloadError, 'invalid_download_directory'):
                pd.download(self.cache, self.meta['doi'], value, self.stop, resolver=self.resolver)
        self.resolver.assert_not_called()

    def test_stop_before_lookup_or_after_lookup_writes_no_file(self):
        self.stop.set()
        with self.assertRaisesRegex(pd.DownloadError, 'download_cancelled'):
            self.run_download()
        self.resolver.assert_not_called()
        self.stop.clear()
        result = self.resolver.return_value
        self.resolver.side_effect = lambda *a: (self.stop.set(), result)[1]
        with self.assertRaisesRegex(pd.DownloadError, 'download_cancelled'):
            self.run_download()
        self.assertEqual(list(self.destination.iterdir()), [])

    def test_wrong_doi_or_outside_cache_rejected(self):
        self.meta['doi'] = '10.1234/another'
        with self.assertRaisesRegex(pd.DownloadError, 'identity_failed'):
            self.run_download()
        self.meta['doi'] = '10.1234/example'
        self.resolver.return_value['pdf'] = str(self.root/'outside.pdf')
        with self.assertRaisesRegex(pd.DownloadError, 'identity_failed'):
            self.run_download()

    def test_error_page_is_not_saved(self):
        self.source.write_bytes(b'<html>login page</html>'*100)
        with self.assertRaisesRegex(pd.DownloadError, 'identity_failed'):
            self.run_download()
        self.assertEqual(list(self.destination.iterdir()), [])

    def test_worker_does_not_require_login_or_touch_ledger(self):
        events = []
        site = Mock(side_effect=AssertionError('must not create AbleSci session'))
        worker = DesktopWorker(self.root/'engine', events.append, site_factory=site)
        worker.invitation_check = Mock(return_value=True)
        result = dict(path=str(self.source), title='test', pages=2)
        with patch('personal_download.download', return_value=result) as download:
            worker.dispatch(dict(action='personal_download', doi=self.meta['doi'], destination=str(self.destination)))
        download.assert_called_once()
        site.assert_not_called()
        self.assertIsNone(worker.ledger)
        self.assertEqual(events[-1]['type'], 'personal_result')
        self.assertEqual(worker.state, 'download_complete')

    def test_resolve_never_uses_sharing_license_gate(self):
        with patch('personal_download.cached_crossref', return_value=(self.meta, False)), \
             patch('personal_download.FreeSources') as sources:
            sources.return_value.acquire.return_value = dict(status='verified', pdf=str(self.source))
            result = pd.resolve(self.cache, self.meta['doi'])
        self.assertEqual(result['metadata']['licenses'], [])

    def test_child_reaped_on_cancellation_and_timeout(self):
        for cancelled, expected in ((True, 'download_cancelled'), (False, 'lookup_timeout')):
            child = Mock()
            child.poll.return_value = None
            if cancelled:
                self.stop.set()
            else:
                self.stop.clear()
            with patch('personal_download.subprocess.Popen', return_value=child), \
                 self.assertRaisesRegex(pd.DownloadError, expected):
                pd.lookup(self.cache, self.meta['doi'], self.stop, seconds=0)
            if cancelled:
                child.terminate.assert_not_called()  # Already stopped: do not launch work.
            else:
                child.terminate.assert_called_once()
                child.wait.assert_called_once()

    def test_metadata_child_is_cancelled_while_running(self):
        child=Mock(); child.poll.return_value=None
        stop=Mock(); stop.is_set.return_value=False; stop.wait.return_value=True
        with patch('personal_download.subprocess.Popen',return_value=child) as spawn, \
             self.assertRaisesRegex(pd.DownloadError,'download_cancelled'):
            pd.metadata_lookup(self.cache,self.meta['doi'],stop)
        self.assertIn('metadata-resolve',spawn.call_args.args[0])
        child.terminate.assert_called_once()
        child.wait.assert_called_once()

    def test_save_permission_failure_retains_no_success_result(self):
        with patch('personal_download.rename_exclusive', side_effect=PermissionError(13, 'Denied')), \
             self.assertRaisesRegex(pd.DownloadError, 'save_failed_partial_retained'):
            self.run_download()
        self.assertEqual(list(self.destination.glob('*.pdf')), [])
        self.assertEqual(len(list(self.destination.glob('.*.partial'))), 1)
