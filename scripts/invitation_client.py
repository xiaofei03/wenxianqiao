"""Shared Mac/Windows invitation client. No research data or account secrets leave here."""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
import secrets
import time
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from platform_runtime import load_private_json, save_private_json
from product_contract import CONTRACT


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *_args, **_kwargs):
        return None


class InvitationError(Exception):
    pass


def _endpoint(base, path):
    parsed = urlsplit(base)
    try:
        port = parsed.port
    except ValueError:
        raise InvitationError('invitation_service_invalid') from None
    if (parsed.scheme != 'https' or not parsed.hostname or parsed.username or parsed.password
            or parsed.query or parsed.fragment or port not in (None, 443)
            or not re.fullmatch(r'/[A-Za-z0-9/_-]*', parsed.path)):
        raise InvitationError('invitation_service_invalid')
    return base.rstrip('/') + '/' + path.lstrip('/')


class InvitationClient:
    def __init__(self, root, url=None, clock=time.monotonic):
        self.root = Path(root)
        self.path = self.root / 'invitation-activation.json'
        self.url = url if url is not None else CONTRACT['invitation']['service_url']
        self.clock = clock
        self.next_check = 0
        self.active = False
        self.last_error = 'invitation_required'
        self.record = None
        if self.path.exists():
            try:
                record = load_private_json(self.path, encrypted=os.name == 'nt')
                if (isinstance(record, dict) and re.fullmatch(r'[a-f0-9]{32}', record.get('installation_id', ''))
                        and (record.get('activation_token') is None or
                             re.fullmatch(r'[a-f0-9]{64}', record['activation_token']))):
                    self.record = record
            except (OSError, ValueError, TypeError, KeyError):
                self.last_error = 'invitation_storage_invalid'
        if self.record is None:
            self.record = {'installation_id': secrets.token_hex(16)}
            save_private_json(self.path, self.record, encrypted=os.name == 'nt')

    def _post(self, path, body, admin=None):
        raw = json.dumps(body, ensure_ascii=False).encode('utf-8')
        headers = {'Content-Type': 'application/json', 'Accept': 'application/json'}
        if admin is not None:
            if not isinstance(admin, str) or len(admin) < 32 or len(admin) > 256 or '\n' in admin:
                raise InvitationError('invitation_admin_denied')
            headers['Authorization'] = 'Bearer ' + admin
        request = Request(_endpoint(self.url, path), raw, headers, method='POST')
        try:
            with build_opener(_NoRedirect()).open(request, timeout=4) as response:
                if response.status != 200 and response.status != 201:
                    raise InvitationError('invitation_service_error')
                payload = response.read(8193)
        except HTTPError as exc:
            errors = {400:'invitation_invalid_input', 403:'invitation_admin_denied' if admin is not None else 'invitation_denied',
                      409:'invitation_used', 429:'invitation_rate_limited'}
            raise InvitationError(errors.get(exc.code, 'invitation_service_error')) from None
        except (URLError, OSError, TimeoutError):
            raise InvitationError('invitation_network_unavailable') from None
        if len(payload) > 8192:
            raise InvitationError('invitation_service_error')
        try:
            result = json.loads(payload)
        except (ValueError, UnicodeError):
            raise InvitationError('invitation_service_error') from None
        if not isinstance(result, dict):
            raise InvitationError('invitation_service_error')
        return result

    def check(self, force=False):
        if not self.record.get('activation_token'):
            self.active = False
            self.last_error = 'invitation_required'
            return False
        if not force and self.active and self.clock() < self.next_check:
            return True
        try:
            result = self._post('v1/check', {'installation_id': self.record['installation_id'],
                                             'activation_token': self.record['activation_token']})
            if result.get('active') is not True:
                raise InvitationError('invitation_denied')
        except InvitationError as exc:
            self.active = False
            self.last_error = str(exc)
            self.next_check = 0
            return False
        self.active = True
        self.last_error = ''
        interval = result.get('next_check_after', 900)
        if type(interval) is not int:
            interval = 900
        self.next_check = self.clock() + min(max(interval, 60), 900)
        return True

    def activate(self, code):
        if not isinstance(code, str) or not re.fullmatch(r'WQ-[A-Za-z0-9_-]{24,48}', code.strip()):
            raise InvitationError('invitation_invalid_input')
        result = self._post('v1/activate', {'code': code.strip(), 'installation_id': self.record['installation_id']})
        token = result.get('activation_token')
        if not isinstance(token, str) or not re.fullmatch(r'[a-f0-9]{64}', token):
            raise InvitationError('invitation_service_error')
        self.record['activation_token'] = token
        save_private_json(self.path, self.record, encrypted=os.name == 'nt')
        self.active = True
        self.last_error = ''
        self.next_check = self.clock() + 900
        return {'active': True, 'expires_at': result.get('expires_at')}

    def create(self, admin_token, days=30, label=''):
        return self._post('v1/admin/invitations', {'days': days, 'label': label}, admin_token)

    def revoke(self, admin_token, identifier):
        if not isinstance(identifier, str) or not re.fullmatch(r'[a-f0-9]{32}', identifier):
            raise InvitationError('invitation_invalid_input')
        return self._post('v1/admin/invitations/' + identifier + '/revoke', {}, admin_token)

    def list_invitations(self, admin_token):
        if not isinstance(admin_token, str) or not 32 <= len(admin_token) <= 256 or '\n' in admin_token:
            raise InvitationError('invitation_admin_denied')
        headers = {'Authorization': 'Bearer ' + admin_token, 'Accept': 'application/json'}
        request = Request(_endpoint(self.url, 'v1/admin/invitations'), headers=headers, method='GET')
        try:
            with build_opener(_NoRedirect()).open(request, timeout=4) as response:
                payload = response.read(131073)
            if len(payload) > 131072:
                raise ValueError()
            result = json.loads(payload)
            if not isinstance(result, dict) or not isinstance(result.get('invitations'), list):
                raise ValueError()
            return result
        except HTTPError as exc:
            raise InvitationError('invitation_admin_denied' if exc.code == 403 else 'invitation_service_error') from None
        except (URLError, OSError, TimeoutError):
            raise InvitationError('invitation_network_unavailable') from None
        except (ValueError, UnicodeError):
            raise InvitationError('invitation_service_error') from None
