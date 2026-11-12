"""Account-scoped observation and presentation, independent of paid actions.

This module never posts, requests download tokens, imports, or accepts a file.
The owning LibraryTasks worker may execute its evidence-based next step later.
"""
import json
import os
from pathlib import Path
import re
import tempfile
import threading
import time

import assist_bot as bot
import personal_download as pd
import request_download as rd
from paper_core import doi_normalize, opening_doi_tokens, validate_pdf
from pypdf import PdfReader

RECONCILE_SECONDS = 600
UNCERTAIN_REASONS = {'request_post_uncertain', 'request_token_uncertain',
    'request_acceptance_uncertain', 'posting_uncertain', 'request_history_incomplete'}
HUMAN_REASONS = {'browser_verification_required', 'verification_required',
    'request_browser_download_required', 'zotero_extension_required',
    'zotero_metadata_extension_update', 'request_identity_mismatch',
    'request_duplicate_review', 'request_external_cost_unknown',
    'request_acceptance_file_changed', 'request_budget_exceeded',
    'request_insufficient_points', 'invalid_download_directory'}


def atomic_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    if path.is_symlink():
        raise pd.DownloadError('download_filesystem_error')
    descriptor, temp = tempfile.mkstemp(prefix='.followup-', dir=path.parent)
    try:
        os.fchmod(descriptor, 0o600)
        with os.fdopen(descriptor, 'w', encoding='utf-8') as stream:
            descriptor = None
            json.dump(value, stream, ensure_ascii=False)
            stream.write('\n')
        os.replace(temp, path)
    finally:
        if descriptor is not None:
            os.close(descriptor)
        if os.path.exists(temp):
            os.unlink(temp)


class LocalPDFIndex:
    """One daemon performs external filesystem reads; the owner never waits."""
    def __init__(self,clock=time.monotonic):
        self.entries = {}
        self.clock=clock
        self.thread=None
        self.started=0
        self.completed=None
        self.results={}
        self.lock=threading.Lock()
        self.closed=False

    def candidates(self, folders, doi, budget=4, metadata=None, files=()):
        folders=tuple(str(p) for p in folders)
        files=tuple(str(p) for p in files if p)
        key=(folders,files,doi,bool(metadata))
        with self.lock:
            if self.completed is not None:
                finished,result=self.completed
                self.completed=None
                entries,found,pending,error=result
                self.entries=dict(entries)
                self.results[finished]=(found,pending,error)
            if key in self.results:
                found,pending,error=self.results.pop(key)
                if error:raise pd.DownloadError(error)
                return ([dict(v) if metadata else Path(v) for v in found],pending)
            if self.thread is not None and self.thread.is_alive():
                if self.clock()-self.started>=10:
                    raise pd.DownloadError('invalid_download_directory')
                return [],True
            if self.closed:raise pd.DownloadError('download_cancelled')
            self.started=self.clock()
            entries=dict(self.entries)
            meta=json.loads(json.dumps(metadata)) if metadata else None
            def scan():
                try:result=self._scan(folders,doi,budget,entries,meta,files)
                except Exception:result=(tuple(entries.items()),(),False,'invalid_download_directory')
                with self.lock:self.completed=(key,result)
            self.thread=threading.Thread(target=scan,name='library-file-index',daemon=True)
            self.thread.start()
        return [],True

    def close(self):
        # A disconnected cloud volume may block the kernel indefinitely. The
        # daemon never owns SQLite or writes files and is deliberately not joined.
        self.closed=True

    @staticmethod
    def _scan(folders,doi,budget,entries,metadata,explicit_files):
        found, pending = [], False
        candidates=[]
        for directory in folders:
            folder = Path(directory)
            if not folder.is_dir() or folder.is_symlink():
                continue
            try:
                files = sorted(p for p in folder.iterdir()
                               if p.is_file() and not p.is_symlink() and p.suffix.lower()=='.pdf')
            except OSError:
                return (tuple(entries.items()),(),False,'invalid_download_directory')
            candidates.extend(files)
        candidates.extend(Path(p) for p in explicit_files)
        for path in dict.fromkeys(candidates):
            if path.is_symlink() or not path.is_file():continue
            try:
                stat = path.stat()
                signature = (stat.st_size, stat.st_mtime_ns)
                if stat.st_size > 60*1024*1024:
                    continue
                old = entries.get(str(path))
                if old is None or old[0] != signature:
                    if budget <= 0:
                        pending = True
                        continue
                    budget -= 1
                    reader = PdfReader(path)
                    text = '\n'.join((page.extract_text() or '')[:12000] for page in reader.pages[:2])
                    old = (signature, opening_doi_tokens(text))
                    entries[str(path)] = (signature,frozenset(old[1]))
                if doi in old[1]:
                    if metadata:
                        verified=verified_candidate(path,metadata)
                        if verified:
                            verified['bound_directory']=next((str(folder) for folder in folders
                                if path.parent==Path(folder)),'')
                            found.append(tuple(verified.items()))
                    else:found.append(str(path))
            except Exception:
                # Invalid or unrelated local files are not task failures.
                entries[str(path)] = (signature if 'signature' in locals() else None, frozenset())
        return tuple(entries.items()),tuple(found),pending,''


