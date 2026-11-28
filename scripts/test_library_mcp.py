import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch
import library_mcp as mcp
from platform_runtime import private_file
from desktop_worker import DesktopWorker
from personal_download import DownloadError


class MCPTests(unittest.TestCase):
    def test_destination_contract_accepts_both_modes_and_legacy_collection(self):
        for args in (
                dict(dois=['10.1234/a'],collection='KEY'),
                dict(dois=['10.1234/a'],destination_mode='zotero',collection='KEY'),
                dict(dois=['10.1234/a'],destination_mode='local',destination='/chosen/folder')):
            mcp.validate_tool('submit_dois',args)
        tool=next(t for t in mcp.TOOLS if t['name']=='submit_dois')
        self.assertEqual(tool['inputSchema']['properties']['destination_mode']['enum'],['local','zotero'])

    def test_destination_contract_rejects_missing_or_mixed_targets_before_dispatch(self):
        base=dict(dois=['10.1234/a'])
        callback=Mock()
        for updates in ({}, {'destination':'/folder'},
                        {'destination_mode':'cloud','destination':'/folder'},
                        {'destination_mode':'local'},
                        {'destination_mode':'local','destination':''},
                        {'destination_mode':'local','destination':'/folder','collection':''},
                        {'destination_mode':'zotero'},
                        {'destination_mode':'zotero','collection':'   '},
                        {'collection':'KEY','destination':'/folder'},
                        {'destination_mode':'zotero','collection':'KEY','destination':'/folder'}):
            with self.subTest(updates=updates):
                reply=mcp.rpc(dict(jsonrpc='2.0',id=1,method='tools/call',
                                   params=dict(name='submit_dois',arguments=dict(base,**updates))),callback)
                self.assertTrue(reply['result']['isError'])
        callback.assert_not_called()

    def test_worker_preserves_selected_destination_and_rejects_invalid_local_folder(self):
        with tempfile.TemporaryDirectory() as tmp:
            w=DesktopWorker(tmp,emit=lambda _:None)
            w.mcp_request_settings=dict(enable_request=True,reward=10,point_cap=120,batch_cap=200,
                                        wait_minutes=5,fast=False,auto_reward=True)
            folder=Path(tmp)/'papers space \u6587\u732e'; folder.mkdir()
            args=dict(dois=['10.1234/a'],destination_mode='local',destination=str(folder),enable_request=False)
            actual=w.mcp_submission(args)
            self.assertEqual(actual['destination'],str(folder.resolve()))
            self.assertEqual(actual['destination_mode'],'local')
            self.assertNotIn('zotero_collection',actual)
            self.assertFalse(actual['enable_request'])
            self.assertEqual(actual['batch_cap'],200)
            for path in ('relative/folder',str(folder/'missing'),str(folder/'paper.pdf')):
                if path.endswith('paper.pdf'): Path(path).write_text('not a directory')
                with self.subTest(path=path), self.assertRaisesRegex(DownloadError,'invalid_download_directory'):
                    w.mcp_submission(dict(args,destination=path))
            with patch('desktop_worker.os.access',return_value=False):
                with self.assertRaisesRegex(DownloadError,'invalid_download_directory'):
                    w.mcp_submission(args)
            self.assertFalse((folder/'missing').exists())
            for updates in ({'point_cap':121},{'batch_cap':201},{'reward':11}):
                with self.assertRaisesRegex(DownloadError,'request_settings_exceeded'):
                    w.mcp_submission(dict(args,**updates))
            w.mcp_request_settings['enable_request']=False
            with self.assertRaisesRegex(DownloadError,'request_paid_disabled'):
                w.mcp_submission(dict(args,enable_request=True))

    def test_explicit_and_legacy_zotero_commands_are_identical(self):
        with tempfile.TemporaryDirectory() as tmp:
            w=DesktopWorker(tmp,emit=lambda _:None)
            w.mcp_request_settings=dict(enable_request=True,reward=10,point_cap=120,batch_cap=200,
                                        wait_minutes=5,fast=False,auto_reward=True)
            args=dict(dois=['10.1234/a'],collection='KEY')
            self.assertEqual(w.mcp_submission(args),w.mcp_submission(dict(args,destination_mode='zotero')))
            self.assertEqual(w.mcp_submission(args)['zotero_collection'],'KEY')
            self.assertNotIn('destination',w.mcp_submission(args))

    def test_status_reports_available_modes_without_claiming_extension_ready(self):
        import queue
        with tempfile.TemporaryDirectory() as tmp:
            w=DesktopWorker(tmp,emit=lambda _:None)
            w.invitation_check=Mock(return_value=True); w.mcp_enabled=True
            response=queue.Queue()
            w.controls.put(dict(action='mcp_call',command=dict(name='status',arguments={}),response=response))
            w.service_controls()
            actual=response.get()
            self.assertEqual(actual['supported_destinations'],['local','zotero'])
            self.assertTrue(actual['zotero_requires_extension'])
            self.assertNotIn('zotero_ready',actual)

    def test_list_tasks_reads_back_destination_and_actual_saved_path(self):
        import queue
        with tempfile.TemporaryDirectory() as tmp:
            w=DesktopWorker(tmp,emit=lambda _:None)
            w.invitation_check=Mock(return_value=True); w.mcp_enabled=True; w.owner='owner'
            row=dict(id='TASK',doi='10.1234/a',state='complete',mode='local',destination=tmp,
                     collection='',path=str(Path(tmp)/'verified.pdf'),private_receipt='not exposed')
            w.library_engine=Mock()
            presented={key:value for key,value in row.items() if key!='private_receipt'}
            w.library_engine.return_value.list_tasks.return_value=[presented]
            response=queue.Queue()
            w.controls.put(dict(action='mcp_call',command=dict(name='list_tasks',arguments={}),response=response))
            w.service_controls()
            actual=response.get()['tasks'][0]
            self.assertEqual(actual['mode'],'local')
            self.assertEqual(actual['destination'],tmp)
            self.assertEqual(actual['path'],row['path'])
            self.assertNotIn('private_receipt',actual)
            w.library_engine.return_value.list_tasks.assert_called_once_with('owner','all')

    def test_paper_hard_cap_applies_to_mcp_and_preserves_batch_cap(self):
        with tempfile.TemporaryDirectory() as tmp:
            w=DesktopWorker(tmp,emit=lambda _:None)
            w.mcp_request_settings=dict(enable_request=True,reward=10,point_cap=120,batch_cap=200,wait_minutes=5,fast=True,auto_reward=True)
            args=dict(dois=['10.1234/a'],collection='KEY')
            self.assertEqual(w.mcp_submission(args)['point_cap'],120)
            self.assertEqual(w.mcp_submission(args)['batch_cap'],200)
            with self.assertRaisesRegex(DownloadError,'request_settings_exceeded'):
                w.mcp_submission(dict(args,point_cap=121))
            w.mcp_request_settings['point_cap']=1000
            with self.assertRaisesRegex(DownloadError,'invalid_request_options'):
                w.mcp_submission(args)

    def test_followup_tools_validate_before_dispatch(self):
        callback=Mock()
        invalid=[('list_tasks',{'view':'unknown'}),('reconcile_tasks',{'observe_only':1}),
                 ('archive_tasks',{}),('restore_tasks',{'task_ids':[]}),
                 ('set_followup_paused',{'paused':'false'}),
                 ('set_followup_paused',{'paused':False,'budget':9999}),
                 ('archive_tasks',{'task_ids':['x']*31})]
        for name,args in invalid:
            with self.subTest(name=name,args=args):
                result=mcp.rpc(dict(jsonrpc='2.0',id=1,method='tools/call',
                                    params=dict(name=name,arguments=args)),callback)
                self.assertTrue(result['result']['isError'])
        callback.assert_not_called()

    def test_mcp_followup_controls_return_engine_results_and_owner(self):
        import queue
        with tempfile.TemporaryDirectory() as tmp:
            w=DesktopWorker(tmp,emit=lambda _:None)
            w.invitation_check=Mock(return_value=True); w.mcp_enabled=True; w.owner='owner'
            engine=Mock(); w.library_engine=Mock(return_value=engine)
            cases=[('cancel_task',{'task_id':'x'},'cancel',('x','owner')),
                   ('retry_task',{'task_id':'x'},'retry',('x','owner')),
                   ('reconcile_tasks',{'task_ids':['x'],'observe_only':True},'reconcile',(['x'],'owner',True)),
                   ('archive_tasks',{'task_ids':['x']},'archive',(['x'],'owner')),
                   ('restore_tasks',{'task_ids':['x']},'restore',(['x'],'owner')),
                   ('set_followup_paused',{'paused':False},'pause',('owner',False,None))]
            expected={'changed':[], 'skipped':[{'task_id':'x','reason':'task_not_found'}]}
            for name,args,method,positional in cases:
                with self.subTest(name=name):
                    getattr(engine,method).return_value=expected
                    response=queue.Queue()
                    w.controls.put(dict(action='mcp_call',command=dict(name=name,arguments=args),response=response))
                    w.service_controls()
                    self.assertEqual(response.get(),expected)
                    getattr(engine,method).assert_called_once_with(*positional)

    def test_mcp_history_read_does_not_change_ui_filter(self):
        import queue
        with tempfile.TemporaryDirectory() as tmp:
            w=DesktopWorker(tmp,emit=lambda _:None)
            w.invitation_check=Mock(return_value=True); w.mcp_enabled=True; w.owner='owner'
            engine=Mock(); engine.list_tasks.return_value=[]; w.library_engine=Mock(return_value=engine)
            response=queue.Queue()
            w.controls.put(dict(action='mcp_call',command=dict(name='list_tasks',arguments={'view':'history'}),response=response))
            w.service_controls()
            self.assertEqual(response.get(),{'tasks':[]})
            engine.list_tasks.assert_called_once_with('owner','history')
            engine.set_view.assert_not_called()

    def test_read_status_and_cached_tasks_do_not_wait_for_busy_owner(self):
        with tempfile.TemporaryDirectory() as tmp:
            w=DesktopWorker(tmp,emit=lambda _:None)
            w.mcp_enabled=True;w.owner='owner';w.site=object();w.busy.set()
            w.library=Mock()
            w.library.cached_summary.return_value={'current':1,'paused':True}
            w.library.cached_tasks.return_value=[{'id':'x','state':'review'}]
            status=w.mcp_call({'name':'status','arguments':{}})
            self.assertEqual(status['followup']['current'],1)
            tasks=w.mcp_call({'name':'list_tasks','arguments':{'view':'history'}})
            self.assertEqual(tasks,{'tasks':[{'id':'x','state':'review'}]})
            w.library.cached_tasks.assert_called_once_with('owner','history')
            self.assertTrue(w.controls.empty())
            w.library.store.rows.assert_not_called()
            self.assertEqual(w.mcp_call({'name':'list_tasks','arguments':{'view':'bad'}}),{'error':'invalid_arguments'})

    def test_gui_and_mcp_use_identical_followup_controls(self):
        with tempfile.TemporaryDirectory() as tmp:
            w=DesktopWorker(tmp,emit=lambda _:None)
            w.invitation_check=Mock(return_value=True); w.owner='owner'
            engine=Mock(); w.library_engine=Mock(return_value=engine)
            for action,args,method,positional in [
                    ('library_reconcile',{'task_ids':['x'],'observe_only':True},'reconcile',(['x'],'owner',True)),
                    ('library_archive',{'task_ids':['x']},'archive',(['x'],'owner')),
                    ('library_restore',{'task_ids':['x']},'restore',(['x'],'owner')),
                    ('library_pause',{'paused':True},'pause',('owner',True,None))]:
                with self.subTest(action=action):
                    w.controls.put(dict(action=action,**args)); w.service_controls()
                    getattr(engine,method).assert_called_once_with(*positional)

    def test_thirty_doi_limit_and_long_socket_payload(self):
        args=dict(dois=['10.1234/'+str(i)+'x'*450 for i in range(30)],collection='KEY')
        mcp.validate_tool('submit_dois',args)
        with self.assertRaises(ValueError):
            mcp.validate_tool('submit_dois',dict(args,dois=args['dois']+['10.1234/extra']))
        with tempfile.TemporaryDirectory(dir=None if os.name == 'nt' else '/tmp',prefix='wxq-') as tmp:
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
        self.assertEqual({tool['name'] for tool in tools},
                         {'status','list_tasks','list_collections','submit_dois','cancel_task',
                          'retry_task','reconcile_tasks','archive_tasks','restore_tasks','set_followup_paused'})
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
        with tempfile.TemporaryDirectory(dir=None if os.name == 'nt' else '/tmp',prefix='wxq-') as tmp:
            path=Path(tmp)/'c.sock'
            server=mcp.LocalServer(path,lambda c:dict(ok=c['name']))
            try:
                if os.name == 'nt':
                    self.assertTrue(private_file(server.path))
                else:
                    self.assertEqual(path.stat().st_mode & 0o777,0o600)
                self.assertEqual(mcp.call_app(path,'status',{}),dict(ok='status'))
                with self.assertRaises(BlockingIOError if os.name == 'nt' else ValueError):
                    mcp.LocalServer(path,lambda c:{})
            finally: server.close()
    def test_app_disabled_by_default(self):
        with tempfile.TemporaryDirectory() as tmp:
            w=DesktopWorker(tmp,emit=lambda _:None)
            self.assertEqual(w.mcp_call(dict(name='status'))['error'],'mcp_not_enabled')
    def test_shared_workbench_settings_enforced_in_app(self):
        with tempfile.TemporaryDirectory() as tmp:
            import queue
            w=DesktopWorker(tmp,emit=lambda _:None)
            w.mcp_enabled=True
            w.invitation_check=Mock(return_value=True)
            w.mcp_request_settings=dict(enable_request=True,reward=10,point_cap=30,batch_cap=40,wait_minutes=3,fast=True,auto_reward=True)
            w.submit_library=Mock(return_value=dict(task_ids=['one']))
            response=queue.Queue()
            args=dict(dois=['10.1234/a'],collection='KEY',enable_request=True,batch_cap=50)
            w.controls.put(dict(action='mcp_call',command=dict(name='submit_dois',arguments=args),response=response))
            w.service_controls()
            self.assertEqual(response.get()['error'],'request_settings_exceeded')
            w.submit_library.assert_not_called()
            args['batch_cap']=10
            w.controls.put(dict(action='mcp_call',command=dict(name='submit_dois',arguments=args),response=response))
            w.service_controls()
            self.assertEqual(response.get()['task_ids'],['one'])
            settings=w.submit_library.call_args.args[0]
            self.assertEqual(settings['point_cap'],30)
            self.assertEqual(settings['batch_cap'],10)
            self.assertEqual(settings['wait_minutes'],3)
            self.assertTrue(settings['fast'])
            self.assertTrue(settings['auto_reward'])
            self.assertEqual(w.mcp_request_settings['batch_cap'],40) # A per-batch cap, not duplicate AI accounting.

    def test_shared_policy_defaults_and_free_only_override(self):
        with tempfile.TemporaryDirectory() as tmp:
            w=DesktopWorker(tmp,emit=lambda _:None)
            w.mcp_request_settings=dict(enable_request=True,reward=10,point_cap=50,batch_cap=200,wait_minutes=5,fast=False,auto_reward=True)
            args=dict(dois=['10.1234/a'],collection='KEY')
            self.assertTrue(w.mcp_submission(args)['enable_request'])
            self.assertFalse(w.mcp_submission(dict(args,enable_request=False))['enable_request'])
            w.mcp_request_settings['enable_request']=False
            self.assertFalse(w.mcp_submission(args)['enable_request'])
            with self.assertRaisesRegex(DownloadError,'request_paid_disabled'):
                w.mcp_submission(dict(args,enable_request=True))
            for key,value in [('reward',11),('point_cap',51),('batch_cap',201)]:
                with self.assertRaisesRegex(DownloadError,'request_settings_exceeded'):
                    w.mcp_submission(dict(args,**{key:value}))

    def test_invalid_policy_edit_disables_connection_and_clears_stale_limits(self):
        with tempfile.TemporaryDirectory() as tmp:
            events=[]; w=DesktopWorker(tmp,emit=events.append)
            w.mcp_enabled=True; w.mcp_request_settings={'batch_cap':500}
            w.invitation_check=Mock(return_value=True)
            w.controls.put(dict(action='mcp_config',enabled=True,request_settings={}))
            w.service_controls()
            self.assertFalse(w.mcp_enabled)
            self.assertIsNone(w.mcp_request_settings)
            self.assertTrue(any(e['type']=='mcp_configured' and not e['enabled'] for e in events))

    def test_ui_policy_update_and_disable(self):
        with tempfile.TemporaryDirectory() as tmp:
            w=DesktopWorker(tmp,emit=lambda _:None); w.mcp_server=Mock()
            w.invitation_check=Mock(return_value=True)
            settings=dict(enable_request=True,reward=10,point_cap=50,batch_cap=200,wait_minutes=5,fast=False,auto_reward=True)
            w.controls.put(dict(action='mcp_config',enabled=True,request_settings=settings)); w.service_controls()
            self.assertTrue(w.mcp_enabled)
            self.assertEqual(w.mcp_request_settings,settings)
            settings=dict(settings,point_cap=20,batch_cap=40,auto_reward=False)
            w.controls.put(dict(action='mcp_config',enabled=True,request_settings=settings)); w.service_controls()
            self.assertEqual(w.mcp_request_settings,settings)
            w.controls.put(dict(action='mcp_config',enabled=False)); w.service_controls()
            self.assertFalse(w.mcp_enabled); self.assertIsNone(w.mcp_request_settings)
    def test_email_required_even_for_mcp(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ,{'SCANSCI_EMAIL':''}):
            w=DesktopWorker(tmp,emit=lambda _:None)
            with self.assertRaisesRegex(DownloadError,'contact_email_required'): w.submit_library({})


if __name__=='__main__': unittest.main()
