"""Persistent personal library jobs. Free lookup is concurrent; site writes are serial.

The desktop engine alone ticks this queue. Nothing runs while the app is closed.
Only immutable user-approved job options survive restart, never account secrets.
"""
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import shutil
import threading
import time
import uuid
import assist_bot as bot

import personal_download as pd
import request_download as rd
import request_acceptance as ra
from paper_core import cached_crossref, doi_normalize, validate_pdf, parallel_metadata, plain_title
from zotero_durable import DurableZotero

TERMINAL = {'complete', 'cancelled', 'closed', 'review'}
TASK_FILTERS = ('all', 'missing_pdf', 'processing', 'waiting', 'acceptance', 'complete', 'review', 'stopped', 'closed')
PAGE_SIZE = 100
MAX_BATCH_DOIS = 30  # App admission limit, not an AbleSci bulk endpoint limit.
FAST_POLL_SECONDS = 3
MAX_RETRY_SECONDS = 300
LOGIN_ERRORS = {'request_login_required', 'login_required', 'saved_login_expired'}
RETRYABLE = {'request_transfer_failed', 'request_transfer_timeout', 'request_file_size_mismatch',
             'request_metadata_failed', 'lookup_timeout', 'lookup_failed', 'zotero_extension_required',
             'zotero_connection_failed', 'download_filesystem_error', 'request_status_unconfirmed'}


def parse_dois(value):
    values = value if isinstance(value, list) else re.split(r'[\s,;，；]+', value.strip()) if isinstance(value, str) else []
    if not values or len(values) > 100:
        raise pd.DownloadError('batch_doi_invalid')
    try:
        from request_inputs import classify
        result = list(dict.fromkeys(classify(v)['doi'] for v in values if v))
    except (ValueError, TypeError, KeyError, pd.DownloadError):
        raise pd.DownloadError('batch_doi_invalid') from None
    if not 1 <= len(result) <= MAX_BATCH_DOIS or any(len(v) > 512 for v in result):
        raise pd.DownloadError('batch_doi_invalid')
    return result


def compact_meta(meta, doi):
    if not isinstance(meta, dict) or meta.get('doi') != doi or not meta.get('title'):
        raise pd.DownloadError('request_metadata_failed')
    kind = str(meta.get('resource_type', meta.get('type', 'unknown'))).lower()
    if kind in ('dataset', 'component', 'software', 'database', 'image', 'sound', 'model', 'physicalobject'):
        raise pd.DownloadError('request_resource_not_article')
    result = {k: meta[k] for k in ('doi','title','authors','creators','year','date','journal','page_range',
            'volume','issue','article_number','issn','publisher','resource_type','metadata_source','metadata_schema') if k in meta}
    result['title'] = plain_title(result['title'])
    if not result['title']:
        raise pd.DownloadError('request_metadata_failed')
    return result


class Store:
    def __init__(self, root):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.db = sqlite3.connect(self.root / 'library-tasks.sqlite', timeout=5)
        self.db.execute('CREATE TABLE IF NOT EXISTS tasks (id TEXT PRIMARY KEY, account TEXT NOT NULL, doi TEXT NOT NULL, data TEXT NOT NULL)')
        self.db.execute('CREATE UNIQUE INDEX IF NOT EXISTS task_identity ON tasks(account,doi)')
        self.db.commit()

    def rows(self, owner=None):
        rows = self.db.execute('SELECT data FROM tasks' + (' WHERE account=?' if owner is not None else ''),
                               (owner,) if owner is not None else ()).fetchall()
        return [json.loads(row[0]) for row in rows]

    def get(self, ident):
        row = self.db.execute('SELECT data FROM tasks WHERE id=?', (ident,)).fetchone()
        if not row:
            raise pd.DownloadError('task_not_found')
        return json.loads(row[0])

    def save(self, task):
        self.db.execute('INSERT OR REPLACE INTO tasks VALUES (?,?,?,?)',
                        (task['id'], task['account'], task['doi'], json.dumps(task, ensure_ascii=False)))
        self.db.commit()

    def close(self):
        self.db.close()


