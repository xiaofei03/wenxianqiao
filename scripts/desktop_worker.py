#!/usr/bin/env python3
"""Private stdin/stdout JSON protocol for the native app. No listener or AI service.

The single engine thread owns session + SQLite. Input thread only requests stop
or queues commands; authentication secrets live in memory and never enter logs.
"""
from __future__ import annotations

import json
import math
import os
from pathlib import Path
import queue
import re
import select
import signal
import sys
import threading
import time
import http.cookiejar
from types import SimpleNamespace
from urllib.parse import urlsplit, urljoin, parse_qs

import assist_bot as bot
import personal_download
import request_download
import zotero_bridge
import library_tasks
import library_mcp
from worker_protocol import read_commands, diagnostic_event
from product_contract import RELEASE
from app_presentation import format_log, reason_label
from platform_runtime import lock_file, protect_path, installer_guard
from help_scheduler import Scheduler
from checkin import DailyCheckin
from account_points import AccountPoints
from tls_runtime import configure_tls, tls_diagnostics
from invitation_client import InvitationClient, InvitationError

PROTOCOL = 1
LOGIN_EXPIRED = frozenset(('login_required', 'browser_login_required'))
LOGIN_NETWORK_ERRORS = frozenset(('site_http_502', 'site_http_503', 'site_http_504',
                                  'site_timeout', 'site_transport_error'))


