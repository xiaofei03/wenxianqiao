"""Offline MCP dispatch -> real task queue -> verified local file delivery.

Only synthetic PDFs and disposable directories are used. No live app, website,
credentials, Zotero installation, paid request, or GUI is involved.
"""
import hashlib
import json
import os
from pathlib import Path
import queue
import tempfile
import unittest
from unittest.mock import Mock, patch

from reportlab.pdfgen import canvas

from desktop_worker import DesktopWorker
import library_mcp as mcp
from library_tasks import LibraryTasks
from personal_download import DownloadError
from zotero_durable import DurableZotero


DOI = '10.1234/headless-destination-fixture'
META = dict(doi=DOI, title='Isolated Destination Study', authors=['Example'],
            licenses=[], metadata_source='fixture', resource_type='journal-article')


class DestinationIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.destination = self.root / '\u6587\u732e \u5168\u6587'
        self.destination.mkdir()
        self.clock = 1000.
        self.events = []
        self.worker = DesktopWorker(self.root/'app', emit=self.events.append)
        self.worker.mcp_enabled = True
        self.worker.invitation_check = Mock(return_value=True)
        self.worker.mcp_request_settings = dict(enable_request=True, reward=10,
            point_cap=50, batch_cap=200, wait_minutes=5, fast=False, auto_reward=False)
        # Real durable extension gate with a deliberately missing isolated token.
        self.bridge = DurableZotero(token_path=self.root/'absent-extension.token')
        self.bridge.probe = Mock(wraps=self.bridge.probe)
        self.lookup = Mock(side_effect=self.make_lookup_pdf)
        self.tasks = LibraryTasks(self.worker.root, self.worker.emit,
            clock=lambda:self.clock, bridge=self.bridge, lookup=self.lookup)
        self.worker.library = self.tasks
        self.addCleanup(self.tasks.close)
        self.source_hash = None
        self.addCleanup(patch.stopall)
        patch.dict(os.environ, {'SCANSCI_EMAIL':'fixture@example.test'}).start()
        self.network = patch('urllib.request.urlopen',
            side_effect=AssertionError('offline integration test attempted a network call')).start()

    def make_lookup_pdf(self, cache, doi, stopped):
        self.assertEqual(doi, DOI)
        path = Path(cache)/'fixture.pdf'
        writer = canvas.Canvas(str(path), invariant=1)
        writer.drawString(20,800, META['title']+' Example '+DOI)
        for _ in range(2):
            for y in range(40,750,20):
                writer.drawString(20,y,'Methods results discussion references evidence. '*3)
            writer.showPage()
        writer.save()
        self.source_hash = hashlib.sha256(path.read_bytes()).hexdigest()
        return dict(pdf=str(path), metadata=dict(META))

    def dispatch(self, arguments):
        def control(name, args):
            response = queue.Queue()
            self.worker.controls.put(dict(action='mcp_call',
                command=dict(name=name, arguments=args), response=response))
            self.worker.service_controls()
            return response.get_nowait()
        reply = mcp.rpc(dict(jsonrpc='2.0', id=1, method='tools/call',
            params=dict(name='submit_dois', arguments=arguments)), control)
        return json.loads(reply['result']['content'][0]['text'])

    def local_args(self, **updates):
        args = dict(dois=[DOI], destination_mode='local',
                    destination=str(self.destination), enable_request=False)
        return dict(args, **updates)

    def test_local_dispatch_delivers_verified_pdf_without_extension_or_overwrite(self):
        old = self.destination/'10.1234_headless-destination-fixture.pdf'
        old.write_bytes(b'existing user file must remain intact')
        before = old.read_bytes()
        result = self.dispatch(self.local_args())
        self.assertEqual(len(result['task_ids']), 1)
        self.tasks.tick()
        for future, _ in list(self.tasks.futures.values()):
            future.result(timeout=3)
        self.clock += 2
        self.tasks.tick()
        task = self.tasks.store.get(result['task_ids'][0])
        self.assertEqual(task['state'], 'complete')
        self.assertEqual(task['mode'], 'local')
        self.assertEqual(task['pages'], 2)
        delivered = Path(task['path'])
        self.assertEqual(delivered.parent, self.destination.resolve())
        self.assertNotEqual(delivered, old)
        self.assertEqual(old.read_bytes(), before)
        self.assertEqual(hashlib.sha256(delivered.read_bytes()).hexdigest(), self.source_hash)
        self.assertNotIn('item_key', task)
        self.assertFalse(task['paid'])
        self.assertEqual(task['reserved'], 0)
        self.bridge.probe.assert_not_called()
        self.lookup.assert_called_once()
        self.network.assert_not_called()

    def test_legacy_zotero_target_still_requires_extension_before_queue_creation(self):
        result = self.dispatch(dict(dois=[DOI], collection='TESTKEY1', enable_request=False))
        self.assertEqual(result['error'], 'zotero_extension_required')
        self.assertEqual(self.tasks.store.rows(), [])
        self.bridge.probe.assert_called_once_with('TESTKEY1')
        self.lookup.assert_not_called()
        self.network.assert_not_called()

    def test_invalid_or_unwritable_local_targets_create_no_tasks(self):
        wrong_file = self.root/'not-a-directory'
        wrong_file.write_bytes(b'user-owned file')
        for target in ('relative/path', str(self.root/'missing'), str(wrong_file), ''):
            with self.subTest(target=target):
                result = self.dispatch(self.local_args(destination=target))
                self.assertIn('error', result)
                self.assertEqual(self.tasks.store.rows(), [])
        access = os.access
        with patch('os.access', side_effect=lambda path, mode:
                   False if Path(path) == self.destination else access(path, mode)):
            result = self.dispatch(self.local_args())
        self.assertEqual(result['error'], 'invalid_download_directory')
        self.assertFalse((self.root/'missing').exists())
        self.assertEqual(wrong_file.read_bytes(), b'user-owned file')
        self.assertEqual(self.tasks.store.rows(), [])
        self.bridge.probe.assert_not_called()
        self.lookup.assert_not_called()
        self.network.assert_not_called()

    def test_existing_target_and_receipts_cannot_be_replaced_by_resubmission(self):
        self.worker.owner = 'fixture-owner'
        result = self.dispatch(self.local_args(enable_request=True))
        task = self.tasks.store.get(result['task_ids'][0])
        task.update(state='review', reserved=22, request_id='REQFIX1',
                    reason='request_post_uncertain')
        self.tasks.store.save(task)
        lower = self.dispatch(self.local_args(enable_request=True, point_cap=20, batch_cap=30))
        self.assertEqual(lower['task_ids'], result['task_ids'])
        self.assertEqual(self.tasks.store.get(task['id']), task)
        other = self.root/'another destination'
        other.mkdir()
        conflict = self.dispatch(self.local_args(destination=str(other), enable_request=True))
        self.assertEqual(conflict['error'], 'task_destination_conflict')
        self.assertEqual(self.tasks.store.rows(), [task])
        self.assertEqual(list(other.iterdir()), [])
        self.bridge.probe.assert_not_called()
        self.lookup.assert_not_called()
        self.network.assert_not_called()

    def test_existing_local_task_ignores_unused_legacy_zotero_selection(self):
        result = self.dispatch(self.local_args())
        task = self.tasks.store.get(result['task_ids'][0])
        task.update(collection='PREVIOUS_ZOTERO_SELECTION', state='review',
                    reserved=17, request_id='RECEIPT_TO_PRESERVE')
        self.tasks.store.save(task)
        reused = self.dispatch(self.local_args())
        self.assertEqual(reused['task_ids'], result['task_ids'])
        self.assertEqual(self.tasks.store.get(task['id']), task)
        other = self.root/'other local folder'
        other.mkdir()
        self.assertEqual(self.dispatch(self.local_args(destination=str(other)))['error'],
                         'task_destination_conflict')
        self.bridge.probe.assert_not_called()
        self.lookup.assert_not_called()
        self.network.assert_not_called()

    def test_gui_local_submission_does_not_persist_inactive_zotero_selection(self):
        command = self.worker.mcp_submission(self.local_args())
        command['zotero_collection'] = 'INACTIVE_GUI_SELECTION'
        ids = self.tasks.submit(command, self.worker.owner)
        self.assertEqual(self.tasks.store.get(ids[0])['collection'], '')
        self.bridge.probe.assert_not_called()
        self.lookup.assert_not_called()


if __name__ == '__main__':
    unittest.main()