class LibraryTasks:
    def __init__(self, root, emit, clock=time.time, bridge=None, lookup=pd.lookup):
        self.root, self.emit, self.clock = Path(root), emit, clock
        self.store = Store(root)
        self.bridge = bridge or DurableZotero()
        self.lookup = lookup
        self.pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix='personal-oa')
        self.futures = {}
        self.next_tick = 0
        self.last_snapshot = None
        self.repair_pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix='bibliography')
        self.repair_future = None
        self.view_filter, self.view_page = 'all', 0
        self.view_lock = threading.RLock()
        self.view_cache = None
        self.repair_stop = threading.Event()
        # Metadata/import writes use DOI/key reconciliation; never blind creation.
        for task in self.store.rows():
            # Existing queues may contain Crossref inline markup. Only normalize
            # display/bibliographic text; keep destination, budget and receipts.
            metadata = task.get('metadata')
            if isinstance(metadata, dict) and isinstance(metadata.get('title'), str):
                clean = plain_title(metadata['title'])
                if clean and clean != metadata['title']:
                    task['metadata'] = dict(metadata, title=clean)
                    task['title'] = clean
                    self.store.save(task)
            # v0.2.5 treated any non-waiting badge without a link as closed.
            # Re-read the original post once; never reset its spend or POST receipt.
            if (task['state'] == 'closed' and task.get('reason') == 'request_closed_without_pdf'
                    and task.get('request_id') and not task.get('closure_verified')):
                task.update(state='waiting', reason='request_status_recheck',
                            wait_until=task.get('wait_until', self.clock()))
            if task['state'] == 'retrieving':
                task['state'] = 'queued'
            if task['state'] not in TERMINAL:
                task['next_check'] = self.clock()
                self.store.save(task)

    @staticmethod
    def needs_acceptance(task):
        return (task['state'] == 'complete' and task.get('mode') == 'zotero'
                and task.get('request_id') and task.get('attachment_key')
                and task.get('auto_accept', True) is True
                and task.get('acceptance') not in ('confirmed', 'review'))

    def acceptance_step(self, task, site, owner, stop):
        try:
            if not site or owner != task['account']:
                raise pd.DownloadError('request_login_required')
            # Legacy receipts retain the original app staging path after cleanup.
            # Never infer a file ID from DOI, title, or website ordering alone.
            source = Path(task.get('pdf', ''))
            expected = self.root/'library-staging'/task['id']
            match = re.fullmatch(r'ablesci-([A-Za-z0-9]{4,20})\.pdf', source.name)
            file_id = task.get('source_file_id')
            if not file_id and source.parent == expected and match:
                file_id = match[1]
            if not file_id:
                raise pd.DownloadError('request_acceptance_file_changed')
            self._binding(task)
            digest = self.bridge.verify_receipt(task)
            requests = rd.Requests(self.root/'accounts'/owner/'personal-requests',site,owner,stop)
            try:
                task['acceptance'] = ra.confirm(requests,task,file_id,digest)
            finally:
                requests.close()
            task.update(acceptance_reason='', acceptance_failures=0)
            # Only a confirmed readback releases jobs blocked by this gate.
            # Their existing request journal still prevents ambiguous re-posts.
            for blocked in self.store.rows(owner):
                if (blocked['state'] == 'review' and blocked.get('reason') == 'request_pending_acceptance'
                        and not blocked.get('request_id')):
                    blocked.update(state='free_miss',reason='',failures=0,next_check=self.clock())
                    self.store.save(blocked)
        except Exception as exc:
            reason = str(exc) if isinstance(exc,(pd.DownloadError,bot.Halt)) else 'request_acceptance_review'
            retry = reason in LOGIN_ERRORS or reason in RETRYABLE or reason.startswith('site_') or reason in (
                'request_acceptance_uncertain','zotero_import_pending')
            task.update(acceptance='pending' if retry else 'review', acceptance_reason=reason)
            failures=task.get('acceptance_failures',0)+1
            task.update(acceptance_failures=failures,
                        acceptance_next_check=self.clock()+min(MAX_RETRY_SECONDS,60*2**min(failures-1,3)))
        self.store.save(task)

    def resume_after_login(self, owner):
        """Wake this account's existing polls, not new posts or uncertain writes.

        Keep non-authentication backoff (e.g. rate limiting) intact. Called once
        after verified login on the owning worker thread; tick performs serial IO.
        """
        now = self.clock()
        for task in self.store.rows(owner):
            if self.needs_acceptance(task) and task.get('acceptance_reason','') in LOGIN_ERRORS | {''}:
                task.update(acceptance_next_check=now,acceptance_reason='',acceptance_failures=0)
                self.store.save(task)
            if (task['state'] not in ('waiting', 'awaiting_pdf') or not task.get('request_id')
                    or task.get('reason', '') not in LOGIN_ERRORS | {'', 'request_status_recheck'}):
                continue
            task['next_check'] = now
            if task.get('reason') in LOGIN_ERRORS:
                task.update(reason='', failures=0)
            self.store.save(task)
        self.next_tick = 0
        self.snapshot(owner)

    def stage(self, task):
        if not re.fullmatch(r'[0-9a-f]{32}', task['id']):
            raise pd.DownloadError('task_not_found')
        path = self.root / 'library-staging' / task['id']
        if path.is_symlink() or path.parent.is_symlink():
            raise pd.DownloadError('download_filesystem_error')
        path.mkdir(parents=True, exist_ok=True, mode=0o700)
        return path

    @classmethod
    def category(cls, task):
        state = task['state']
        if state == 'complete':
            if task.get('acceptance_reason') == 'request_acceptance_stopped':
                return 'stopped'
            if task.get('acceptance') == 'review':
                return 'review'
            if cls.needs_acceptance(task):
                return 'acceptance'
            return 'complete'
        return {'waiting':'waiting', 'awaiting_pdf':'waiting', 'review':'review',
                'cancelled':'stopped', 'closed':'closed'}.get(state, 'processing')

    def set_view(self, owner, category='all', page=0):
        # Presentation only: no retry, cancellation, website or Zotero operation.
        if category not in TASK_FILTERS or type(page) is not int or page < 0:
            raise pd.DownloadError('invalid_command')
        with self.view_lock:
            self.view_filter, self.view_page = category, page
        self.snapshot(owner)

    def cached_view(self, owner, category='all', page=0):
        """Reader-thread fast path: immutable presentation cache, no SQLite or IO."""
        if category not in TASK_FILTERS or type(page) is not int or page < 0:
            raise pd.DownloadError('invalid_command')
        with self.view_lock:
            if self.view_cache is None or self.view_cache[0] != owner:
                return False
            self.view_filter, self.view_page = category, page
            self._emit_view(owner, self.view_cache[1])
            return True

    @staticmethod
    def missing_pdf(task):
        if task.get('mode') == 'zotero':
            return not task.get('attachment_key') or not Path(task.get('path','')).is_file()
        return task.get('state') != 'complete' or not Path(task.get('path','')).is_file()

    def snapshot(self, owner):
        rows = self.store.rows(owner)
        # Filesystem checks and database reads stay on the owning worker thread.
        rows = [dict(r, _missing_pdf=self.missing_pdf(r)) for r in rows]
        with self.view_lock:
            self.view_cache = (owner, rows)
            self._emit_view(owner, rows)

    def _emit_view(self, owner, rows):
        from app_presentation import library_task_label
        counts = {key:0 for key in TASK_FILTERS}
        counts['all'] = len(rows)
        counts['missing_pdf'] = sum(r['_missing_pdf'] for r in rows)
        for row in rows:
            counts[self.category(row)] += 1
        selected = [r for r in rows if self.view_filter == 'all' or self.category(r) == self.view_filter
                    or (self.view_filter == 'missing_pdf' and r['_missing_pdf'])]
        selected.sort(key=lambda r:(self.category(r) in ('complete','stopped','closed'), -r['created'], r['id']))
        self.view_page = min(self.view_page, max(0,(len(selected)-1)//PAGE_SIZE))
        start = self.view_page*PAGE_SIZE
        visible = [{k:(r[k][:300] if isinstance(r[k],str) else r[k]) for k in
                  ('id', 'doi', 'state', 'reason', 'title', 'item_key', 'request_id', 'next_check', 'reserved',
                   'site_status', 'site_badge', 'acceptance', 'acceptance_reason', 'metadata_reason', 'failure_stage') if k in r}
                  | {'category':self.category(r), 'tracking_acceptance':bool(self.needs_acceptance(r))}
                  for r in selected[start:start+PAGE_SIZE]]
        for task in visible:
            task['display_state'] = library_task_label(task)
        payload = dict(tasks=visible,total=len(rows),counts=counts,filter=self.view_filter,
                       page=self.view_page,filtered_total=len(selected))
        fingerprint = json.dumps([owner,payload],sort_keys=True)
        if fingerprint != self.last_snapshot:
            self.emit('library_tasks', scope='request', **payload)
            self.last_snapshot = fingerprint

    def submit(self, command, owner, balance=None):
        dois = parse_dois(command.get('dois', command.get('doi', '')))
        paid = command.get('enable_request', True) is True
        if paid and not owner:
            raise pd.DownloadError('request_login_required')
        if paid and len(dois) > 1 and (type(balance) is not int or balance <= 1000):
            raise pd.DownloadError('batch_balance_required')
        settings = rd.options(command)
        total = command.get('batch_cap', settings['cap'])
        if type(total) is not int or not 10 <= total <= 10000:
            raise pd.DownloadError('batch_budget_invalid')
        mode = command.get('destination_mode', 'local')
        collection = command.get('zotero_collection', '') if mode == 'zotero' else ''
        if mode == 'zotero':
            binding = self.bridge.probe(collection)
        elif mode == 'local':
            folder = Path(command.get('destination', '')).expanduser()
            if not folder.is_absolute() or not folder.is_dir() or not os.access(folder, os.W_OK):
                raise pd.DownloadError('invalid_download_directory')
            binding = {}
        else:
            raise pd.DownloadError('invalid_destination_mode')
        account = owner or 'local'
        rows = self.store.rows(account)
        if len(rows) + len(dois) > 10000 or sum(r['state'] not in TERMINAL for r in rows) + len(dois) > 1000:
            raise pd.DownloadError('task_queue_full')
        existing = {r['doi']:r for r in rows}
        # Reject conflicting destinations for active/recovered records. Never silently move an existing job.
        for doi in dois:
            old = existing.get(doi)
            if old and (old['mode'] != mode
                        or (mode == 'zotero' and old.get('collection') != collection)
                        or (mode == 'local' and old['destination'] != str(folder.resolve()))):
                raise pd.DownloadError('task_destination_conflict')
        batch = uuid.uuid4().hex
        ids = []
        for doi in dois:
            old = existing.get(doi)
            if old:
                # Re-submission cannot reset a spent budget, terminal uncertainty or receipt.
                ids.append(old['id'])
                continue
            now = self.clock()
            task = dict(id=uuid.uuid4().hex, batch=batch, batch_cap=total, batch_size=len(dois),
                        account=account, doi=doi, mode=mode, collection=collection,
                        destination=str(folder.resolve()) if mode == 'local' else '', binding=binding,
                        paid=paid, settings=settings, state='queued', created=now, next_check=now,
                        reserved=0, failures=0)
            source = command.get('_resolved_input_pdfs', {}).get(doi)
            if source:
                path = Path(source['pdf']).resolve()
                if not path.is_relative_to((self.root/'input-staging').resolve()):
                    raise pd.DownloadError('download_identity_failed')
                task.update(input_pdf=str(path), metadata=compact_meta(source['metadata'],doi))
            self.store.save(task)
            ids.append(task['id'])
        self.snapshot(account)
        return ids

    def cancel(self, ident, owner):
        task = self.store.get(ident)
        if task['account'] != (owner or 'local'):
            raise pd.DownloadError('task_not_found')
        if task['state'] == 'complete' and self.needs_acceptance(task):
            task.update(auto_accept=False, acceptance='review', acceptance_reason='request_acceptance_stopped')
            self.store.save(task)
            self.snapshot(task['account'])
            return
        if task['state'] in TERMINAL:
            return
        if ident in self.futures:
            self.futures[ident][1].set()
        task.update(state='cancelled', reason='download_cancelled')
        self.store.save(task)
        self.snapshot(task['account'])

    def retry(self, ident, owner):
        task = self.store.get(ident)
        if task['account'] != (owner or 'local'):
            raise pd.DownloadError('task_not_found')
        if task['state'] not in ('review','cancelled','closed'):
            return
        task['state'] = ('importing' if task.get('pdf') else 'waiting' if task.get('request_id')
                         else 'queued')
        task.update(next_check=self.clock(), reason='', failure_stage='', failures=0)
        self.store.save(task)
        self.snapshot(task['account'])

    def _lookup(self, task, stop):
        cache = self.stage(task)
        if task.get('input_pdf'):
            source = Path(task['input_pdf'])
            if (source.is_symlink() or not source.resolve().is_relative_to((self.root/'input-staging').resolve())
                    or not source.is_file()):
                raise pd.DownloadError('download_identity_failed')
            target = cache/'provided.pdf'
            shutil.copyfile(source, target)
            return dict(result=dict(pdf=str(target),metadata=task['metadata']), metadata=task['metadata'])
        if task['mode'] == 'zotero' and hasattr(self.bridge, 'existing_pdf'):
            meta, _ = cached_crossref(cache, task['doi'])
            compact_meta(meta, task['doi'])
            found = self.bridge.existing_pdf(meta)
            if found:
                target = cache/'existing.pdf'
                shutil.copyfile(found['path'], target)
                return dict(result=dict(pdf=str(target),metadata=meta), metadata=compact_meta(meta,task['doi']))
        try:
            result = self.lookup(cache, task['doi'], stop)
            return dict(result=result, metadata=compact_meta(result['metadata'], task['doi']))
        except pd.DownloadError as exc:
            if str(exc) not in ('no_verified_pdf', 'lookup_timeout', 'lookup_failed'):
                raise
            if stop.is_set():
                raise pd.DownloadError('download_cancelled')
            meta, _ = cached_crossref(cache, task['doi'])
            return dict(result=None, metadata=compact_meta(meta, task['doi']))

    def _binding(self, task):
        current = self.bridge.probe(task['collection'])
        if current.get('instance') != task['binding'].get('instance'):
            raise pd.DownloadError('zotero_item_changed')

    def _ensure_metadata(self, task):
        if task['mode'] == 'zotero':
            self._binding(task)
            task['item_key'] = self.bridge.ensure(task['metadata'], task['collection'], task.get('item_key'))
            self.store.save(task)

    def repair_metadata_tick(self, owner):
        # One background metadata read; all Zotero writes remain on owner thread.
        if not owner or not hasattr(self.bridge,'repair'):
            return
        if self.repair_future:
            ident, future = self.repair_future
            if not future.done():
                return
            self.repair_future = None
            task = self.store.get(ident)
            if task['account'] != owner or task['state'] == 'cancelled':
                return
            try:
                meta = compact_meta(future.result(), task['doi'])
                self._binding(task)
                receipt = self.bridge.repair(meta,task['collection'],task['item_key'])
                # Keep validation provenance for the original downloaded PDF.
                task.update(metadata_revision=3, metadata_reason='')
                if isinstance(receipt,dict) and isinstance(receipt.get('locator_mapping'),dict):
                    mapping = receipt['locator_mapping']
                    task['locator_mapping'] = {k:str(mapping.get(k,''))[:2000]
                        for k in ('pages_before','pages_after','number')}
            except Exception as exc:
                reason = str(exc) if isinstance(exc,pd.DownloadError) else 'request_metadata_failed'
                task.update(metadata_reason=reason, metadata_retry=self.clock()+MAX_RETRY_SECONDS)
            self.store.save(task)
            return
        for task in self.store.rows(owner):
            if (task.get('mode') == 'zotero' and task.get('item_key') and task['state'] != 'cancelled'
                    and task.get('metadata_revision',0) < 3 and task.get('metadata_retry',0) <= self.clock()):
                self.repair_future = (task['id'], self.repair_pool.submit(pd.metadata_lookup,self.stage(task),task['doi'],self.repair_stop))
                return

    def _deliver(self, task, result):
        source = Path(result['pdf']).resolve()
        if not source.is_relative_to(self.stage(task).resolve()) or result['metadata']['doi'] != task['doi']:
            raise pd.DownloadError('download_identity_failed')
        validation = validate_pdf(source, task['metadata'])
        if validation['status'] not in ('verified', 'probably_correct'):
            raise pd.DownloadError('download_identity_failed')
        task.update(state='importing', pdf=str(source), source_sha256=validation['sha256'])
        match = re.fullmatch(r'ablesci-([A-Za-z0-9]{4,20})\.pdf', source.name)
        if match and task.get('request_id'):
            task['source_file_id'] = match[1]
        self.store.save(task)
        if task['mode'] == 'zotero':
            self._ensure_metadata(task)
            delivered = self.bridge.attach(source, task['metadata'], task['collection'], task['item_key'])
            task['attachment_key'] = delivered['zotero_attachment']
            task['path'] = delivered['path']
        else:
            target, _ = pd.save_verified(source, Path(task['destination']), task['doi'], validation['sha256'])
            task['path'] = str(target)
        task.update(state='complete', reason='', pages=validation['pages'])
        if task['mode'] == 'zotero' and task.get('request_id'):
            task.update(acceptance='pending', acceptance_next_check=self.clock())
        self.store.save(task)  # Commit destination receipt BEFORE removing staging.
        self._cleanup(task)

    def _cleanup(self, task):
        # Only exact, app-owned per-task files. No user PDFs, library files or records.
        folder = self.stage(task)
        paths = [p for p in folder.rglob('*') if p.is_file() and not p.is_symlink()]
        self.emit('library_cleanup', scope='request', task_id=task['id'],
                  paths=[str(p) for p in paths], count=len(paths), bytes=sum(p.stat().st_size for p in paths))
        for path in paths:
            path.unlink()

    def _settings(self, task, requests):
        # Sum the authoritative request ledger, including writes whose replies were lost.
        other = sum(requests.load(r['doi'])['reserved'] for r in self.store.rows(task['account'])
                    if r['batch'] == task['batch'] and r['id'] != task['id'])
        settings = dict(task['settings'], batch=task['batch_size'] > 1)
        settings['cap'] = min(settings['cap'], task['batch_cap'] - other)
        return settings

    def _site_step(self, task, site, owner, stop):
        if not site or owner != task['account']:
            raise pd.DownloadError('request_login_required')
        requests = rd.Requests(self.root/'accounts'/owner/'personal-requests', site, owner, stop)
        try:
            settings = self._settings(task, requests)
            if task['state'] in ('free_miss', 'posting'):
                task['state'] = 'posting'
                self.store.save(task)
                job = requests.ensure(task['metadata'], settings)
                task.update(request_id=job['request_id'], reserved=job['reserved'], state='waiting',
                            wait_until=self.clock() + task['settings']['seconds'], next_check=self.clock())
                self.store.save(task)
                return
            job = requests.load(task['doi'])
            # Never create new posts in a poll, even if a local receipt is damaged.
            if not job.get('request_id') or job['request_id'] != task.get('request_id'):
                raise pd.DownloadError('request_identity_mismatch')
            # Recover an already received complete PDF before removing/re-fetching
            # it. Restrict recovery to acknowledged files from this exact request.
            if task.get('reason') == 'request_file_size_mismatch':
                for file_id, receipt in job.get('files', {}).items():
                    if not re.fullmatch(r'[A-Za-z0-9]{4,20}', file_id) or receipt.get('token_uncertain'):
                        continue
                    candidate = self.stage(task) / ('ablesci-' + file_id + '.pdf')
                    if rd.recoverable_size_mismatch(candidate, task['metadata']):
                        self.emit('download_size_reconciled', scope='request', doi=task['doi'],
                                  actual=candidate.stat().st_size, validation='strict_pdf_identity')
                        self._deliver(task, dict(pdf=str(candidate), metadata=task['metadata']))
                        return
            # Metadata import does not depend on the website answering the deadline poll.
            if self.clock() >= task['wait_until'] and not task.get('item_key'):
                self._ensure_metadata(task)
            self._cleanup_partial_transfer(task)
            result = requests.poll_once(self.stage(task), job, task['metadata'], settings)
            task['reserved'] = job['reserved']
            task.update(failures=0, reason='')
            if result:
                self._deliver(task, result)
            elif self.clock() >= task['wait_until']:
                if not task.get('item_key'):
                    self._ensure_metadata(task)
                task.update(state='awaiting_pdf', next_check=self.clock()+600, reason='')
                self.store.save(task)
            else:
                # Schedule from completion, never overlap reads or catch up in bursts.
                task['next_check'] = min(self.clock()+FAST_POLL_SECONDS, task['wait_until'])
                self.store.save(task)
        finally:
            # Transfer/POST errors still leave conservative per-task reservations visible.
            receipt = requests.load(task['doi'])
            task['reserved'] = receipt['reserved']
            observed = receipt.get('observed_status', {})
            task['site_status'] = observed.get('status', '')
            task['site_badge'] = observed.get('badge', '')
            task['closure_verified'] = observed.get('status') == 'closed'
            self.store.save(task)
            requests.close()

    def _cleanup_partial_transfer(self, task):
        for path in self.stage(task).glob('ablesci-*.pdf'):
            if task.get('pdf') == str(path):
                continue
            self.emit('library_cleanup', scope='request', paths=[str(path)], count=1, bytes=path.stat().st_size)
            path.unlink()

    def _error(self, task, exc):
        reason = str(exc) if isinstance(exc, (pd.DownloadError, bot.Halt)) else type(exc).__name__
        task['reason'] = reason[:100]
        task['failure_stage'] = task['state']
        self.emit('library_failure', scope='request', task_id=task['id'],
                  stage=task['failure_stage'], reason=task['reason'],
                  has_request=bool(task.get('request_id')), has_pdf=bool(task.get('pdf')))
        task['failures'] += 1
        if reason == 'request_closed_without_pdf':
            task['state'] = 'closed'
        elif reason == 'download_cancelled':
            task['state'] = 'cancelled'
        elif reason == 'request_status_unconfirmed':
            task['next_check'] = self.clock()+min(60, 15 * 2**min(task['failures']-1, 2))
        elif reason in RETRYABLE or reason.startswith('site_') or reason in LOGIN_ERRORS:
            # Keep phase + bounded backoff; no reset of POST/token uncertainty receipts.
            task['next_check'] = self.clock()+min(MAX_RETRY_SECONDS, 60 * 2**min(task['failures']-1, 3))
            if task['state'] == 'retrieving':
                task['state'] = 'queued'
        else:
            task['state'] = 'review'
        self.store.save(task)

    def tick(self, site=None, owner=None, stopped=None):
        if stopped and stopped.is_set():
            return
        if self.clock() < self.next_tick:
            return
        self.next_tick = self.clock()+1
        # Drain completed free lookups. Never mutate SQLite from child threads.
        for ident, (future, event) in list(self.futures.items()):
            if stopped and stopped.is_set():
                break
            if not future.done():
                continue
            del self.futures[ident]
            task = self.store.get(ident)
            if task['state'] == 'cancelled':
                self._cleanup(task)
                continue
            try:
                outcome = future.result()
                task['metadata'] = outcome['metadata']
                task['title'] = outcome['metadata']['title']
                if outcome['result']:
                    self._deliver(task, outcome['result'])
                elif task['paid']:
                    task.update(state='free_miss', next_check=self.clock())
                    self.store.save(task)
                else:
                    self._ensure_metadata(task)
                    task.update(state='review', reason='no_verified_pdf')
                    self.store.save(task)
            except Exception as exc:
                if not (stopped and stopped.is_set()):
                    self._error(task, exc)
        eligible = sorted((r for r in self.store.rows() if r['state'] not in TERMINAL
                           and r['account'] in ('local', owner) and r.get('next_check', 0) <= self.clock()),
                          key=lambda r:r.get('next_check', 0))
        # Free lookup can run in parallel with assisting; TWO bounded subprocesses.
        for task in eligible:
            if stopped and stopped.is_set():
                break
            if task['state'] != 'queued' or len(self.futures) >= 2:
                continue
            if sum(p.stat().st_size for p in (self.root/'library-staging').rglob('*') if p.is_file()) > 256*1024*1024:
                self._error(task, pd.DownloadError('zotero_recovery_full'))
                continue
            task['state'] = 'retrieving'
            self.store.save(task)
            event = threading.Event()
            self.futures[task['id']] = (self.pool.submit(self._lookup, task, event), event)
        # One bounded site step at a safe checkpoint, not a five-minute blocking loop.
        # Completion confirmation uses its own retry clock and never changes PDF
        # completion, import keys or budget. All operations stay on this thread.
        if site and owner and not (stopped and stopped.is_set()):
            completed = sorted((r for r in self.store.rows(owner) if self.needs_acceptance(r)
                                and r.get('acceptance_next_check',0) <= self.clock()),
                               key=lambda r:r.get('acceptance_next_check',0))
            if completed:
                self.acceptance_step(completed[0],site,owner,stopped or threading.Event())
                self.snapshot(owner)
                return
        for task in eligible:
            if stopped and stopped.is_set():
                break
            try:
                if task['state'] == 'importing':
                    self._deliver(task, dict(pdf=task['pdf'], metadata=task['metadata']))
                elif task['state'] in ('free_miss', 'posting', 'waiting', 'awaiting_pdf'):
                    self._site_step(task, site, owner, stopped or threading.Event())
                else:
                    continue
            except Exception as exc:
                self._error(task, exc)
            break
        self.snapshot(owner or 'local')

    def request_close(self):
        # No DB access or joins here: safe on the command reader thread.
        self.repair_stop.set()
        for _, event in list(self.futures.values()):
            event.set()

    def close(self):
        self.request_close()
        self.pool.shutdown(wait=True, cancel_futures=True)
        self.repair_pool.shutdown(wait=True, cancel_futures=True)
        self.store.close()
