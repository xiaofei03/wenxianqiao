"""Online invitation authority. Deploy behind HTTPS with a production WSGI server.

Only this service holds the signing secret and invitation database. No paper,
research account credentials, DOI, or PDF is sent here.
"""
from __future__ import annotations

import hashlib
import hmac
import ipaddress
import json
import os
from contextlib import contextmanager
from pathlib import Path
import re
import secrets
import sqlite3
import time
from urllib.parse import unquote


CODE_RE = re.compile(r'WQ-[A-Za-z0-9_-]{24,48}')
INSTALL_RE = re.compile(r'[a-f0-9]{32}')
TOKEN_RE = re.compile(r'[a-f0-9]{64}')
ID_RE = re.compile(r'[a-f0-9]{32}')
MAX_BODY = 2048
WINDOW_SECONDS = 600
MAX_ACTIVATION_ATTEMPTS = 12


class InvitationAuthority:
    def __init__(self, database: Path, admin_token: str, signing_secret: str, clock=time.time):
        if len(admin_token) < 32 or len(signing_secret) < 32:
            raise ValueError('Admin token and signing secret must each have at least 32 characters')
        self.database = Path(database)
        self.database.parent.mkdir(parents=True, exist_ok=True)
        self.admin_token = admin_token
        self.signing_secret = signing_secret.encode()
        self.clock = clock
        with self.connect() as db:
            db.executescript('''
                CREATE TABLE IF NOT EXISTS invitations (
                    id TEXT PRIMARY KEY, code_hash TEXT UNIQUE NOT NULL,
                    created_at INTEGER NOT NULL, expires_at INTEGER NOT NULL,
                    revoked_at INTEGER, label TEXT NOT NULL DEFAULT ''
                );
                CREATE TABLE IF NOT EXISTS activations (
                    id TEXT PRIMARY KEY, invitation_id TEXT UNIQUE NOT NULL,
                    installation_id TEXT NOT NULL, token_hash TEXT UNIQUE NOT NULL,
                    created_at INTEGER NOT NULL, last_check INTEGER NOT NULL,
                    revoked_at INTEGER,
                    FOREIGN KEY(invitation_id) REFERENCES invitations(id)
                );
                CREATE TABLE IF NOT EXISTS attempts (
                    remote_hash TEXT NOT NULL, at INTEGER NOT NULL
                );
                CREATE INDEX IF NOT EXISTS attempts_by_remote ON attempts(remote_hash,at);
            ''')

    @contextmanager
    def connect(self):
        db = sqlite3.connect(self.database, timeout=10, isolation_level=None)
        try:
            db.execute('PRAGMA foreign_keys=ON')
            db.execute('PRAGMA busy_timeout=10000')
            yield db
        finally:
            db.close()

    def digest(self, value):
        return hmac.new(self.signing_secret, value.encode(), hashlib.sha256).hexdigest()

    def token_for(self, code_hash, installation_id):
        return self.digest('token:' + code_hash + ':' + installation_id)

    def admin(self, token):
        return bool(token) and hmac.compare_digest(token, self.admin_token)

    def create(self, token, days=30, label=''):
        if not self.admin(token):
            return 403, {'error': 'admin_denied'}
        if type(days) is not int or not 1 <= days <= 365 or not isinstance(label, str) or len(label) > 80:
            return 400, {'error': 'invalid_request'}
        now = int(self.clock())
        code = 'WQ-' + secrets.token_urlsafe(24)
        identifier = secrets.token_hex(16)
        expires = now + days * 86400
        with self.connect() as db:
            db.execute('INSERT INTO invitations (id,code_hash,created_at,expires_at,label) VALUES (?,?,?,?,?)',
                       (identifier, self.digest('code:' + code), now, expires, label))
        return 201, {'id': identifier, 'code': code, 'expires_at': expires}

    def list_invitations(self, token):
        if not self.admin(token):
            return 403, {'error': 'admin_denied'}
        with self.connect() as db:
            rows = db.execute('''SELECT i.id,i.created_at,i.expires_at,i.revoked_at,i.label,
                                a.installation_id,a.last_check,a.revoked_at
                                FROM invitations i LEFT JOIN activations a ON a.invitation_id=i.id
                                ORDER BY i.created_at DESC LIMIT 200''').fetchall()
        return 200, {'invitations': [dict(zip(('id','created_at','expires_at','revoked_at','label',
                                               'installation_id','last_check','activation_revoked_at'), row)) for row in rows]}

    def revoke(self, token, identifier):
        if not self.admin(token):
            return 403, {'error': 'admin_denied'}
        if not isinstance(identifier, str) or not ID_RE.fullmatch(identifier):
            return 400, {'error': 'invalid_request'}
        with self.connect() as db:
            result = db.execute('UPDATE invitations SET revoked_at=COALESCE(revoked_at,?) WHERE id=?',
                                (int(self.clock()), identifier))
        return (200, {'revoked': True}) if result.rowcount else (404, {'error': 'not_found'})

    def activate(self, code, installation_id, remote):
        if not isinstance(code, str) or not CODE_RE.fullmatch(code) or not isinstance(installation_id, str) or not INSTALL_RE.fullmatch(installation_id):
            return 400, {'error': 'invalid_request'}
        now = int(self.clock())
        remote_hash = self.digest('remote:' + (remote or 'unknown'))
        with self.connect() as db:
            try:
                db.execute('BEGIN IMMEDIATE')
                db.execute('DELETE FROM attempts WHERE at<?', (now-WINDOW_SECONDS,))
                count = db.execute('SELECT COUNT(*) FROM attempts WHERE remote_hash=?', (remote_hash,)).fetchone()[0]
                if count >= MAX_ACTIVATION_ATTEMPTS:
                    db.execute('COMMIT')
                    return 429, {'error': 'rate_limited'}
                db.execute('INSERT INTO attempts(remote_hash,at) VALUES (?,?)', (remote_hash,now))
                row = db.execute('''SELECT i.id,i.code_hash,i.expires_at,i.revoked_at,
                                    a.id,a.installation_id,a.revoked_at
                                    FROM invitations i LEFT JOIN activations a ON a.invitation_id=i.id
                                    WHERE i.code_hash=?''', (self.digest('code:' + code),)).fetchone()
                if not row or row[2] <= now or row[3] is not None or row[6] is not None:
                    db.execute('COMMIT')
                    return 403, {'error': 'invite_invalid'}
                if row[4] and row[5] != installation_id:
                    db.execute('COMMIT')
                    return 409, {'error': 'invite_used'}
                token = self.token_for(row[1], installation_id)
                if not row[4]:
                    db.execute('''INSERT INTO activations
                                  (id,invitation_id,installation_id,token_hash,created_at,last_check)
                                  VALUES (?,?,?,?,?,?)''',
                               (secrets.token_hex(16),row[0],installation_id,self.digest('activation:' + token),now,now))
                db.execute('COMMIT')
                return 200, {'activation_token': token, 'expires_at': row[2]}
            except Exception:
                db.execute('ROLLBACK')
                raise

    def check(self, token, installation_id):
        if not isinstance(token, str) or not TOKEN_RE.fullmatch(token) or not isinstance(installation_id, str) or not INSTALL_RE.fullmatch(installation_id):
            return 400, {'error': 'invalid_request'}
        now = int(self.clock())
        with self.connect() as db:
            row = db.execute('''SELECT a.id,i.expires_at,i.revoked_at,a.revoked_at
                                FROM activations a JOIN invitations i ON i.id=a.invitation_id
                                WHERE a.token_hash=? AND a.installation_id=?''',
                             (self.digest('activation:' + token), installation_id)).fetchone()
            if not row or row[1] <= now or row[2] is not None or row[3] is not None:
                return 403, {'active': False, 'error': 'activation_inactive'}
            db.execute('UPDATE activations SET last_check=? WHERE id=?', (now,row[0]))
        return 200, {'active': True, 'expires_at': row[1], 'next_check_after': 900}


