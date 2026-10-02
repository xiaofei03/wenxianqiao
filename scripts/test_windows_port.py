import json
import os
from pathlib import Path
import socket
import tempfile
import unittest
from unittest.mock import Mock, patch
import platform_runtime as runtime
import windows_control
from library_mcp import validate_tool
from desktop_worker import DesktopWorker


class WindowsPortTests(unittest.TestCase):
    def test_windows_probe_does_not_change_mac_idle_contract(self):
        with tempfile.TemporaryDirectory() as folder:
            events=[]
            worker=DesktopWorker(folder,emit=events.append)
            worker.accept({'action':'zotero_probe'})
            self.assertTrue(worker.busy.is_set())
            self.assertEqual(worker.commands.get_nowait()['action'],'zotero_probe')
            worker.busy.clear()
            worker.accept({'action':'library_zotero_probe'})
            self.assertFalse(worker.busy.is_set())
            with patch('desktop_worker.zotero_bridge.Client') as client:
                client.return_value.probe.return_value={'version':'9','targets':[]}
                worker.service_controls()
            self.assertEqual(events[-1]['type'],'zotero_targets')

    def test_zotero_windows_file_url_and_unc_rejection(self):
        self.assertEqual(runtime.decode_file_url('file:///D:/%E8%AE%BA%E6%96%87/test%20one.pdf',windows=True),
                         'D:\\论文\\test one.pdf')
        self.assertEqual(runtime.decode_file_url('file:///Users/test/a%2520b.pdf',windows=False),'/Users/test/a%20b.pdf')
        for value in ('file://server/share/a.pdf','https://example.org/a.pdf','file:////server/share/a.pdf'):
            with self.assertRaises(ValueError):
                runtime.decode_file_url(value,windows=True)

    def test_kernel_lock_and_release(self):
        with tempfile.TemporaryDirectory() as folder:
            first = (Path(folder)/'lock').open('a')
            second = (Path(folder)/'lock').open('a')
            try:
                runtime.lock_file(first)
                with self.assertRaises(BlockingIOError):
                    runtime.lock_file(second)
                first.close()
                runtime.lock_file(second)
            finally:
                first.close()
                second.close()

    def test_private_json_atomic_unicode(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)/'中文配置.json'
            runtime.save_private_json(path,{'title':'文献桥'})
            self.assertEqual(runtime.load_private_json(path),{'title':'文献桥'})
            self.assertEqual(len(list(Path(folder).iterdir())),1)

    def test_no_plaintext_crypto_fallback(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)/'credentials'
            # Failure injection applies on either OS; no plaintext fallback.
            with patch.object(runtime,'seal',side_effect=RuntimeError('crypto_unavailable')), self.assertRaises(RuntimeError):
                runtime.save_private_json(path,{'password':'test'},encrypted=True)
            self.assertFalse(path.exists())

    def test_native_credential_storage_contract(self):
        if os.name != 'nt':
            with self.assertRaises(RuntimeError): runtime.seal(b'fixture')
            return
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/'credentials'
            runtime.save_private_json(path,{'password':'fixture-secret'},encrypted=True)
            self.assertNotIn(b'fixture-secret',path.read_bytes())
            self.assertTrue(runtime.private_file(path))
            self.assertEqual(runtime.load_private_json(path,encrypted=True),{'password':'fixture-secret'})

    def test_authenticated_transport_schema_and_duplicate_server(self):
        # Transport can be exercised on macOS using an explicitly fake encryption
        # codec. This is NOT a DPAPI test; Windows smoke performs real encryption.
        with tempfile.TemporaryDirectory() as folder, patch.object(runtime,'seal',side_effect=lambda b:b'FAKE'+b), patch.object(runtime,'unseal',side_effect=lambda b:b[4:]):
            path = Path(folder)/'control'
            callback = Mock(return_value={'ok':True})
            server = windows_control.WindowsServer(path,callback,validate_tool)
            try:
                with self.assertRaises(BlockingIOError):
                    windows_control.WindowsServer(path,callback,validate_tool)
                info = runtime.load_private_json(server.path,encrypted=True)
                self.assertEqual(server.server.server_address[0],'127.0.0.1')
                for body in [dict(token='wrong',name='status',arguments={}),
                             dict(token=info['token'],name='execute_python',arguments={})]:
                    with socket.create_connection(server.server.server_address,timeout=3) as client:
                        client.sendall(json.dumps(body).encode()+b'\n')
                        self.assertEqual(client.recv(100),b'')
                callback.assert_not_called()
                self.assertEqual(windows_control.call(path,'status',{}),{'ok':True})
                self.assertEqual(callback.call_count,1)
            finally:
                server.close()
            self.assertFalse(server.path.exists())


if __name__ == '__main__':
    unittest.main()