class OwnRequestIndex:
    """One GET per step; complete coverage required before claiming absence."""
    def __init__(self):
        self.owner = None
        self.started = 0
        self.route = '/my/assist-my'
        self.pages = set()
        self.ids = []
        self.details = {}
        self.list_complete = False
        self.complete = False
        self.error = ''

    def reset(self, owner, now):
        self.__init__()
        self.owner, self.started = owner, now

    def step(self, site, owner, now, stop):
        if self.owner != owner or ((self.complete or self.error) and now-self.started >= RECONCILE_SECONDS):
            self.reset(owner, now)
        if self.error or self.complete:
            return
        if stop.is_set():
            return
        if not self.list_complete:
            if self.route in self.pages or len(self.pages) >= 30:
                self.error = 'request_history_incomplete'
                return
            root,nexts = rd.history_page(site.call(self.route),self.route)
            self.pages.add(self.route)
            for node in root.all('a'):
                ident = bot.request_id(node.attrs.get('href', ''))
                if ident and ident not in self.ids:
                    self.ids.append(ident)
            # A changed pagination template must not look like a complete list.
            from urllib.parse import urlsplit,parse_qs
            current=int(parse_qs(urlsplit(self.route).query).get('page',['1'])[0])
            numbered=[]
            for anchor in root.all('a'):
                target=urlsplit(anchor.attrs.get('href',''))
                page=parse_qs(target.query).get('page',[''])[0]
                if target.path=='/my/assist-my' and page.isdigit():numbered.append(int(page))
            if not nexts and any(page>current for page in numbered):
                self.error='request_history_incomplete'
                return
            if len(nexts) > 1:
                self.error = 'request_history_incomplete'
            elif nexts:
                self.route = rd.site_path(nexts[0].attrs.get('href',''), '/my/assist-my')
            else:
                self.list_complete = True
            if self.list_complete and not self.ids:
                self.complete = True
            return
        for ident in self.ids:
            if ident in self.details:
                continue
            html = site.call('/assist/detail?id='+ident)
            rd.authenticated(html)
            item = bot.detail_page(html, ident)
            if item.get('owner') != owner:
                self.error = 'request_identity_mismatch'
                return
            if not item.get('doi'):
                self.error='request_history_incomplete'
                return
            # Store only safe facts, never HTML, CSRF, cookies or user notes.
            reward = self.reward(html)
            self.details[ident] = {k:item.get(k) for k in
                ('id','doi','title','owner','state','inactive_reason','badge_text')}
            self.details[ident]['reward'] = reward
            self.complete = len(self.details) == len(self.ids)
            return

    @staticmethod
    def reward(html):
        text = bot.Page(html).root.text()
        values = {int(value) for value in re.findall(r'悬赏\s*(?:\W{0,8})?(\d+)\s*积分', text)}
        return next(iter(values)) if len(values)==1 else None

    def matches(self, doi):
        return [r for r in self.details.values() if r.get('doi') == doi]


def observed_request(html, ident, owner, doi):
    rd.authenticated(html)
    item = bot.detail_page(html, ident)
    if item.get('owner') != owner or item.get('doi') != doi:
        raise pd.DownloadError('request_identity_mismatch')
    links = []
    for anchor in bot.Page(html).root.all('a'):
        href = anchor.attrs.get('href','')
        if href.startswith('/assist/download') or href.startswith(bot.BASE+'/assist/download'):
            path = rd.site_path(href, '/assist/download')
            if path not in links:
                links.append(path)
    return dict(request_id=ident, site_badge=item.get('badge_text',''),
                site_status=('closed' if item.get('badge_text') in ('已关闭','已取消') else
                             'finished' if item.get('badge_text')=='已完结' else
                             'answered' if links or item.get('inactive_reason')=='skip_answered' else
                             'waiting' if item.get('state')=='waiting' else 'unknown'),
                download_links=links, title=item.get('title',''),
                title_matches=None, reward=OwnRequestIndex.reward(html))


def verified_candidate(path, metadata):
    path=Path(path)
    if path.is_symlink():return None
    check = validate_pdf(path, metadata)
    if check['status'] not in ('verified','probably_correct'):
        return None
    return dict(path=str(Path(path).resolve()), sha256=check['sha256'],
                pages=check['pages'], validation=check['status'])
