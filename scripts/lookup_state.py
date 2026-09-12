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
        self.path = folder/'lookup.sqlite'
        if self.path.is_symlink():
            raise ValueError('lookup_state_symlink')
        with self.connect() as db:
            db.executescript('''
                CREATE TABLE IF NOT EXISTS cache(key TEXT PRIMARY KEY,at REAL,expires REAL,value TEXT);
                CREATE TABLE IF NOT EXISTS hosts(host TEXT PRIMARY KEY,next REAL,cooldown REAL);
                CREATE TABLE IF NOT EXISTS leases(token TEXT PRIMARY KEY,host TEXT,expires REAL);
            ''')
        os.chmod(self.path, 0o600)

    def connect(self):
        # Explicit closing: sqlite connection context alone only commits.
        from contextlib import contextmanager
        @contextmanager
        def opened():
            db = sqlite3.connect(self.path, timeout=.5)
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
        limit, gap = (1, 3) if host == 'api.semanticscholar.org' else (2, 0)
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            db.execute('DELETE FROM leases WHERE expires<=?', (now,))
            db.execute('DELETE FROM hosts WHERE next<? AND cooldown<?', (now-3600,now-3600))
            row = db.execute('SELECT next,cooldown FROM hosts WHERE host=?', (host,)).fetchone()
            if row and row[1] > now:
                return None, 'shared_host_cooldown'
            active = db.execute('SELECT COUNT(*) FROM leases WHERE host=?', (host,)).fetchone()[0]
            if active >= limit or row and row[0] > now:
                return None, 'shared_host_busy'
            token = self.owner+':'+uuid.uuid4().hex
            db.execute('INSERT INTO leases VALUES(?,?,?)', (token,host,now+lease_seconds))
            db.execute('INSERT OR REPLACE INTO hosts VALUES(?,?,?)', (host,now+gap,row[1] if row else 0))
            return token, None

    def release(self, token):
        with self.connect() as db:
            db.execute('DELETE FROM leases WHERE token=?', (token,))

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
