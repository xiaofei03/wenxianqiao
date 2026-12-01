import hashlib
import json
import os
from pathlib import Path
import tempfile
import subprocess
import sys
import threading
import time
import unittest
from unittest.mock import patch

from assist_bot import (Halt, Ledger, detail_page, eligible, multipart, request_id,
                        safe_host, scan_page, upload, STOP, Site, lookup_child, reconcile, authenticate,
                        require_pdf_runtime, BrowserSite)


def detail_html(state='waiting', note='', owner='OTHER', doi='10.1000/test'):
    return f'''<span class="assist-badge assist-badge-{state}">求助中</span>
    <table class="stable"><tr><td>标题</td><td class="assist-title">
    <a title="复制标题" data-clipboard-text="Example Study">copy</a></td></tr>
    <tr><td>DOI</td><td><div class="assist-doi">{doi}<button data-clipboard-text="{doi}">copy</button></div></td></tr>
    <tr><td>求助人</td><td><a class="show-user-tips" data-id="{owner}">User</a></td></tr>
    {('<tr><td>备注</td><td>'+note+'</td></tr>') if note else ''}</table>
    <input class="assist-id-val" value="ABC123">
    <meta name="csrf-token" content="secret-token">
    <script>new ss.SimpleUpload(); var x="/assist/upload-request";</script>'''


