"""Bounded public lookup cache and cross-process host admission, never cookies/PDFs.

Opt-in root is supplied by the desktop worker. SQLite transactions are short;
no network operation holds a transaction. Expiring leases survive killed readers.
"""
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import time
import uuid
from email.utils import parsedate_to_datetime
from platform_runtime import protect_path


def retry_delay(raw, now=None):
    now = time.time() if now is None else now
    try:
        seconds = float(raw)
    except (ValueError, TypeError):
        try:
            seconds = parsedate_to_datetime(raw).timestamp()-now
        except (ValueError, TypeError, OverflowError):
            seconds = 60
    import math
    return max(15, seconds) if math.isfinite(seconds) else 60


class LookupState:
    def __init__(self, root):
        self.owner = self.key(os.environ.get('BOOKBRIDGE_RESULT_FILE') or 'process:'+str(os.getpid()))
        folder = Path(root)
        folder.mkdir(parents=True, exist_ok=True, mode=0o700)
        protect_path(folder)
        self.path = folder/'lookup.sqlite'
        if self.path.is_symlink():
            raise ValueError('lookup_state_symlink')
        with self.connect() as db:
            db.executescript('''
                CREATE TABLE IF NOT EXISTS cache(key TEXT PRIMARY KEY,at REAL,expires REAL,value TEXT);
                CREATE TABLE IF NOT EXISTS hosts(host TEXT PRIMARY KEY,next REAL,cooldown REAL);
                CREATE TABLE IF NOT EXISTS leases(token TEXT PRIMARY KEY,host TEXT,expires REAL);
                CREATE TABLE IF NOT EXISTS core_policy(scope TEXT PRIMARY KEY,next REAL,cooldown REAL,
                    gap REAL,healthy INTEGER,updated REAL);
                CREATE TABLE IF NOT EXISTS host_health(host TEXT PRIMARY KEY,failures INTEGER,
                    backoffs INTEGER,updated REAL);
                CREATE TABLE IF NOT EXISTS api_pacing(host TEXT PRIMARY KEY,gap REAL,
                    healthy INTEGER,updated REAL);
            ''')
        protect_path(self.path)

    def connect(self):
        # Explicit closing: sqlite connection context alone only commits.
        from contextlib import contextmanager
        @contextmanager
        def opened():
            # Windows filesystem scheduling can hold a very short write lock
            # while several readers initialize together. Waiting for that
            # transaction preserves single-flight semantics without a second
            # provider request or a quota burst.
            db = sqlite3.connect(self.path, timeout=3)
            try:
                with db:
                    yield db
            finally:
                db.close()
        return opened()

    @staticmethod
    def key(value):
        return hashlib.sha256(value.encode()).hexdigest()

    def get(self, key):
        now = time.time()
        with self.connect() as db:
            row = db.execute('SELECT value FROM cache WHERE key=? AND at<=? AND expires>?',
                             (self.key(key),now,now)).fetchone()
        return json.loads(row[0]) if row else None

    def put(self, key, value, ttl):
        raw = json.dumps(value, ensure_ascii=False)
        if len(raw.encode()) > 65536:
            return
        now = time.time()
        with self.connect() as db:
            db.execute('INSERT OR REPLACE INTO cache VALUES(?,?,?,?)', (self.key(key),now,now+ttl,raw))
            db.execute('DELETE FROM cache WHERE expires<=? OR at>?', (now,now))
            db.execute('DELETE FROM cache WHERE key NOT IN (SELECT key FROM cache ORDER BY at DESC LIMIT 512)')

    def admit(self, host, lease_seconds=30):
        now = time.time()
        # The unkeyed Semantic Scholar channel was repeatedly rate-limited.
        # A real keyed probe still saw 429 at 1.3s. Leave wider headroom below
        # the account's combined 1 request/second ceiling; never burst endpoints.
        limit, gap = ((1,2.0) if host.startswith('s2-key:') else
                      (1,3) if host == 'api.semanticscholar.org' else (2,0))
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            db.execute('DELETE FROM leases WHERE expires<=?', (now,))
            db.execute('DELETE FROM hosts WHERE next<? AND cooldown<?', (now-3600,now-3600))
            if host.startswith('s2-key:') or host == 'api.semanticscholar.org':
                pace = db.execute('SELECT gap FROM api_pacing WHERE host=?',(host,)).fetchone()
                if pace:
                    gap = max(gap, min(30,pace[0]))
            row = db.execute('SELECT next,cooldown FROM hosts WHERE host=?', (host,)).fetchone()
            if row and row[1] > now:
                return None, 'shared_host_cooldown'
            active = db.execute('SELECT COUNT(*) FROM leases WHERE host=?', (host,)).fetchone()[0]
            health = db.execute('SELECT backoffs FROM host_health WHERE host=?', (host,)).fetchone()
            # After a circuit opens, only one reader may probe recovery. A killed
            # reader's lease expires/is reaped through the existing lease path.
            if health and health[0] and active:
                return None, 'shared_host_probe_busy'
            if active >= limit or row and row[0] > now:
                return None, 'shared_host_busy'
            token = self.owner+':'+uuid.uuid4().hex
            db.execute('INSERT INTO leases VALUES(?,?,?)', (token,host,now+lease_seconds))
            db.execute('INSERT OR REPLACE INTO hosts VALUES(?,?,?)', (host,now+gap,row[1] if row else 0))
            return token, None

    def observe_host(self, host, outcome, retry_after=''):
        """Transport circuit for discovery APIs only, never website writes/PDFs.

        Three failed reads open 60s -> 120s -> ... -> 300s backoff. Repeated 429
        uses 60s -> ... -> 900s, never less than the server's Retry-After.
        A late success from an already-in-flight request cannot cancel cooldown.
        """
        if host not in ('api.unpaywall.org','api.semanticscholar.org','api.openalex.org') and not host.startswith('s2-key:'):
            return
        if outcome not in ('received','not_found','bad_request','timeout','server_error','tls_record_error',
                           'tls_handshake_error','rate_limited'):
            return
        now = time.time()
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            if host.startswith('s2-key:') or host == 'api.semanticscholar.org':
                minimum = 2.0 if host.startswith('s2-key:') else 3.0
                pace = db.execute('SELECT gap,healthy FROM api_pacing WHERE host=?',(host,)).fetchone()
                gap, successes = pace or (minimum,0)
                if outcome == 'rate_limited':
                    gap, successes = min(30,max(minimum,gap)*2), 0
                elif outcome in ('received','not_found'):
                    # Late in-flight success must not undo an active cooldown.
                    cooling = db.execute('SELECT cooldown FROM hosts WHERE host=?',(host,)).fetchone()
                    if not cooling or cooling[0] <= now:
                        successes += 1
                        if successes >= 20:
                            gap, successes = max(minimum,gap*.9), 0
                else:
                    successes = 0
                db.execute('INSERT OR REPLACE INTO api_pacing VALUES(?,?,?,?)',(host,gap,successes,now))
                # Never shorten an already reserved start or server cooldown.
                if outcome == 'rate_limited':
                    db.execute('UPDATE hosts SET next=MAX(next,?) WHERE host=?',(now+gap,host))
                db.execute('DELETE FROM api_pacing WHERE updated<?',(now-30*86400,))
            row = db.execute('SELECT failures,backoffs,updated FROM host_health WHERE host=?', (host,)).fetchone()
            healthy = outcome in ('received','not_found','bad_request')
            if healthy and row is None:
                return
            failures, backoffs, updated = row or (0,0,now)
            state = db.execute('SELECT cooldown FROM hosts WHERE host=?', (host,)).fetchone()
            cooling = bool(state and state[0] > now)
            if updated < now-3600 and not cooling:
                failures = backoffs = 0
            if cooling:
                # Still honor a longer Retry-After on a concurrent late response.
                if outcome == 'rate_limited':
                    db.execute('UPDATE hosts SET cooldown=MAX(cooldown,?) WHERE host=?',
                               (now+retry_delay(retry_after),host))
                return
            if healthy:
                failures = backoffs = 0
            else:
                failures += 1
                if failures >= 3 or backoffs or outcome == 'rate_limited':
                    backoffs = min(5,backoffs+1)
                    delay = min(900 if outcome == 'rate_limited' else 300,60*2**(backoffs-1))
                    if outcome == 'rate_limited':
                        delay = max(delay,retry_delay(retry_after))
                    db.execute('INSERT INTO hosts VALUES(?,?,?) ON CONFLICT(host) DO UPDATE SET cooldown=MAX(cooldown,excluded.cooldown)',
                               (host,0,now+delay))
            db.execute('INSERT OR REPLACE INTO host_health VALUES(?,?,?,?)',
                       (host,failures,backoffs,now))

    def release(self, token):
        with self.connect() as db:
            db.execute('DELETE FROM leases WHERE token=?', (token,))

    def scheduled_delay(self, host, core_key=None):
        """Known not-before time only, not a guess about in-flight completion.

        Read-only hint: callers still use atomic admit() before every request.
        Never reserve/bypass a slot or shorten a server's cooldown here.
        """
        with self.connect() as db:
            if core_key is not None:
                row = db.execute('SELECT next,cooldown FROM core_policy WHERE scope=?',
                                 ('core:'+self.key(core_key),)).fetchone()
            else:
                row = db.execute('SELECT next,cooldown FROM hosts WHERE host=?',(host,)).fetchone()
        return max(0,max(row)-time.time()) if row else 0

    def claim(self, name, seconds=15):
        """Single-flight owner for a public candidate lookup, with crash expiry."""
        now=time.time(); host='flight:'+self.key(name)
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            db.execute('DELETE FROM leases WHERE expires<=?',(now,))
            if db.execute('SELECT 1 FROM leases WHERE host=?',(host,)).fetchone(): return None
            token=self.owner+':'+uuid.uuid4().hex
            db.execute('INSERT INTO leases VALUES(?,?,?)',(token,host,now+seconds))
            return token

    def admit_core(self, key, lease_seconds=30):
        # A hash partitions quota by credential without persisting the credential.
        # Two sockets can overlap; starts are spaced, including PDF API calls.
        now=time.time(); scope='core:'+self.key(key)
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            db.execute('DELETE FROM leases WHERE expires<=?',(now,))
            row=db.execute('SELECT next,cooldown,gap,healthy FROM core_policy WHERE scope=?',(scope,)).fetchone()
            next_at,cooldown,gap,healthy=row or (0,0,6.2,0)
            if cooldown>now: return None,'core_quota_cooldown'
            active=db.execute('SELECT COUNT(*) FROM leases WHERE host=?',(scope,)).fetchone()[0]
            if active>=2 or next_at>now: return None,'core_rate_deferred'
            token=self.owner+':'+uuid.uuid4().hex
            db.execute('INSERT INTO leases VALUES(?,?,?)',(token,scope,now+lease_seconds))
            db.execute('INSERT OR REPLACE INTO core_policy VALUES(?,?,?,?,?,?)',
                       (scope,now+gap,cooldown,gap,healthy,now))
            return token,None

    def observe_core(self, key, status, headers):
        from core_api import retry_seconds
        now=time.time(); scope='core:'+self.key(key)
        h={k.lower():v for k,v in headers.items()}
        try:
            remaining=float(h.get('x-ratelimit-remaining',h.get('x-ratelimitremaining','nan')))
            limit=float(h.get('x-ratelimit-limit','nan'))
        except (TypeError,ValueError): remaining=limit=float('nan')
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            row=db.execute('SELECT next,cooldown,gap,healthy FROM core_policy WHERE scope=?',(scope,)).fetchone()
            next_at,cooldown,gap,healthy=row or (0,0,6.2,0)
            if status in (401,403,429,503) or remaining<=0:
                delay=max(300 if status in (401,403) else 1,retry_seconds(h))
                cooldown=max(cooldown,now+delay)
                gap=min(60,max(6.2,gap*2)); healthy=0
            elif 200<=status<400:
                # Only explicit, ample headroom permits a gradual speed increase.
                if remaining>=50 and limit>0 and remaining/limit>=.25:
                    healthy+=1
                    if healthy>=3: gap=max(2,gap*.8)
                else:
                    healthy=0; gap=max(6.2,gap)
            db.execute('INSERT OR REPLACE INTO core_policy VALUES(?,?,?,?,?,?)',
                       (scope,max(next_at,now+gap),cooldown,gap,healthy,now))
            # Retain unexpired cooldowns even for credentials no longer in use.
            db.execute('DELETE FROM core_policy WHERE updated<? AND cooldown<?',(now-30*86400,now))

    def release_child(self, result_path):
        # Called only after the exact subprocess has exited and been reaped.
        # A per-launch nonce avoids confusing a reused OS process id.
        with self.connect() as db:
            db.execute('DELETE FROM leases WHERE token LIKE ?', (self.key(str(result_path))+':%',))

    def cooldown(self, host, seconds):
        with self.connect() as db:
            db.execute('INSERT INTO hosts VALUES(?,?,?) ON CONFLICT(host) DO UPDATE SET cooldown=MAX(cooldown,excluded.cooldown)',
                       (host,0,time.time()+seconds))


def configured_state():
    root = os.environ.get('BOOKBRIDGE_LOOKUP_STATE')
    return LookupState(root) if root else None