class DesktopWorker:
    def __init__(self, root, emit=None, site_factory=bot.Site):
        self.root = Path(root).expanduser().resolve()
        self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
        if os.name == 'nt':
            protect_path(self.root)
        self.output_lock = threading.Lock()
        self.emit_callback = emit
        self.site_factory = site_factory
        self.site = None
        self.owner = None
        self.ledger = None
        self.lock_file = None
        self.busy = threading.Event()
        self.closing = threading.Event()
        self.control_failure_done = threading.Event()
        self.control_failure_done.set()
        self.stop_reason = None
        self.exit_code = 0
        self.requested_stop = threading.Event()
        self.commands = queue.Queue(maxsize=1)
        self.state = 'signed_out'
        self.run_started = None
        self.run_outcome = None
        self.run_initial_attempts = None
        self.log_path = self.root / 'desktop.log'
        self.auto_checkin = False  # GUI sends the visible default explicitly.
        self.checkin = None
        self.checkin_immediate = threading.Event()
        self.points = AccountPoints()
        self.session_expired = False
        # Credentials never enter the ledger/log. Kept only for this process's
        # authenticated session so an explicitly authorized run can reconnect.
        self.login_credentials = None
        self.remember_login = False
        self.recent_login_attempts = []
        self.idle_retry_at = None
        self.idle_retry_failures = 0
        self.account_change_pending = threading.Event()
        self.pending_request = queue.Queue(maxsize=1)
        self.request_stop = threading.Event()
        self.request_scope = False
        self.request_pending = threading.Event()
        self.library = None
        self.controls = queue.Queue(maxsize=32)
        self.mcp_server = None
        self.mcp_enabled = False
        self.mcp_request_settings = None
        self.library_retry_at = 0
        self.upload_reconcile_next = 0
        self.title_lock = threading.Lock()
        self.title_next = 0
        self.title_thread = None
        self.title_cache = {}
        # The two macOS workers share this record through an explicit private
        # directory. No invitation or administrator secret enters diagnostic logs.
        self.invitation = InvitationClient(os.environ.get('WENXIANQIAO_LICENSE_DIR') or self.root)
        self.invitation_lock = threading.RLock()

    def invitation_check(self, force=False):
        with self.invitation_lock:
            return self.invitation.check(force=force)

    def invitation_status(self, force=False):
        active = self.invitation_check(force=force)
        self.emit('invitation_status', active=active, reason='' if active else self.invitation.last_error)
        return active

    def invitation_watch(self):
        while not self.closing.wait(30):
            if not self.invitation.active or time.monotonic() < self.invitation.next_check:
                continue
            if self.invitation_status(force=True):
                continue
            # Brief service outages should not immediately terminate a long run.
            # Retry only transport failures; explicit denial remains terminal.
            for delay in (5, 15, 30):
                reason = self.invitation.last_error
                self.log(dict(stage='invitation_check_failed', reason=reason))
                if reason not in ('invitation_network_unavailable', 'invitation_service_error'):
                    break
                if self.closing.wait(delay) or self.requested_stop.is_set():
                    return
                if self.invitation_status(force=True):
                    self.log(dict(stage='invitation_check_recovered'))
                    break
            if self.invitation.active:
                continue
            if self.closing.is_set() or self.requested_stop.is_set():
                return
            self.stop_reason = self.invitation.last_error
            self.log(dict(stage='invitation_check_stopped', reason=self.stop_reason))
            self.request_stop.set()
            self.requested_stop.set()
            bot.STOP.set()
            self.mcp_enabled = False
            self.emit('error', reason=self.invitation.last_error)

    def library_engine(self):
        if self.library is None:
            self.library = library_tasks.LibraryTasks(self.root, self.emit)
        return self.library

    def connection_status(self):
        return dict(logged_in=bool(self.site), account=self.owner,
                    can_reauthenticate=bool(self.owner and self.login_credentials),
                    request_settings=self.mcp_request_settings, budget_scope='per_submission_batch',
                    supported_destinations=['local','zotero'], zotero_requires_extension=True)

    def mcp_call(self, command):
        if not self.mcp_enabled or self.closing.is_set():
            return dict(error='mcp_not_enabled')
        # Read-side status must not queue behind a slow filesystem or website
        # checkpoint. Cached rows are account-scoped immutable presentation data;
        # mutations still run on the owner thread with the original checks.
        name=command.get('name')
        if name in ('status','list_tasks'):
            args=command.get('arguments',{})
            try:
                library_mcp.validate_tool(name,args)
            except ValueError as exc:
                return dict(error=str(exc))
            account=self.owner or 'local'
            if name=='status':
                result = self.connection_status()
                summary=self.library.cached_summary(account) if self.library is not None else None
                if summary is not None:result['followup']=summary
                return result
            rows=self.library.cached_tasks(account,args.get('view','all')) if self.library is not None else None
            if rows is not None:return dict(tasks=rows[-1000:])
        response = queue.Queue(maxsize=1)
        envelope = dict(action='mcp_call', command=command, response=response, cancelled=threading.Event())
        self.controls.put_nowait(envelope)
        deadline = time.monotonic()+80
        while time.monotonic() < deadline and not self.closing.is_set():
            try:
                return response.get(timeout=.5)
            except queue.Empty:
                pass
        envelope['cancelled'].set()
        return dict(error='command_pending_review_before_retry')

    def service_controls(self):
        try:
            command = self.controls.get_nowait()
        except queue.Empty:
            return
        response = command.get('response')
        try:
            if command.get('cancelled') and command['cancelled'].is_set():
                return
            action = command['action']
            external = action == 'mcp_call'
            if action not in ('library_view', 'library_zotero_probe') and not self.invitation_check():
                raise personal_download.DownloadError(self.invitation.last_error)
            if external:
                if not self.mcp_enabled:
                    raise personal_download.DownloadError('mcp_not_enabled')
                name = command['command']['name']
                args = command['command'].get('arguments', {})
                library_mcp.validate_tool(name, args)
                if name == 'status':
                    result = self.connection_status()
                    if self.library is not None:
                        result['followup'] = self.library.status_summary(self.owner or 'local')
                elif name == 'list_collections':
                    info = zotero_bridge.Client().probe()
                    result = dict(collections=info['targets'], version=info['version'])
                elif name == 'list_tasks':
                    result = dict(tasks=self.library_engine().list_tasks(
                        self.owner or 'local', args.get('view','all'))[-1000:])
                elif name == 'cancel_task':
                    result = self.library_engine().cancel(args['task_id'], self.owner)
                elif name == 'retry_task':
                    result = self.library_engine().retry(args['task_id'], self.owner)
                elif name == 'reconcile_tasks':
                    result = self.library_engine().reconcile(args.get('task_ids'),self.owner,
                                                            args.get('observe_only',False))
                elif name == 'archive_tasks':
                    result = self.library_engine().archive(args['task_ids'],self.owner)
                elif name == 'restore_tasks':
                    result = self.library_engine().restore(args['task_ids'],self.owner)
                elif name == 'set_followup_paused':
                    result = self.library_engine().pause(self.owner,args['paused'],args.get('task_ids'))
                else:
                    settings = self.mcp_submission(args)
                    result = self.submit_library(settings)
            elif action == 'library_submit':
                result = self.submit_library(command)
                self.emit('library_submitted', scope='request', **result)
            elif action == 'library_cancel':
                result = self.library_engine().cancel(command['task_id'], self.owner)
            elif action == 'library_retry':
                result = self.library_engine().retry(command['task_id'], self.owner)
            elif action == 'library_reconcile':
                result = self.library_engine().reconcile(command.get('task_ids'),self.owner,
                                                        command.get('observe_only',False))
                self.emit('library_command_result',scope='request',action=action,**result)
            elif action == 'library_archive':
                result = self.library_engine().archive(command.get('task_ids',[]),self.owner)
            elif action == 'library_restore':
                result = self.library_engine().restore(command.get('task_ids',[]),self.owner)
            elif action == 'library_pause':
                if type(command.get('paused')) is not bool:
                    raise personal_download.DownloadError('invalid_command')
                result = self.library_engine().pause(self.owner,command['paused'],command.get('task_ids'))
            elif action == 'library_view':
                self.library_engine().set_view(self.owner or 'local', command.get('filter','current'), command.get('page',0))
                result = dict(view_updated=True)
            elif action == 'library_zotero_probe':
                # Preserve the existing macOS event contract while allowing this
                # read-only action to wait for a safe checkpoint during helping.
                result = zotero_bridge.Client().probe()
                self.emit('zotero_targets', scope='request', version=result['version'], targets=result['targets'])
            elif action == 'mcp_config':
                # Fail closed on invalid UI edits; never keep stale paid settings active.
                self.mcp_enabled = False
                self.mcp_request_settings = None
                if type(command.get('enabled')) is not bool:
                    raise personal_download.DownloadError('invalid_request_options')
                if command['enabled']:
                    policy=command.get('request_settings')
                    if not isinstance(policy,dict):
                        raise personal_download.DownloadError('invalid_request_options')
                    request_download.options(policy)
                    if (type(policy.get('enable_request')) is not bool or type(policy.get('batch_cap')) is not int
                            or not 10 <= policy['batch_cap'] <= 10000):
                        raise personal_download.DownloadError('invalid_request_options')
                    self.mcp_request_settings={k:policy[k] for k in ('enable_request','reward','point_cap','batch_cap','wait_minutes','fast','auto_reward')}
                if command['enabled'] and self.mcp_server is None:
                    self.mcp_server = library_mcp.LocalServer(self.root/'control.sock', self.mcp_call)
                self.mcp_enabled = command['enabled']
                result = dict(enabled=self.mcp_enabled)
                self.emit('mcp_configured', **result)
            else:
                raise personal_download.DownloadError('unknown_command')
            if response:
                response.put_nowait(result)
        except Exception as exc:
            if command.get('action') == 'mcp_config':
                self.emit('mcp_configured', enabled=False)
            reason = str(exc) if isinstance(exc, (personal_download.DownloadError, bot.Halt)) else type(exc).__name__
            if response:
                response.put_nowait(dict(error=reason))
            else:
                self.emit('library_error', scope='request', reason=reason)
                if command.get('action')=='library_reconcile':
                    self.emit('library_command_result',scope='request',action='library_reconcile',
                              error=reason,task_ids=command.get('task_ids'))
                    if self.library is not None:self.library.snapshot(self.owner or 'local')

    def mcp_submission(self, args):
        if not self.mcp_request_settings:
            raise personal_download.DownloadError('request_settings_required')
        try:
            destination = library_mcp.submission_destination(args)
        except ValueError as exc:
            raise personal_download.DownloadError(str(exc)) from None
        if destination['destination_mode'] == 'local':
            folder = Path(destination['destination'])
            if not folder.is_absolute() or not folder.is_dir() or not os.access(folder, os.W_OK):
                raise personal_download.DownloadError('invalid_download_directory')
            destination['destination'] = str(folder.resolve())
        settings=dict(self.mcp_request_settings)
        paid=args.get('enable_request',settings['enable_request'])
        if paid and not settings['enable_request']:
            raise personal_download.DownloadError('request_paid_disabled')
        # Older clients may request stricter limits, but never raise the visible GUI limits.
        for key in ('reward','point_cap','batch_cap'):
            if key in args:
                if args[key] > settings[key]:
                    raise personal_download.DownloadError('request_settings_exceeded')
                settings[key]=args[key]
        settings.update(dois=args['dois'], enable_request=paid, **destination)
        if 'request_id' in args:
            settings['request_id'] = args['request_id']
        request_download.options(settings)
        return settings

    def submit_library(self, command):
        contact_missing = not re.fullmatch(r'[^\s@]+@[^\s@]+\.[^\s@]+', os.environ.get('SCANSCI_EMAIL',''))
        if contact_missing and command.get('destination_mode') != 'zotero':
            raise personal_download.DownloadError('contact_email_required')
        from request_inputs import prepare_inputs

        def resolve_original(ident):
            if not self.site or not self.owner:
                raise personal_download.DownloadError('request_login_required')
            try:
                html = self.site.call('/assist/detail?id=' + ident)
                item = request_download.owned_detail(html, ident, self.owner)
            except bot.Halt as error:
                raise personal_download.DownloadError(str(error)) from None
            if not item.get('doi'):
                raise personal_download.DownloadError('request_identity_mismatch')
            return item['doi']

        prepared = prepare_inputs(command.get('dois', command.get('doi','')),
                                  self.root/'input-staging', self.closing,resolve_original=resolve_original)
        dois = prepared['dois']
        if not dois:
            return dict(task_ids=[], rejected_inputs=prepared['rejected_inputs'])
        def balance():
            if not self.site:
                raise personal_download.DownloadError('request_login_required')
            from account_points import balance as read_balance
            return read_balance(self.site.call('/assist/create'))
        values = dict(command, dois=dois, _resolved_input_pdfs=prepared['input_pdfs'],
                      _original_posts=prepared['original_posts'], _contact_missing=contact_missing)
        ids = self.library_engine().submit(values, self.owner, balance)
        return dict(task_ids=ids, rejected_inputs=prepared['rejected_inputs'])

    def emit(self, kind, **values):
        event = dict(type=kind, at=time.time(), **values)
        if kind == 'log':
            facts=event.get('event',{})
            event['display_text']=format_log(facts)
            event['technical_text']=format_log(facts,detail=True)
        elif kind == 'hello':
            event['release']=RELEASE
        if self.request_scope:
            event.setdefault('scope', 'request')
        with self.output_lock:
            if self.emit_callback:
                self.emit_callback(event)
            else:
                print(json.dumps(event, ensure_ascii=False), flush=True)

    def status(self, state, reason=None):
        if not self.request_scope:
            self.state = state
            if self.run_started is not None and self.run_outcome is None and state in ('stopped', 'completed', 'needs_review'):
                self.run_outcome = dict(state='help_interrupted' if state == 'needs_review' else state,
                                        reason=reason, elapsed_seconds=round(time.monotonic()-self.run_started))
        show_outcome = self.run_outcome and (state == 'ready' or (
            state in ('stopped', 'completed', 'needs_review') and reason == self.run_outcome['reason']))
        self.log(dict(at=time.time(), stage='worker_state', status=state, reason=reason))
        self.emit('state', state=state, reason=reason, account=self.owner,
                  logged_in=self.site is not None and reason != 'login_recovery_in_progress', data_dir=str(self.root),
                  last_run=self.run_outcome if show_outcome and not self.request_scope else None)

    def lifecycle(self, stage, **fields):
        event = diagnostic_event(self.root/'engine-lifecycle.jsonl', stage, **fields)
        try:
            self.emit('log', event=event)
        except (OSError, ValueError):
            pass  # Disk evidence still exists if the GUI's output pipe is gone.

    def control_failed(self, reason, error=None):
        self.control_failure_done.clear()
        try:
            self._report_control_failure(reason, error)
        finally:
            self.control_failure_done.set()

    def _report_control_failure(self, reason, error=None):
        self.exit_code = 74
        self.stop_reason = reason
        # Stop authority is revoked BEFORE any fallible output/diagnostics.
        self.closing.set()
        self.requested_stop.set()
        self.request_stop.set()
        bot.STOP.set()
        if self.library is not None:
            self.library.request_close()
        self.lifecycle('control_failure', reason=reason, error_type=type(error).__name__ if error else None,
                       errno=getattr(error, 'errno', None), winerror=getattr(error, 'winerror', None))
        try:
            self.emit('error', reason=reason)
            if self.busy.is_set():
                self.status('stopping', reason)
        except (OSError, ValueError):
            pass

    def log(self, event):
        # Strict allowlist: never forward arbitrary HTTP, signed URLs or fields.
        keys = ('at', 'stage', 'request_id', 'doi', 'result', 'seconds',
                'queue_inclusive_seconds', 'attempt', 'route', 'method',
                'delay_seconds', 'inspected', 'reason', 'summary', 'status', 'phase',
                'http_status', 'response_code', 'response_bytes', 'metadata_seconds', 'metadata_cached',
                'content_type', 'page_kind', 'identity_count', 'table_count', 'badge_count',
                'host', 'storage_sent')
        clean = {k: v for k, v in event.items() if k in keys and isinstance(v, (str, int, float, bool))}
        self.emit('log', event=clean)
        try:
            # Bounded local log: active 2 MiB plus one older segment. No secrets.
            if self.log_path.exists() and self.log_path.stat().st_size > 2 * 1024 * 1024:
                self.log_path.replace(self.root / 'desktop.previous.log')
            with self.log_path.open('a', encoding='utf-8') as stream:
                stream.write(json.dumps(clean, ensure_ascii=False) + '\n')
        except OSError:
            pass
        if event.get('stage') in ('pdf_result', 'upload_acknowledged', 'item_finished', 'upload_readback', 'storage_response_uncertain', 'upload_destination_blocked', 'upload_quarantined', 'detail_isolated', 'detail_deferred', 'detail_readback_deferred'):
            self.snapshot()

    def snapshot(self):
        if not self.ledger:
            return
        rows = self.ledger.db.execute("SELECT id,state,data FROM jobs WHERE state!='skip_user_archived' ORDER BY updated DESC LIMIT 100").fetchall()
        jobs = []
        for ident, state, raw in rows:
            record = json.loads(raw)
            item = record.get('item', record)
            observation = record.get('remote_observation', {})
            artifact = record.get('artifact', {})
            diagnostic = record.get('upload_diagnostic', {})
            blocked = (state in ('posting_uncertain', 'upload_quarantined', 'upload_destination_blocked') and
                       diagnostic.get('phase') == 'storage_destination' and
                       diagnostic.get('storage_sent') is False and diagnostic.get('response_code') == 0)
            reason = ('upload_destination_' + diagnostic.get('reason', 'invalid_url')) if blocked else str(artifact.get('reason', ''))
            if state in (*bot.PENDING_UPLOADS, bot.INACTIVE_UPLOAD) and not blocked:
                reason = str(record.get('upload_followup_reason') or record.get('quarantine_reason') or
                             ('upload_result_uncertain' if diagnostic else '') or reason or
                             ('upload_attribution_unconfirmed' if observation else 'upload_result_uncertain'))
            # Snapshot job reasons are display copy. Keep their machine identity
            # separately while both native clients receive the common Chinese text.
            reason_code=reason if blocked or state in (*bot.PENDING_UPLOADS, bot.INACTIVE_UPLOAD) else ''
            if reason_code:reason=reason_label(reason_code)
            display_state = 'stopped' if state == 'run_deadline' and artifact.get('reason') == 'stopped' else state
            jobs.append(dict(id=ident, state='upload_destination_blocked' if blocked else display_state, title=str(item.get('title', ''))[:180],
                             doi=str(item.get('doi', ''))[:200], acceptance=observation.get('acceptance', 'not_verified'),
                             reason=reason[:1200],reason_code=reason_code,last_checked_at=record.get('upload_checked_at'),
                             next_check=record.get('reconcile_next_at')))
        self.emit('snapshot', counts=self.ledger.summary(), jobs=jobs,
                  attempted_today=self.ledger.attempted_today(),
                  run_attempts=max(0, self.attempts() - self.run_initial_attempts) if self.run_initial_attempts is not None else 0,
                  elapsed_seconds=(self.run_outcome['elapsed_seconds'] if self.run_outcome else
                                   round(time.monotonic() - self.run_started) if self.run_started is not None else 0))

    def close_account(self):
        self.mcp_enabled = False
        self.mcp_request_settings = None
        self.emit('mcp_configured', enabled=False)
        self.session_expired = False
        self.recent_login_attempts.clear()
        self.idle_retry_at = None
        self.idle_retry_failures = 0
        self.login_credentials = None
        self.remember_login = False
        self.points = AccountPoints()
        self.checkin = None
        self.checkin_immediate.clear()
        self.site = None
        self.owner = None
        self.run_started = None
        self.run_outcome = None
        self.run_initial_attempts = None
        self.upload_reconcile_next = 0
        if self.ledger:
            self.ledger.db.close()
            self.ledger = None
        if self.lock_file:
            self.lock_file.close()
            self.lock_file = None

    def cleanup_logs_if_safe(self):
        # desktop.log already rotates at 2 MiB. Do not erase the only evidence
        # immediately after an interrupted run; lifecycle logs are separately bounded.
        return

    def login(self, command):
        self.close_account()
        self.auto_checkin = command.get('auto_checkin') is True
        self.status('signing_in')
        saved = command.pop('session', None)
        username = command.pop('username', '')
        password = command.pop('password', '')
        if saved is None and (not isinstance(username, str) or not isinstance(password, str) or not username.strip() or not password):
            raise bot.Halt('credentials_required')
        if len(username) > 320 or len(password) > 1024:
            raise bot.Halt('invalid_credentials_length')
        credentials = (username.strip(), password) if saved is None else None
        recovery_user = command.pop('recovery_username', None)
        recovery_password = command.pop('recovery_password', None)
        if (saved is not None and command.get('remember_login') is True
                and isinstance(recovery_user, str) and 0 < len(recovery_user.strip()) <= 320
                and isinstance(recovery_password, str) and 0 < len(recovery_password) <= 1024):
            credentials = (recovery_user.strip(), recovery_password)
        site = self.site_factory()
        try:
            if saved is None:
                site.login(username.strip(), password)
            else:
                if not isinstance(saved, list) or not 0 < len(saved) <= 100:
                    raise bot.Halt('saved_login_expired')
                for record in saved:
                    if not isinstance(record, dict) or record.get('domain', '').lstrip('.') not in ('ablesci.com', 'www.ablesci.com'):
                        raise bot.Halt('saved_login_expired')
                    cookie = http.cookiejar.Cookie(**record)
                    if not cookie.is_expired():
                        site.jar.set_cookie(cookie)
        finally:
            password = None
        owner = self.confirm_account(site, saved is not None)
        folder = self.root / 'accounts' / owner
        folder.mkdir(parents=True, exist_ok=True, mode=0o700)
        lock = (folder / 'run.lock').open('a')
        try:
            lock_file(lock)
        except BlockingIOError:
            lock.close()
            raise bot.Halt('another_runner_owns_this_work_directory') from None
        self.lock_file = lock
        self.ledger = bot.Ledger(folder)
        self.ledger.compact_records = True
        site.defer_wrong_detail = True
        self.site, self.owner = site, owner
        self.login_credentials = credentials
        self.remember_login = command.get('remember_login') is True
        self.checkin = DailyCheckin(folder)
        self.checkin_immediate.set()
        if self.requested_stop.is_set():
            raise bot.StopRequested('stopped')
        self.snapshot()
        self.status('ready')

        self.wake_library(owner)
        if self.remember_login:
            self.export_session()

    def wake_library(self, owner):
        # Login succeeds independently of queue recovery. Existing polls resume
        # at the next serial maintenance checkpoint, without re-posting a DOI.
        if self.library is not None or (self.root/'library-tasks.sqlite').exists():
            try:
                self.library_engine().resume_after_login(owner)
                self.library_retry_at = 0
            except Exception:
                self.library_retry_at = time.monotonic()+60
                self.emit('library_error', scope='request', reason='task_queue_failed')

    @staticmethod
    def confirm_account(site, saved=False):
        html = site.call('/my/home')
        root = bot.Page(html).root
        ids = set()
        for a in root.all('a'):
            p = urlsplit(urljoin(bot.BASE, a.attrs.get('href', '')))
            if p.netloc == 'www.ablesci.com' and p.path == '/user/home':
                ids.update(parse_qs(p.query).get('id', []))
        if len(ids) != 1 or not re.fullmatch(r'[A-Za-z0-9]{1,40}', next(iter(ids))):
            # Only an explicit login form establishes expiry; unknown/challenge pages
            # remain review states and must not trigger repeated credential login.
            if saved:
                try:
                    bot.detail_access_guard(root, html)
                except bot.Halt as exc:
                    if str(exc) == 'login_required':
                        raise bot.Halt('saved_login_expired') from None
                    raise
            raise bot.Halt('logged_in_account_id_not_confirmed')
        return next(iter(ids))

    def export_session(self):
        if not self.site or not self.owner:
            raise bot.Halt('login_required')
        keys = ('version', 'name', 'value', 'port', 'port_specified', 'domain', 'domain_specified',
                'domain_initial_dot', 'path', 'path_specified', 'secure', 'expires', 'discard',
                'comment', 'comment_url', 'rfc2109')
        records = []
        for cookie in self.site.jar:
            if cookie.domain.lstrip('.') in ('ablesci.com', 'www.ablesci.com') and not cookie.is_expired():
                record = {key: getattr(cookie, key) for key in keys}
                record['rest'] = cookie._rest
                records.append(record)
        self.emit('saved_session', session=records)  # private pipe only, never log()

    def maintenance_tick(self, should_yield=lambda: False):
        self.service_controls()
        if should_yield():
            return
        if not self.invitation.active:
            return
        if self.idle_retry_at is not None:
            if time.monotonic() >= self.idle_retry_at:
                self.handle_expiry()
            return
        if not self.closing.is_set() and not self.requested_stop.is_set():
            if self.library is None and (self.root/'library-tasks.sqlite').exists() and time.monotonic() >= self.library_retry_at:
                try:
                    self.library_engine()
                except Exception:
                    self.library_retry_at = time.monotonic()+60
                    self.emit('library_error', scope='request', reason='task_queue_failed')
            if self.library is not None and os.environ.get('SCANSCI_EMAIL') and time.monotonic() >= self.library_retry_at:
                prior_scope = self.request_scope
                self.request_scope = True
                expiry = None
                try:
                    expiry = self.library.tick(self.site, self.owner, self.closing)
                    if self.site and not expiry and not self.closing.is_set() and not should_yield():
                        self.library.repair_metadata_tick(self.owner)
                except Exception:
                    self.library_retry_at = time.monotonic()+60
                    self.emit('library_error', scope='request', reason='task_queue_failed')
                finally:
                    self.request_scope = prior_scope
                if self.site and expiry in library_tasks.LOGIN_ERRORS:
                    self.handle_expiry()
                    return
        if should_yield():
            return
        self.upload_followup_tick()
        if should_yield():
            return
        if self.site and not self.requested_stop.is_set() and not self.closing.is_set():
            try:
                self.points.tick(self.site, self.emit, busy=self.busy.is_set() or bool(self.library and self.library.futures))
            except bot.Halt as exc:
                if str(exc) not in LOGIN_EXPIRED:
                    self.emit('points', field='current', ok=False)
                    self.log(dict(stage='account_refresh_failed', reason=str(exc)))
                    return
                self.handle_expiry()
                return
        if not should_yield():
            self.checkin_tick()

    def upload_followup_tick(self):
        """Read back old assistance writes while idle; never start a help round."""
        if (not self.invitation.active or not self.site or not self.ledger or not self.owner
                or self.busy.is_set() or self.closing.is_set() or self.requested_stop.is_set()
                or bot.STOP.is_set()):
            return
        if self.library is not None:
            followup=self.library.cached_summary(self.owner)
            if followup is not None and followup.get('paused'):
                return
        if time.monotonic()<self.upload_reconcile_next:
            return
        try:
            self.upload_reconcile_next=bot.reconcile_background(
                self.site,self.ledger,self.owner,self.upload_reconcile_next,
                bot.UPLOAD_FOLLOWUP['queue_interval_seconds'])
            self.snapshot()
        except Exception as exc:
            self.upload_reconcile_next=time.monotonic()+bot.upload_reconcile_delay(exc)
            reason=str(exc) if isinstance(exc,bot.Halt) else type(exc).__name__
            self.log(dict(stage='upload_readback_failed',reason=reason))
            if reason in LOGIN_EXPIRED:
                self.handle_expiry()

    def handle_expiry(self):
        # An active help run owns its scheduler, remaining time and upload ceiling.
        if getattr(self, 'run_scheduler', None) is not None:
            raise bot.Halt('login_required')
        if self.closing.is_set() or self.requested_stop.is_set() or self.account_change_pending.is_set():
            return
        try:
            self.recover_session(self.login_credentials, None, float('inf'), 0)
            self.idle_retry_at = None
            self.idle_retry_failures = 0
        except bot.StopRequested:
            return
        except bot.Halt as exc:
            if str(exc) in LOGIN_NETWORK_ERRORS:
                # Keep the original owner/ledger, but expose no valid session during backoff.
                self.site = None
                delay = min(300, 15 * 2 ** min(self.idle_retry_failures, 5))
                self.idle_retry_failures += 1
                self.idle_retry_at = time.monotonic() + delay
                if len(self.recent_login_attempts) >= 6:
                    self.idle_retry_at = max(self.idle_retry_at, self.recent_login_attempts[0] + 900)
                self.status('reconnect_wait', 'login_retry_when_online')
                return
            self.emit('session_expired')
            self.close_account()
            self.status('signed_out', str(exc))

    def checkin_tick(self):
        if not self.auto_checkin or not self.site or not self.checkin or self.requested_stop.is_set() or self.closing.is_set():
            return
        immediate = self.checkin_immediate.is_set()
        self.checkin_immediate.clear()
        if not self.checkin.due(immediate):
            return
        self.emit('checkin', status='checking')
        try:
            result = self.checkin.run(self.site, enabled=lambda: self.auto_checkin and not self.closing.is_set() and not self.requested_stop.is_set())
        except bot.Halt as exc:
            if str(exc) in LOGIN_EXPIRED:
                self.handle_expiry()
                return
            result = dict(status='network_or_login_review')
        except Exception:
            result = dict(status='network_or_login_review')
        self.emit('checkin', **result)

    @staticmethod
    def options(command):
        hours = command.get('hours', 1)
        cap = command.get('max_uploads', 5)
        live = command.get('allow_upload', False)
        if type(hours) not in (int, float) or not math.isfinite(hours) or not 0 < hours <= 168:
            raise bot.Halt('hours_must_be_between_zero_and_168')
        if type(cap) is not int or not 1 <= cap <= 10000:
            raise bot.Halt('upload_cap_must_be_1_to_10000')
        if type(live) is not bool:
            raise bot.Halt('invalid_upload_authorization')
        return hours, cap, live

    def recover_session(self, credentials, scheduler, end, attempted):
        """Reauthenticate at most twice per expiry, without reopening the run.

        A fresh Site replaces only the cookie jar. The ledger, queue, owner and
        original run budget stay put. No upload POST is repeated here.
        """
        if not credentials:
            raise bot.Halt('login_recovery_credentials_required')
        username, password = credentials
        if (not isinstance(username, str) or not isinstance(password, str)
                or not username.strip() or not password or len(username) > 320 or len(password) > 1024):
            raise bot.Halt('login_recovery_credentials_required')
        if self.requested_stop.is_set() or self.closing.is_set():
            raise bot.StopRequested('stopped')
        bot.STOP.clear()
        if self.requested_stop.is_set() or self.closing.is_set():
            bot.STOP.set()
            raise bot.StopRequested('stopped')
        for episode_attempt in range(2):
            if self.closing.is_set() or self.requested_stop.is_set() or time.monotonic() >= end:
                raise bot.StopRequested('stopped')
            if episode_attempt:
                delay = min(15, max(0, end-time.monotonic()))
                self.log(dict(stage='login_recovery_wait', delay_seconds=delay))
                if bot.STOP.wait(delay) or self.requested_stop.is_set() or self.closing.is_set():
                    raise bot.StopRequested('stopped')
                if time.monotonic() >= end:
                    raise bot.StopRequested('stopped')
            if self.account_change_pending.is_set():
                raise bot.StopRequested('stopped')
            # Apply the same rolling budget in both modes. Healthy hourly
            # renewals must not exhaust the entire budget of a ten-hour run.
            now = time.monotonic()
            self.recent_login_attempts = [stamp for stamp in self.recent_login_attempts if now - stamp < 900]
            if len(self.recent_login_attempts) >= 6:
                raise bot.Halt('login_recovery_limit_reached')
            self.recent_login_attempts.append(now)
            attempted += 1
            self.status('recovering' if scheduler is not None else 'signing_in', 'login_recovery_in_progress')
            self.log(dict(stage='login_recovery_attempt', attempt=attempted))
            # process_candidates marks STOP while draining its children. That
            # internal stop is clearable only when no user/revocation stop exists.
            if self.requested_stop.is_set() or self.closing.is_set():
                raise bot.StopRequested('stopped')
            bot.STOP.clear()
            if self.requested_stop.is_set() or self.closing.is_set():
                bot.STOP.set()
                raise bot.StopRequested('stopped')
            candidate = self.site_factory()
            candidate.last = getattr(self.site, 'last', 0.0)
            try:
                candidate.login(username.strip(), password)
                owner = self.confirm_account(candidate)
                if owner != self.owner:
                    raise bot.Halt('login_recovery_account_mismatch')
            except bot.Halt as exc:
                self.log(dict(stage='login_recovery_failed', reason=str(exc), attempt=attempted))
                if scheduler is None or str(exc) not in LOGIN_NETWORK_ERRORS | {'login_required'}:
                    raise
                if episode_attempt == 1:
                    raise bot.Halt('login_recovery_failed') from None
                # Keep the request interval even when authentication failed.
                self.site.last = max(getattr(self.site, 'last', 0.0), getattr(candidate, 'last', 0.0))
                bot.STOP.clear()
                continue
            if self.requested_stop.is_set() or self.closing.is_set() or self.account_change_pending.is_set():
                raise bot.StopRequested('stopped')
            if time.monotonic() >= end:
                raise bot.StopRequested('stopped')
            candidate.defer_wrong_detail = True
            self.site = candidate
            if scheduler is not None:
                scheduler.site = candidate
            self.points = AccountPoints()
            self.wake_library(owner)
            self.status('running' if scheduler is not None else 'ready')
            self.log(dict(stage='login_recovery_succeeded', attempt=attempted))
            if self.remember_login:
                self.export_session()
            return attempted
        raise bot.Halt('login_recovery_failed')

    def run(self, command):
        hours, cap, live = self.options(command)
        recovery_user = command.pop('recovery_username', None)
        recovery_password = command.pop('recovery_password', None)
        credentials = self.login_credentials
        if recovery_user is not None or recovery_password is not None:
            credentials = (recovery_user, recovery_password)
        recovery_user = recovery_password = None
        if not self.site or not self.ledger:
            raise bot.Halt('login_required')
        bot.require_pdf_runtime()
        self.run_started = time.monotonic()
        self.run_outcome = None
        end = self.run_started + hours * 3600
        if live:
            # Legacy unknown records must not prevent unrelated new work. Preserve
            # them in a non-runnable state; periodic GET reconciliation can resolve.
            for (ident,) in self.ledger.db.execute("SELECT id FROM jobs WHERE state IN ('posting_uncertain','submitted_unconfirmed')").fetchall():
                bot.quarantine_upload(self.ledger, ident, 'previous_run_unconfirmed')
        # Fixed per-run ceiling survives midnight; count unique lifetime write IDs.
        initial = self.attempts()
        self.run_initial_attempts = initial
        args = SimpleNamespace(allow_upload=live, own_user_id=self.owner,
            max_daily_uploads=self.ledger.attempted_today() + cap, max_total_attempts=initial + cap, max_items_per_cycle=3,
            lookup_workers=3, lookup_seconds=25, continue_uncertain=True, isolate_detail_errors=True,
            isolate_missing_detail_ids=True,
            unverified_sharing=command.get('unverified_sharing') is True,
            upload_host=sorted(bot.APPROVED_UPLOAD_HOSTS))
        scheduler = Scheduler(self.site, self.ledger, live)
        self.run_scheduler = scheduler
        args.scheduler = scheduler
        args.ephemeral_papers = True
        args.continuous = True
        self.status('running')
        # Discovery gets the first slot; persisted per-record cooldowns prevent
        # repeated start/stop cycles from hammering the same uncertain uploads.
        next_reconcile = time.monotonic()+30
        def maintenance():
            nonlocal next_reconcile
            should_yield = getattr(args,'result_pending',lambda:False)
            if should_yield():
                return
            self.service_request()
            self.maintenance_tick(should_yield)
            if live and not should_yield():
                next_reconcile = bot.reconcile_due(self.site, self.ledger, 1, self.owner, next_reconcile,
                                                  bot.UPLOAD_FOLLOWUP['queue_interval_seconds'])
            args.max_daily_uploads = self.ledger.attempted_today() + max(0, cap - (self.attempts() - initial))
        args.maintenance = maintenance
        failures = 0
        verify_connection = False
        login_attempts = 0
        reason = 'duration_complete'
        while time.monotonic() < end and not bot.STOP.is_set():
            try:
                if verify_connection:
                    # Before resuming any work, require a verified HTTPS GET
                    # that identifies the same account. Never replay a POST.
                    self.site.confirm_account(self.owner)
                    if (time.monotonic() >= end or self.requested_stop.is_set()
                            or self.closing.is_set() or bot.STOP.is_set()):
                        break
                    verify_connection = False
                    self.status('running')
                self.service_request()
                if scheduler.next_fast_delay() is None:
                    self.maintenance_tick()
                remaining = cap - (self.attempts() - initial)
                if live and remaining <= 0:
                    reason = 'upload_cap_reached'
                    break
                args.max_daily_uploads = self.ledger.attempted_today() + remaining
                if live and scheduler.next_fast_delay() is None:
                    next_reconcile = bot.reconcile_due(self.site, self.ledger, 1, self.owner, next_reconcile,
                                                      bot.UPLOAD_FOLLOWUP['queue_interval_seconds'])
                scheduler.tick(history=True)
                # Pick subsequent candidates only when a lookup slot is free so
                # newly discovered work can compete with the current backlog.
                candidates = scheduler.take(1)
                bot.process_candidates(self.site, self.ledger, candidates, end, args)
                failures = 0
                self.snapshot()
                if live and self.attempts() - initial >= cap:
                    reason = 'upload_cap_reached'
                    break
                # Drain candidates already observed before polling slowly again.
                # Per-site 3s request spacing and bounded PDF workers are unchanged.
                backlog = bool(scheduler.new or scheduler.old)
                delay = 3 if backlog else 30
                fast_delay=scheduler.next_fast_delay()
                if fast_delay is not None:
                    delay=min(delay,fast_delay)
                bot.STOP.wait(min(delay, max(0, end - time.monotonic())))
            except bot.Halt as exc:
                if str(exc) in LOGIN_EXPIRED and not self.requested_stop.is_set() and not self.closing.is_set():
                    try:
                        login_attempts = self.recover_session(credentials, scheduler, end, login_attempts)
                    except bot.StopRequested:
                        if time.monotonic() >= end and not self.requested_stop.is_set() and not self.closing.is_set():
                            bot.STOP.clear()
                            reason = 'duration_complete'
                            break
                        raise
                    except bot.Halt:
                        self.session_expired = True
                        self.emit('session_expired')
                        raise
                    failures = 0
                    verify_connection = False
                    continue
                # A queue failure sets STOP to drain child lookups. Recovery is
                # allowed for read failures with no unisolated in-flight write.
                certificate_read = isinstance(exc, bot.ReadCertificateError)
                transient = certificate_read or str(exc) in LOGIN_NETWORK_ERRORS
                uncertain = self.ledger.db.execute("SELECT 1 FROM jobs WHERE state='posting_uncertain' LIMIT 1").fetchone()
                if not transient or uncertain or self.closing.is_set() or self.requested_stop.is_set():
                    raise
                failures += 1
                bot.STOP.clear()
                if self.closing.is_set() or self.requested_stop.is_set():
                    bot.STOP.set()
                    break
                verify_connection = verify_connection or certificate_read
                backoff = min(300, 60 * 2 ** min(failures - 1, 3)) if verify_connection else 15 * 2 ** min(failures - 1, 3)
                delay = min(backoff, max(0, end - time.monotonic()))
                self.status('recovering', 'tls_waiting_for_verified_connection' if verify_connection else str(exc))
                self.log(dict(stage='network_backoff', delay_seconds=delay, attempt=failures))
                bot.STOP.wait(delay)
                if not verify_connection and not bot.STOP.is_set() and time.monotonic() < end:
                    self.status('running')
        if verify_connection and time.monotonic() >= end:
            reason = 'duration_complete_waiting_for_tls'
        self.snapshot()
        scheduler.close()
        self.status('stopped' if bot.STOP.is_set() else 'completed',
                    (self.stop_reason or 'run_interrupted') if bot.STOP.is_set() else reason)

    def has_uncertain(self):
        return bool(self.ledger.db.execute("SELECT 1 FROM jobs WHERE state IN ('posting_uncertain','submitted_unconfirmed','upload_quarantined') LIMIT 1").fetchone())

    def service_request(self):
        """Cooperative account handoff; never interrupts a site write or resets run limits."""
        if self.idle_retry_at is not None:
            return
        try:
            command = self.pending_request.get_nowait()
        except queue.Empty:
            return
        self.emit('request_handoff', paused=True)
        self.request_scope = True
        retry_after_login = False
        try:
            if command.get('_resume_owner') and self.owner != command['_resume_owner']:
                raise bot.Halt('login_recovery_account_mismatch')
            if self.request_stop.is_set() or self.closing.is_set() or bot.STOP.is_set():
                self.status('download_failed', 'requested')
            else:
                self.dispatch(command)
        except Exception as exc:
            if (str(exc) in library_tasks.LOGIN_ERRORS and self.site and self.owner
                    and not command.get('_resume_owner') and not self.request_stop.is_set()):
                command['_resume_owner'] = self.owner
                retry_after_login = True
                self.pending_request.put_nowait(command)
            else:
                self.status('download_failed', str(exc) if isinstance(exc, bot.Halt) else type(exc).__name__)
        finally:
            if not retry_after_login:
                command.clear()
                self.request_pending.clear()
            self.request_scope = False
            if self.requested_stop.is_set():
                bot.STOP.set()
            self.emit('request_handoff', paused=False)
        if retry_after_login:
            self.handle_expiry()

    def check_pending(self, request_id=None):
        if not self.site or not self.ledger:
            raise bot.Halt('login_required')
        if request_id is not None and (not isinstance(request_id,str) or not re.fullmatch(r'[A-Za-z0-9-]{1,64}',request_id)):
            raise bot.Halt('invalid_command')
        if self.closing.is_set():
            raise bot.StopRequested('stopped')
        # An explicit new readback authorizes reads again, not a new upload run.
        self.requested_stop.clear()
        bot.STOP.clear()
        self.status('checking_uploads')
        # One bounded readback pass per user action, with uncertainty prioritized.
        if request_id is None:
            bot.reconcile(self.site, self.ledger, limit=3, own_id=self.owner, uncertain_only=True)
        else:
            bot.reconcile(self.site, self.ledger, limit=1, own_id=self.owner, uncertain_only=True,request_ids=[request_id])
        if bot.STOP.is_set():
            raise bot.StopRequested('stopped')
        self.snapshot()
        if self.has_uncertain():
            self.status('ready', 'upload_checks_pending')
        else:
            self.status('ready', 'upload_checks_complete')

    def attempts(self):
        return self.ledger.db.execute("SELECT COUNT(DISTINCT id) FROM events WHERE state='posting_uncertain'").fetchone()[0]

    def dispatch(self, command):
        action = command.get('action')
        if action == 'invitation_status':
            self.invitation_status(force=True)
            return
        if action == 'invitation_activate':
            try:
                with self.invitation_lock:
                    result = self.invitation.activate(command.get('code'))
                self.emit('invitation_status', **result)
            except InvitationError as exc:
                self.emit('invitation_status', active=False, reason=str(exc))
            return
        if action in ('invitation_create', 'invitation_list', 'invitation_revoke'):
            try:
                token = command.get('admin_token')
                if action == 'invitation_create':
                    result = self.invitation.create(token,command.get('days',30),command.get('label',''))
                elif action == 'invitation_list':
                    result = self.invitation.list_invitations(token)
                else:
                    result = self.invitation.revoke(token,command.get('id'))
                self.emit('invitation_admin', operation=action, **result)
            except InvitationError as exc:
                self.emit('invitation_admin', operation=action, reason=str(exc))
            return
        if action in ('login', 'logout'):
            self.account_change_pending.clear()
        if action in ('login', 'start', 'reconcile', 'personal_download', 'save_session', 'zotero_probe'):
            if not self.invitation_check():
                self.invitation_status()
                raise bot.Halt(self.invitation.last_error)
        needs_email = command.get('require_contact_email') is True
        if needs_email and (action == 'start' or
                            action == 'personal_download' and command.get('destination_mode') != 'zotero'):
            if not re.fullmatch(r'[^\s@]+@[^\s@]+\.[^\s@]+', os.environ.get('SCANSCI_EMAIL', '')):
                raise bot.Halt('contact_email_required')
        if action == 'login':
            self.login(command)
        elif action == 'save_session':
            self.export_session()
        elif action == 'start':
            try:
                self.run(command)
            finally:
                scheduler = getattr(self, 'run_scheduler', None)
                if scheduler:
                    scheduler.close()
                    self.run_scheduler = None
        elif action == 'reconcile':
            try:
                self.check_pending(command.get('request_id'))
            except bot.Halt as exc:
                if str(exc) not in LOGIN_EXPIRED or not self.site:
                    raise
                self.handle_expiry()
                if self.site and not self.requested_stop.is_set() and not self.closing.is_set():
                    self.check_pending(command.get('request_id'))  # Read-only original selection.
        elif action == 'zotero_probe':
            try:
                info = zotero_bridge.Client().probe()
                self.emit('zotero_targets', version=info['version'], targets=info['targets'])
            except personal_download.DownloadError as exc:
                self.emit('zotero_targets', reason=str(exc), targets=[])
            except Exception:
                self.emit('zotero_targets', reason='zotero_api_required', targets=[])
        elif action == 'personal_download':
            # The UI launches a separate engine/data root for this operation.
            # No account, upload authority, sharing license or ledger is needed.
            self.status('downloading')
            try:
                mode = command.get('destination_mode', 'local')
                if mode not in ('local', 'zotero'):
                    raise personal_download.DownloadError('invalid_destination_mode')
                stop = self.request_stop if self.request_scope else self.requested_stop
                progress = lambda phase, **facts: self.emit('download_progress', phase=phase, **facts)
                def acquire(folder):
                    if needs_email and mode == 'zotero' and not re.fullmatch(r'[^\s@]+@[^\s@]+\.[^\s@]+', os.environ.get('SCANSCI_EMAIL', '')):
                        raise personal_download.DownloadError('contact_email_required')
                    if command.get('enable_request') is True:
                        return request_download.download(self.root, command.get('doi'), str(folder),
                            stop, self.site, self.owner, command, progress=progress)
                    return personal_download.download(
                        Path(folder) / 'cache' if mode == 'zotero' else self.root / 'downloads',
                        command.get('doi'), str(folder), stop, progress=progress)
                if mode == 'zotero':
                    result = zotero_bridge.deliver(self.root, command, stop, acquire, progress)
                else:
                    result = acquire(command.get('destination'))
                result.pop('_metadata', None)
                self.status('download_complete')
                self.emit('personal_result', **result)
            except personal_download.DownloadError as exc:
                if self.request_scope and str(exc) in library_tasks.LOGIN_ERRORS:
                    raise bot.Halt(str(exc)) from None
                self.status('download_failed', str(exc))
            except OSError:
                self.status('download_failed', 'download_filesystem_error')
        elif action == 'logout':
            self.close_account()
            self.status('signed_out')
        elif action == 'configure':
            email = command.get('SCANSCI_EMAIL', '')
            if email and (not isinstance(email, str) or not re.fullmatch(r'[^\s@]+@[^\s@]+\.[^\s@]+', email)):
                raise bot.Halt('invalid_contact_email')
            keys=('OPENALEX_API_KEY', 'ELSEVIER_API_KEY', 'CORE_API_KEY', 'SEMANTIC_SCHOLAR_API_KEY', 'SCANSCI_EMAIL')
            for key in keys:
                value = command.get(key, '')
                if not isinstance(value, str) or len(value) > 2048 or '\n' in value or '\r' in value:
                    raise bot.Halt('invalid_provider_configuration')
            for key in keys:
                value = command.get(key, '')
                if value:
                    os.environ[key] = value
                else:
                    os.environ.pop(key, None)
            self.emit('configured')
        else:
            raise bot.Halt('unknown_command')

    def accept(self, command):
        if not isinstance(command, dict):
            self.emit('error', reason='invalid_command')
            return
        if command.get('action') == 'title_search':
            if not self.invitation.active:
                self.emit('title_results', scope='request', request_id=command.get('request_id',''),
                          error=self.invitation.last_error)
                return
            self.search_titles(command)
            return
        if command.get('action') == 'library_view' and self.library is not None:
            try:
                # Immediate cached display stays read-only on the IPC reader;
                # the account worker still persists the selected view below.
                self.library.cached_view(self.owner or 'local',command.get('filter','current'),command.get('page',0))
            except personal_download.DownloadError as exc:
                self.emit('library_error',scope='request',reason=str(exc))
                return
        if command.get('action') in ('library_submit', 'library_cancel', 'library_retry', 'library_view', 'mcp_config', 'library_zotero_probe',
                                    'library_reconcile','library_archive','library_restore','library_pause'):
            try:
                self.controls.put_nowait(command)
            except queue.Full:
                self.emit('library_error', scope='request', reason='worker_busy')
            return
        if command.get('action') == 'stop_request':
            self.request_stop.set()
            return
        if command.get('action') == 'queue_request':
            if not self.invitation.active:
                self.emit('error', scope='request', reason=self.invitation.last_error)
                return
            if self.closing.is_set() or self.request_pending.is_set() or (self.busy.is_set() and self.state not in ('running', 'recovering')):
                self.emit('error', scope='request', reason='worker_busy')
                return
            self.request_stop.clear()
            self.request_pending.set()
            self.pending_request.put_nowait(dict(command, action='personal_download', enable_request=True))
            return
        if command.get('action') == 'auto_checkin':
            if type(command.get('enabled')) is not bool:
                self.emit('error', reason='invalid_command')
                return
            self.auto_checkin = command['enabled']
            if self.auto_checkin:
                self.checkin_immediate.set()
            self.emit('checkin', status='enabled' if self.auto_checkin else 'disabled')
            return
        if command.get('action') in ('stop', 'shutdown'):
            source = command.get('source')
            allowed = ('ui_stop', 'ui_close', 'control_eof', 'control_truncated', 'control_read_failed',
                       'command_too_large', 'signal_SIGTERM', 'signal_SIGINT')
            source = source if source in allowed else 'external_command'
            if not self.closing.is_set():
                self.stop_reason = source
                self.lifecycle('stop_requested', source=source, reason=command['action'])
            if command['action'] == 'shutdown':
                self.closing.set()
                if self.library is not None:
                    self.library.request_close()
            self.requested_stop.set()
            if command['action'] == 'shutdown':
                self.request_stop.set()
            elif self.request_scope:
                # Stop the helping run after the independent request returns.
                self.emit('state', scope='help', state='stopping', account=self.owner,
                          logged_in=self.site is not None)
                return
            if self.busy.is_set():
                self.status('stopping', self.stop_reason)
            bot.STOP.set()
            return
        changing_offline_account = command.get('action') in ('login','logout') and self.idle_retry_at is not None
        if self.busy.is_set() or self.closing.is_set() or (self.request_pending.is_set() and not changing_offline_account):
            self.emit('error', reason='worker_busy')
            return
        bot.STOP.clear()
        self.requested_stop.clear()
        self.stop_reason = None
        self.busy.set()
        if command.get('action') in ('login', 'logout'):
            self.account_change_pending.set()
        self.commands.put_nowait(command)

    def search_titles(self, command):
        from title_search import query_text
        ident = command.get('request_id', '')
        if not isinstance(ident,str) or not re.fullmatch(r'[A-Za-z0-9-]{1,64}', ident):
            return
        def reply(**data):
            self.emit('title_results', scope='request', request_id=ident, **data)
        try:
            query = query_text(command.get('query'))
        except ValueError:
            reply(error='invalid_title_query'); return
        cached = self.title_cache.get(query.casefold())
        if cached and time.monotonic()-cached[0] < 300:
            reply(**cached[1], cached=True); return
        if self.closing.is_set() or time.monotonic() < self.title_next or not self.title_lock.acquire(blocking=False):
            reply(error='title_search_busy'); return
        self.title_next = time.monotonic()+3
        def run():
            try:
                root = self.root/'title-search'
                root.mkdir(exist_ok=True,mode=0o700)
                result = personal_download.lookup(root, query, self.closing, seconds=12, mode='title-search')
                if result.get('results') and all(p.get('status')=='ok' for p in result.get('providers',[])):
                    if len(self.title_cache)>=32:
                        self.title_cache.pop(next(iter(self.title_cache)))
                    self.title_cache[query.casefold()] = (time.monotonic(), result)
                reply(**result)
            except Exception:
                if not self.closing.is_set(): reply(error='title_search_failed')
            finally:
                self.title_lock.release()
        self.title_thread = threading.Thread(target=run,daemon=True)
        self.title_thread.start()

    def serve(self):
        bot.log_event = self.log
        bot.TRACE_FILE = None
        self.emit('hello', protocol=PROTOCOL, browser_required=False, ai_required=False)
        threading.Thread(target=self.invitation_watch,daemon=True).start()
        threading.Thread(target=lambda:self.invitation_status(force=True),daemon=True).start()
        self.status('signed_out')
        self.emit('idle')
        try:
            while not self.closing.is_set():
                try:
                    command = self.commands.get(timeout=.2)
                except queue.Empty:
                    self.service_request()
                    self.maintenance_tick()
                    continue
                try:
                    self.dispatch(command)
                except bot.StopRequested:
                    self.snapshot()
                    self.status('stopped', self.stop_reason or 'run_interrupted')
                except Exception as exc:
                    reason = str(exc) if isinstance(exc, bot.Halt) else type(exc).__name__
                    if any(s in reason for s in ('login', 'credentials', 'verification', 'challenge', 'account_id')):
                        self.close_account()
                    self.snapshot()
                    self.status('needs_review', reason)
                finally:
                    if command.get('action') in ('start', 'personal_download') and not self.closing.is_set():
                        self.requested_stop.clear()
                        bot.STOP.clear()
                    if command.get('action') == 'start' and self.state in ('ready', 'completed', 'stopped'):
                        self.cleanup_logs_if_safe()
                    command.clear()
                    self.busy.clear()
                    self.emit('idle')
                    if self.session_expired:
                        self.close_account()
                        self.status('signed_out', 'login_required')
        finally:
            self.closing.set()
            if self.title_thread:
                self.title_thread.join(timeout=2.5)
            self.mcp_enabled = False
            if self.library:
                self.library.close()
            if self.mcp_server:
                self.mcp_server.close()
            self.close_account()
            # Revocation happens immediately in the reader; its diagnostics must
            # finish before the terminal event, even with delayed disk output.
            self.control_failure_done.wait()
            self.emit('bye', reason=self.stop_reason, exit_code=self.exit_code)


