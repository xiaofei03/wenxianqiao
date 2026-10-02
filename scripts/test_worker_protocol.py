import errno
import json
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import Mock, patch
import assist_bot as bot
from desktop_worker import DesktopWorker
from worker_protocol import read_commands, diagnostic_event, LIMIT


class ProtocolTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.events = []
        self.worker = DesktopWorker(self.root,self.events.append)
        bot.STOP.clear()

    def tearDown(self):
        bot.STOP.clear()
        self.temp.cleanup()

    def test_read_error_is_explicit_nonzero_not_user_stop(self):
        self.worker.busy.set()
        read_commands(self.worker,Mock(side_effect=OSError(errno.EINVAL,'secret-token-url')))
        self.assertEqual(self.worker.exit_code,74)
        self.assertEqual(self.worker.stop_reason,'control_read_failed')
        self.assertTrue(self.worker.closing.is_set())
        raw = (self.root/'engine-lifecycle.jsonl').read_text()
        self.assertIn('OSError',raw)
        self.assertIn('22',raw)
        self.assertNotIn('secret-token',raw)

    def test_interrupted_read_recovers_without_stopping(self):
        read = Mock(side_effect=[InterruptedError(),b'{"action":"configure"}\n',
                                 b'{"action":"shutdown","source":"ui_close"}\n'])
        read_commands(self.worker,read)
        self.assertEqual(self.worker.exit_code,0)
        self.assertEqual(self.worker.stop_reason,'ui_close')
        self.assertEqual(self.worker.commands.get()['action'],'configure')

    def test_stop_does_not_close_then_start_can_queue_again(self):
        self.worker.busy.set()
        self.worker.accept(dict(action='stop',source='ui_stop'))
        self.assertFalse(self.worker.closing.is_set())
        self.assertTrue(bot.STOP.is_set())
        self.worker.busy.clear()
        self.worker.accept(dict(action='start',hours=.25))
        self.assertFalse(bot.STOP.is_set())
        self.assertIsNone(self.worker.stop_reason)

    def test_unicode_fragment_crlf_and_invalid_frame(self):
        received = []
        original = self.worker.accept
        def accept(command):
            received.append(command)
            if command.get('action')=='shutdown':original(command)
        self.worker.accept = accept
        line = json.dumps({'action':'configure','name':'中文'},ensure_ascii=False).encode()+b'\r\n'
        read = Mock(side_effect=[b'bad-json\n',line[:33],line[33:35],None,line[35:],
                                 b'{"action":"shutdown","source":"ui_close"}\n'])
        read_commands(self.worker,read)
        self.assertEqual(received[0]['name'],'中文')
        self.assertEqual(self.worker.exit_code,0)

    def test_eof_and_partial_frame_are_distinct(self):
        for chunks, reason in (([b''], 'control_eof'),([b'{',b''], 'control_truncated')):
            worker = DesktopWorker(self.root,lambda _:None)
            read_commands(worker,Mock(side_effect=chunks))
            self.assertEqual(worker.exit_code,74)
            self.assertEqual(worker.stop_reason,reason)

    def test_oversize_and_repeated_interruptions_are_bounded(self):
        read_commands(self.worker,Mock(return_value=b'x'*(LIMIT+1)))
        self.assertEqual(self.worker.stop_reason,'command_too_large')
        worker = DesktopWorker(self.root,lambda _:None)
        read = Mock(side_effect=InterruptedError())
        read_commands(worker,read)
        self.assertEqual(read.call_count,4)
        self.assertEqual(worker.exit_code,74)

    def test_stop_logs_survive_cleanup_and_cancel_is_not_deadline(self):
        self.worker.ledger = bot.Ledger(self.root/'ledger')
        self.worker.ledger.save('P1','run_deadline',{'artifact':{'reason':'stopped'}})
        self.worker.snapshot()
        self.assertEqual(self.events[-1]['jobs'][0]['state'],'stopped')
        self.worker.log({'stage':'evidence'})
        self.worker.cleanup_logs_if_safe()
        self.assertTrue(self.worker.log_path.exists())
        self.worker.close_account()

    def test_diagnostic_allowlist(self):
        diagnostic_event(self.root/'safe.jsonl','test',reason='safe_code',password='secret',
                         error_type='url?token=secret',errno=22)
        raw = (self.root/'safe.jsonl').read_text()
        self.assertNotIn('secret',raw)
        self.assertIn('safe_code',raw)

    def test_dead_output_pipe_cannot_prevent_safe_stop(self):
        self.worker.emit = Mock(side_effect=BrokenPipeError())
        self.worker.control_failed('control_eof')
        self.assertTrue(bot.STOP.is_set())
        self.assertTrue(self.worker.closing.is_set())
        self.assertEqual(self.worker.exit_code,74)

    def test_bye_follows_delayed_control_failure_diagnostics(self):
        reporting=threading.Event(); release=threading.Event()
        original=self.worker.lifecycle
        def delayed(*args,**kwargs):
            reporting.set()
            if not release.wait(3): raise AssertionError('test failed to release diagnostics')
            original(*args,**kwargs)
        previous=bot.log_event
        with patch.object(self.worker,'lifecycle',side_effect=delayed):
            reader=threading.Thread(target=self.worker.control_failed,args=('control_eof',))
            service=threading.Thread(target=self.worker.serve)
            try:
                reader.start(); self.assertTrue(reporting.wait(2))
                self.assertTrue(bot.STOP.is_set())
                service.start(); service.join(.1)
                self.assertTrue(service.is_alive())
                self.assertFalse(any(e['type']=='bye' for e in self.events))
            finally:
                release.set(); reader.join(3); service.join(3)
                bot.log_event=previous
        self.assertFalse(reader.is_alive()); self.assertFalse(service.is_alive())
        self.assertEqual(self.events[-1]['type'],'bye')
        self.assertEqual(self.events[-1]['reason'],'control_eof')
        self.assertEqual(self.events[-1]['exit_code'],74)
        self.assertTrue(any(e['type']=='error' for e in self.events[:-1]))


if __name__ == '__main__':
    unittest.main()