class Application:
    """Small WSGI surface; TLS and request throttling also belong at the proxy."""
    def __init__(self, authority):
        self.authority = authority

    def __call__(self, environ, start_response):
        path = unquote(environ.get('PATH_INFO', ''))
        method = environ.get('REQUEST_METHOD', '')
        admin = environ.get('HTTP_AUTHORIZATION', '')
        admin = admin[7:] if admin.startswith('Bearer ') else ''
        try:
            size = int(environ.get('CONTENT_LENGTH', '0') or '0')
        except ValueError:
            size = MAX_BODY + 1
        if size < 0 or size > MAX_BODY:
            status, result = 413, {'error': 'request_too_large'}
        else:
            try:
                body = json.loads(environ['wsgi.input'].read(size)) if size else {}
            except (ValueError, UnicodeError):
                body = None
            if not isinstance(body, dict):
                status, result = 400, {'error': 'invalid_request'}
            elif method == 'GET' and path == '/v1/health':
                status, result = 200, {'ok': True}
            elif method == 'GET' and path == '/v1/admin/invitations':
                status, result = self.authority.list_invitations(admin)
            elif method == 'POST' and path == '/v1/admin/invitations':
                status, result = self.authority.create(admin,body.get('days',30),body.get('label',''))
            elif method == 'POST' and path.startswith('/v1/admin/invitations/') and path.endswith('/revoke'):
                identifier = path[len('/v1/admin/invitations/'):-len('/revoke')].strip('/')
                status, result = self.authority.revoke(admin,identifier)
            elif method == 'POST' and path == '/v1/activate':
                remote = environ.get('REMOTE_ADDR','')
                # Only the loopback proxy may supply a client address. Never
                # trust an internet client's X-Real-IP header directly.
                if remote in ('127.0.0.1','::1'):
                    proposed = environ.get('HTTP_X_REAL_IP','')
                    try:
                        remote = str(ipaddress.ip_address(proposed))
                    except ValueError:
                        pass
                status, result = self.authority.activate(body.get('code'),body.get('installation_id'),remote)
            elif method == 'POST' and path == '/v1/check':
                status, result = self.authority.check(body.get('activation_token'),body.get('installation_id'))
            else:
                status, result = 404, {'error': 'not_found'}
        response = json.dumps(result,ensure_ascii=False,separators=(',',':')).encode()
        start_response(str(status)+' '+{200:'OK',201:'Created',400:'Bad Request',403:'Forbidden',
                                        404:'Not Found',409:'Conflict',413:'Content Too Large',429:'Too Many Requests'}[status],
                       [('Content-Type','application/json; charset=utf-8'),('Cache-Control','no-store'),
                        ('X-Content-Type-Options','nosniff'),('Content-Length',str(len(response)))])
        return [response]


def from_environment():
    token_path = Path(os.environ.get('WENXIANQIAO_ADMIN_TOKEN_FILE','/nonexistent'))
    secret_path = Path(os.environ.get('WENXIANQIAO_SIGNING_SECRET_FILE','/nonexistent'))
    token = token_path.read_text(encoding='ascii').strip()
    secret = secret_path.read_text(encoding='ascii').strip()
    database = Path(os.environ.get('WENXIANQIAO_INVITE_DATABASE','./invitation.sqlite'))
    return Application(InvitationAuthority(database,token,secret))


app = None  # WSGI entrypoint created lazily, so imports and tests need no secrets.


def wsgi(environ,start_response):
    global app
    if app is None:
        app = from_environment()
    return app(environ,start_response)