def main():
    if sys.argv[1:] == ['--file-index-scan']:
        from task_followup import file_index_main
        return file_index_main()
    configure_tls()
    if sys.argv[1:] == ['--tls-probe']:
        result = tls_diagnostics()
        print(json.dumps(result), flush=True)
        return 0 if (result['ca_certificates'] > 0 and result['certificate_required'] and result['hostname_checked']) else 2
    if sys.argv[1:] == ['--storage-route-probe']:
        from urllib.error import HTTPError
        from urllib.request import Request
        results = []
        for bucket in sorted(bot.APPROVED_UPLOAD_HOSTS):
            url = 'https://' + bucket + '/'
            try:
                opener = bot.storage_opener(url, bot.APPROVED_UPLOAD_HOSTS)
                try:
                    response = opener.open(Request(url, method='HEAD'), timeout=15)
                except HTTPError as error:
                    response = error
                with response:
                    results.append(dict(host=bucket, status=response.status,
                                        ok=response.status in (200, 403) and
                                           response.headers.get('Server', '').lower() == 'aliyunoss'))
            except (OSError, ValueError, bot.Halt) as error:
                results.append(dict(host=bucket, ok=False, error=type(error).__name__))
        print(json.dumps(results), flush=True)
        return 0 if all(row['ok'] for row in results) else 2
    install_mutex = installer_guard('Engine')  # keep handle alive through every CLI mode
    os.umask(0o077)
    for stream in (sys.stdin, sys.stdout, sys.stderr):
        if hasattr(stream, 'reconfigure'):
            stream.reconfigure(encoding='utf-8')
    if len(sys.argv) > 1 and sys.argv[1] == 'mcp':
        return library_mcp.main(sys.argv[2:])
    if len(sys.argv) > 1 and sys.argv[1] == 'resolve':
        if os.environ.get('BOOKBRIDGE_OFFLINE_PROBE') == '1':
            from worker_probe import block_network
            block_network()
        return bot.cli()
    if len(sys.argv) > 1 and sys.argv[1] == 'personal-resolve':
        return personal_download.cli(sys.argv[2:])
    if len(sys.argv) > 1 and sys.argv[1] == 'metadata-resolve':
        return personal_download.cli(sys.argv[2:], metadata_only=True)
    if len(sys.argv) > 1 and sys.argv[1] == 'title-search':
        import title_search
        return title_search.cli(sys.argv[2:])
    offline = len(sys.argv) == 4 and sys.argv[1:3] == ['--offline-probe','--data-dir']
    if not offline and (len(sys.argv) != 3 or sys.argv[1] != '--data-dir'):
        print(json.dumps({'type': 'error', 'reason': 'data_directory_required'}), flush=True)
        return 2
    root = Path(sys.argv[-1])
    os.environ['BOOKBRIDGE_LOOKUP_STATE'] = str(root/'lookup-shared-v1')
    if offline:
        from worker_probe import make_worker
        worker = make_worker(DesktopWorker,root)
    else:
        worker = DesktopWorker(root)
    worker.lifecycle('engine_started', pid=os.getpid())
    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, lambda number, *_: worker.accept(
            {'action':'shutdown', 'source':'signal_'+signal.Signals(number).name}))
    reader = threading.Thread(target=read_commands, args=(worker,), daemon=True)
    reader.start()
    worker.serve()
    reader.join(timeout=1)
    diagnostic_event(worker.root/'engine-lifecycle.jsonl', 'engine_exited',
                     reason=worker.stop_reason or 'serve_finished', exit_code=worker.exit_code)
    return worker.exit_code


if __name__ == '__main__':
    sys.exit(main())
