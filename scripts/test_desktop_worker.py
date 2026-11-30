import contextlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import MagicMock, patch

import assist_bot as bot
from desktop_worker import DesktopWorker


class DesktopTests(unittest.TestCase):
    def test_mixed_input_submission_reports_rejected_rows_and_preserves_policy(self):
        with tempfile.TemporaryDirectory() as folder,patch.dict(os.environ,{'SCANSCI_EMAIL':'researcher@example.com'}):
            worker=DesktopWorker(folder,lambda _:None)
            worker.library=MagicMock();worker.library.submit.return_value=['TASK1']
            command=dict(dois='10.1234/a\nhttps://journal.example/article/123',
                         enable_request=False,destination_mode='local',destination=folder,
                         reward=10,point_cap=120,batch_cap=200,wait_minutes=5,fast=True)
            result=worker.submit_library(command)
            self.assertEqual(result,dict(task_ids=['TASK1'],rejected_inputs=[dict(number=2,reason='input_url_unsupported')]))
            submitted=worker.library.submit.call_args.args[0]
            self.assertEqual(submitted['dois'],['10.1234/a'])
            for key in ('reward','point_cap','batch_cap','wait_minutes','fast'):
                self.assertEqual(submitted[key],command[key])
            self.assertIsNone(worker.site)

    def test_all_unsupported_links_do_not_create_queue_or_website_posts(self):
        with tempfile.TemporaryDirectory() as folder,patch.dict(os.environ,{'SCANSCI_EMAIL':'researcher@example.com'}):
            worker=DesktopWorker(folder,lambda _:None)
            worker.library=MagicMock();worker.site=MagicMock()
            result=worker.submit_library(dict(dois='https://journal.example/article/123',enable_request=True))
            self.assertEqual(result['task_ids'],[])
            self.assertEqual(result['rejected_inputs'],[dict(number=1,reason='input_url_unsupported')])
            worker.library.submit.assert_not_called();worker.site.call.assert_not_called()

    def test_wrong_page_events_refresh_isolation_rows_immediately(self):
        with tempfile.TemporaryDirectory() as folder:
            worker=DesktopWorker(folder,lambda _:None)
            with patch.object(worker,'snapshot') as snapshot:
                worker.log({'stage':'detail_deferred'})
                worker.log({'stage':'detail_readback_deferred'})
                self.assertEqual(snapshot.call_count,2)

    def test_filter_displays_immediately_and_persists_on_owner_thread(self):
        with tempfile.TemporaryDirectory() as folder:
            worker=DesktopWorker(folder,lambda _:None)
            worker.library=MagicMock(); worker.library.cached_view.return_value=True
            worker.owner='ME'; worker.busy.set()
            worker.accept(dict(action='library_view',filter='waiting',page=0))
            worker.library.cached_view.assert_called_once_with('ME','waiting',0)
            worker.library.set_view.assert_not_called()
            self.assertFalse(worker.controls.empty())
            worker.service_controls()
            worker.library.set_view.assert_called_once_with('ME','waiting',0)

    def test_shutdown_signals_library_before_owner_thread_finishes(self):
        with tempfile.TemporaryDirectory() as folder:
            worker=DesktopWorker(folder,lambda _:None)
            worker.library=MagicMock(); worker.busy.set()
            worker.accept(dict(action='shutdown'))
            worker.library.request_close.assert_called_once()
            worker.library.close.assert_not_called()
            self.assertTrue(worker.closing.is_set())

    def setUp(self):
        bot.STOP.clear()

    def tearDown(self):
        bot.STOP.clear()

    def test_options_reject_nonfinite_boolean_cap_and_implicit_upload(self):
        for value in (float('nan'), float('inf'), 0, -1, 169, True, '1'):
            with self.assertRaises(bot.Halt):
                DesktopWorker.options({'hours': value})
        for value in (True, 0, 10001, '3', 3.5):
            with self.assertRaises(bot.Halt):
                DesktopWorker.options({'max_uploads': value})
        self.assertEqual(DesktopWorker.options({}), (1, 5, False))
        self.assertEqual(DesktopWorker.options({'hours':168,'max_uploads':10000}), (168,10000,False))
        with self.assertRaises(bot.Halt):
            DesktopWorker.options({'allow_upload': 'true'})

    def test_login_session_and_account_remain_private(self):
        events = []
        with tempfile.TemporaryDirectory() as folder:
            site = MagicMock()
            site.call.return_value = '<a href="/user/home?id=ME">Account</a>'
            worker = DesktopWorker(folder, events.append, lambda: site)
            command = dict(username='user', password='secret-password')
            worker.login(command)
            self.assertEqual(worker.owner, 'ME')
            site.login.assert_called_once_with('user', 'secret-password')
            self.assertNotIn('secret-password', json.dumps(events))
            self.assertNotIn('password', command)
            worker.close_account()

    def test_login_expiry_recovers_inside_same_run_without_resetting_budget(self):
        with tempfile.TemporaryDirectory() as folder:
            events=[]
            first, second=MagicMock(), MagicMock()
            for site in (first,second):
                site.call.return_value='<a href="/user/home?id=ME">Account</a>'
                site.last=0.0
            sites=iter((first,second))
            worker=DesktopWorker(folder,events.append,lambda:next(sites))
            worker.login(dict(username='user',password='private-password'))
            ledger=worker.ledger
            seen=[]
            def scan(*_):
                seen.append((worker.run_started,worker.run_initial_attempts,worker.ledger))
                if len(seen)==1:
                    raise bot.Halt('login_required')
                bot.STOP.set()
                return []
            with patch('assist_bot.scan_filtered',side_effect=scan):
                worker.run(dict(hours=0.01,max_uploads=2))
            self.assertEqual(len(seen),2)
            self.assertEqual(seen[0],seen[1])
            self.assertIs(worker.ledger,ledger)
            self.assertIs(worker.site,second)
            second.login.assert_called_once_with('user','private-password')
            self.assertFalse(worker.session_expired)
            self.assertTrue(any(e.get('event',{}).get('stage')=='login_recovery_succeeded' for e in events))
            self.assertNotIn('private-password',json.dumps(events))
            self.assertNotIn('private-password',worker.log_path.read_text())
            worker.close_account()

    def test_expiry_after_uncertain_post_never_reposts_or_resets_cap(self):
        with tempfile.TemporaryDirectory() as folder:
            first, second=MagicMock(), MagicMock()
            for site in (first,second):
                site.call.return_value='<a href="/user/home?id=ME">Account</a>'
                site.last=0.0
            sites=iter((first,second))
            worker=DesktopWorker(folder,lambda _:None,lambda:next(sites))
            worker.login(dict(username='user',password='private-password'))
            def interrupted(*_):
                worker.ledger.save('ID1','posting_uncertain',{})
                bot.STOP.set()  # child-drain signal, not a user stop
                raise bot.Halt('login_required')
            with patch('assist_bot.scan_filtered',return_value=[]), \
                 patch('assist_bot.process_candidates',side_effect=interrupted) as process:
                worker.run(dict(hours=0.01,max_uploads=1,allow_upload=True))
            process.assert_called_once()
            self.assertEqual(worker.attempts(),1)
            self.assertEqual(worker.ledger.state('ID1')[0],'posting_uncertain')
            second.login.assert_called_once()
            worker.close_account()

    def test_balance_poll_expiry_recovers_without_ending_the_run(self):
        with tempfile.TemporaryDirectory() as folder:
            first, second=MagicMock(), MagicMock()
            for site in (first,second):
                site.call.return_value='<a href="/user/home?id=ME">Account</a>'
                site.last=0.0
            sites=iter((first,second))
            worker=DesktopWorker(folder,lambda _:None,lambda:next(sites))
            worker.login(dict(username='user',password='private-password'))
            worker.invitation.active=True
            worker.busy.set()
            points=MagicMock()
            points.tick.side_effect=bot.Halt('login_required')
            worker.points=points
            def scan(*_):
                bot.STOP.set()
                return []
            with patch('assist_bot.scan_filtered',side_effect=scan):
                worker.run(dict(hours=0.01))
            self.assertIs(worker.site,second)
            self.assertFalse(worker.requested_stop.is_set())
            second.login.assert_called_once()
            worker.close_account()

    def test_relogin_never_bypasses_manual_stop_or_challenge(self):
        for stopped, failure in ((True,None),(False,'login_verification_required'),
                                 (False,'login_rate_limited')):
            with tempfile.TemporaryDirectory() as folder:
                worker=DesktopWorker(folder,lambda _:None)
                worker.site=MagicMock(last=0.0)
                worker.owner='ME'
                scheduler=MagicMock()
                candidate=MagicMock(last=0.0)
                if failure:
                    candidate.login.side_effect=bot.Halt(failure)
                worker.site_factory=lambda:candidate
                if stopped:
                    worker.accept({'action':'stop'})
                    with self.assertRaises(bot.StopRequested):
                        worker.recover_session(('user','secret'),scheduler,time.monotonic()+60,0)
                    candidate.login.assert_not_called()
                else:
                    with self.assertRaisesRegex(bot.Halt,failure):
                        worker.recover_session(('user','secret'),scheduler,time.monotonic()+60,0)
                    candidate.login.assert_called_once()

    def test_relogin_rejects_different_account_and_missing_credentials(self):
        with tempfile.TemporaryDirectory() as folder:
            worker=DesktopWorker(folder,lambda _:None)
            worker.site=MagicMock(last=0.0)
            worker.owner='ME'
            candidate=MagicMock(last=0.0)
            candidate.call.return_value='<a href="/user/home?id=OTHER">Other</a>'
            worker.site_factory=lambda:candidate
            scheduler=MagicMock()
            scheduler.site=worker.site
            with self.assertRaisesRegex(bot.Halt,'credentials_required'):
                worker.recover_session(None,scheduler,time.monotonic()+60,0)
            with self.assertRaisesRegex(bot.Halt,'account_mismatch'):
                worker.recover_session(('user','secret'),scheduler,time.monotonic()+60,0)
            self.assertIsNot(worker.site,candidate)
            self.assertIs(scheduler.site,worker.site)
            candidate.login.assert_called_once()
            with self.assertRaises(bot.StopRequested):
                worker.recover_session(('user','secret'),scheduler,time.monotonic()-1,0)
            candidate.login.assert_called_once()

    def test_library_filter_is_read_only_queued_control(self):
        with tempfile.TemporaryDirectory() as folder:
            worker=DesktopWorker(folder,lambda _:None)
            worker.owner='ME'
            library=MagicMock()
            with patch.object(worker,'library_engine',return_value=library):
                worker.accept(dict(action='library_view',filter='acceptance',page=1))
                library.set_view.assert_not_called()
                worker.service_controls()
                library.set_view.assert_called_once_with('ME','acceptance',1)
                library.tick.assert_not_called()
                library.submit.assert_not_called()
                library.retry.assert_not_called()
                library.cancel.assert_not_called()

    def test_second_instance_cannot_own_account(self):
        with tempfile.TemporaryDirectory() as folder:
            site = MagicMock()
            site.call.return_value = '<a href="/user/home?id=ME">Account</a>'
            a = DesktopWorker(folder, lambda _: None, lambda: site)
            b = DesktopWorker(folder, lambda _: None, lambda: site)
            a.login(dict(username='u', password='p'))
            try:
                with self.assertRaisesRegex(bot.Halt, 'another_runner'):
                    b.login(dict(username='u', password='p'))
            finally:
                a.close_account()
                b.close_account()

    def test_verified_login_wakes_queue_without_network_poll(self):
        with tempfile.TemporaryDirectory() as folder:
            site=MagicMock()
            site.call.return_value='<a href="/user/home?id=ME">Account</a>'
            worker=DesktopWorker(folder,lambda _:None,lambda:site)
            worker.library=MagicMock()
            worker.library_retry_at=time.monotonic()+600
            try:
                worker.login(dict(username='u',password='p'))
                worker.library.resume_after_login.assert_called_once_with('ME')
                worker.library.tick.assert_not_called()
                self.assertEqual(worker.library_retry_at,0)
            finally:
                worker.close_account()

    def test_failed_login_does_not_wake_queue(self):
        with tempfile.TemporaryDirectory() as folder:
            site=MagicMock()
            site.login.side_effect=bot.Halt('login_or_verification_required')
            worker=DesktopWorker(folder,lambda _:None,lambda:site)
            worker.library=MagicMock()
            with self.assertRaises(bot.Halt):
                worker.login(dict(username='u',password='p'))
            worker.library.resume_after_login.assert_not_called()

    def test_unknown_upload_is_quarantined_and_new_run_continues(self):
        with tempfile.TemporaryDirectory() as folder:
            worker = DesktopWorker(folder, lambda _: None)
            worker.site, worker.owner = MagicMock(), 'ME'
            worker.ledger = bot.Ledger(Path(folder) / 'account')
            worker.ledger.save('ID1', 'posting_uncertain', {})
            with patch('assist_bot.reconcile_due'), patch('assist_bot.scan_filtered',return_value=[]) as scan, \
                 patch('assist_bot.process_candidates',side_effect=lambda *a:bot.STOP.set()):
                worker.run(dict(allow_upload=True))
            scan.assert_called_once()
            self.assertEqual(worker.ledger.state('ID1')[0], 'upload_quarantined')
            self.assertEqual(worker.attempts(),1)
            self.assertEqual(worker.ledger.candidates([{'id':'ID1'}],True,6),[])
            bot.STOP.set()
            worker.run(dict(allow_upload=False))
            worker.close_account()

    def test_manual_readback_pending_still_allows_work(self):
        with tempfile.TemporaryDirectory() as folder:
            events=[]
            worker=DesktopWorker(folder, events.append)
            worker.site,worker.owner=MagicMock(),'ME'
            worker.ledger=bot.Ledger(Path(folder)/'account')
            worker.ledger.save('ID1','upload_quarantined',{})
            with patch('assist_bot.reconcile'):
                worker.check_pending()
            self.assertEqual(events[-1]['state'],'ready')
            self.assertEqual(events[-1]['reason'],'upload_checks_pending')
            worker.close_account()

    def test_protocol_busy_stop_and_no_secret_log(self):
        with tempfile.TemporaryDirectory() as folder:
            events = []
            worker = DesktopWorker(folder, events.append)
            worker.accept({'action':'start'})
            worker.accept({'action':'start'})
            self.assertEqual(worker.commands.qsize(), 1)
            self.assertEqual(events[-1]['reason'], 'worker_busy')
            worker.accept({'action':'stop'})
            self.assertTrue(bot.STOP.is_set())
            worker.log(dict(stage='safe', password='secret', cookie='session', fields={'csrf':'token'}))
            self.assertNotIn('secret', json.dumps(events))
            self.assertNotIn('token', Path(folder, 'desktop.log').read_text())

    def test_eof_shuts_down_real_worker_without_browser(self):
        with tempfile.TemporaryDirectory() as folder:
            run = subprocess.run([sys.executable, str(Path(__file__).with_name('desktop_worker.py')),
                                  '--data-dir', folder], input='', text=True, capture_output=True, timeout=8)
            self.assertEqual(run.returncode, 74, run.stderr)
            events = [json.loads(line) for line in run.stdout.splitlines()]
            hello = next(e for e in events if e['type'] == 'hello')
            self.assertFalse(hello['ai_required'])
            self.assertFalse(hello['browser_required'])
            self.assertEqual(events[-1]['type'], 'bye', events)

    def test_transient_read_retry_and_post_never_retry(self):
        for reason in ('site_http_502', 'site_http_503', 'site_http_504'):
            site = bot.Site(interval=0)
            site._call_once = MagicMock(side_effect=[bot.Halt(reason), 'ok'])
            with patch.object(bot.STOP, 'wait', return_value=False):
                self.assertEqual(site.call('/assist/index'), 'ok')
            self.assertEqual(site._call_once.call_count, 2)
            site._call_once = MagicMock(side_effect=bot.Halt(reason))
            with self.assertRaises(bot.Halt):
                site.call('/assist/upload-request', {'_csrf':'secret'})
            self.assertEqual(site._call_once.call_count, 1)

    def test_recovery_backoff_is_capped_and_unknown_write_never_restarted(self):
        for uncertain in (False, True):
            with tempfile.TemporaryDirectory() as folder:
                events=[]
                worker=DesktopWorker(folder, events.append)
                worker.site, worker.owner = MagicMock(), 'ME'
                worker.ledger = bot.Ledger(Path(folder)/'account')
                failures = 0
                def broken(*_):
                    nonlocal failures
                    failures += 1
                    if uncertain:
                        worker.ledger.save('ID1', 'posting_uncertain', {})
                    if not uncertain and failures == 7:
                        bot.STOP.set()
                        return []
                    bot.STOP.set()
                    raise bot.Halt('site_http_503')
                with patch('assist_bot.scan_filtered', side_effect=broken) as scan, \
                     patch.object(bot.STOP, 'wait', return_value=False):
                    if uncertain:
                        with self.assertRaisesRegex(bot.Halt, 'site_http_503'):
                            worker.run({'hours':1})
                    else:
                        worker.run({'hours':1})
                self.assertEqual(scan.call_count, 1 if uncertain else 7)
                if not uncertain:
                    delays=[e['event']['delay_seconds'] for e in events
                            if e.get('event',{}).get('stage')=='network_backoff']
                    self.assertEqual(delays,[15,30,60,120,120,120])
                worker.close_account()
                bot.STOP.clear()

    def test_lifetime_run_cap_holds_when_utc_day_resets(self):
        from types import SimpleNamespace
        with tempfile.TemporaryDirectory() as folder:
            ledger=bot.Ledger(folder)
            ledger.save('ID1','posting_uncertain',{})
            ledger.save('ID1','uploaded',{})
            with patch.object(ledger,'attempted_today',return_value=0):
                self.assertTrue(bot.upload_limit_reached(ledger, SimpleNamespace(max_daily_uploads=5,max_total_attempts=1)))
            ledger.db.close()

    def test_certificate_read_waits_for_verified_account_and_respects_original_limits(self):
        for outcome in ('recovered', 'deadline', 'stop', 'different_account', 'uncertain_write', 'post_tls'):
            with self.subTest(outcome=outcome), tempfile.TemporaryDirectory() as folder:
                bot.STOP.clear()
                self.addCleanup(bot.STOP.clear)
                events=[]
                worker=DesktopWorker(folder, events.append)
                worker.invitation_check=MagicMock(return_value=True)
                worker.site, worker.owner = MagicMock(), 'ME'
                worker.ledger=bot.Ledger(Path(folder)/'account')
                clock=[100.]
                def scan(history):
                    if outcome == 'uncertain_write':
                        worker.ledger.save('HELD','posting_uncertain',{})
                    error = bot.Halt if outcome == 'post_tls' else bot.ReadCertificateError
                    raise error('site_tls_certificate_error')
                def wait(seconds):
                    clock[0] += seconds
                    if outcome == 'stop':
                        worker.accept({'action':'stop', 'source':'ui_stop'})
                    return bot.STOP.is_set()
                probe=worker.site.confirm_account
                probe.side_effect = ([bot.ReadCertificateError('site_tls_certificate_error'), None]
                                     if outcome == 'recovered' else bot.ReadCertificateError('site_tls_certificate_error'))
                if outcome == 'different_account':
                    probe.side_effect = bot.Halt('logged_in_account_id_not_confirmed')
                def process(*args):
                    # The mock records one attempted write against the original ceiling.
                    self.assertEqual(outcome,'recovered')
                    self.assertEqual(probe.call_count,2)
                    worker.ledger.save('NEW','posting_uncertain',{})
                with patch('desktop_worker.time.monotonic',side_effect=lambda:clock[0]), \
                     patch.object(bot.STOP,'wait',side_effect=wait), \
                     patch('desktop_worker.Scheduler') as scheduler, \
                     patch('assist_bot.process_candidates',side_effect=process) as work:
                    scheduler.return_value.tick.side_effect = [bot.ReadCertificateError('site_tls_certificate_error'),None]
                    if outcome in ('uncertain_write','post_tls'):
                        scheduler.return_value.tick.side_effect = scan
                    command=dict(hours=1 if outcome!='deadline' else .05,max_uploads=1,allow_upload=True)
                    if outcome in ('different_account','uncertain_write','post_tls'):
                        expected_error = 'logged_in_account_id_not_confirmed' if outcome == 'different_account' else 'site_tls_certificate_error'
                        with self.assertRaisesRegex(bot.Halt,expected_error):
                            worker.dispatch(dict(action='start',**command))
                    else:
                        worker.dispatch(dict(action='start',**command))
                    states=[e for e in events if e.get('type')=='state']
                    if outcome in ('recovered','deadline','stop'):
                        self.assertIn('tls_waiting_for_verified_connection',[e['reason'] for e in states])
                        expected={'recovered':'upload_cap_reached','deadline':'duration_complete_waiting_for_tls','stop':'ui_stop'}
                        self.assertEqual(states[-1]['reason'],expected[outcome])
                    self.assertEqual(work.call_count,int(outcome=='recovered'))
                    if outcome in ('uncertain_write','post_tls','stop'):
                        probe.assert_not_called()
                    for call in probe.call_args_list:
                        self.assertEqual(call.args,('ME',))
                worker.close_account()

    def test_idle_authentication_retains_round_outcome_and_frozen_elapsed(self):
        with tempfile.TemporaryDirectory() as folder:
            events=[]
            candidate=MagicMock(last=0.0)
            candidate.call.return_value='<a href="/user/home?id=ME">Account</a>'
            worker=DesktopWorker(folder,events.append,lambda:candidate)
            worker.site,worker.owner=MagicMock(last=0.0),'ME'
            worker.ledger=bot.Ledger(Path(folder)/'account')
            worker.run_started=100
            with patch('desktop_worker.time.monotonic',return_value=200):
                worker.status('needs_review','site_tls_certificate_error')
            with patch('desktop_worker.time.monotonic',return_value=3800):
                worker.recover_session(('user','fixture'),None,float('inf'),0)
                worker.snapshot()
            ready=[e for e in events if e.get('state')=='ready'][-1]
            self.assertTrue(ready['logged_in'])
            self.assertEqual(ready['last_run'],dict(state='help_interrupted',reason='site_tls_certificate_error',elapsed_seconds=100))
            self.assertEqual(events[-1]['elapsed_seconds'],100)
            worker.close_account()
            worker.status('signed_out')
            self.assertIsNone(events[-1]['last_run'])

    def test_hourly_renewals_share_rolling_limit_with_idle_login(self):
        with tempfile.TemporaryDirectory() as folder:
            candidate=MagicMock(last=0.0)
            candidate.call.return_value='<a href="/user/home?id=ME">Account</a>'
            worker=DesktopWorker(folder,lambda _:None,lambda:candidate)
            worker.site,worker.owner=candidate,'ME'
            scheduler=MagicMock()
            attempted=0
            for hour in range(10):
                with patch('desktop_worker.time.monotonic',return_value=3600*hour):
                    attempted=worker.recover_session(('user','fixture'),scheduler,36000,attempted)
            self.assertEqual(attempted,10)
            with patch('desktop_worker.time.monotonic',return_value=32401):
                for _ in range(5):
                    worker.recover_session(('user','fixture'),None,float('inf'),0)
                with self.assertRaisesRegex(bot.Halt,'login_recovery_limit_reached'):
                    worker.recover_session(('user','fixture'),scheduler,36000,attempted)
            self.assertEqual(candidate.login.call_count,15)

    def test_manual_stop_never_cleared_by_network_recovery(self):
        with tempfile.TemporaryDirectory() as folder:
            worker=DesktopWorker(folder, lambda _:None)
            worker.site, worker.owner = MagicMock(), 'ME'
            worker.ledger=bot.Ledger(Path(folder)/'account')
            def broken(*_):
                worker.accept({'action':'stop'})
                raise bot.Halt('site_http_503')
            with patch('assist_bot.scan_filtered',side_effect=broken) as scan:
                with self.assertRaises(bot.Halt):
                    worker.run({})
            self.assertEqual(scan.call_count,1)
            self.assertTrue(bot.STOP.is_set())
            worker.close_account()

    def test_frozen_lookup_invokes_resolve_not_embedded_script(self):
        child=MagicMock()
        child.communicate.return_value=('{"status":"rights_not_verified"}', '')
        child.returncode=0
        with patch.object(sys,'frozen',True,create=True), patch('assist_bot.subprocess.Popen',return_value=child) as launch:
            bot.lookup_child(Path('/private/test'), '10.1234/example', time.monotonic()+10, 5)
        self.assertEqual(launch.call_args.args[0][1],'resolve')
        self.assertEqual(launch.call_args.kwargs['stdin'],subprocess.DEVNULL)

    def test_snapshot_titles_bounded_and_secrets_absent(self):
        with tempfile.TemporaryDirectory() as folder:
            events=[]
            worker=DesktopWorker(folder,events.append)
            worker.ledger=bot.Ledger(Path(folder)/'account')
            worker.ledger.save('ID1','ready',{'item':{'title':'x'*2000,'doi':'d'*2000,'csrf':'private'},'artifact':{'policy':'private'}})
            worker.snapshot()
            row=events[-1]['jobs'][0]
            self.assertEqual(len(row['title']),180)
            self.assertEqual(len(row['doi']),200)
            self.assertNotIn('private',json.dumps(events))
            worker.close_account()


if __name__ == '__main__':
    unittest.main()
