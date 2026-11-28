"""Account-scoped observation and presentation, independent of paid actions.

This module never posts, requests download tokens, imports, or accepts a file.
The owning LibraryTasks worker may execute its evidence-based next step later.
"""
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import threading
import time

import assist_bot as bot
import personal_download as pd
import request_download as rd
from paper_core import doi_normalize, opening_doi_tokens, validate_pdf
from pypdf import PdfReader

from platform_runtime import protect_path
from product_contract import DEFAULTS

RECONCILE_SECONDS = DEFAULTS['reconcile_interval_seconds']
UNCERTAIN_REASONS = {'request_post_uncertain', 'request_token_uncertain',
    'request_acceptance_uncertain', 'posting_uncertain', 'request_history_incomplete'}
HUMAN_REASONS = {'browser_verification_required', 'verification_required','request_existing_post_missing',
    'request_browser_download_required', 'request_official_browser_unavailable','request_official_login_required','zotero_extension_required',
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
        if os.name == 'nt':
            protect_path(temp)
        else:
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
    """One cancellable process scans local files; the owner never waits.

    A blocked cloud volume or PDF parser cannot poison another task's result.
    The daemon only owns process IPC, so its child can be killed and reaped.
    """
    def __init__(self,clock=time.monotonic,timeout=10):
        self.entries = {}
        self.clock=clock
        self.thread=None
        self.started=0
        self.completed=None
        self.results={}
        self.lock=threading.Lock()
        self.closed=False
        self.timeout=timeout
        self.child=None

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
                return [],True
            if self.closed:raise pd.DownloadError('download_cancelled')
            self.started=self.clock()
            entries=dict(self.entries)
            meta=json.loads(json.dumps(metadata)) if metadata else None
            def scan():
                try:result=self._run_scan(folders,doi,budget,entries,meta,files)
                except Exception:result=(tuple(entries.items()),(),False,'download_filesystem_error')
                with self.lock:self.completed=(key,result)
            self.thread=threading.Thread(target=scan,name='library-file-index',daemon=True)
            self.thread.start()
        return [],True

    def close(self):
        with self.lock:
            self.closed=True
            child=self.child
        # Termination itself does not wait for the filesystem or parser. The
        # daemon reaps the child; no SQLite, file publication or website write.
        if child is not None and child.poll() is None:
            try:child.terminate()
            except OSError:pass

    @staticmethod
    def _command():
        command=[sys.executable]
        if not getattr(sys,'frozen',False):
            command.append(str(Path(__file__).with_name('desktop_worker.py')))
        return command+['--file-index-scan']

    def _run_scan(self,folders,doi,budget,entries,metadata,files):
        from platform_runtime import hidden_process
        # Retain only bounded index facts, never PDF contents or account data.
        entries=dict(list(entries.items())[-4096:])
        payload=json.dumps(dict(folders=folders,doi=doi,budget=budget,
            entries={p:[v[0],sorted(v[1])] for p,v in entries.items()},
            metadata=metadata,files=files)).encode('utf-8')
        if len(payload)>2*1024*1024:
            return (tuple(entries.items()),(),False,'download_filesystem_error')
        allowed={'PATH','HOME','USER','LOGNAME','TMPDIR','LANG','SYSTEMROOT','SystemRoot',
                 'WINDIR','TEMP','TMP','USERPROFILE','LOCALAPPDATA','LD_LIBRARY_PATH','DYLD_LIBRARY_PATH'}
        env={k:v for k,v in os.environ.items() if k in allowed or k.startswith(('LC_','_PYI_'))}
        child=None
        with tempfile.TemporaryFile() as output:
            try:
                with self.lock:
                    if self.closed:return (tuple(entries.items()),(),False,'download_cancelled')
                    child=subprocess.Popen(self._command(),stdin=subprocess.PIPE,stdout=output,
                        stderr=subprocess.DEVNULL,env=env,**hidden_process())
                    self.child=child
                try:
                    child.communicate(payload,timeout=self.timeout)
                except subprocess.TimeoutExpired:
                    child.kill();child.communicate(timeout=2)
                    return (tuple(entries.items()),(),False,'local_pdf_check_timeout')
                if self.closed:return (tuple(entries.items()),(),False,'download_cancelled')
                output.seek(0);raw=output.read(2*1024*1024+1)
                if child.returncode or len(raw)>2*1024*1024:
                    return (tuple(entries.items()),(),False,'download_filesystem_error')
                result=json.loads(raw)
                parsed={p:(tuple(v[0]) if v[0] is not None else None,frozenset(v[1]))
                        for p,v in result['entries']}
                return (tuple(parsed.items()),tuple(result['found']),bool(result['pending']),result['error'])
            finally:
                if child is not None:
                    if child.poll() is None:
                        child.kill()
                        try:child.communicate(timeout=2)
                        except subprocess.TimeoutExpired:pass
                    with self.lock:
                        if self.child is child:self.child=None

    @staticmethod
    def _scan(folders,doi,budget,entries,metadata,explicit_files):
        found, pending = [], False
        def inspect(path):
            nonlocal budget,pending
            signature=None
            if path.is_symlink() or not path.is_file():return None
            try:
                stat = path.stat()
                signature = (stat.st_size, stat.st_mtime_ns)
                if stat.st_size > 60*1024*1024:
                    return None
                old = entries.get(str(path))
                if old is None or old[0] != signature:
                    if budget <= 0:
                        pending = True
                        return None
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
                            return tuple(verified.items())
                    else:return str(path)
            except Exception:
                # Invalid or unrelated local files are not task failures.
                entries[str(path)] = (signature, frozenset())
            return None
        explicit=list(dict.fromkeys(Path(p) for p in explicit_files))
        # Existing task receipts name one exact delivery file. Strictly verify
        # that file before touching Downloads or any unrelated PDF; the owner
        # still checks its original source SHA before trusting the observation.
        for path in explicit:
            match=inspect(path)
            if match is not None:
                return tuple(entries.items()),(match,),False,''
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
        for path in dict.fromkeys(candidates):
            if path in explicit:continue
            match=inspect(path)
            if match is not None:found.append(match)
        return tuple(entries.items()),tuple(found),pending,''


def file_index_main():
    """Read-only subprocess entry. Bounded JSON pipes, no app/account startup."""
    os.umask(0o077)
    try:
        raw=sys.stdin.buffer.read(2*1024*1024+1)
        if len(raw)>2*1024*1024:raise ValueError()
        value=json.loads(raw)
        folders,files=value['folders'],value['files']
        if (not isinstance(folders,list) or len(folders)>8 or not isinstance(files,list) or len(files)>8
                or any(not isinstance(p,str) or len(p)>4096 for p in folders+files)
                or not isinstance(value['doi'],str) or len(value['doi'])>512
                or type(value['budget']) is not int or not 1<=value['budget']<=32
                or not isinstance(value['entries'],dict) or len(value['entries'])>4096
                or value['metadata'] is not None and not isinstance(value['metadata'],dict)):
            raise ValueError()
        entries={p:(tuple(v[0]) if v[0] is not None else None,frozenset(v[1]))
                 for p,v in value['entries'].items()}
        indexed,found,pending,error=LocalPDFIndex._scan(folders,value['doi'],value['budget'],
                                                     entries,value['metadata'],files)
        result=dict(entries=[(p,[v[0],sorted(v[1])]) for p,v in indexed],
                    found=found,pending=pending,error=error)
        payload=json.dumps(result).encode('utf-8')
        if len(payload)>2*1024*1024:raise ValueError()
        sys.stdout.buffer.write(payload);sys.stdout.buffer.flush()
        return 0
    except Exception:
        sys.stdout.write('{"error":"download_filesystem_error"}')
        return 2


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
        self.incomplete = False

    def reset(self, owner, now):
        self.__init__()
        self.owner, self.started = owner, now

    @property
    def finished_with_missing_dois(self):
        return (self.error=='request_history_incomplete' and self.list_complete
                and len(self.details)==len(self.ids))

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
                # An unrelated legacy post without a DOI cannot prove absence,
                # but it must not hide positively matched later originals.
                self.incomplete = True
            # Store only safe facts, never HTML, CSRF, cookies or user notes.
            reward = self.reward(html)
            self.details[ident] = {k:item.get(k) for k in
                ('id','doi','title','owner','state','inactive_reason','badge_text')}
            self.details[ident]['reward'] = reward
            if len(self.details) == len(self.ids):
                self.complete = not self.incomplete
                if self.incomplete:self.error='request_history_incomplete'
            return

    @staticmethod
    def reward(html):
        text = bot.Page(html).root.text()
        values = {int(value) for value in re.findall(r'悬赏\s*(?:\W{0,8})?(\d+)\s*积分', text)}
        return next(iter(values)) if len(values)==1 else None

    def matches(self, doi):
        return [r for r in self.details.values() if r.get('doi') == doi]


def observed_request(html, ident, owner, doi):
    item = rd.owned_detail(html, ident, owner)
    if item.get('doi') != doi:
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