class BotTests(unittest.TestCase):
    def test_bounty_is_scoped_to_current_requester_cell(self):
        html = detail_html(note='悬赏 99 积分') + '<aside>悬赏 777 积分</aside>'
        self.assertIsNone(detail_page(html, 'ABC123')['reward_points'])
        marker = 'User</a>'
        bounty = '悬赏 <span><i></i>35</span> 积分'
        self.assertEqual(detail_page(html.replace(marker,marker+bounty), 'ABC123')['reward_points'],35)
        self.assertIsNone(detail_page(html.replace(marker,marker+bounty+bounty), 'ABC123')['reward_points'])

    def test_round_bounty_counts_confirmed_unique_posts_from_original_round(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        ledger = Ledger(folder.name)
        self.addCleanup(ledger.db.close)
        ledger.help_round = 'new'
        for ident, state, group, reward in [('a','uploaded','new',30),('b','posting_uncertain','new',20),
                ('c','uploaded','old',99),('d','uploaded','new',None),('e','superseded_unconfirmed','new',80),('f','skip_answered','new',80)]:
            ledger.save(ident,state,dict(help_round=group,reward_points=reward))
        self.assertEqual(ledger.round_statistics(), (2,40,1))
        for _ in range(2):
            ledger.save('b','uploaded',dict(help_round='new',reward_points=20))
            self.assertEqual(ledger.round_statistics(), (3,60,1))
        ledger.help_round = 'following'
        self.assertEqual(ledger.round_statistics(), (0,0,0))

    def test_five_attempts_four_confirmed_and_late_bounty(self):
        with tempfile.TemporaryDirectory() as folder:
            ledger = Ledger(folder)
            try:
                ledger.help_round = 'example'
                for n in range(5):
                    record = dict(help_round='example', reward_points=10)
                    ledger.save(str(n), 'posting_uncertain', record)
                    ledger.save(str(n), 'uploaded' if n < 4 else 'superseded_unconfirmed', record)
                self.assertEqual(ledger.round_statistics(), (4, 40, 0))
                record['reward_points'] = None
                ledger.save('extra', 'uploaded', record)
                self.assertEqual(ledger.round_statistics(), (5, 50, 1))
                record['reward_points'] = 35
                ledger.save('extra', 'uploaded', record, observation=True)
                self.assertEqual(ledger.round_statistics(), (5, 75, 0))
            finally:
                ledger.db.close()

    def test_reconciliation_is_periodic_not_every_discovery_cycle(self):
        from assist_bot import reconcile_due
        next_at = 0.0
        with patch('assist_bot.reconcile', return_value=[]) as observe:
            for now in range(0, 451, 30):
                with patch('assist_bot.time.monotonic', return_value=now):
                    next_at = reconcile_due('site', 'ledger', 12, 'ME', next_at, 300)
        self.assertEqual(observe.call_count, 2)
        self.assertEqual(next_at, 600)
        observe.assert_called_with('site', 'ledger', 12, own_id='ME', uncertain_only=True, due_only=True)

    def test_reconciliation_interval_starts_after_slow_read_finishes(self):
        from assist_bot import reconcile_due
        with patch('assist_bot.reconcile', return_value=[{}]), \
             patch('assist_bot.time.monotonic', side_effect=[300, 340]):
            self.assertEqual(reconcile_due('site', 'ledger', 12, 'ME', 300, 300), 640)

    def test_reconciliation_errors_are_not_hidden_by_schedule(self):
        from assist_bot import reconcile_due
        with patch('assist_bot.reconcile', side_effect=Halt('browser_verification_required')), \
             patch('assist_bot.time.monotonic', return_value=300):
            with self.assertRaisesRegex(Halt, '^browser_verification_required$'):
                reconcile_due('site', 'ledger', 12, 'ME', 300, 300)

    def test_sigterm_read_stop_exits_cleanly_but_schema_error_does_not(self):
        import signal
        code = '''import os, signal, sys, threading
import assist_bot as bot
def work():
    signal.signal(signal.SIGTERM, lambda *_: bot.STOP.set())
    if os.name == 'nt':
        # Windows terminate() is forceful; desktop shutdown uses a control pipe.
        threading.Thread(target=lambda: (sys.stdin.readline(), bot.STOP.set()), daemon=True).start()
    print('ready', flush=True)
    bot.STOP.wait(5)
    if sys.argv[1] == 'schema':
        raise bot.Halt('schema_changed')
    bot.Site(interval=0).call('/assist/index')
bot.main = work
sys.exit(bot.cli())
'''
        for mode, expected in [('read', 0), ('schema', 2)]:
            child = subprocess.Popen([sys.executable, '-c', code, mode],
                                     cwd=Path(__file__).parent, stdout=subprocess.PIPE,
                                     stderr=subprocess.PIPE, stdin=subprocess.PIPE, text=True)
            try:
                self.assertEqual(child.stdout.readline().strip(), 'ready')
                if os.name == 'nt':
                    child.stdin.write('stop\n'); child.stdin.flush()
                else:
                    child.send_signal(signal.SIGTERM)
                _, err = child.communicate(timeout=5)
                self.assertEqual(child.returncode, expected)
                self.assertEqual(json.loads(err.splitlines()[-1])['status'],
                                 'stopped' if mode == 'read' else 'needs_review')
            finally:
                if child.poll() is None:
                    child.kill()
                child.communicate()

    def test_interrupted_detail_drains_worker_and_preserves_resume(self):
        from types import SimpleNamespace
        from unittest.mock import MagicMock
        from assist_bot import process_candidates, StopRequested, progress, TRACE
        worker_started = threading.Event()
        def detail(ident):
            if ident == 'SECOND':
                self.assertTrue(worker_started.wait(2))
                progress('site_request', route='/assist/detail', method='GET')
                STOP.set()
                raise StopRequested('stopped')
            return dict(id=ident, state='waiting', doi='10.1234/'+ident,
                        title=ident, owner='OTHER', special=False)
        def lookup(*_):
            worker_started.set()
            if not STOP.wait(2):
                raise AssertionError('worker not stopped')
            raise StopRequested('stopped')
        args = SimpleNamespace(lookup_workers=2, allow_upload=True, max_daily_uploads=1,
                               own_user_id='ME', lookup_seconds=2, upload_host=[])
        with tempfile.TemporaryDirectory() as root:
            ledger = Ledger(root)
            site = MagicMock()
            site.detail.side_effect = detail
            with patch('assist_bot.lookup_child', side_effect=lookup), patch('assist_bot.upload') as post:
                with self.assertRaises(StopRequested):
                    process_candidates(site, ledger, [{'id':'FIRST'}, {'id':'SECOND'}],
                                       time.monotonic()+10, args)
                post.assert_not_called()
            self.assertEqual(ledger.state('FIRST')[0], 'run_deadline')
            self.assertEqual(ledger.candidates([], True, 10), [{'id':'FIRST'}])
            self.assertEqual(ledger.attempted_today(), 0)
            self.assertEqual(TRACE, dict(stage='site_request', route='/assist/detail', method='GET'))
            ledger.db.close()

    def test_stop_during_post_remains_uncertain(self):
        self.run_upload('stop')

    def test_filters_only_follow_current_same_site_waiting_links(self):
        from assist_bot import scan_filtered
        from unittest.mock import MagicMock
        site = MagicMock()
        site.call.side_effect = [
            '<a href="/assist/index?status=waiting&publisher=frontiersin">10</a>'
            '<a href="https://evil.example/assist/index?status=waiting&publisher=plos">2</a>',
            '<h2 class="assist-list-title"><a href="/assist/detail?id=GOOD12">Study</a></h2>']
        self.assertEqual(scan_filtered(site, ['frontiersin','plos'])[0]['id'], 'GOOD12')
        self.assertEqual(site.call.call_count,2)

    def test_upload_attribution_needs_same_timeline_owner_and_filename(self):
        from assist_bot import upload_observation
        html = '<div class="timeline-body"><p class="timeline-user"><a data-id="ME">Me</a>上传了文件</p>待审核 a.pdf</div>'
        self.assertEqual(upload_observation(html,'ME','a.pdf')['acceptance'],'pending')
        for owner, name in [('OTHER','a.pdf'),('ME','b.pdf')]:
            self.assertEqual(upload_observation(html,owner,name)['upload_attribution'],'not_verified')

    def test_license_retry_does_not_reopen_any_upload(self):
        with tempfile.TemporaryDirectory() as root:
            ledger = Ledger(root)
            for ident,state in [('READ1','file_license_not_confirmed'),('WRITE1','posting_uncertain'),('WRITE2','uploaded')]:
                ledger.save(ident,state,{})
            self.assertEqual(ledger.candidates([],True,10,retry_file_license=True),[{'id':'READ1'}])
            ledger.db.close()

    def test_fast_ready_candidate_does_not_wait_for_slow_lookup(self):
        from types import SimpleNamespace
        from unittest.mock import MagicMock
        from assist_bot import process_candidates
        release = threading.Event()
        order = []
        with tempfile.TemporaryDirectory() as root:
            ledger = Ledger(root)
            site = MagicMock()
            site.detail.side_effect = lambda ident: dict(id=ident, state='waiting', doi='10.1234/'+ident,
                                                         title=ident, owner='OTHER', special=False)
            def lookup(root, doi, end, seconds):
                if doi.endswith('SLOW'):
                    if not release.wait(2): raise AssertionError('head-of-line blocking')
                return {'status': 'ready', 'doi': doi}
            def post(site, ledger, item, artifact, own, hosts):
                order.append(item['id'])
                ledger.save(item['id'], 'posting_uncertain', {})
                ledger.save(item['id'], 'uploaded', {})
                release.set()
            args = SimpleNamespace(lookup_workers=2, allow_upload=True, max_daily_uploads=1,
                                   own_user_id='ME', lookup_seconds=2, upload_host=[])
            with patch('assist_bot.lookup_child', side_effect=lookup), patch('assist_bot.upload', side_effect=post):
                process_candidates(site, ledger, [{'id':'SLOW'}, {'id':'FAST'}], time.monotonic()+10, args)
            self.assertEqual(order, ['FAST'])
            self.assertEqual(ledger.state('SLOW')[0], 'ready')
            ledger.db.close()

    def test_publisher_names_preserve_website_order_without_fixed_tiers(self):
        html = ''.join('<h2 class="assist-list-title"><a href="/assist/detail?id='+i+'">'+i+
                       '</a><img class="publisher-icon" title="'+p+'"></h2>'
                       for i, p in [('TEST11', 'Wiley'), ('TEST22', 'MDPI'), ('TEST33', 'Elsevier')])
        self.assertEqual([r['id'] for r in scan_page(html)], ['TEST11', 'TEST22', 'TEST33'])
        self.assertTrue(all('csrf' not in r for r in scan_page(html)))

    def test_read_timeout_retries_once_with_safe_context(self):
        from unittest.mock import MagicMock
        site = Site(interval=0)
        site._call_once = MagicMock(side_effect=[TimeoutError('secret-body'), 'ok'])
        with patch('assist_bot.progress') as event:
            self.assertEqual(site.call('/assist/detail?id=ABC123'), 'ok')
        self.assertEqual(site._call_once.call_count, 2)
        self.assertNotIn('secret-body', str(event.call_args_list))

    def test_read_context_loss_retries_once(self):
        from unittest.mock import MagicMock
        site = Site(interval=0)
        site._call_once = MagicMock(side_effect=[Halt('browser_context_lost'), 'ok'])
        self.assertEqual(site.call('/assist/detail?id=ABC123'), 'ok')
        self.assertEqual(site._call_once.call_count, 2)

    def test_read_context_loss_retry_is_bounded(self):
        from unittest.mock import MagicMock
        site = Site(interval=0)
        site._call_once = MagicMock(side_effect=Halt('browser_context_lost'))
        with self.assertRaisesRegex(Halt, '^browser_context_lost$'):
            site.call('/assist/detail?id=ABC123')
        self.assertEqual(site._call_once.call_count, 2)

    def test_context_retry_excludes_posts_and_other_halts(self):
        from unittest.mock import MagicMock
        for reason, fields in [('browser_context_lost', {'_csrf': 'private-token'}),
                               ('browser_response_schema_changed', None),
                               ('browser_verification_required', None),
                               ('browser_tab_missing_or_ambiguous', None)]:
            with self.subTest(reason=reason):
                site = Site(interval=0)
                site._call_once = MagicMock(side_effect=Halt(reason))
                with self.assertRaisesRegex(Halt, '^' + reason + '$'):
                    site.call('/assist/upload-request' if fields else '/assist/detail', fields)
                self.assertEqual(site._call_once.call_count, 1)

    def test_post_timeout_never_retries_or_prints_fields(self):
        from unittest.mock import MagicMock
        site = Site(interval=0)
        site._call_once = MagicMock(side_effect=TimeoutError('secret-body'))
        with patch('assist_bot.progress') as event:
            with self.assertRaisesRegex(Halt, '^site_timeout$'):
                site.call('/assist/upload-request?t=1', {'_csrf': 'private-token'})
        self.assertEqual(site._call_once.call_count, 1)
        self.assertNotIn('private-token', str(event.call_args_list))

    def test_prepare_browser_verifies_plain_worker_without_login(self):
        from types import SimpleNamespace
        url = 'https://www.ablesci.com/robots.txt#ablesci-helper-worker'
        doc = json.dumps(dict(ready='complete', url=url, type='text/plain', scripts=0))
        with patch('assist_bot.sys.platform', 'darwin'), \
             patch('assist_bot.subprocess.run', return_value=SimpleNamespace(returncode=0, stdout='77\n88\n')), \
             patch.object(BrowserSite, 'chrome', return_value=doc), \
             patch('assist_bot.STOP.wait', return_value=False):
            self.assertEqual(BrowserSite.prepare_worker(), dict(browser_tab_url=url,
                window_id='77', tab_id='88', verified_plain_document=True))

    def test_prepare_browser_rejects_challenge_redirect_or_script(self):
        from types import SimpleNamespace
        base = dict(ready='complete', url='https://www.ablesci.com/robots.txt#ablesci-helper-worker',
                    type='text/plain', scripts=0)
        for changed in ({'type': 'text/html'}, {'scripts': 1}, {'url': 'https://www.ablesci.com/site/login'}):
            with self.subTest(changed=changed), patch('assist_bot.sys.platform', 'darwin'), \
                 patch('assist_bot.subprocess.run', return_value=SimpleNamespace(returncode=0, stdout='77\n88\n')), \
                 patch.object(BrowserSite, 'chrome', return_value=json.dumps(dict(base, **changed))), \
                 patch('assist_bot.STOP.wait', return_value=False):
                with self.assertRaisesRegex(Halt, '^browser_worker_document_unverified$'):
                    BrowserSite.prepare_worker()

    def test_prepare_browser_separate_window_has_distinct_worker_identity(self):
        from types import SimpleNamespace
        url = 'https://www.ablesci.com/robots.txt#ablesci-helper-worker-window'
        doc = json.dumps(dict(ready='complete', url=url, type='text/plain', scripts=0))
        with patch('assist_bot.sys.platform', 'darwin'), \
             patch('assist_bot.subprocess.run', return_value=SimpleNamespace(returncode=0, stdout='91\n92\n')) as run, \
             patch.object(BrowserSite, 'chrome', return_value=doc), \
             patch('assist_bot.STOP.wait', return_value=False):
            result = BrowserSite.prepare_worker(separate_window=True)
        self.assertEqual(result['browser_tab_url'], url)
        self.assertEqual(result['window_id'], '91')
        self.assertEqual(run.call_args.args[0][-2:], [url, 'window'])

    def test_prepare_browser_stops_on_missing_or_ambiguous_tabs(self):
        from types import SimpleNamespace
        for output in ('missing', 'ambiguous', 'setup_failed'):
            with self.subTest(output=output), patch('assist_bot.sys.platform', 'darwin'), \
                 patch('assist_bot.subprocess.run', return_value=SimpleNamespace(returncode=0, stdout=output)), \
                 patch.object(BrowserSite, 'chrome') as call:
                with self.assertRaisesRegex(Halt, '^browser_worker_setup_failed$'):
                    BrowserSite.prepare_worker()
                call.assert_not_called()

    def test_prepare_browser_wait_is_bounded(self):
        from types import SimpleNamespace
        with patch('assist_bot.sys.platform', 'darwin'), \
             patch('assist_bot.subprocess.run', return_value=SimpleNamespace(returncode=0, stdout='77\n88\n')), \
             patch.object(BrowserSite, 'chrome', return_value='{"ready":"loading"}') as call, \
             patch('assist_bot.STOP.wait', return_value=False):
            with self.assertRaisesRegex(Halt, '^browser_worker_load_timeout$'):
                BrowserSite.prepare_worker()
            self.assertEqual(call.call_count, 20)

    def test_browser_route_allowlist(self):
        for path, fields in [('/site/logout', None), ('//evil.example/', None),
                             ('https://www.ablesci.com/my/home', None),
                             ('/assist/create', {}), ('/assist/detail?id=ABC123', {}),
                             ('/assist/upload-request', None)]:
            with self.assertRaises(Halt):
                BrowserSite.check_path(path, fields)
        BrowserSite.check_path('/my/home', None)
        BrowserSite.check_path('/assist/upload-request?t=1', {})

    def test_browser_session_needs_no_password_prompt(self):
        with patch('assist_bot.sys.platform', 'darwin'):
            site = BrowserSite()
        with patch.object(site, 'confirm_session') as confirm, patch('builtins.input') as prompt:
            authenticate(site, False)
        confirm.assert_called_once()
        prompt.assert_not_called()

    def test_account_identity_must_match_before_upload(self):
        from unittest.mock import MagicMock
        site = Site(interval=0)
        site.call = MagicMock(return_value='<a href="/user/home?id=OTHER">My public profile</a>')
        with self.assertRaisesRegex(Halt, 'account_id_not_confirmed'):
            site.confirm_account('ME')
        site.call.return_value = '<a href="/user/home?id=ME">My public profile</a>'
        site.confirm_account('ME')

    def test_browser_response_and_cleanup_without_navigation(self):
        from unittest.mock import MagicMock
        with patch('assist_bot.sys.platform', 'darwin'):
            site = BrowserSite(interval=0)
        site.chrome = MagicMock(side_effect=['started', json.dumps({'done': True, 'text': 'article HTML'}), 'cleared'])
        with patch('assist_bot.STOP.wait', return_value=False):
            self.assertEqual(site.call('/assist/detail?id=ABC123'), 'article HTML')
        scripts = [c.args[0] for c in site.chrome.call_args_list]
        self.assertIn('credentials:"same-origin"', scripts[0])
        self.assertIn('delete window[k]', scripts[-1])
        for script in scripts:
            for forbidden in ('document.cookie', '.click(', 'location.href=', 'window.open('):
                self.assertNotIn(forbidden, script)

    def test_browser_pins_tab_ids_and_redacts_command_errors(self):
        from types import SimpleNamespace
        with patch('assist_bot.sys.platform', 'darwin'):
            site = BrowserSite()
        with patch('assist_bot.subprocess.run', return_value=SimpleNamespace(returncode=0, stdout='77\n88\nstarted\n')) as run:
            self.assertEqual(site.chrome('test-js'), 'started')
            self.assertEqual(site.target, ('77', '88'))
            site.chrome('poll-js')
            self.assertEqual(run.call_args.args[0][-3:], ['77', '88', 'poll-js'])
        with patch('assist_bot.subprocess.run', return_value=SimpleNamespace(returncode=1, stdout='', stderr='secret-token')):
            with self.assertRaisesRegex(Halt, '^browser_automation_unavailable$'):
                site.chrome('poll-js')

    def test_browser_numeric_error_retained_without_echoed_credentials(self):
        from types import SimpleNamespace
        with patch('assist_bot.sys.platform', 'darwin'):
            site = BrowserSite()
        for stderr, expected in [
                ('execution error: private-csrf (-1743)\n', 'browser_automation_error_code_-1743'),
                ('execution error: private-csrf (-1728)\n', 'browser_automation_error_code_-1728'),
                ('private-csrf (-1728) secret suffix', 'browser_automation_unavailable')]:
            result = SimpleNamespace(returncode=1, stdout='', stderr=stderr)
            with patch('assist_bot.subprocess.run', return_value=result):
                with self.assertRaises(Halt) as error:
                    site.chrome('private-csrf')
                self.assertEqual(str(error.exception), expected)
                self.assertNotIn('private-csrf', str(error.exception))

    def test_browser_post_timeout_cleans_up_and_never_redispatches(self):
        from unittest.mock import MagicMock
        with patch('assist_bot.sys.platform', 'darwin'):
            site = BrowserSite(interval=0)
        site.chrome = MagicMock(side_effect=['started', json.dumps({'done': True, 'error': 'timeout'}), 'cleared'])
        with patch('assist_bot.STOP.wait', return_value=False), patch('assist_bot.progress'):
            with self.assertRaisesRegex(Halt, '^site_timeout$'):
                site.call('/assist/upload-request', {'_csrf': 'private-token'})
        self.assertEqual(site.chrome.call_count, 3)
        self.assertIn('delete window[k]', site.chrome.call_args.args[0])

    def test_missing_pdf_runtime_fails_before_login(self):
        with patch('assist_bot.importlib.import_module', side_effect=ImportError):
            with self.assertRaisesRegex(Halt, 'pdf_runtime_missing'):
                require_pdf_runtime()

    def test_pdf_runtime_version_range(self):
        from types import SimpleNamespace
        for version in ('6.9.0', '7.0.0', 'unknown'):
            with patch('assist_bot.importlib.import_module', return_value=SimpleNamespace(__version__=version)):
                with self.assertRaises(Halt):
                    require_pdf_runtime()
        with patch('assist_bot.importlib.import_module', return_value=SimpleNamespace(__version__='6.10.0')):
            self.assertEqual(require_pdf_runtime(), {'pypdf_version': '6.10.0'})

    def tearDown(self):
        STOP.clear()

    def test_queue_resumes_ready_items_not_on_first_page(self):
        with tempfile.TemporaryDirectory() as folder:
            ledger = Ledger(folder)
            ledger.save('ABC123', 'ready', {})
            ledger.save('POSTED', 'posting_uncertain', {})
            fresh = [{'id': 'FRESH1'}, {'id': 'ABC123'}, {'id': 'POSTED'}]
            self.assertEqual([r['id'] for r in ledger.candidates(fresh, True, 10)], ['ABC123', 'FRESH1'])
            self.assertEqual(ledger.candidates(fresh, False, 10), [{'id': 'FRESH1'}])
            self.assertEqual(ledger.candidates([], True, 10), [{'id': 'ABC123'}])
            ledger.db.close()

    def test_queue_retry_backoff_without_resetting_write_states(self):
        with tempfile.TemporaryDirectory() as folder:
            ledger = Ledger(folder)
            for ident, state in [('FAILED', 'lookup_failed'), ('TIMEOUT', 'lookup_timeout'),
                                 ('UPLOAD', 'uploaded'), ('UNCERT', 'posting_uncertain')]:
                ledger.save(ident, state, {})
            now = time.time()
            self.assertEqual(ledger.candidates([], True, 10, now), [])
            self.assertEqual({r['id'] for r in ledger.candidates([], True, 10, now, retry_failed=True)}, {'FAILED', 'TIMEOUT'})
            self.assertEqual({r['id'] for r in ledger.candidates([], True, 10, now + 21601)}, {'FAILED', 'TIMEOUT'})
            ledger.save('DEFER1', 'run_deadline', {})
            self.assertEqual(ledger.candidates([], True, 10, now), [{'id': 'DEFER1'}])
            ledger.db.close()

    def test_login_requires_positive_authenticated_page_evidence(self):
        from unittest.mock import MagicMock
        site = Site(interval=0)
        site.call = MagicMock(side_effect=['<meta name="csrf-token" content="token">', {'code': 0}, '<html>maintenance</html>'])
        with self.assertRaisesRegex(Halt, 'login_not_confirmed'):
            site.login('user', 'not-a-real-password')
        site.call = MagicMock(side_effect=['<meta name="csrf-token" content="token">', {'code': 0}, '<a href="/site/logout">退出</a>'])
        site.login('user', 'not-a-real-password')

    def test_login_prompt_cannot_fall_back_to_echoed_pipe(self):
        with patch('sys.stdin.isatty', return_value=False), patch.dict('os.environ', {'ABLESCI_PASSWORD': 'test-secret'}):
            with self.assertRaisesRegex(Halt, 'private_interactive_terminal'):
                authenticate(None, True)
            import os
            self.assertNotIn('ABLESCI_PASSWORD', os.environ)

    def test_real_lookup_child_terminated_on_stop(self):
        original_popen = subprocess.Popen
        children = []
        def spawn(*args, **kwargs):
            child = original_popen([sys.executable, '-c', 'import time; time.sleep(30)'], **kwargs)
            children.append(child)
            return child
        timer = threading.Timer(0.1, STOP.set)
        timer.start()
        try:
            with patch('assist_bot.subprocess.Popen', side_effect=spawn):
                with self.assertRaisesRegex(Halt, 'stopped'):
                    lookup_child(Path('/unused'), '10.1000/test', time.monotonic() + 10)
            self.assertTrue(children)
            self.assertIsNotNone(children[0].poll())
        finally:
            timer.join()
            for child in children:
                if child.poll() is None:
                    child.kill(); child.wait()

    def test_real_lookup_child_timeout_reaped(self):
        original_popen = subprocess.Popen
        children = []
        def spawn(*args, **kwargs):
            child = original_popen([sys.executable, '-c', 'import time; time.sleep(30)'], **kwargs)
            children.append(child)
            return child
        with patch('assist_bot.subprocess.Popen', side_effect=spawn):
            result = lookup_child(Path('/unused'), '10.1000/test', time.monotonic() + 0.2)
        self.assertEqual(result['status'], 'run_deadline')
        self.assertIsNotNone(children[0].poll())

    def test_reconcile_is_read_only_and_does_not_invent_acceptance(self):
        from unittest.mock import MagicMock
        with tempfile.TemporaryDirectory() as folder:
            ledger = Ledger(folder)
            ledger.save('ABC123', 'posting_uncertain', {'artifact': {'doi': '10.1000/test'},
                                                       'uploader_id': 'ME', 'filename': 'a.pdf'})
            site = MagicMock()
            site.detail.return_value = detail_page(detail_html(state='completed'), 'ABC123')
            observations = reconcile(site, ledger)
            self.assertEqual(ledger.state('ABC123')[0], 'posting_uncertain')
            self.assertEqual(observations[0]['acceptance'], 'not_verified')
            self.assertIsNone(observations[0]['points_earned'])
            self.assertTrue(observations[0]['doi_matches'])
            site.call.assert_not_called()
            ledger.db.close()

    def test_detail_identity_and_note(self):
        item = detail_page(detail_html(), 'ABC123')
        self.assertEqual(item['doi'], '10.1000/test')
        self.assertEqual(item['title'], 'Example Study')
        self.assertTrue(item['upload_form'])
        self.assertTrue(eligible(item, 'ME'))
        self.assertFalse(eligible(detail_page(detail_html(owner='ME'), 'ABC123'), 'ME'))
        self.assertFalse(eligible(detail_page(detail_html(note='Need supplement'), 'ABC123'), 'ME'))
        self.assertFalse(eligible(detail_page(detail_html(state='uploaded'), 'ABC123'), 'ME'))

    def test_wrong_id_and_ambiguous_doi(self):
        with self.assertRaises(Halt):
            detail_page(detail_html(), 'DIFFERENT')
        d = detail_page(detail_html().replace('data-clipboard-text="10.1000/test"', 'data-other="x"'), 'ABC123')
        self.assertFalse(eligible(d, 'ME'))

    def test_identical_repeated_request_doi_is_collapsed(self):
        doi = '10.1038/s41572-023-00487-6'
        for raw in (doi + 'doi:' + doi, doi + ' DOI: ' + doi.upper()):
            with self.subTest(raw=raw):
                item = detail_page(detail_html(doi=raw), 'ABC123')
                self.assertEqual(item['doi'], doi)
                self.assertTrue(item['doi_input_repaired'])

    def test_different_request_dois_are_not_guessed(self):
        item = detail_page(detail_html(doi='10.1000/test doi:10.1000/other'), 'ABC123')
        self.assertIsNone(item['doi'])
        self.assertFalse(eligible(item, 'ME'))

    def test_doi_colon_inside_opaque_suffix_is_preserved(self):
        item = detail_page(detail_html(doi='10.1000/example-doi:part'), 'ABC123')
        self.assertEqual(item['doi'], '10.1000/example-doi:part')
        self.assertFalse(item['doi_input_repaired'])

    def test_list_skips_pinned_and_uploaded(self):
        html = ''.join(f'<h2 class="assist-list-title"><a class="{cls}" href="/assist/detail?id={ident}">{ident}</a></h2>'
                       for cls, ident in [('', 'ABC123'), ('stick-assist', 'PIN123'), ('high-point-uploaded', 'DONE12'), ('', 'ABC123')])
        self.assertEqual(scan_page(html), [{'id': 'ABC123', 'title': 'ABC123', 'pdf_hint': False}])

    def test_external_id_rejected(self):
        for url in ('https://evil.test/assist/detail?id=ABC123', '//evil.test/assist/detail?id=ABC123',
                    '/assist/detail?id=ABC123&id=XYZ123', '/assist/detail?id=../../etc'):
            self.assertIsNone(request_id(url))

    def test_nonpublic_storage_host(self):
        with self.assertRaises(Halt):
            safe_host('http://bucket.example/', set())
        with self.assertRaises(Halt):
            safe_host('https://unknown.example/', {'allowed.example'})
        with patch('socket.getaddrinfo', return_value=[(None, None, None, None, ('127.0.0.1', 443))]):
            with self.assertRaises(Halt):
                safe_host('https://bucket.example/', set())

    def test_multipart_preserves_original_bytes(self):
        raw = b'%PDF-1.7\n\x00\xff\n'
        body, typ = multipart({'x:assist_id': 'ABC123'}, 'article-abcd.pdf', raw)
        self.assertIn(raw, body)
        self.assertIn(b'name="x:assist_id"', body)
        self.assertIn('boundary=', typ)

    def test_ledger_keeps_write_before_network_and_no_secrets(self):
        with tempfile.TemporaryDirectory() as folder:
            ledger = Ledger(folder)
            ledger.save('ABC123', 'posting_uncertain', {'csrf': 'secret', 'item': {'csrf': 'nested-secret'}, 'title': 'Study'})
            self.assertEqual(ledger.attempted_today(), 1)
            self.assertNotIn('secret', ledger.db.execute('SELECT data FROM jobs').fetchone()[0])
            ledger.save('ABC123', 'uploaded', {})
            self.assertEqual(ledger.attempted_today(), 1)
            ledger.db.close()

    def run_upload(self, code, changed=False):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        path = root / 'test.pdf'
        path.write_bytes(b'%PDF-' + b'x' * 2000)
        sha = hashlib.sha256(path.read_bytes()).hexdigest()
        artifact = dict(doi='10.1000/test', pdf=str(path), sha256='bad' if changed else sha,
                        metadata={'title': 'Example Study'}, license={'license_url': 'https://creativecommons.org/licenses/by/4.0/'})
        ledger = Ledger(root)
        self.addCleanup(ledger.db.close)
        ledger.help_round = 'fixture'
        item = detail_page(detail_html().replace('User</a>','User</a> 悬赏 45 积分'), 'ABC123')

        class FakeSite:
            called = 0
            def detail(self, ident):
                return item
            def call(self, path, fields):
                self.called += 1
                if ledger.state('ABC123')[0] != 'posting_uncertain':
                    raise AssertionError('network started without uncertainty checkpoint')
                if code == 'timeout':
                    raise TimeoutError()
                if code == 'stop':
                    from assist_bot import StopRequested
                    raise StopRequested('stopped')
                return {'code': code}
        site = FakeSite()
        with patch('paper_core.validate_pdf', return_value={'status': 'verified'}):
            if changed:
                with self.assertRaises(Halt):
                    upload(site, ledger, item, artifact, 'ME', set())
                self.assertEqual(site.called, 0)
                return
            if code == 10:
                upload(site, ledger, item, artifact, 'ME', set())
                self.assertEqual(ledger.state('ABC123')[0], 'uploaded')
            else:
                with self.assertRaises((Halt, TimeoutError)) as failure:
                    upload(site, ledger, item, artifact, 'ME', set())
                if code == 'stop':
                    from assist_bot import StopRequested
                    self.assertNotIsInstance(failure.exception, StopRequested)
                    self.assertEqual(str(failure.exception), 'upload_interrupted_needs_review')
                self.assertEqual(ledger.state('ABC123')[0], 'posting_uncertain')
            with self.assertRaises(Halt):
                upload(site, ledger, item, artifact, 'ME', set())
            self.assertEqual(site.called, 1)
            self.assertEqual(ledger.round_statistics(), ((1,45,0) if code == 10 else (0,0,0)))

    def test_md5_dedup_is_already_a_committing_write(self):
        self.run_upload(10)

    def test_captcha_stops_without_retry(self):
        self.run_upload(2)

    def test_timeout_is_not_reposted(self):
        self.run_upload('timeout')

    def test_changed_pdf_not_uploaded(self):
        self.run_upload(10, changed=True)

    def test_storage_handshake_does_not_forward_site_credentials(self):
        from unittest.mock import MagicMock
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            path = root / 'article.pdf'
            path.write_bytes(b'%PDF-' + b'x' * 2000)
            sha = hashlib.sha256(path.read_bytes()).hexdigest()
            artifact = dict(doi='10.1000/test', pdf=str(path), sha256=sha,
                            metadata={'title': 'Example Study'}, license={'license_url': 'cc'})
            item = detail_page(detail_html(), 'ABC123')
            site = MagicMock()
            site.detail.return_value = item
            site.call.return_value = {'code': 0, 'data': dict(host='https://storage.example/',
                dir='folder/', randFilename='file.pdf', policy='signed-policy', accessid='signed-access',
                callback='signed-callback', signature='signed-signature', filename='article.pdf',
                assist_id=123, user_id=456)}
            ledger = Ledger(root)
            response = MagicMock()
            response.__enter__.return_value.read.return_value = b'{"code":0}'
            opener = MagicMock()
            opener.open.return_value = response
            with patch('paper_core.validate_pdf', return_value={'status': 'verified'}), \
                 patch('assist_bot.safe_host', return_value='https://storage.example/'), \
                 patch('assist_bot.request.build_opener', return_value=opener):
                upload(site, ledger, item, artifact, 'ME', {'storage.example'})
            req = opener.open.call_args.args[0]
            self.assertNotIn(b'secret-token', req.data)
            self.assertFalse(req.has_header('Cookie'))
            self.assertFalse(req.has_header('Authorization'))
            self.assertIn(b'name="x:user_id"\r\n\r\n456', req.data)
            self.assertEqual(ledger.state('ABC123')[0], 'uploaded')
            self.assertNotIn('signed-policy', ledger.db.execute('SELECT data FROM jobs').fetchone()[0])
            self.assertNotIn('secret-token', ledger.db.execute('SELECT data FROM jobs').fetchone()[0])
            ledger.db.close()


if __name__ == '__main__':
    unittest.main()
