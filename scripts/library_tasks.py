"""Persistent personal library jobs. Free lookup is concurrent; site writes are serial.

The desktop engine alone ticks this queue, including while its window is hidden.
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
from product_contract import RELEASE
from task_followup import (RECONCILE_SECONDS, UNCERTAIN_REASONS, HUMAN_REASONS,
    atomic_json, LocalPDFIndex, OwnRequestIndex, observed_request, verified_candidate)

TERMINAL = {'complete', 'cancelled', 'closed', 'review'}
TASK_FILTERS = ('current', 'history', 'all', 'missing_pdf', 'processing', 'waiting', 'acceptance', 'complete', 'review', 'stopped', 'closed')
PAGE_SIZE = 100
STAGING_LIMIT = 256 * 1024 * 1024
MAX_BATCH_DOIS = 30  # App admission limit, not an AbleSci bulk endpoint limit.
FAST_POLL_SECONDS = 3
MAX_RETRY_SECONDS = 300
LOGIN_ERRORS = {'request_login_required', 'login_required', 'saved_login_expired', 'request_official_login_required'}
RETRYABLE = {'request_transfer_failed', 'request_transfer_timeout', 'request_file_size_mismatch',
             'request_metadata_failed', 'lookup_timeout', 'lookup_failed', 'zotero_extension_required',
             'zotero_connection_failed', 'zotero_service_unavailable', 'download_filesystem_error', 'request_status_unconfirmed',
             'local_pdf_check_timeout'}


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
    def __init__(self, root, clock=time.time):
        self.root = Path(root)
        self.clock = clock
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
        prior = self.db.execute('SELECT data FROM tasks WHERE id=?', (task['id'],)).fetchone()
        before = json.loads(prior[0]) if prior else None
        keys = ('state','reason','site_status','acceptance','path','request_id',
                'pending_action','automation_paused','archived_at')
        changed = {k:task.get(k) for k in keys if before and before.get(k)!=task.get(k)}
        if before is None:
            task.setdefault('last_activity_at', task.get('created', self.clock()))
        elif changed:
            task['last_activity_at'] = self.clock()
            history = list(task.get('history', []))[-29:]
            history.append(dict(at=self.clock(), version=RELEASE['engine_version'], changes=changed))
            task['history'] = history
        self.db.execute('INSERT OR REPLACE INTO tasks VALUES (?,?,?,?)',
                        (task['id'], task['account'], task['doi'], json.dumps(task, ensure_ascii=False)))
        self.db.commit()

    def close(self):
        self.db.close()


class LibraryTasks:
    def __init__(self, root, emit, clock=time.time, bridge=None, lookup=pd.lookup):
        self.root, self.emit, self.clock = Path(root), emit, clock
        self.store = Store(root, clock=clock)
        self.bridge = bridge or DurableZotero()
        self.lookup = lookup
        self.pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix='personal-oa')
        self.futures = {}
        self.next_tick = 0
        self.last_snapshot = None
        self.repair_pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix='bibliography')
        self.repair_future = None
        self.view_filter, self.view_page = 'current', 0
        self.view_lock = threading.RLock()
        self.view_cache = None
        self.repair_stop = threading.Event()
        self.followup_path = self.root/'followup-policy.json'
        try:
            self.followup_policy = json.loads(self.followup_path.read_text(encoding='utf-8'))
            if not isinstance(self.followup_policy,dict): raise ValueError()
        except (OSError,ValueError):
            self.followup_policy = {}
        self.file_index = LocalPDFIndex()
        self.request_index = OwnRequestIndex()
        self.reconcile_requests = {}
        self.reconcile_cursor = {}
        # Metadata/import writes use DOI/key reconciliation; never blind creation.
        existing = self.store.rows()
        self.reclaim_lookup_cache(existing)
        for task in existing:
            if (task['state'] == 'review' and task.get('failure_stage') == 'queued'
                    and task.get('reason') == 'zotero_recovery_full' and not self.critical(task)
                    and not task.get('pending_action') and not task.get('pdf')):
                task.update(state='queued', reason='', check_result_reason='', check_status='queued')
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
            if task.get('reason') and not task.get('last_error'):
                task['last_error'] = dict(reason=task['reason'])
            self._policy(task['account'], legacy=True)
            task.setdefault('reconcile_next_check', self.clock())
            if (task['state']=='closed' and task.get('reason')=='request_closed_without_pdf'
                    and task.get('closure_verified') is not True):
                task.update(state='review',reason='request_status_recheck')
            if task['state'] == 'retrieving':
                task['state'] = 'queued'
            if task['state'] not in TERMINAL:
                task['next_check'] = self.clock()
            self.store.save(task)

    def _policy(self, owner, legacy=False):
        account = owner or 'local'
        if account not in self.followup_policy:
            self.followup_policy[account] = dict(paused=False,
                auto_resume_enabled=not legacy, observation_pending=bool(legacy), view='current')
            atomic_json(self.followup_path,self.followup_policy)
        return self.followup_policy[account]

    @staticmethod
    def critical(task):
        return (task.get('write_uncertain') is True
                or task.get('reason') in UNCERTAIN_REASONS
                or task.get('acceptance') in ('pending','confirming','review')
                   and task.get('acceptance_reason') != 'request_acceptance_stopped'
                or task.get('pending_action') in ('confirm_request','resolve_receipt'))

    @classmethod
    def current(cls, task):
        return cls.critical(task) or (not task.get('archived_at')
            and cls.category(task) not in ('complete','stopped','closed'))

    @classmethod
    def can_archive(cls, task):
        # An explicitly archived completed job may have a missing/moved file or
        # unavailable connector. Unknown writes and acceptance remain protected.
        return not cls.critical(task) and task.get('state') in ('complete','cancelled','closed')

    def _owned(self, task_ids, owner):
        rows = self.store.rows(owner or 'local')
        if task_ids is None:
            return rows
        if not isinstance(task_ids,list) or len(task_ids)>100 or any(not isinstance(i,str) for i in task_ids):
            raise pd.DownloadError('invalid_command')
        by_id = {t['id']:t for t in rows}
        if any(ident not in by_id for ident in task_ids):
            raise pd.DownloadError('task_not_found')
        return [by_id[ident] for ident in dict.fromkeys(task_ids)]

    def status_summary(self, owner):
        rows = self.store.rows(owner or 'local')
        policy = self._policy(owner)
        return self._summary(rows,policy)

    def _summary(self,rows,policy):
        return dict(current=sum(self.current(t) for t in rows),
            history=sum(not self.current(t) for t in rows),
            needs_action=sum(self.needs_user_action(t) for t in rows if self.current(t)),
            paused=bool(policy.get('paused') or not policy.get('auto_resume_enabled')),
            paused_tasks=sum(bool(t.get('automation_paused')) for t in rows),
            auto_resume_enabled=bool(policy.get('auto_resume_enabled')),
            observation_pending=bool(policy.get('observation_pending')))

    @staticmethod
    def needs_user_action(task):
        reason=task.get('pending_action') or task.get('acceptance_reason') or task.get('reason','')
        return (reason != 'zotero_service_unavailable' and task.get('check_status') not in ('queued','checking','waiting') and
                (reason in HUMAN_REASONS | {'download_filesystem_error','confirm_request',
                    'request_settings_required','zotero_connection_failed'} or reason.startswith('zotero_')))

    def reconcile(self, task_ids=None, owner=None, observe_only=False):
        rows = self._owned(task_ids, owner)
        selected = [t for t in rows if t['state'] not in ('cancelled','closed') and not t.get('archived_at')]
        for task in selected:
            self.reconcile_requests[task['id']] = bool(observe_only)
            task.update(reconcile_next_check=self.clock(),check_status='queued')
            self.store.save(task)
        self.next_tick=0
        self.snapshot(owner or 'local')
        return dict(scheduled=[t['id'] for t in selected],
                    skipped=[t['id'] for t in rows if t not in selected], observe_only=bool(observe_only))

    def archive(self, task_ids, owner):
        rows = self._owned(task_ids,owner)
        changed, skipped = [], []
        for task in rows:
            if not self.can_archive(task):
                skipped.append(task['id']); continue
            if not task.get('archived_at'):
                task['archived_at'] = self.clock()
                self.store.save(task); changed.append(task['id'])
        self.snapshot(owner or 'local')
        return dict(changed=changed, skipped=skipped)

    def restore(self, task_ids, owner):
        rows = self._owned(task_ids,owner)
        changed=[]
        for task in rows:
            if task.pop('archived_at',None):
                self.store.save(task); changed.append(task['id'])
        self.snapshot(owner or 'local')
        return dict(changed=changed)

    def pause(self, owner, paused=True, task_ids=None):
        if type(paused) is not bool: raise pd.DownloadError('invalid_command')
        if task_ids is None:
            policy=self._policy(owner)
            policy['paused']=paused
            if not paused and not policy.get('observation_pending'):
                policy['auto_resume_enabled']=True
                for task in self.store.rows(owner or 'local'):
                    if task['state']=='review':
                        task['reconcile_next_check']=self.clock();self.store.save(task)
            atomic_json(self.followup_path,self.followup_policy)
            changed=[]
        else:
            changed=[]
            for task in self._owned(task_ids,owner):
                if task.get('automation_paused',False)!=paused:
                    task['automation_paused']=paused; self.store.save(task);changed.append(task['id'])
        self.snapshot(owner or 'local')
        return dict(changed=changed, **self.status_summary(owner))

    def _may_execute(self, task):
        policy=self._policy(task['account'])
        return (not policy.get('paused') and not task.get('automation_paused')
                and not task.get('archived_at')
                and not task.get('write_uncertain') and not task.get('external_cost_unknown')
                and (task.get('authorization_version') or policy.get('auto_resume_enabled')))

    def _observation_error(self, task, reason):
        task['pending_action'] = reason
        task['reconcile_next_check'] = self.clock()+RECONCILE_SECONDS
        task['last_checked_at'] = self.clock()
        task.update(check_completed_at=self.clock(),check_result_reason=reason)
        task['check_status']='needs_action' if self.needs_user_action(dict(task,check_status='')) else 'waiting'
        self.store.save(task)

    def _observation_done(self,task):
        task.update(check_completed_at=self.clock(),check_result_reason=task.get('pending_action')
            or task.get('acceptance_reason') or task.get('reason',''))
        task['check_status']='needs_action' if self.needs_user_action(dict(task,check_status='')) else 'checked'
        self.store.save(task)

    def _verified_free_completion(self,task,evidence,stop):
        """A delivered OA file needs no search for a post we never created."""
        if (task.get('state')!='complete' or not evidence or task.get('delivery_missing')
                or task.get('request_id') or task.get('source_file_id')
                or task.get('write_uncertain') or task.get('external_cost_unknown')
                or task.get('external_download_untracked') or task.get('reserved',0)
                or task.get('acceptance') or task.get('acceptance_reason')
                or task.get('pending_action') in ('confirm_request','resolve_receipt')
                or task.get('reason') in UNCERTAIN_REASONS-{'request_history_incomplete'}):
            return False
        account=task.get('account') or 'local'
        requests=rd.Requests(self.root/'accounts'/account/'personal-requests',None,account,stop)
        try:journal=requests.load(task['doi'])
        finally:requests.close()
        # Even an incomplete fee/write receipt requires the normal readback lane.
        if any(journal.get(key) for key in ('request_id','state','reserved','actual_reward','files','acceptance')):
            return False
        task.update(reason='',last_checked_at=self.clock(),
                    reconcile_next_check=self.clock()+RECONCILE_SECONDS)
        task.pop('pending_action',None)
        self._observation_done(task)
        return True

    def _observe(self, task, site, owner, stop, observe_only):
        """Observe file and website facts. Never call poll_once/ensure/attach."""
        now=self.clock()
        was_complete=task['state']=='complete'
        if (not was_complete and not observe_only and self._may_execute(task)
                and self._check_original(task)):
            self._observation_done(task)
            return True
        # Older builds conflated an unavailable connector with missing PDFs.
        # Missing delivery is asserted only after completed file/target reads.
        if was_complete and task.get('mode')=='zotero':task.pop('delivery_missing',None)
        meta=task.get('metadata')
        if not meta:
            meta=compact_meta(pd.metadata_lookup(self.stage(task),task['doi'],stop),task['doi'])
            task['metadata']=meta; task['title']=meta['title']
        evidence=None
        folders=[self.stage(task)]
        if task.get('mode')=='local':folders.insert(0,Path(task['destination']))
        verified,pending_files=self.file_index.candidates(folders,task['doi'],metadata=meta,
                                                         files=(task.get('path'),))
        distinct={v['sha256'] for v in verified}
        if len(distinct)>1:raise pd.DownloadError('download_identity_failed')
        if verified:evidence=verified[0]
        if pending_files and not evidence:
            task.update(reconcile_next_check=now+1,check_status='checking')
            if task.get('pending_action') not in ('confirm_request','resolve_receipt'):
                task['pending_action']='checking'
            self.store.save(task);return False
        if not evidence and task.get('mode')=='zotero' and task.get('item_key'):
            # Observation is restricted to this task's original target item.
            self._binding(task)
            if hasattr(self.bridge,'client'):
                item=self.bridge.client.call('/api/users/0/items/'+task['item_key'])
                if task['collection'] not in item.get('data',{}).get('collections',[]):
                    raise pd.DownloadError('zotero_item_changed')
                if task.get('reused_pdf'):
                    found=self.bridge.client.verified_attachment(item,meta,task.get('source_sha256'),allow_linked=True)
                else:
                    found=self.bridge.client.verified_attachment(item,meta,task.get('source_sha256'))
                if found:
                    evidence=verified_candidate(found['path'],meta)
                    if evidence:
                        task.update(path=found['path'],attachment_key=found['zotero_attachment'])
        if evidence:
            if task.get('source_sha256') and evidence['sha256']!=task['source_sha256']:
                raise pd.DownloadError('download_identity_failed')
            task['observed_pdf']=evidence
        if was_complete and not evidence:
            task['delivery_missing']=True
        if was_complete and evidence:
            if task['mode']=='local':
                if evidence.get('bound_directory')==task['destination']:
                    task.pop('delivery_missing',None)
                else:task['delivery_missing']=True
            else:
                self._binding(task)
                if self.bridge.verify_receipt(task)==evidence['sha256']:
                    task.pop('delivery_missing',None)
        if self._verified_free_completion(task,evidence,stop):
            return True
        request=None
        request_html=None
        requests=None
        try:
            if task.get('paid') or task.get('request_id') or task.get('receive_existing_only'):
                if not site or owner!=task['account']:
                    raise pd.DownloadError('request_login_required')
                requests=rd.Requests(self.root/'accounts'/owner/'personal-requests',site,owner,stop)
                journal=requests.load(task['doi'])
                post_uncertain=(journal.get('state')=='posting_uncertain'
                    or task.get('reason')=='request_post_uncertain')
                unknown_token=(task.get('reason')=='request_token_uncertain'
                    and not (journal.get('files') and all(
                        f.get('token_uncertain') is False for f in journal['files'].values())))
                unknown_acceptance=(task.get('reason')=='request_acceptance_uncertain'
                    and journal.get('acceptance',{}).get('state')!='confirmed')
                uncertain=(post_uncertain or unknown_token or unknown_acceptance
                    or any(f.get('token_uncertain') for f in journal.get('files',{}).values())
                    or journal.get('acceptance',{}).get('state')=='confirming')
                ident=task.get('request_id') or journal.get('request_id')
                if task.get('request_id') and journal.get('request_id') not in (None,'',task['request_id']):
                    raise pd.DownloadError('request_identity_mismatch')
                hint=task.get('existing_post_hint')
                if hint and ident and hint!=ident:
                    raise pd.DownloadError('request_identity_mismatch')
                ident=ident or hint
                if ident:
                    request_html=site.call('/assist/detail?id='+ident)
                    request=observed_request(request_html,ident,owner,task['doi'])
                else:
                    index=self.request_index
                    # Finish enumerating known originals before selecting one:
                    # a second same-DOI post must not be hidden by an early hit.
                    finished_incomplete=index.finished_with_missing_dois
                    if index.error and not finished_incomplete:
                        raise pd.DownloadError(index.error)
                    if not index.complete and not finished_incomplete:
                        task.update(reconcile_next_check=now+1,check_status='checking')
                        if task.get('pending_action') not in ('confirm_request','resolve_receipt'):
                            task['pending_action']='checking'
                        self.store.save(task);return False
                    matches=index.matches(task['doi'])
                    if len(matches)>1: raise pd.DownloadError('request_duplicate_review')
                    if matches:
                        item=matches[0]
                        ident=item['id']
                        request_html=site.call('/assist/detail?id='+ident)
                        request=observed_request(request_html,ident,owner,task['doi'])
                    elif index.error: raise pd.DownloadError(index.error)
                if request:
                    # A free lookup has finished and the app has not attempted a
                    # paid write. An already existing post is a pickup, even
                    # when the user submitted only its DOI through the desktop.
                    external_match=(task['state']=='free_miss' and task.get('official_delivery')
                        and not task.get('request_id') and not task.get('reserved')
                        and not task.get('external_cost_unknown') and not self.critical(task))
                    task.update(request_id=ident, site_status=request['site_status'],
                                site_badge=request['site_badge'],closure_verified=request['site_status'] in ('closed','finished'))
                    # DOI and authenticated owner establish the original post;
                    # titles can change between preprint and publication.
                    if ((task.get('receive_existing_only') or external_match)
                            and not any(journal.get(k) for k in ('request_id','state','files','reserved','actual_reward','acceptance'))
                            and not uncertain):
                        # The post predates this zero-cost pickup. Its independently
                        # observed reward does not belong to the application's batch.
                        journal.update(request_id=ident,state='waiting',external_reward=request.get('reward'),
                                       existing_post_pickup=True)
                        requests.save(journal)
                        task['prior_external_download_unknown']=bool(request['download_links'])
                    if journal.get('existing_post_pickup') and journal.get('request_id')==ident:
                        task.update(receive_existing_only=True,auto_accept=False)
                    if not journal.get('request_id'):
                        reward=request.get('reward')
                        if reward is None and journal.get('state')=='posting_uncertain':
                            reward=journal.get('actual_reward')
                        journal.update(request_id=ident,state='waiting')
                        if type(reward) is int and 0<=reward<=rd.MAX_PAPER_POINTS:
                            fast=sum(f.get('fast_reserved',0) for f in journal.get('files',{}).values())
                            journal.update(reserved=max(journal['reserved'],reward+fast),
                                           actual_reward=reward,external_reward_recorded=True)
                            task.pop('external_cost_unknown',None)
                        else:
                            task['external_cost_unknown']=True
                        if request.get('download_links') and not journal.get('files'):
                            # A manually downloaded/answered original can have
                            # fees outside our ledger; reward alone is not a
                            # complete receipt for that external activity.
                            task['external_cost_unknown']=True
                            task['external_download_untracked']=True
                        requests.save(journal)
                    if (task.get('external_cost_unknown') and not task.get('external_download_untracked')
                            and type(request.get('reward')) is int):
                        reward=request['reward']
                        if 0<=reward<=rd.MAX_PAPER_POINTS:
                            journal.update(reserved=max(journal['reserved'],reward+sum(
                                f.get('fast_reserved',0) for f in journal.get('files',{}).values())),
                                actual_reward=reward,external_reward_recorded=True)
                            task.pop('external_cost_unknown',None);requests.save(journal)
                    task['reserved']=max(task.get('reserved',0),journal.get('reserved',0))
                    # A uniquely observed original post settles only the POST
                    # uncertainty. It does not settle token/acceptance writes.
                    if journal.get('state')=='posting_uncertain':
                        journal['state']='waiting';requests.save(journal)
                    uncertain=(unknown_token or unknown_acceptance
                        or any(f.get('token_uncertain') for f in journal.get('files',{}).values())
                        or journal.get('acceptance',{}).get('state')=='confirming')
                    if journal.get('acceptance',{}).get('state')=='confirming' and request['site_status']=='finished':
                        old=journal['acceptance']
                        accepted,_=ra.file_control(request_html,old.get('file_id',''))
                        if accepted and old.get('file_id')==task.get('source_file_id') and old.get('sha256')==task.get('source_sha256'):
                            journal['acceptance']=dict(old,state='confirmed');requests.save(journal)
                            task['acceptance']='confirmed'
                            uncertain=(unknown_token or any(f.get('token_uncertain') for f in journal.get('files',{}).values()))
                task['write_uncertain']=bool(uncertain)
                if uncertain:
                    raise pd.DownloadError('request_post_uncertain')
        finally:
            if requests:requests.close()
        if task.get('free_recovery_only') and (request or
                self.request_index.complete and self.request_index.owner==task['account']):
            # Only complete, identity-checked website observation can return a
            # recovery job to its original paid lane. A free miss cannot do so.
            task.pop('free_recovery_only',None)
        task.update(last_checked_at=now,reconcile_next_check=now+RECONCILE_SECONDS)
        task.pop('pending_action',None)
        if task.get('delivery_missing'):
            task['pending_action']='download_filesystem_error'
        recoverable_acceptance=(RETRYABLE|LOGIN_ERRORS|{'zotero_import_pending',
            'request_acceptance_file_changed','invalid_download_directory'})
        if (task.get('acceptance')=='review' and task.get('acceptance_reason') in recoverable_acceptance
                and evidence and task.get('source_file_id') and task.get('source_sha256')==evidence['sha256']
                and not task.get('write_uncertain') and request):
            if task['mode']=='zotero' and not (was_complete and not task.get('delivery_missing')):
                self._binding(task);self.bridge.verify_receipt(task)
            task.update(acceptance='pending',acceptance_reason='',acceptance_next_check=now)
        if evidence and task['mode']=='local' and evidence.get('bound_directory')==task['destination']:
            task.update(path=evidence['path'],pages=evidence['pages'],state='complete',reason='',
                        observed_delivery=True)
            task.setdefault('source_sha256',evidence['sha256'])
            if task.get('request_id') and task.get('site_status') not in ('closed','finished'):
                if task.get('source_file_id'):
                    task.setdefault('acceptance','pending')
                else:
                    task.update(pending_action='confirm_request',acceptance='review',
                                acceptance_reason='request_acceptance_file_changed')
        elif request and request['site_status'] in ('closed','finished') and not (
                task.get('receive_existing_only') and request['download_links']):
            if task['state']!='complete':task.update(state='closed',reason='request_closed_without_pdf')
        elif task.get('external_cost_unknown'):
            task['pending_action']='request_external_cost_unknown'
        elif not observe_only and self._may_execute(task) and task['state']=='review':
            if evidence:
                # Only private staging may be copied/imported by _deliver.
                source=Path(evidence['path'])
                if task.get('source_file_id') and not task.get('source_sha256'):
                    task.update(pending_action='confirm_request',acceptance='review',
                                acceptance_reason='request_acceptance_file_changed')
                    self._observation_done(task);return True
                target=self.stage(task)/'observed.pdf'
                if source!=target:shutil.copyfile(source,target)
                task.update(pdf=str(target),state='importing',reason='')
            elif request:
                task.update(state='waiting',reason='', next_check=now,
                            wait_until=task.get('wait_until',task['created']+task['settings']['seconds']))
            elif task.get('receive_existing_only'):
                task.update(pending_action='request_existing_post_missing',reason='request_existing_post_missing')
            elif task.get('paid') and isinstance(task.get('settings'),dict):
                task.update(state='queued',reason='',next_check=now)
            elif task.get('paid') is False:
                task.update(state='queued',reason='',next_check=now)
            else:
                task['pending_action']='request_settings_required'
        self._observation_done(task)
        return True

    def _queue_free_recovery(self,task,stop):
        """An incomplete website index must not block authorized OA retrieval."""
        recoverable=(task.get('state')=='review' or
                     task.get('state')=='complete' and task.get('delivery_missing'))
        if (not recoverable or task['id'] in self.futures or not self._may_execute(task)
                or task.get('request_id') or task.get('source_file_id') or task.get('reserved',0)
                or task.get('write_uncertain') or task.get('external_cost_unknown')
                or task.get('external_download_untracked') or task.get('acceptance')
                or task.get('acceptance_reason')
                or task.get('pending_action') in ('confirm_request','resolve_receipt')
                or task.get('reason') in UNCERTAIN_REASONS-{'request_history_incomplete'}):
            return False
        account=task['account']
        requests=rd.Requests(self.root/'accounts'/account/'personal-requests',None,account,stop)
        try:journal=requests.load(task['doi'])
        finally:requests.close()
        if any(journal.get(key) for key in ('request_id','state','reserved','actual_reward','files','acceptance')):
            return False
        task.update(state='queued',free_recovery_only=True,reason='request_history_incomplete',
                    pending_action='checking',check_status='queued',next_check=self.clock(),
                    reconcile_next_check=self.clock()+RECONCILE_SECONDS,
                    check_completed_at=self.clock(),check_result_reason='request_history_incomplete')
        self.store.save(task)
        return True

    def _free_recovery_wait(self,task):
        task.update(state='review',reason='request_history_incomplete',next_check=self.clock()+RECONCILE_SECONDS)
        self._observation_error(task,'request_history_incomplete')
        self.emit('library_check_result',scope='request',task=self._presentation(task))

    def _followup_tick(self,site,owner,stop):
        account=owner or 'local'
        policy=self._policy(account)
        rows=self.store.rows(account)
        if policy.get('paused') and not self.reconcile_requests:return
        due=[t for t in rows if t['state'] not in ('cancelled','closed')
             and not t.get('archived_at') and (not t.get('automation_paused') or t['id'] in self.reconcile_requests)
             and (t['id'] in self.reconcile_requests or t.get('reconcile_next_check',0)<=self.clock())
             and (self.category(t)=='review' or policy.get('observation_pending') or t['id'] in self.reconcile_requests)]
        # One shared history traversal for all managed DOIs, never one crawl per task.
        unbound=[t for t in due if (t.get('paid') or t.get('receive_existing_only'))
                 and not t.get('request_id') and not t.get('existing_post_hint')]
        if unbound and site and owner:
            index=self.request_index
            if index.owner!=owner or ((index.complete or index.error) and self.clock()-index.started>=RECONCILE_SECONDS):
                index.reset(owner,self.clock())
            if not index.complete and not index.error:
                try:index.step(site,owner,self.clock(),stop)
                except Exception as exc:
                    index.error=str(exc) if isinstance(exc,(pd.DownloadError,bot.Halt)) else 'request_history_incomplete'
        if not due:
            if policy.get('observation_pending'):
                policy.update(observation_pending=False,observation_completed_at=self.clock())
                atomic_json(self.followup_path,self.followup_policy)
            return
        task=min(due,key=lambda t:(t['id'] not in self.reconcile_requests,
            t.get('reconcile_attempt_at',0),t.get('last_checked_at',0),t.get('created',0)))
        explicitly_requested=task['id'] in self.reconcile_requests
        observe_only=self.reconcile_requests.pop(task['id'],False) or policy.get('observation_pending',False)
        task.update(check_status='checking',reconcile_attempt_at=self.clock())
        self.store.save(task);self.snapshot(account)
        complete=False
        try:
            complete=self._observe(task,site,owner,stop,observe_only)
            if complete is False and explicitly_requested:self.reconcile_requests[task['id']]=observe_only
        except Exception as exc:
            reason=str(exc) if isinstance(exc,(pd.DownloadError,bot.Halt)) else 'request_status_unconfirmed'
            recovered=(reason=='request_history_incomplete' and not observe_only
                       and self._queue_free_recovery(task,stop))
            if not recovered:self._observation_error(task,reason)
            if site and reason in LOGIN_ERRORS:
                if explicitly_requested:
                    self.reconcile_requests[task['id']] = observe_only
                self.emit('library_check_result',scope='request',task=self._presentation(self.store.get(task['id'])))
                return reason
            complete=True
        if complete is not False:
            self.emit('library_check_result',scope='request',task=self._presentation(self.store.get(task['id'])))

    @staticmethod
    def needs_acceptance(task):
        return (task['state'] == 'complete'
                and not task.get('delivery_missing')
                and task.get('request_id')
                and (task.get('mode')=='local' and task.get('source_file_id')
                     or task.get('mode')=='zotero' and task.get('attachment_key'))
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
            if task.get('mode')=='local':
                path=Path(task.get('path',''))
                if (path.is_symlink() or not path.is_file()
                        or path.resolve().parent!=Path(task['destination']).resolve()
                        or not task.get('source_sha256')):
                    raise pd.DownloadError('request_acceptance_file_changed')
                verified=verified_candidate(path,task['metadata'])
                if not verified or verified['sha256']!=task['source_sha256']:
                    raise pd.DownloadError('request_acceptance_file_changed')
                digest=verified['sha256']
            else:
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
        return task.get('acceptance_reason')

    def resume_after_login(self, owner):
        """Wake this account's existing polls, not new posts or uncertain writes.

        Keep non-authentication backoff (e.g. rate limiting) intact. Called once
        after verified login on the owning worker thread; tick performs serial IO.
        """
        now = self.clock()
        if self.request_index.owner == owner and self.request_index.error in LOGIN_ERRORS:
            self.request_index.reset(owner, now)
        for task in self.store.rows(owner):
            if task.get('pending_action') in LOGIN_ERRORS and not task.get('automation_paused'):
                task['reconcile_next_check'] = now
                self.store.save(task)
            if (task['state'] in ('free_miss', 'posting') and not task.get('request_id')
                    and task.get('reason') in LOGIN_ERRORS and self._may_execute(task)):
                # The normal site step consults the original request journal before any write.
                task.update(next_check=now, reason='', failures=0)
                self.store.save(task)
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

    def reclaim_lookup_cache(self, tasks):
        # Legacy lookups wrote every download before validation. A selected cache
        # entry has a provenance sidecar. Keep receipts and every other location.
        base = self.root / 'library-staging'
        if not base.is_dir() or base.is_symlink():
            return
        protected = {Path(t[k]).resolve() for t in tasks for k in ('pdf','path','input_pdf') if t.get(k)}
        for task in tasks:
            if not re.fullmatch(r'[0-9a-f]{32}', task['id']):
                continue
            folder = base / task['id'] / 'free_sources' / hashlib.sha256(task['doi'].encode()).hexdigest()[:20]
            if (not folder.is_dir() or any(p.is_symlink() for p in
                                           (folder, folder.parent, folder.parent.parent))):
                continue
            obsolete = []
            for path in folder.glob('*.pdf'):
                if (not re.fullmatch(r'[0-9a-f]{64}', path.stem) or path.is_symlink()
                        or path.resolve() in protected or path.stem == task.get('source_sha256')
                        or path.with_suffix('.json').exists()):
                    continue
                try:
                    stat = path.stat()
                    if time.time() - stat.st_mtime > 600 and path.is_file():
                        obsolete.append((path, stat.st_size))
                except OSError:
                    continue
            if obsolete:
                self.emit('library_cleanup', scope='request', task_id=task['id'],
                          paths=[str(p) for p,_ in obsolete], count=len(obsolete),
                          bytes=sum(size for _,size in obsolete))
                for path, _ in obsolete:
                    try:
                        path.unlink(missing_ok=True)
                    except OSError:
                        continue

    def recovery_bytes(self):
        # Only PDFs staged for known library tasks count toward this queue.
        # External research folders and Zotero-managed attachments are out of scope.
        base = self.root / 'library-staging'
        if base.is_symlink():
            raise pd.DownloadError('download_filesystem_error')
        total = 0
        for task in self.store.rows():
            if not re.fullmatch(r'[0-9a-f]{32}', task['id']):
                continue
            folder = base / task['id']
            if folder.is_symlink():
                continue
            for path in folder.rglob('*.pdf'):
                if not path.is_symlink() and path.is_file():
                    try:
                        total += path.stat().st_size
                    except FileNotFoundError:
                        continue
        return total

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
            if task.get('delivery_missing'):
                return 'review'
            if task.get('pending_action'):
                return 'review'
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
            self._policy(owner)['view']=category
            atomic_json(self.followup_path,self.followup_policy)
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
        # Filesystem evidence is refreshed by the bounded daemon index, never
        # by presentation or input/control threads.
        if task.get('delivery_missing'):return True
        if task.get('mode') == 'zotero':
            return not task.get('attachment_key') or not task.get('path')
        return task.get('state') != 'complete' or not task.get('path')

    def snapshot(self, owner):
        rows = self.store.rows(owner)
        # Filesystem checks and database reads stay on the owning worker thread.
        rows = [dict(r, _missing_pdf=self.missing_pdf(r)) for r in rows]
        with self.view_lock:
            if self.view_cache is None or self.view_cache[0]!=owner:
                self.view_filter=self._policy(owner).get('view','current')
            self.view_cache = (owner, rows)
            self._emit_view(owner, rows)

    def _presentation(self, row):
        from app_presentation import library_task_label
        keys=('id','doi','state','reason','title','item_key','request_id','next_check','reserved',
              'site_status','site_badge','acceptance','acceptance_reason','metadata_reason','failure_stage',
              'path','mode','collection','destination','delivery_missing','pending_action','last_checked_at','last_activity_at',
              'last_attempt_at','attempt_version','last_error','archived_at','automation_paused','history')
        keys+=('check_status','check_result_reason','check_completed_at')
        result={k:row[k] for k in keys if k in row}
        reason=row.get('pending_action') or row.get('acceptance_reason') or row.get('reason','')
        result['reason']=reason
        if row.get('check_status') in ('queued','checking'):
            action,label='none','正在核对'
        elif row.get('automation_paused'):
            action,label='resume','继续自动跟进'
        elif row.get('state') in ('cancelled','closed','complete') and not self.current(row):
            action,label='details','查看详情'
        elif reason == 'zotero_service_unavailable':
            action,label='reconcile','立即重查连接'
        elif not self.needs_user_action(row):
            action,label='none','自动跟进中'
        elif reason in ('invalid_download_directory','download_filesystem_error'):
            action,label='choose_destination','检查保存目录'
        elif reason.startswith('zotero_'):
            action,label='connect_zotero','检查 Zotero 连接'
        elif reason in ('request_browser_download_required','browser_verification_required','verification_required','confirm_request'):
            action,label=('open_request','打开原帖') if row.get('request_id') else ('details','查看详情')
        elif row.get('delivery_missing'):
            action,label=('connect_zotero','检查 Zotero 连接') if row.get('mode')=='zotero' else ('choose_destination','检查保存目录')
        elif row.get('state')=='complete' and row.get('path') and not self.critical(row):
            action,label='details','查看详情'
        elif row.get('state') in ('cancelled','closed'):
            action,label='details','查看详情'
        else:
            action,label='reconcile','立即核对'
        result.update(category=self.category(row),tracking_acceptance=bool(self.needs_acceptance(row)),
                      requires_user_action=self.needs_user_action(row),
                      next_action=action,action_label=label,can_archive=self.can_archive(row))
        for key,value in (('point_cap',row.get('settings',{}).get('cap')),('batch_cap',row.get('batch_cap'))):
            if type(value) is int:result[key]=value
        result['display_state']=library_task_label(result)
        return result

    def list_tasks(self, owner, view='all'):
        if view not in ('current','history','all'):
            raise pd.DownloadError('invalid_command')
        rows=self.store.rows(owner or 'local')
        return [self._presentation(r) for r in sorted(rows,key=lambda r:(-r['created'],r['id']))
                if view=='all' or (self.current(r) if view=='current' else not self.current(r))]

    def cached_tasks(self,owner,view='all'):
        if view not in ('current','history','all'):raise pd.DownloadError('invalid_command')
        with self.view_lock:
            if self.view_cache is None or self.view_cache[0]!=(owner or 'local'):return None
            rows=self.view_cache[1]
            return [self._presentation(r) for r in sorted(rows,key=lambda r:(-r['created'],r['id']))
                    if view=='all' or (self.current(r) if view=='current' else not self.current(r))]

    def cached_summary(self,owner):
        with self.view_lock:
            if self.view_cache is None or self.view_cache[0]!=(owner or 'local'):return None
            policy=self.followup_policy.get(owner or 'local')
            return self._summary(self.view_cache[1],policy) if policy is not None else None

    def _emit_view(self, owner, rows):
        from app_presentation import library_task_label
        counts = {key:0 for key in TASK_FILTERS}
        counts['all'] = len(rows)
        counts['missing_pdf'] = sum(r['_missing_pdf'] for r in rows)
        for row in rows:
            counts[self.category(row)] += 1
        counts['current']=sum(self.current(r) for r in rows)
        counts['history']=len(rows)-counts['current']
        selected = [r for r in rows if self.view_filter == 'all' or self.category(r) == self.view_filter
                    or (self.view_filter=='current' and self.current(r))
                    or (self.view_filter=='history' and not self.current(r))
                    or (self.view_filter == 'missing_pdf' and r['_missing_pdf'])]
        selected.sort(key=lambda r:(self.category(r) in ('complete','stopped','closed'), -r['created'], r['id']))
        self.view_page = min(self.view_page, max(0,(len(selected)-1)//PAGE_SIZE))
        start = self.view_page*PAGE_SIZE
        visible = [self._presentation(r) for r in selected[start:start+PAGE_SIZE]]
        policy=self._policy(owner)
        payload = dict(tasks=visible,total=len(rows),counts=counts,filter=self.view_filter,
                       page=self.view_page,filtered_total=len(selected),overview=self._summary(rows,policy),
                       followup_paused=bool(policy.get('paused') or not policy.get('auto_resume_enabled')),
                       observation_pending=bool(policy.get('observation_pending')),
                       auto_resume_enabled=bool(policy.get('auto_resume_enabled')))
        fingerprint = json.dumps([owner,payload],sort_keys=True)
        if fingerprint != self.last_snapshot:
            self.emit('library_tasks', scope='request', **payload)
            self.last_snapshot = fingerprint

    def _unspent_free_miss(self, task):
        if (task['state']!='review' or task.get('paid') is not False
                or task.get('reason') not in ('no_verified_pdf','request_existing_post_missing')
                or not self._may_execute(task) or self.critical(task)
                or any(task.get(k) for k in ('request_id','existing_post_hint','reserved','source_file_id',
                    'acceptance','archived_at','external_cost_unknown','external_download_untracked'))):
            return False
        requests=rd.Requests(self.root/'accounts'/task['account']/'personal-requests', None,
                             task['account'], threading.Event())
        try:
            job=requests.load(task['doi'])
            return not any(job.get(k) for k in ('request_id','state','files','reserved','actual_reward','acceptance'))
        finally:
            requests.close()

    def submit(self, command, owner, balance=None):
        dois = parse_dois(command.get('dois', command.get('doi', '')))
        paid = command.get('enable_request', True) is True
        hint = command.get('request_id')
        if hint is not None and (not isinstance(hint, str) or not re.fullmatch(r'[A-Za-z0-9]{4,20}',hint)
                                 or len(dois)!=1 or not owner):
            raise pd.DownloadError('request_identity_mismatch')
        originals=dict(command.get('_original_posts',{}))
        if hint:
            if originals.get(dois[0],hint)!=hint:
                raise pd.DownloadError('request_identity_mismatch')
            originals[dois[0]]=hint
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
            hint = originals.get(doi)
            if hint and old and old.get('request_id') not in (None,'',hint):
                raise pd.DownloadError('request_identity_mismatch')
            if old and (old['mode'] != mode
                        or (mode == 'zotero' and old.get('collection') != collection)
                        or (mode == 'local' and old['destination'] != str(folder.resolve()))):
                raise pd.DownloadError('task_destination_conflict')
        # An explicit desktop submission can fund a previously free-only miss.
        # Observe-only/MCP recovery and tasks with any website write keep their
        # existing authorization. Only missing papers count toward the new batch.
        upgrades=set()
        inspected, local_review = {}, {}
        if owner and paid and command.get('action')=='library_submit':
            for doi in dois:
                old=existing.get(doi)
                if old and doi not in originals and self._unspent_free_miss(old):
                    try:
                        if not self._check_original(old):
                            upgrades.add(doi)
                    except pd.DownloadError as exc:
                        if str(exc) not in ('zotero_duplicates_review','zotero_pdf_needs_review'):
                            raise
                        local_review[doi]=str(exc)
        if mode == 'zotero':
            for doi in dois:
                if doi not in existing:
                    try:
                        inspected[doi] = self.bridge.inspect_doi(doi)
                    except pd.DownloadError as exc:
                        if str(exc) not in ('zotero_duplicates_review','zotero_pdf_needs_review'):
                            raise
                        local_review[doi] = str(exc)
        missing = [doi for doi in dois if (doi not in existing or doi in upgrades) and doi not in local_review and
                   not (inspected.get(doi) or {}).get('attachment')]
        if missing and command.get('_contact_missing'):
            raise pd.DownloadError('contact_email_required')
        if paid and missing and not owner:
            raise pd.DownloadError('request_login_required')
        new_requests=[doi for doi in missing if doi not in originals]
        if paid and len(new_requests) > 1:
            available = balance() if callable(balance) else balance
            if type(available) is not int or available <= 1000:
                raise pd.DownloadError('batch_balance_required')
        batch = uuid.uuid4().hex
        ids = []
        for doi in dois:
            old = existing.get(doi)
            hint=originals.get(doi)
            if old:
                if doi in local_review:
                    old.update(state='review',reason=local_review[doi],pending_action=local_review[doi])
                    self.store.save(old)
                    ids.append(old['id'])
                    continue
                if doi in upgrades:
                    old.update(paid=True,settings=settings,batch=batch,batch_cap=total,batch_size=len(new_requests),
                               official_delivery=True,state='queued',reason='',check_status='queued',next_check=self.clock())
                    self.reconcile_requests.pop(old['id'],None)
                    for key in ('receive_existing_only','auto_accept','pending_action','free_recovery_only'):
                        old.pop(key,None)
                    self.store.save(old)
                    ids.append(old['id'])
                    continue
                if (owner and not old.get('request_id') and not old.get('reserved') and
                        (hint or paid and old.get('paid') is False) and old['state'] in ('review','queued','retrieving','free_miss')
                        and not old.get('archived_at') and not old.get('external_cost_unknown') and not self.critical(old)):
                    old.update(receive_existing_only=True, auto_accept=False,
                               reconcile_next_check=self.clock(),check_status='queued')
                    if hint:
                        old['existing_post_hint']=hint
                    self.store.save(old)
                    if old['state'] in ('queued','free_miss'):
                        old['state']='review'
                        self.store.save(old)
                    if old['state']!='retrieving':
                        self.reconcile_requests[old['id']]=False
                # Re-submission cannot reset a spent budget, terminal uncertainty or receipt.
                if (mode == 'zotero' and old['state'] in ('review','complete')
                        and not old.get('archived_at') and self._may_execute(old)):
                    self.reconcile_requests[old['id']] = False
                    old.update(reconcile_next_check=self.clock(), check_status='queued')
                    self.store.save(old)
                ids.append(old['id'])
                continue
            now = self.clock()
            task = dict(id=uuid.uuid4().hex, batch=batch, batch_cap=total, batch_size=max(1,len(new_requests)),
                        account=account, doi=doi, mode=mode, collection=collection,
                        destination=str(folder.resolve()) if mode == 'local' else '', binding=binding,
                        paid=paid, settings=settings, state='queued', created=now, next_check=now,
                        reserved=0, failures=0,official_delivery=True,authorization_version=RELEASE['engine_version'])
            source = command.get('_resolved_input_pdfs', {}).get(doi)
            if source:
                path = Path(source['pdf']).resolve()
                if not path.is_relative_to((self.root/'input-staging').resolve()):
                    raise pd.DownloadError('download_identity_failed')
                task.update(input_pdf=str(path), metadata=compact_meta(source['metadata'],doi))
            if hint:
                task.update(existing_post_hint=hint,receive_existing_only=True,paid=False,auto_accept=False,state='review')
                self.reconcile_requests[task['id']]=False
            self.store.save(task)
            if doi in local_review:
                task.update(state='review', reason=local_review[doi], pending_action=local_review[doi])
                self.store.save(task)
            elif inspected.get(doi):
                self._use_record(task, inspected[doi])
            ids.append(task['id'])
        self.snapshot(account)
        return ids

    def cancel(self, ident, owner):
        task = self.store.get(ident)
        if task['account'] != (owner or 'local'):
            raise pd.DownloadError('task_not_found')
        if task['state'] == 'complete' and (self.needs_acceptance(task)
                or task.get('acceptance') in ('pending','review','confirming')
                   and task.get('acceptance_reason')!='request_acceptance_stopped'):
            task.update(auto_accept=False, acceptance='review', acceptance_reason='request_acceptance_stopped')
            task.pop('pending_action',None)
            self.store.save(task)
            self.snapshot(task['account'])
            return dict(changed=[ident],skipped=[])
        if task['state'] in ('complete','cancelled','closed'):
            return dict(changed=[],skipped=[ident])
        if ident in self.futures:
            self.futures[ident][1].set()
        task.update(state='cancelled', reason='download_cancelled')
        self.store.save(task)
        self.snapshot(task['account'])
        return dict(changed=[ident],skipped=[])

    def retry(self, ident, owner):
        task = self.store.get(ident)
        if task['account'] != (owner or 'local'):
            raise pd.DownloadError('task_not_found')
        if task['state'] not in ('review','cancelled'):
            return dict(changed=[],skipped=[ident])
        # Retry means observe evidence first. A button cannot erase an ambiguous
        # post/token/acceptance receipt or reset its original budget.
        task.update(state='review',reconcile_next_check=self.clock(),automation_paused=False)
        self.reconcile_requests[ident]=False
        self.store.save(task)
        self.snapshot(task['account'])
        return dict(changed=[ident],skipped=[])

    def _lookup(self, task, stop):
        cache = self.stage(task)
        meta = task.get('metadata')
        if task['mode'] == 'zotero' and not task.get('item_key') and hasattr(self.bridge, 'inspect_metadata'):
            if not meta:
                meta, _ = cached_crossref(cache, task['doi'])
            record = self.bridge.inspect_metadata(meta, task['collection'])
            if record and record['attachment']:
                return dict(record=record, result=None, metadata=compact_meta(meta, task['doi']))
        if task.get('input_pdf'):
            source = Path(task['input_pdf'])
            if (source.is_symlink() or not source.resolve().is_relative_to((self.root/'input-staging').resolve())
                    or not source.is_file()):
                raise pd.DownloadError('download_identity_failed')
            target = cache/'provided.pdf'
            shutil.copyfile(source, target)
            return dict(result=dict(pdf=str(target),metadata=task['metadata']), metadata=task['metadata'])
        try:
            result = self.lookup(cache, task['doi'], stop)
            return dict(result=result, metadata=compact_meta(result['metadata'], task['doi']))
        except pd.DownloadError as exc:
            if str(exc) not in ('no_verified_pdf', 'lookup_timeout', 'lookup_failed'):
                raise
            if stop.is_set():
                raise pd.DownloadError('download_cancelled')
            if not meta or not meta.get('title'):
                meta, _ = cached_crossref(cache, task['doi'])
            return dict(result=None, metadata=compact_meta(meta, task['doi']))

    def _use_record(self, task, record):
        """Pin the original parent even on a miss. A local hit never enters import staging."""
        if not record:
            return False
        task['item_key'] = record['item_key']
        if not task.get('metadata') and record['metadata'].get('title'):
            task['metadata'] = record['metadata']
            task['title'] = record['metadata']['title']
        self.store.save(task)
        hit = record['attachment']
        if not hit or not self._may_execute(task):
            return False
        if task['collection'] not in record['collections']:
            self._ensure_metadata(task)
        task.update(state='complete', reason='', reused_pdf=True, attachment_key=hit['zotero_attachment'],
                    path=hit['path'], pages=hit['pages'], source_sha256=hit['sha256'],
                    check_status='checked', check_completed_at=self.clock(), check_result_reason='')
        for key in ('free_recovery_only','delivery_missing','pending_action'):
            task.pop(key,None)
        if task.get('request_id'):
            task.update(acceptance='review', acceptance_reason='request_acceptance_file_changed')
        self.store.save(task)
        self.emit('library_check_result',scope='request',task=self._presentation(task))
        return True

    def _check_original(self, task):
        if (task['mode'] != 'zotero' or self.critical(task)
                or task.get('source_file_id') or task.get('write_uncertain')
                or task.get('external_cost_unknown') or task.get('external_download_untracked')):
            return False
        self._binding(task)
        return self._use_record(task, self.bridge.inspect_doi(task['doi'], task.get('item_key')))

    def _binding(self, task):
        current = self.bridge.probe(task['collection'])
        original=task['binding']
        old_instance,new_instance=original.get('instance'),current.get('instance')
        if ('library_id' in original and current.get('library_id')!=original['library_id']):
            raise pd.DownloadError('zotero_item_changed')
        if old_instance==new_instance:return
        try:
            if (not isinstance(old_instance,str) or not isinstance(new_instance,str)
                    or not old_instance or not new_instance):raise ValueError()
            old_path,new_path=Path(old_instance),Path(new_instance)
            if not old_path.is_absolute() or not new_path.is_absolute():raise ValueError()
            if old_path.resolve()==new_path.resolve():return
            if old_path.exists() or not new_path.is_dir():raise ValueError()
            key,collection=task.get('item_key'),task.get('collection')
            doi=doi_normalize(task.get('doi',''))
            if (not isinstance(key,str) or not re.fullmatch(r'[A-Z0-9]{8}',key)
                    or not isinstance(collection,str) or not re.fullmatch(r'[A-Z0-9]{8}',collection)
                    or type(current.get('library_id')) is not int or current['library_id']<1):
                raise ValueError()
            identity=dict(instance=new_instance,original_instance=old_instance,
                          original_item_key=key,doi=doi,collection=collection,
                          library_id=current['library_id'])
            prior=task.get('binding_relocation')
            if (isinstance(prior,dict) and all(prior.get(k)==v for k,v in identity.items())
                    and type(prior.get('api_library_id')) is int and prior['api_library_id']>0
                    and type(prior.get('confirmed_at')) in (int,float) and prior['confirmed_at']>0):
                return
            if not hasattr(self.bridge,'client'):raise ValueError()
            # The local API exposes the personal library's web user ID, while
            # the extension exposes its internal library ID. Compare those
            # namespaces separately; an item and its original collection must
            # belong to the same current personal library.
            item=self.bridge.client.call('/api/users/0/items/'+key)
            target=self.bridge.client.call('/api/users/0/collections/'+collection)
            data=item.get('data',{});library=item.get('library',{})
            target_data=target.get('data',{});target_library=target.get('library',{})
            if (item.get('key')!=key or data.get('key')!=key or data.get('deleted')
                    or doi_normalize(data.get('DOI',''))!=doi
                    or collection not in data.get('collections',[])
                    or target.get('key')!=collection or target_data.get('key')!=collection
                    or target_data.get('deleted') or library.get('type')!='user'
                    or target_library.get('type')!='user'
                    or type(library.get('id')) is not int or library['id']<1
                    or target_library.get('id')!=library['id']):
                raise ValueError()
            # Preserve the immutable original binding, target and task fields.
            # Record only the new observation on this existing owned task.
            stored=self.store.get(task['id'])
            if any(stored.get(k)!=task.get(k) for k in
                   ('account','doi','mode','collection','item_key','binding')):
                raise ValueError()
            proof=dict(identity,api_library_id=library['id'],confirmed_at=self.clock())
            stored['binding_relocation']=proof
            self.store.save(stored)
            task['binding_relocation']=proof
        except pd.DownloadError as exc:
            if str(exc) in ('zotero_service_unavailable','zotero_api_required'):
                raise
            raise pd.DownloadError('zotero_item_changed') from None
        except (ValueError,TypeError,KeyError,OSError,AttributeError):
            raise pd.DownloadError('zotero_item_changed') from None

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
            if (task.get('mode') == 'zotero' and task.get('item_key') and not task.get('reused_pdf') and task['state'] != 'cancelled'
                    and task.get('metadata_revision',0) < 3 and task.get('metadata_retry',0) <= self.clock()):
                self.repair_future = (task['id'], self.repair_pool.submit(pd.metadata_lookup,self.stage(task),task['doi'],self.repair_stop))
                return

    def _deliver(self, task, result):
        if self._check_original(task):
            self._cleanup(task)
            return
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
            requests=rd.Requests(self.root/'accounts'/task['account']/'personal-requests',None,task['account'],threading.Event())
            try:
                journal=requests.load(task['doi'])
                receipt=journal.get('files',{}).get(match[1])
                if (journal.get('request_id')!=task['request_id'] or receipt is None
                        or receipt.get('token_uncertain')):
                    raise pd.DownloadError('request_acceptance_file_changed')
                receipt['sha256']=validation['sha256'];requests.save(journal)
            finally:requests.close()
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
        task.pop('free_recovery_only',None)
        task.pop('pending_action',None)
        task.pop('delivery_missing',None)
        task.update(check_status='checked',check_completed_at=self.clock(),check_result_reason='')
        if task.get('request_id'):
            if task.get('receive_existing_only'):
                task.update(acceptance='manual',auto_accept=False)
            else:
                task.update(acceptance='pending', acceptance_next_check=self.clock())
        self.store.save(task)  # Commit destination receipt BEFORE removing staging.
        self.emit('library_check_result',scope='request',task=self._presentation(task))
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
        if task.get('receive_existing_only'):
            return dict(task['settings'], fast=False, cap=0, receipt_only=True)
        if any(r.get('external_cost_unknown') for r in self.store.rows(task['account'])):
            raise pd.DownloadError('request_external_cost_unknown')
        other = sum(requests.load(r['doi'])['reserved'] for r in self.store.rows(task['account'])
                    if r['batch'] == task['batch'] and r['id'] != task['id'])
        settings = dict(task['settings'], batch=task['batch_size'] > 1,official_delivery=task.get('official_delivery',False))
        settings['cap'] = min(settings['cap'], task['batch_cap'] - other)
        return settings

    def _site_step(self, task, site, owner, stop):
        if task.get('receive_existing_only') and (task['state'] not in ('waiting','awaiting_pdf') or not task.get('request_id')):
            raise pd.DownloadError('request_existing_post_missing')
        if task.get('free_recovery_only'):
            self._free_recovery_wait(task)
            return
        if task['state'] in ('free_miss','waiting','awaiting_pdf') and self._check_original(task):
            return
        if not site or owner != task['account']:
            raise pd.DownloadError('request_login_required')
        if task['state'] in ('free_miss','posting') and not task.get('request_id'):
            index=self.request_index
            if index.owner!=owner or ((index.complete or index.error) and self.clock()-index.started>=RECONCILE_SECONDS):
                index.reset(owner,self.clock())
            if index.error and not index.finished_with_missing_dois:raise pd.DownloadError(index.error)
            if not index.complete and not index.finished_with_missing_dois:
                index.step(site,owner,self.clock(),stop)
                if not index.complete and not index.finished_with_missing_dois:
                    task['next_check']=self.clock()+1;self.store.save(task)
                    return
            matches=index.matches(task['doi'])
            if len(matches)>1:raise pd.DownloadError('request_duplicate_review')
            if matches:
                if self._observe(task,site,owner,stop,True) is False:
                    task['next_check']=self.clock()+1;self.store.save(task)
                    return
                if task.get('external_cost_unknown'):raise pd.DownloadError('request_external_cost_unknown')
                if task.get('receive_existing_only') and task.get('request_id'):
                    task.update(state='waiting',reason='',wait_until=self.clock()+task['settings']['seconds'],
                                next_check=self.clock())
                    self.store.save(task)
                    return
            elif not index.complete:
                raise pd.DownloadError('request_history_incomplete')
        requests = rd.Requests(self.root/'accounts'/owner/'personal-requests', site, owner, stop)
        try:
            settings = self._settings(task, requests)
            if task['state'] in ('free_miss', 'posting'):
                task['state'] = 'posting'
                self.store.save(task)
                job = requests.ensure(task['metadata'], settings,existing_checked=self.request_index.complete)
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
        task['last_error']=dict(reason=task['reason'],at=self.clock(),version=RELEASE['engine_version'])
        self.emit('library_failure', scope='request', task_id=task['id'],
                  stage=task['failure_stage'], reason=task['reason'],
                  has_request=bool(task.get('request_id')), has_pdf=bool(task.get('pdf')))
        task['failures'] += 1
        if (reason in ('browser_verification_required','request_official_browser_unavailable')
                and (task.get('receive_existing_only') or task.get('official_delivery'))):
            task.update(automation_paused=True,state='review',pending_action=reason,check_status='needs_action')
        elif reason == 'request_closed_without_pdf':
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
        expiry = self._followup_tick(site,owner,stopped or threading.Event())
        if site and expiry in LOGIN_ERRORS:
            return expiry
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
                if outcome.get('record') and self._use_record(task, outcome['record']):
                    continue
                if outcome['result']:
                    if self._may_execute(task):
                        self._deliver(task, outcome['result'])
                    else:
                        task.update(state='importing',pdf=outcome['result']['pdf'])
                        self.store.save(task)
                elif task.get('receive_existing_only'):
                    task.update(state='review',reconcile_next_check=self.clock())
                    self.reconcile_requests[ident]=False
                    self.store.save(task)
                elif task.get('free_recovery_only'):
                    self._free_recovery_wait(task)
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
                           and r['account'] in ('local', owner) and self._may_execute(r)
                           and r.get('next_check', 0) <= self.clock()),
                          key=lambda r:r.get('next_check', 0))
        # Free lookup can run in parallel with assisting; TWO bounded subprocesses.
        for task in eligible:
            if stopped and stopped.is_set():
                break
            if task['state'] != 'queued' or len(self.futures) >= 2:
                continue
            try:
                if self._check_original(task):
                    continue
            except Exception as exc:
                self._error(task, exc)
                continue
            if self.recovery_bytes() >= STAGING_LIMIT:
                task.update(reason='library_staging_full', next_check=self.clock()+60, check_status='waiting')
                self.store.save(task)
                continue
            task.update(state='retrieving', reason='')
            if task.get('free_recovery_only'):task['check_status']='checking'
            self.store.save(task)
            event = threading.Event()
            self.futures[task['id']] = (self.pool.submit(self._lookup, task, event), event)
        # One bounded site step at a safe checkpoint, not a five-minute blocking loop.
        # Completion confirmation uses its own retry clock and never changes PDF
        # completion, import keys or budget. All operations stay on this thread.
        if site and owner and not (stopped and stopped.is_set()):
            completed = sorted((r for r in self.store.rows(owner) if self.needs_acceptance(r)
                                and self._may_execute(r)
                                and r.get('acceptance_next_check',0) <= self.clock()),
                               key=lambda r:r.get('acceptance_next_check',0))
            if completed:
                reason = self.acceptance_step(completed[0],site,owner,stopped or threading.Event())
                self.snapshot(owner)
                return reason if reason in LOGIN_ERRORS else None
        for task in eligible:
            if stopped and stopped.is_set():
                break
            try:
                task.update(last_attempt_at=self.clock(),attempt_version=RELEASE['engine_version'])
                self.store.save(task)
                if task['state'] == 'importing':
                    self._deliver(task, dict(pdf=task['pdf'], metadata=task['metadata']))
                elif task['state'] in ('free_miss', 'posting', 'waiting', 'awaiting_pdf'):
                    self._site_step(task, site, owner, stopped or threading.Event())
                else:
                    continue
            except Exception as exc:
                if not (stopped and stopped.is_set() and str(exc)=='download_cancelled'):
                    self._error(task, exc)
                    if site and task['account'] == owner and task.get('reason') in LOGIN_ERRORS:
                        self.snapshot(owner)
                        return task['reason']
            break
        self.snapshot(owner or 'local')

    def request_close(self):
        # No DB access or joins here: safe on the command reader thread.
        self.repair_stop.set()
        self.file_index.close()
        for _, event in list(self.futures.values()):
            event.set()

    def close(self):
        self.request_close()
        self.pool.shutdown(wait=True, cancel_futures=True)
        self.repair_pool.shutdown(wait=True, cancel_futures=True)
        self.store.close()
