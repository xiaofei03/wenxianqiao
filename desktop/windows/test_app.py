"""Headless UI tests with synthetic task events, no app account or Zotero access."""
import os
os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import Mock
from PySide6.QtWidgets import QApplication
from PySide6.QtCore import QProcess
from app import Window, Records

QT = QApplication.instance() or QApplication([])


class UITests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.window = Window(Path(self.tmp.name),launch=False)
        self.window.send = Mock(return_value=True)
        self.window.show()
        QT.processEvents()

    def tearDown(self):
        self.window.close()
        QT.processEvents()
        self.tmp.cleanup()

    def test_defaults_and_budget_boundary(self):
        self.assertEqual(self.window.policy(),dict(reward=10,point_cap=120,batch_cap=500,
            wait_minutes=5,fast=True,auto_reward=True,enable_request=True))
        self.window.paper_cap.setValue(1000)
        self.assertEqual(self.window.paper_cap.value(),120)
        self.assertFalse(self.window.unverified.isChecked())
        self.assertTrue(self.window.ai.isChecked())

    def test_filter_is_read_only(self):
        self.window.filters.setCurrentIndex(1)
        self.assertEqual(self.window.send.call_args.args[0],dict(action='library_view',filter='missing_pdf',page=0))

    def test_explicit_zotero_selection(self):
        self.window.configured = True
        self.window.destination_mode.setCurrentIndex(1)
        self.window.handle_event(dict(type='zotero_targets',targets=[dict(key='ABCD1234',name='测试分类')],version='9'))
        self.assertIsNone(self.window.collections.currentData())
        self.window.send.reset_mock()
        self.window.submit()
        self.window.send.assert_not_called()
        self.window.collections.setCurrentIndex(0)
        self.window.dois.setPlainText('10.1234/test')
        self.window.submit()
        command = self.window.send.call_args.args[0]
        self.assertEqual(command['destination_mode'],'zotero')
        self.assertEqual(command['zotero_collection'],'ABCD1234')

    def test_scoped_logs_and_no_idle_repaint(self):
        self.window.handle_event(dict(type='log',scope='request',event=dict(stage='download',request_id='ONE')))
        self.assertEqual(len(self.window.logs[0]),0)
        self.assertEqual(len(self.window.logs[1]),1)
        self.window.navigate(1)
        self.window.request_log.show()
        self.window.render_logs()
        self.window.request_log.setPlainText = Mock()
        self.window.render_logs()
        self.window.request_log.setPlainText.assert_not_called()

    def test_points_contract(self):
        self.window.handle_event(dict(type='points',field='current',ok=True,value=1234))
        self.assertIn('1234',self.window.account.text())

    def test_snapshot_is_bounded_and_fast(self):
        rows = [dict(id=str(i),doi=f'10.1234/{i}',title='Synthetic paper '+str(i),category='waiting') for i in range(100)]
        start = time.perf_counter()
        for _ in range(100):
            self.window.handle_event(dict(type='library_tasks',tasks=rows,counts={},filtered_total=100))
        self.assertLess(time.perf_counter()-start,1)
        self.assertEqual(self.window.task_model.rowCount(),100)

    def test_private_session_never_appears_in_logs(self):
        self.window.handle_event(dict(type='saved_session',session=[dict(value='synthetic-session')]))
        self.assertNotIn('synthetic-session',str(self.window.logs))

    def test_sidebar_can_restore(self):
        self.window.toggle_sidebar()
        self.assertFalse(self.window.sidebar.isVisible())
        self.assertTrue(self.window.toolbar.isVisible())
        self.window.toggle_sidebar()
        self.assertTrue(self.window.sidebar.isVisible())


if __name__ == '__main__':
    unittest.main()
