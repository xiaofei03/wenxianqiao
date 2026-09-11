import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch
import library_mcp as mcp
from desktop_worker import DesktopWorker
from personal_download import DownloadError


class MCPTests(unittest.TestCase):
    def test_thirty_doi_limit_and_long_socket_payload(self):
        args=dict(dois=['10.1234/'+str(i)+'x'*450 for i in range(30)],collection='KEY')
        mcp.validate_tool('submit_dois',args)
        with self.assertRaises(ValueError):
            mcp.validate_tool('submit_dois',dict(args,dois=args['dois']+['10.1234/extra']))
        with tempfile.TemporaryDirectory(dir='/tmp',prefix='wxq-') as tmp:
            path=Path(tmp)/'c.sock'
            server=mcp.LocalServer(path,lambda c:dict(count=len(c['arguments']['dois'])))
            try:
                self.assertEqual(mcp.call_app(path,'submit_dois',args),dict(count=30))
            finally:
                server.close()

    def test_initialize_and_tool_annotations(self):
        r=mcp.rpc(dict(jsonrpc='2.0',id=1,method='initialize',params=dict(protocolVersion='2025-06-18')),None)
        self.assertEqual(r['result']['protocolVersion'],'2025-06-18')
        tools=mcp.rpc(dict(jsonrpc='2.0',id=2,method='tools/list'),None)['result']['tools']
        self.assertEqual(len(tools),5)
        self.assertFalse(next(t for t in tools if t['name']=='submit_dois')['annotations']['readOnlyHint'])
    def test_notifications_no_response(self):
        self.assertIsNone(mcp.rpc(dict(jsonrpc='2.0',method='notifications/initialized'),None))
    def test_unknown_tool_and_extra_arguments_never_dispatch(self):
        callback=Mock()
        for name,args in [('execute_python',{}),('submit_dois',dict(dois=['10.1234/a'],collection='KEY',command='x')),('status',dict(password='secret'))]:
            reply=mcp.rpc(dict(jsonrpc='2.0',id=1,method='tools/call',params=dict(name=name,arguments=args)),callback)
            self.assertTrue(reply['result']['isError'])
        callback.assert_not_called()
    def test_socket_roundtrip_and_permissions(self):
        # Unix socket paths must fit macOS sockaddr_un. Isolated temp only.
        with tempfile.TemporaryDirectory(dir='/tmp',prefix='wxq-') as tmp:
            path=Path(tmp)/'c.sock'
            server=mcp.LocalServer(path,lambda c:dict(ok=c['name']))
            try:
                self.assertEqual(path.stat().st_mode & 0o777,0o600)
                self.assertEqual(mcp.call_app(path,'status',{}),dict(ok='status'))
                with self.assertRaises(ValueError): mcp.LocalServer(path,lambda c:{})
            finally: server.close()
    def test_app_disabled_by_default(self):
        with tempfile.TemporaryDirectory() as tmp:
            w=DesktopWorker(tmp,emit=lambda _:None)
            self.assertEqual(w.mcp_call(dict(name='status'))['error'],'mcp_not_enabled')
    def test_ai_budget_enforced_in_app_not_model(self):
        with tempfile.TemporaryDirectory() as tmp:
            import queue
            w=DesktopWorker(tmp,emit=lambda _:None)
            w.mcp_enabled=True; w.mcp_remaining=20
            w.submit_library=Mock(return_value=dict(task_ids=['one']))
            response=queue.Queue()
            args=dict(dois=['10.1234/a'],collection='KEY',enable_request=True,batch_cap=50)
            w.controls.put(dict(action='mcp_call',command=dict(name='submit_dois',arguments=args),response=response))
            w.service_controls()
            self.assertEqual(response.get()['error'],'mcp_budget_exceeded')
            w.submit_library.assert_not_called()
            args['batch_cap']=10
            w.controls.put(dict(action='mcp_call',command=dict(name='submit_dois',arguments=args),response=response))
            w.service_controls()
            self.assertEqual(response.get()['task_ids'],['one'])
            self.assertEqual(w.mcp_remaining,10)
    def test_email_required_even_for_mcp(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ,{'SCANSCI_EMAIL':''}):
            w=DesktopWorker(tmp,emit=lambda _:None)
            with self.assertRaisesRegex(DownloadError,'contact_email_required'): w.submit_library({})


if __name__=='__main__': unittest.main()
