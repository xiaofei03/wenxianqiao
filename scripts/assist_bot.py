#!/usr/bin/env python3
"""AbleSci helping client. HTTP default; optional local Chrome session transport.

Upload handshake observed in the site's SimpleUpload form on 2026-09-09.
Unknown writes never auto-retry. Run scan first; live mode requires explicit flags.
"""
from __future__ import annotations

import argparse
from concurrent.futures import Future, ThreadPoolExecutor, wait, FIRST_COMPLETED
from datetime import datetime, timezone
import getpass
import hashlib
from html.parser import HTMLParser
import http.cookiejar
import ipaddress
import importlib
import json
import math
import os
from pathlib import Path
import re
import signal
import socket
import ssl
import sqlite3
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse as urlparse
import urllib.request as request
import uuid
from product_contract import CONTRACT
import storage_route

UPLOAD_FOLLOWUP = CONTRACT['upload_followup']
PENDING_UPLOADS = ('posting_uncertain', 'submitted_unconfirmed', 'upload_quarantined')
INACTIVE_UPLOAD = 'upload_inactive_unconfirmed'


def upload_reconcile_delay(error, failures=1):
    """Separate queue rotation from a record's retry and server cooldown."""
    delay = min(UPLOAD_FOLLOWUP['error_max_retry_seconds'],
                UPLOAD_FOLLOWUP['error_retry_seconds'] * 2**min(max(0, failures-1), 4))
    if str(error) in ('site_http_429', 'site_rate_limited'):
        delay = max(delay, UPLOAD_FOLLOWUP['rate_limit_retry_seconds'])
    server_delay = getattr(error, 'retry_after', 0)
    if isinstance(server_delay, (int, float)) and math.isfinite(server_delay):
        delay = max(delay, server_delay)
    return delay


def with_retry_after(error, raw):
    """Keep only a parsed delay, never a response header or response body."""
    if raw:
        from lookup_state import retry_delay
        error.retry_after = retry_delay(raw)
    return error

BASE = 'https://www.ablesci.com'
# Exact buckets observed in the authenticated site's upload tickets. No wildcard.
# ableb1 confirmed by one user-authorized ticket on 2026-09-21.
APPROVED_UPLOAD_HOSTS = frozenset({
    'ables1.oss-cn-shanghai.aliyuncs.com',
    'ableb1.oss-cn-shanghai.aliyuncs.com',
})
STOP = threading.Event()
TRACE = {}
TRACE_FILE = None
VOID = set('area base br col embed hr img input link meta param source track wbr'.split())


class Halt(RuntimeError):
    """An authentication, schema or uncertain-write condition requiring review."""


class StopRequested(Halt):
    """Intentional read-side interruption, not a failed or uncertain write."""


class ReadCertificateError(Halt):
    """A GET failed TLS verification before its response could be trusted."""


class UploadDestinationError(Halt):
    """Allowlisted diagnostic facts only; never retain a signed URL or ticket."""
    def __init__(self, reason, host=''):
        self.diagnostic = dict(phase='storage_destination', reason=reason,
                               storage_sent=False)
        if re.fullmatch(r'[a-z0-9.-]{1,253}', host):
            self.diagnostic['host'] = host
        super().__init__('upload_destination_' + reason)


class TunUploadAddress(UploadDestinationError):
    """The raw URL is unsafe; only a separately verified public route can be used."""


class WrongDetailPage(Halt):
    """Exact unrelated journal template; never usable as request identity."""
    def __init__(self):
        super().__init__('site_wrong_detail_page')


class DetailSchemaError(Halt):
    """Fixed, secret-free parser evidence; isolation requires a verified page ID."""

    def __init__(self, field, count, isolatable=False):
        self.field, self.count, self.isolatable = field, count, isolatable
        super().__init__(f'detail_schema_changed:{field}:{count}')


def progress(stage, **facts):
    TRACE.clear()
    TRACE.update(stage=stage, **facts)
    log_event(dict(at=time.time(), **TRACE))


def log_event(event):
    line = json.dumps(event)
    print(line, file=sys.stderr, flush=True)
    if TRACE_FILE is not None:
        try:
            with TRACE_FILE.open('a', encoding='utf-8') as stream:
                stream.write(line + '\n')
        except OSError:
            pass  # Never hide the real network failure behind a logging failure.


class Node:
    def __init__(self, tag='', attrs=(), parent=None):
        self.tag, self.attrs, self.parent, self.children = tag, dict(attrs), parent, []

    def all(self, tag=None, cls=None):
        for child in self.children:
            if isinstance(child, Node):
                if (tag is None or child.tag == tag) and (cls is None or cls in child.attrs.get('class', '').split()):
                    yield child
                yield from child.all(tag, cls)

    def text(self):
        return ' '.join(c.text() if isinstance(c, Node) else c for c in self.children
                        if not isinstance(c, Node) or c.tag not in ('script', 'style'))


class Page(HTMLParser):
    def __init__(self, html):
        super().__init__(convert_charrefs=True)
        self.root = self.current = Node()
        self.feed(html)

    def handle_starttag(self, tag, attrs):
        n = Node(tag, attrs, self.current)
        self.current.children.append(n)
        if tag not in VOID:
            self.current = n

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        if tag not in VOID:
            self.handle_endtag(tag)

    def handle_endtag(self, tag):
        p = self.current
        while p.parent is not None:
            if p.tag == tag:
                self.current = p.parent
                break
            p = p.parent

    def handle_data(self, data):
        self.current.children.append(data)


def one(nodes):
    values = list(nodes)
    if len(values) != 1:
        raise Halt('page_schema_changed')
    return values[0]


def request_id(href):
    p = urlparse.urlsplit(urlparse.urljoin(BASE, href))
    ids = urlparse.parse_qs(p.query).get('id', [])
    if p.scheme != 'https' or p.netloc != 'www.ablesci.com' or p.path != '/assist/detail':
        return None
    return ids[0] if len(ids) == 1 and re.fullmatch(r'[A-Za-z0-9]{4,20}', ids[0]) else None


def scan_page(html):
    root = Page(html).root
    rows = []
    for heading in root.all('h2', 'assist-list-title'):
        # Skip pinned notices and files already uploaded, even on the waiting list.
        link = next((a for a in heading.all('a') if request_id(a.attrs.get('href', ''))), None)
        if link is None or any(w in link.attrs.get('class', '') for w in ('stick-assist', 'uploaded', 'completed')):
            continue
        row = {'id': request_id(link.attrs['href']), 'title': ' '.join(link.text().split())}
        row['pdf_hint']=any(urlparse.urlsplit(a.attrs.get('href','')).scheme in ('https','http') and
                            urlparse.urlsplit(a.attrs.get('href','')).path.lower().endswith('.pdf') for a in heading.all('a'))
        icons = list(heading.all('img', 'publisher-icon'))
        if len(icons) == 1:
            row['publisher_hint'] = icons[0].attrs.get('title', '')
        rows.append(row)
    # Preserve website order. Publisher names are not fixed priority tiers.
    rows = list({r['id']: r for r in rows}.values())
    return rows


def note_reason(note, title=''):
    text = (title + ' ' + note).lower()
    if any(w in text for w in ('补充材料', 'supplement', 'supporting information')):
        return 'skip_supplement'
    if any(w in text for w in ('禁止应助', '应助此贴', 'do not upload')):
        return 'skip_restricted'
    if any(w in note.lower() for w in ('版本', '正式版', '作者稿', 'accepted manuscript', 'published version', 'version of record')):
        return 'skip_version_request'
    remaining = re.sub(r'[\s，。！!?,.？；;:：、～~🙏👍😊]+', '', note.lower())
    phrases = ('非常感谢', '感谢帮助', '谢谢大家', '谢谢', '感谢', '辛苦了', '麻烦了',
               '感谢大佬', '谢谢大佬', '感谢老师', '谢谢老师', '谢谢各位', '万分感谢',
               '不胜感激', '感激不尽', '谢谢您', '感谢您', '麻烦您', '劳烦', '求助',
               '完整全文', '完整的', '完整', '电子版', '提供', '一份', '这篇', '的全文',
               '麻烦帮忙下载', '请帮忙下载', '帮忙下载', '麻烦提供', '请提供', '求助全文',
               '需要全文', '求全文', '需要', '全文', '下载', '正文', '论文', '文献',
               '麻烦', '帮忙', '帮我', '请', '求',
               'thankyouverymuch', 'manythanks', 'thankyou', 'thanks', 'please',
               'kindly', 'helpme', 'help', 'download', 'thepaper', 'thearticle',
               'ineed', 'couldyou', 'provide', 'thefullarticle', 'fullarticle', 'completearticle',
               'full-text', 'fulltext', 'pdf')
    for phrase in sorted(phrases, key=len, reverse=True):
        remaining = remaining.replace(phrase, '')
    return 'skip_note_review' if remaining else None


def skip_reason(item, own_id):
    if item.get('state') != 'waiting':
        return item.get('inactive_reason', 'skip_inactive_unknown')
    if not all(item.get(k) for k in ('doi','title','owner')):
        return 'skip_missing_info'
    if item['owner'] == own_id:
        return 'skip_own_request'
    if item.get('special'):
        return item.get('special_reason') or 'skip_note_review'
    return None


def detail_access_guard(root, html):
    """Access failures are global stops, never per-item schema exceptions."""
    # Check access boundaries before even considering a per-paper exception.
    if ('cf-chl-' in html or any('Just a moment' in n.text() for n in root.all('title'))
            or any(set(n.attrs.get('class', '').split()) & {'g-recaptcha', 'cf-turnstile', 'h-captcha'} for n in root.all())):
        raise Halt('browser_verification_required')
    # Inspect only page-level/system surfaces, not paper titles or user notes.
    titles = [' '.join(n.text().split()) for n in root.all('title')]
    system_text = ' '.join(n.text()[:2048] for n in root.all()
        if set(n.attrs.get('class', '').split()) & {'site-error', 'alert-danger'})
    verification_title = any(re.fullmatch(
        r'(?:安全验证|人机验证|请完成验证|Security Verification|Verify you are human)'
        r'(?:\s*[-|—]\s*(?:科研通|AbleSci(?:\.com)?|Cloudflare))?', title, re.I) for title in titles)
    rate_title = any(re.fullmatch(r'(?:429\s+)?Too Many Requests|访问过于频繁|请求过于频繁',
                                 title, re.I) for title in titles)
    if verification_title or any(word in system_text.casefold() for word in
           ('验证码', '人机验证', '安全验证', 'verify you are human', 'security verification')):
        raise Halt('browser_verification_required')
    if rate_title or any(word in system_text.casefold() for word in
           ('访问过于频繁', '请求过于频繁', '操作过于频繁', 'too many requests', 'rate limit exceeded')):
        raise Halt('site_rate_limited')
    if (any(n.attrs.get('id') == 'login-form' for n in root.all('form'))
            or any(n.attrs.get('type', '').lower() == 'password' for n in root.all('input'))
            or any('need-login-tips' in n.attrs.get('class', '').split() for n in root.all())):
        raise Halt('login_required')


def wrong_journal_detail(root):
    """Recognize the observed unrelated view, not arbitrary missing-ID pages.

    This is evidence of a wrong response, never of a valid request identity.
    Access guards must run before any recovery is considered.
    """
    titles = [n.text().strip() for head in root.all('head') for n in head.all('title')]
    containers = list(root.all('div', 'able-container-body'))
    return (titles == ['期刊详情 - 科研通'] and len(containers) == 1
            and 'journal-detail-page' in containers[0].attrs.get('class', '').split()
            and not any(root.all('input', 'assist-id-val'))
            and not any(root.all('table', 'stable'))
            and not any(root.all('span', 'assist-badge'))
            and not any(root.all('div', 'assist-detail-page')))


def detail_diagnostic(html):
    """Small fixed categories/counts only; never retain HTML, titles or tokens."""
    root = Page(html).root
    ids = len(list(root.all('input', 'assist-id-val')))
    tables = len(list(root.all('table', 'stable')))
    badges = len(list(root.all('span', 'assist-badge')))
    kind = 'detail_markers_present' if ids and tables and badges else 'unrecognized_detail'
    if wrong_journal_detail(root):
        kind = 'wrong_journal_page'
    try:
        detail_access_guard(root, html)
    except Halt as error:
        kind = str(error)
    return dict(page_kind=kind, identity_count=ids, table_count=tables, badge_count=badges)


def detail_page(html, expected_id):
    from paper_core import doi_normalize
    root = Page(html).root
    detail_access_guard(root, html)
    identities = list(root.all('input', 'assist-id-val'))
    if len(identities) != 1:
        raise DetailSchemaError('request_id', len(identities))
    identity = identities[0].attrs.get('value')
    if identity != expected_id:
        raise Halt('request_id_mismatch')
    cells = {}
    for table in root.all('table', 'stable'):
        for tr in table.all('tr'):
            td = [c for c in tr.children if isinstance(c, Node) and c.tag == 'td']
            if len(td) == 2:
                key = ' '.join(td[0].text().split())
                if key in cells and key in ('标题', 'DOI', '求助人', '备注'):
                    raise DetailSchemaError('duplicate_identity_row', 2)
                cells[key] = td[1]
    owner_cell = cells.get('求助人')
    owners = [a.attrs.get('data-id') for a in owner_cell.all('a', 'show-user-tips')] if owner_cell else []
    owner = owners[0] if len(owners) == 1 else None
    isolatable = bool(owner and re.fullmatch(r'[A-Za-z0-9]{2,40}', owner) and cells.get('标题'))
    badges = list(root.all('span', 'assist-badge'))
    if len(badges) != 1:
        raise DetailSchemaError('status_badge', len(badges), isolatable)
    badge = badges[0]
    state = 'waiting' if 'assist-badge-waiting' in badge.attrs.get('class', '').split() else 'closed_or_uploaded'
    badge_text = badge.text().strip()
    inactive_reason = ('skip_closed' if badge_text in ('已关闭','已完结','已取消') else
                       'skip_answered' if badge_text in ('待确认','已应助','已采纳') else 'skip_inactive_unknown')
    title_cell = cells.get('标题')
    title = ''
    if title_cell:
        # Accept an explicit copy-title button as well as a link; duplicate
        # controls are harmless only when their normalized values agree.
        titles = {' '.join(n.attrs.get('data-clipboard-text', '').split())
                  for n in title_cell.all() if n.attrs.get('title') == '复制标题'}
        if len(titles) != 1 or not next(iter(titles), ''):
            raise DetailSchemaError('title_copy', len(titles), isolatable)
        title = next(iter(titles))
    doi_cell = cells.get('DOI')
    dois = [n.attrs['data-clipboard-text'] for n in doi_cell.all() if n.attrs.get('data-clipboard-text')] if doi_cell else []
    doi_input_repaired = False
    try:
        doi = None
        if len(dois) == 1:
            # The request form sometimes repeats the same DOI after "doi:".
            # Preserve opaque suffixes; split only before another complete prefix.
            parts = re.split(r'\s*doi:\s*(?=10\.\d{4,9}/)', dois[0], flags=re.I)
            normalized = {doi_normalize(part) for part in parts if part.strip()}
            if len(normalized) == 1:
                doi = next(iter(normalized))
                doi_input_repaired = len(parts) > 1
    except ValueError:
        doi = None
    note = ' '.join(cells['备注'].text().split()) if '备注' in cells else ''
    # Do not interpret arbitrary user notes as executable instructions or assume
    # they request the ordinary article. Supplements and notices are not articles.
    special_reason = note_reason(note, title_cell.text()) if title_cell else 'skip_missing_info'
    special = special_reason is not None
    token = next((n.attrs.get('content') for n in root.all('meta') if n.attrs.get('name') == 'csrf-token'), None)
    # The requester cell contains the post's bounty. The sidebar also lists
    # unrelated rewards and account balances, so never scan the whole page.
    rewards = re.findall(r'悬赏\s*[:：]?\s*([0-9]{1,9})\s*积分', owner_cell.text()) if owner_cell else []
    reward = int(rewards[0]) if len(rewards) == 1 else None
    return dict(id=expected_id, reward_points=reward, title=title, doi=doi, owner=owner, state=state,
                doi_input_repaired=doi_input_repaired,
                special=special, csrf=token,
                special_reason=special_reason, inactive_reason=inactive_reason, badge_text=badge_text[:80],
                upload_form='new ss.SimpleUpload' in html and '/assist/upload-request' in html,
                login_required='need-login-tips' in html)


def scan_filtered(site, publishers):
    """Use only current site-advertised filters, not guessed endpoints."""
    html = site.call('/assist/index?status=waiting')
    from help_scheduler import next_page
    site.waiting_next = next_page(html)
    ordinary = scan_page(html)
    paths = {}
    for a in Page(html).root.all('a'):
        p = urlparse.urlsplit(urlparse.urljoin(BASE, a.attrs.get('href','')))
        q = urlparse.parse_qs(p.query)
        names = q.get('publisher', [])
        if (p.scheme == 'https' and p.netloc == 'www.ablesci.com' and p.path == '/assist/index'
                and set(q) == {'status','publisher'} and q['status'] == ['waiting'] and len(names)==1):
            paths[names[0]] = p.path+'?'+p.query
    filtered = []
    for name in publishers:
        if STOP.is_set():
            break
        if name in paths:
            filtered.extend(scan_page(site.call(paths[name])))
    return list({row['id']:row for row in filtered+ordinary}.values())


def eligible(item, own_id):
    return skip_reason(item, own_id) is None


def upload_observation(html, owner, filename):
    """Require both our public account and exact filename in one timeline event."""
    matches = []
    other_uploads = 0
    own_upload_seen = False
    for body in Page(html).root.all('div', 'timeline-body'):
        users = [a.attrs.get('data-id') for p in body.all('p', 'timeline-user')
                 for a in p.all('a') if a.attrs.get('data-id')]
        text = ' '.join(body.text().split())
        if users == [owner] and '上传了文件' in text:
            own_upload_seen = True
        if len(users) == 1 and owner and users[0] != owner and '上传了文件' in text:
            other_uploads += 1
        if (users == [owner] and filename and '上传了文件' in text and
                re.search(r'(?<![\w.-])' + re.escape(filename) + r'(?![\w.-])', text)):
            matches.append(text)
    if len(matches) != 1:
        # This proves the request cannot accept another upload, not that our POST
        # failed. Keep its outcome unknown and permanently exclude this request.
        locked = '已经有人上传了文献，该状态下其他人无法上传' in ''.join(Page(html).root.text().split())
        return {'upload_attribution': 'not_verified', 'acceptance': 'not_verified', 'points_earned': None,
                'other_upload_blocks_request': bool(locked and other_uploads and not own_upload_seen)}
    return {'upload_attribution': 'account_and_filename_confirmed',
            'acceptance': 'pending' if '待审核' in matches[0] else 'not_verified', 'points_earned': None}


class NoRedirect(request.HTTPRedirectHandler):
    def http_error_302(self, req, fp, code, msg, headers):
        # Skip urllib's URL rewriting/parsing entirely. The default HTTP error
        # handler raises HTTPError with the original headers for our classifier.
        return None

    http_error_301 = http_error_303 = http_error_307 = http_error_308 = http_error_302

    def redirect_request(self, *args, **kwargs):
        # Refuse to follow (especially POSTs), but let urllib expose HTTPError
        # so Site can distinguish an expired session from an unknown redirect.
        return None


def login_rejection_reason(result):
    """Classify explicit server text; never log/echo arbitrary response content.

    Business codes are not assumed to have undocumented meanings. Unknown or
    ambiguous replies remain unclassified, rather than blaming the password.
    """
    message = ' '.join(value[:2048] for key in ('msg', 'message', 'error')
                       if isinstance(value := result.get(key), str)).casefold()
    if any(word in message for word in ('验证码', '人机验证', '安全验证', 'captcha', 'two-factor', '二次验证')):
        return 'login_verification_required'
    if any(word in message for word in ('过于频繁', '频繁操作', '尝试次数', 'too many', 'rate limit')):
        return 'login_rate_limited'
    if any(word in message for word in ('账号已禁用', '账户已禁用', '账号被封', '账户已锁定', 'account locked', 'account disabled')):
        return 'login_account_restricted'
    if any(word in message for word in ('csrf', '请求已过期', '页面已过期', 'request expired')):
        return 'login_form_expired'
    if any(word in message for word in ('密码错误', '密码不正确', '密码不匹配', '账号或密码', '账户或密码',
                                         '用户名或密码', '邮箱或密码', 'incorrect password', 'invalid credentials')):
        return 'login_credentials_rejected'
    return 'login_rejected_unknown'


def safe_host(url, allowed):
    if not isinstance(url, str) or len(url) > 2048 or any(ord(c) <= 32 or ord(c) == 127 for c in url) or '\\' in url:
        raise UploadDestinationError('invalid_url')
    try:
        p = urlparse.urlsplit(url)
        host, port = p.hostname or '', p.port
    except ValueError:
        raise UploadDestinationError('invalid_url') from None
    if p.scheme != 'https':
        raise UploadDestinationError('https_required', host)
    if not host or host not in allowed:
        raise UploadDestinationError('host_not_approved', host)
    if port not in (None, 443):
        raise UploadDestinationError('port_not_approved', host)
    if p.username is not None or p.password is not None or '?' in url or '#' in url:
        raise UploadDestinationError('url_credentials_or_parameters', host)
    # Defence in depth; deploy with network egress rules too (DNS can change).
    try:
        addresses = socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
    except OSError:
        raise UploadDestinationError('dns_failed', host) from None
    ips = [ipaddress.ip_address(a[4][0]) for a in addresses]
    if host in APPROVED_UPLOAD_HOSTS and storage_route.tun_answers(ips):
        raise TunUploadAddress('nonpublic_address', host)
    if not ips or not all(storage_route.public_address(ip) for ip in ips):
        raise UploadDestinationError('nonpublic_address', host)
    return url


def storage_opener(url, allowed):
    try:
        safe_host(url, allowed)
    except TunUploadAddress as error:
        bucket = error.diagnostic['host']
        try:
            address = storage_route.resolve_public(bucket, request.build_opener(NoRedirect()))
        except ValueError:
            raise UploadDestinationError('tun_resolution_failed', bucket) from None
        progress('storage_tun_route', host=bucket)
        return request.build_opener(NoRedirect(), storage_route.StorageHTTPSHandler(bucket, address))
    return request.build_opener(NoRedirect())


class Site:
    def receive_official_pdf(self, path, target, stop, free_fast=False, **options):
        from official_pdf import receive
        receive(self.jar,path,target,stop,free_fast,**options)

    def __init__(self, interval=3):
        self.jar = http.cookiejar.CookieJar()  # memory only; never browser cookie export
        self.opener = request.build_opener(NoRedirect(), request.HTTPCookieProcessor(self.jar))
        self.interval, self.last = interval, 0.0
        self.rate_limit_until = 0.0
        self.response_diagnostic = {}

    def call(self, path, fields=None):
        remaining = getattr(self, 'rate_limit_until', 0.0)-time.monotonic()
        if remaining > 0:
            error = Halt('site_rate_limited')
            error.retry_after = remaining
            raise error
        route = urlparse.urlsplit(path).path
        method = 'GET' if fields is None else 'POST'
        for attempt in range(1, 3 if fields is None else 2):
            progress('site_request', method=method, route=route, attempt=attempt)
            started = time.monotonic()
            try:
                result = self._call_once(path, fields)
            except Halt as error:
                if str(error) in ('site_http_429', 'site_rate_limited'):
                    self.hold_rate_limit(error)
                if fields is None and attempt == 1 and str(error) in ('site_http_502', 'site_http_503', 'site_http_504'):
                    progress('read_server_retry', method=method, route=route, delay_seconds=3)
                    if STOP.wait(3):
                        raise StopRequested('stopped') from None
                    continue
                # A lost page slot is safe to repeat only for reads. Never repeat
                # an upload whose server-side outcome could already be committed.
                if fields is None and attempt == 1 and str(error) == 'browser_context_lost':
                    progress('read_context_retry', method=method, route=route)
                    continue
                raise
            except (TimeoutError, urllib.error.URLError, ssl.SSLError, ConnectionError, socket.gaierror) as error:
                cause = getattr(error, 'reason', error)
                if isinstance(cause, ssl.SSLCertVerificationError):
                    progress('site_transport_failure', method=method, route=route,
                             failure='tls_certificate_error', reason='site_tls_certificate_error')
                    if fields is None:
                        raise ReadCertificateError('site_tls_certificate_error') from None
                    raise Halt('site_tls_certificate_error') from None
                timeout = isinstance(error, TimeoutError) or isinstance(getattr(error, 'reason', None), TimeoutError)
                if timeout and fields is None and attempt == 1:
                    progress('read_timeout_retry', method=method, route=route)
                    continue
                if isinstance(cause, ssl.SSLError):
                    progress('site_transport_failure', method=method, route=route,
                             failure='tls_connection_error', reason='site_transport_error')
                raise Halt('site_timeout' if timeout else 'site_transport_error') from None
            progress('site_response', method=method, route=route,
                     seconds=round(time.monotonic() - started, 2),
                     **getattr(self, 'response_diagnostic', {}))
            return result

    def hold_rate_limit(self, error):
        # Fail subsequent requests promptly rather than blocking the owner/UI
        # thread through a multi-minute server cooldown. No request is replayed.
        self.rate_limit_until = max(getattr(self, 'rate_limit_until', 0.0),
                                    time.monotonic()+upload_reconcile_delay(error))

    def _call_once(self, path, fields=None):
        self.response_diagnostic = {}
        if not path.startswith('/') or path.startswith('//'):
            raise Halt('unexpected_site_path')
        if STOP.wait(max(0, self.interval - (time.monotonic() - self.last))):
            raise StopRequested('stopped')
        self.last = time.monotonic()
        data = urlparse.urlencode(fields).encode() if fields is not None else None
        headers = {'User-Agent': 'ScansciAssist/0.1 (research helper)', 'Referer': BASE + '/'}
        if path == '/user/sign':
            headers['X-Requested-With'] = 'XMLHttpRequest'
        if fields is not None:
            headers.update({'Content-Type': 'application/x-www-form-urlencoded', 'X-Requested-With': 'XMLHttpRequest'})
        try:
            with self.opener.open(request.Request(BASE + path, data=data, headers=headers), timeout=25) as r:
                raw = r.read(4 * 1024 * 1024 + 1)
                mime = str(r.headers.get('Content-Type', '')).split(';', 1)[0].strip().lower()
                code = r.getcode()
                self.response_diagnostic = dict(response_bytes=len(raw),
                    content_type=mime if mime in ('text/html', 'text/plain', 'application/json', 'application/xhtml+xml') else 'other')
                if type(code) is int:
                    self.response_diagnostic['http_status'] = code
                if r.headers.get('cf-mitigated') == 'challenge' or len(raw) > 4 * 1024 * 1024:
                    raise Halt('challenge_or_oversize_response')
        except urllib.error.HTTPError as e:
            if e.headers.get('cf-mitigated') == 'challenge':
                progress('site_access_rejected', http_status=e.code, reason='browser_verification_required')
                e.close()
                raise Halt('browser_verification_required') from None
            if e.code in (301, 302, 303, 307, 308):
                reason = 'unexpected_redirect'
                try:
                    target = urlparse.urlsplit(urlparse.urljoin(BASE + path, e.headers.get('Location', '')))
                    # Classify the site's observed HTTP login Location without
                    # following it. Login always starts afresh at HTTPS BASE;
                    # never send cookies/passwords to the downgraded URL.
                    login_transport = (target.scheme == 'https' and target.port in (None, 443)
                                       or target.scheme == 'http' and target.port in (None, 80))
                    if (fields is None and urlparse.urlsplit(path).path != '/site/login'
                            and login_transport and target.hostname == urlparse.urlsplit(BASE).hostname
                            and not target.username and not target.password
                            and not target.fragment and target.path == '/site/login'):
                        reason = 'login_required'
                except ValueError:
                    pass
                progress('site_redirect_blocked', http_status=e.code, method='GET' if fields is None else 'POST',
                         route=urlparse.urlsplit(path).path, reason=reason)
                e.close()
                raise Halt(reason) from None
            progress('site_access_rejected', http_status=e.code, reason='site_http_' + str(e.code))
            error = with_retry_after(Halt('site_http_' + str(e.code)), e.headers.get('Retry-After'))
            e.close()
            raise error from None
        text = raw.decode('utf-8')
        if '<title>Just a moment' in text or 'cf-chl-' in text:
            raise Halt('browser_verification_required')
        if fields is None:
            return text
        try:
            result = json.loads(text)
            if not isinstance(result, dict) or type(result.get('code')) is not int:
                raise ValueError()
            return result
        except (ValueError, TypeError):
            raise Halt('unexpected_json_response') from None

    def login(self, username, password):
        html = self.call('/site/login')
        root = Page(html).root
        try:
            detail_access_guard(root, html)
        except Halt as exc:
            if str(exc) != 'login_required':  # A normal password form is expected here.
                raise
        tokens = [n.attrs.get('content') for n in root.all('meta') if n.attrs.get('name') == 'csrf-token']
        if len(tokens) != 1 or not tokens[0]:
            raise Halt('login_form_unrecognized')
        token = tokens[0]
        result = self.call('/site/login', {'_csrf': token, 'email': username, 'password': password, 'remember': ''})
        if result['code'] != 0:
            reason = login_rejection_reason(result)
            progress('login_rejected', response_code=result['code'], reason=reason)
            raise Halt(reason)
        html = self.call('/my/assist-give')
        logout = [a for a in Page(html).root.all('a') if
                  urlparse.urljoin(BASE, a.attrs.get('href', '')) == BASE + '/site/logout']
        if 'able-head-user-guest' in html or 'id="login-form"' in html or not logout:
            raise Halt('login_not_confirmed')

    def detail(self, ident, owner=None, filename=None):
        # Same-operation GET recovery works before lookup, before a POST and on
        # readback. It never repeats a POST or accepts the list's ID as proof.
        for attempt in range(1, 4):
            html = self.call('/assist/detail?id=' + ident)
            try:
                item = detail_page(html, ident)
            except DetailSchemaError as error:
                diagnostic = detail_diagnostic(html)
                if diagnostic['page_kind'] != 'wrong_journal_page':
                    progress('detail_parse_failed', request_id=ident, reason=str(error),
                             **getattr(self, 'response_diagnostic', {}), **diagnostic)
                    raise
                progress('detail_wrong_page', request_id=ident, attempt=attempt,
                         **getattr(self, 'response_diagnostic', {}), **diagnostic)
                if getattr(self, 'defer_wrong_detail', False) or attempt == 3:
                    raise WrongDetailPage() from None
                progress('detail_page_retry', request_id=ident, attempt=attempt,
                         delay_seconds=3, reason='site_wrong_detail_page')
                if STOP.wait(3):
                    raise StopRequested('stopped')
                continue
            if attempt > 1:
                progress('detail_page_recovered', request_id=ident, attempt=attempt)
            if owner and filename:
                item['upload_observation'] = upload_observation(html, owner, filename)
            return item

    def confirm_account(self, expected):
        html = self.call('/my/home')
        root = Page(html).root
        detail_access_guard(root, html)
        ids = set()
        for a in root.all('a'):
            p = urlparse.urlsplit(urlparse.urljoin(BASE, a.attrs.get('href', '')))
            if p.netloc == 'www.ablesci.com' and p.path == '/user/home':
                ids.update(urlparse.parse_qs(p.query).get('id', []))
        if ids != {expected}:
            raise Halt('logged_in_account_id_not_confirmed')
        progress('account_confirmed', own_user_id=expected)


class BrowserSite(Site):
    """Same-origin HTTP in an existing logged-in tab, no clicks/cookie extraction.

    Uses Apple Events only to execute bounded fetches. The browser keeps cookies.
    Does not open/navigate tabs, change browser preferences or retry POSTs.
    """
    def __init__(self, tab_url=None, interval=3):
        self.interval, self.last = interval, 0.0
        self.rate_limit_until = 0.0
        self.tab_url, self.target = tab_url, None
        p = urlparse.urlsplit(tab_url or BASE + '/')
        if p.scheme != 'https' or p.netloc != 'www.ablesci.com' or p.username or p.password:
            raise Halt('browser_tab_must_be_ablesci_https')
        if sys.platform != 'darwin':
            raise Halt('browser_session_requires_macos')

    @classmethod
    def prepare_worker(cls, separate_window=False):
        """Explicit setup only: a separate plain-text same-origin worker page.

        Existing browsing tabs are never navigated or closed. No cookies leave
        Chrome. The normal request adapter still never creates or switches tabs.
        """
        worker_url = BASE + '/robots.txt#ablesci-helper-worker'
        if separate_window:
            worker_url += '-window'
        site = cls(worker_url)
        script = '''on run argv
tell application "Google Chrome"
set matches to {}
set hostWindow to missing value
repeat with w in windows
repeat with t in tabs of w
if URL of t starts with "https://www.ablesci.com/" then
if hostWindow is missing value then set hostWindow to w
if URL of t is (item 1 of argv) then set end of matches to {id of w, id of t}
end if
end repeat
end repeat
if (count of matches) > 1 then return "ambiguous"
if (count of matches) is 1 then
set pair to item 1 of matches
return (item 1 of pair as text) & linefeed & (item 2 of pair as text)
end if
if (item 2 of argv) is "window" then
set workerWindow to make new window with properties {mode:"normal"}
set URL of active tab of workerWindow to (item 1 of argv)
set minimized of workerWindow to true
return (id of workerWindow as text) & linefeed & (id of active tab of workerWindow as text)
end if
if hostWindow is missing value then return "missing"
set oldIndex to active tab index of hostWindow
try
set workerTab to make new tab at end of tabs of hostWindow with properties {URL:(item 1 of argv)}
set active tab index of hostWindow to oldIndex
on error
set active tab index of hostWindow to oldIndex
return "setup_failed"
end try
return (id of hostWindow as text) & linefeed & (id of workerTab as text)
end tell
end run'''
        try:
            result = subprocess.run(['osascript', '-e', script, worker_url,
                                     'window' if separate_window else 'tab'],
                                    capture_output=True, text=True, timeout=15)
        except subprocess.TimeoutExpired:
            raise Halt('browser_worker_setup_timeout') from None
        pair = result.stdout.strip().splitlines()
        if result.returncode or len(pair) != 2 or not all(re.fullmatch(r'\d+', n) for n in pair):
            raise Halt('browser_worker_setup_failed')
        site.target = tuple(pair)
        for _ in range(20):
            if STOP.wait(0.5):
                raise StopRequested('stopped')
            # A challenge/redirect is not a worker document and is never bypassed.
            raw = site.chrome('JSON.stringify({ready:document.readyState,url:location.href,'
                              'type:document.contentType,scripts:document.scripts.length})')
            try:
                doc = json.loads(raw)
            except (ValueError, TypeError):
                raise Halt('browser_worker_document_unverified') from None
            if not isinstance(doc, dict):
                raise Halt('browser_worker_document_unverified')
            if doc.get('ready') == 'complete':
                if doc.get('url') != worker_url or doc.get('type') != 'text/plain' or doc.get('scripts') != 0:
                    raise Halt('browser_worker_document_unverified')
                return {'browser_tab_url': worker_url, 'window_id': site.target[0],
                        'tab_id': site.target[1], 'verified_plain_document': True}
        raise Halt('browser_worker_load_timeout')

    def chrome(self, javascript):
        script = '''on run argv
tell application "Google Chrome"
if (item 2 of argv) is not "" then
set w to window id ((item 2 of argv) as integer)
set t to tab id ((item 3 of argv) as integer) of w
if URL of t does not start with "https://www.ablesci.com/" then return "__TAB_NOT_UNIQUE__"
if (item 1 of argv) is not "" and URL of t is not (item 1 of argv) then return "__TAB_NOT_UNIQUE__"
set resultText to execute t javascript (item 4 of argv)
return (id of w as text) & linefeed & (id of t as text) & linefeed & resultText
end if
set matches to {}
repeat with w in windows
repeat with t in tabs of w
if URL of t starts with "https://www.ablesci.com/" then
if (item 1 of argv) is "" or URL of t is (item 1 of argv) then
set end of matches to {id of w, id of t}
end if
end if
end repeat
end repeat
if (count of matches) is 0 then return "__TAB_NOT_UNIQUE__"
if (item 1 of argv) is not "" and (item 2 of argv) is "" and (count of matches) is not 1 then return "__TAB_NOT_UNIQUE__"
set targetIds to item 1 of matches
repeat with w in windows
if (id of w as text) is (item 1 of targetIds as text) then
repeat with t in tabs of w
if (id of t as text) is (item 2 of targetIds as text) then
set resultText to execute t javascript (item 4 of argv)
return (id of w as text) & linefeed & (id of t as text) & linefeed & resultText
end if
end repeat
end if
end repeat
return "__TAB_NOT_UNIQUE__"
end tell
end run'''
        try:
            output = subprocess.run(['osascript', '-e', script, self.tab_url or '',
                                     *(self.target or ('', '')), javascript],
                                    capture_output=True, text=True, timeout=15)
        except subprocess.TimeoutExpired:
            raise Halt('browser_command_timeout') from None
        if output.returncode:
            # AppleScript errors can echo JS containing CSRF: never expose stderr.
            # Preserve only the numeric trailer, not any echoed script or token.
            code = re.search(r'\((-?\d{1,6})\)\s*$', output.stderr or '')
            if code:
                raise Halt('browser_automation_error_code_' + code.group(1))
            raise Halt('browser_automation_unavailable')
        if output.stdout.strip() == '__TAB_NOT_UNIQUE__':
            raise Halt('browser_tab_missing_or_ambiguous')
        parts = output.stdout.strip().split('\n', 2)
        if len(parts) != 3 or not all(re.fullmatch(r'\d+', n) for n in parts[:2]):
            raise Halt('browser_command_schema_changed')
        self.target = tuple(parts[:2])
        return parts[2]

    @staticmethod
    def check_path(path, fields):
        p = urlparse.urlsplit(path)
        if p.scheme or p.netloc or p.fragment or not path.startswith('/') or path.startswith('//'):
            raise Halt('unexpected_site_path')
        allowed = ('/', '/assist/index', '/assist/detail', '/my/assist-give', '/my/home')
        if (fields is None and p.path not in allowed) or (fields is not None and p.path != '/assist/upload-request'):
            raise Halt('browser_route_not_allowed')

    def _call_once(self, path, fields=None):
        self.check_path(path, fields)
        if STOP.wait(max(0, self.interval - (time.monotonic() - self.last))):
            raise StopRequested('stopped')
        self.last = time.monotonic()
        key = '__scansci_http_' + uuid.uuid4().hex
        config = json.dumps({'key': key, 'path': path, 'fields': fields})
        js = '''(() => {
const c = CONFIG;
if (location.origin !== "https://www.ablesci.com") return "wrong_origin";
const ac = new AbortController();
const slot = window[c.key] = {done:false, cancel:() => ac.abort()};
const timer = setTimeout(() => ac.abort(), 30000);
(async () => {
try {
const opts = {credentials:"same-origin", redirect:"error", signal:ac.signal};
if (c.fields !== null) Object.assign(opts,{method:"POST", body:new URLSearchParams(c.fields),
headers:{"Content-Type":"application/x-www-form-urlencoded", "X-Requested-With":"XMLHttpRequest"}});
const r = await fetch(c.path, opts);
if (!r.ok) {slot.error="site_http_"+r.status; slot.retryAfter=r.headers.get("Retry-After"); return;}
if (r.headers.get("cf-mitigated") === "challenge") {slot.error="browser_verification_required"; return;}
const reader=r.body.getReader(), chunks=[]; let size=0;
while(true){const part=await reader.read();if(part.done)break;
size+=part.value.length;if(size>4194304){await reader.cancel();slot.error="response_too_large";return;}
chunks.push(part.value);}
const bytes=new Uint8Array(size);let offset=0;
for(const part of chunks){bytes.set(part,offset);offset+=part.length;}
slot.text=new TextDecoder().decode(bytes);
} catch(e) {slot.error=e.name === "AbortError" ? "timeout" : "browser_fetch_failed";}
finally {clearTimeout(timer); slot.done=true;}
})();return "started";
})()'''.replace('CONFIG', config)
        if self.chrome(js) != 'started':
            raise Halt('browser_origin_changed')
        end = time.monotonic() + 40
        try:
            while time.monotonic() < end:
                if STOP.wait(0.4):
                    raise StopRequested('stopped')
                raw = self.chrome('JSON.stringify((() => {const s=window[' + json.dumps(key) +
                                  '];return s ? {done:s.done,error:s.error,text:s.text,retryAfter:s.retryAfter} : {error:"browser_context_lost",done:true};})())')
                try:
                    result = json.loads(raw)
                except ValueError:
                    raise Halt('browser_response_schema_changed') from None
                if not result.get('done'):
                    continue
                if result.get('error') == 'timeout':
                    raise TimeoutError()
                if result.get('error'):
                    raise with_retry_after(Halt(result['error']), result.get('retryAfter'))
                text = result.get('text', '')
                if '<title>Just a moment' in text or 'cf-chl-' in text:
                    raise Halt('browser_verification_required')
                if fields is None:
                    return text
                try:
                    data = json.loads(text)
                    if not isinstance(data, dict) or type(data.get('code')) is not int:
                        raise ValueError()
                    return data
                except ValueError:
                    raise Halt('unexpected_json_response') from None
            raise TimeoutError()
        finally:
            try:
                self.chrome('(() => {const k=' + json.dumps(key) +
                            ';window[k]?.cancel();delete window[k];return "cleared";})()')
            except Halt:
                pass  # Do not conceal original failure or retry an uncertain POST.

    def confirm_session(self):
        html = self.call('/my/assist-give')
        root = Page(html).root
        if not any(urlparse.urljoin(BASE, a.attrs.get('href', '')) == BASE + '/site/logout'
                   for a in root.all('a')) or 'able-head-user-guest' in html:
            raise Halt('browser_login_required')


class Ledger:
    def __init__(self, root):
        self.root = Path(root).resolve()
        self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.db = sqlite3.connect(self.root / 'assist.sqlite', timeout=10)
        self.db.execute('PRAGMA journal_mode=WAL')
        self.db.execute('CREATE TABLE IF NOT EXISTS jobs (id TEXT PRIMARY KEY, state TEXT, updated REAL, data TEXT)')
        self.db.execute('CREATE TABLE IF NOT EXISTS events (at REAL, id TEXT, state TEXT)')
        self.db.execute('CREATE INDEX IF NOT EXISTS jobs_state_updated ON jobs(state,updated)')
        self.db.execute('CREATE INDEX IF NOT EXISTS events_state_at ON events(state,at)')
        self.db.execute("""CREATE INDEX IF NOT EXISTS uploaded_by_round
            ON jobs(json_extract(data,'$.help_round')) WHERE state='uploaded'""")
        self.help_round = None
        self.compact_records = False
        # Old releases reserved the attempt before receiving the upload ticket.
        # A code-0 ticket plus an explicit pre-transfer rejection proves no PDF
        # was sent. Leave uncertain callbacks and the original attempt history alone.
        with self.db:
            moved = self.db.execute("""
                UPDATE jobs SET state='upload_destination_blocked'
                WHERE state IN ('posting_uncertain','submitted_unconfirmed','upload_quarantined')
                  AND json_extract(data,'$.upload_diagnostic.phase')='storage_destination'
                  AND json_type(data,'$.upload_diagnostic.storage_sent')='false'
                  AND json_type(data,'$.upload_diagnostic.response_code')='integer'
                  AND json_extract(data,'$.upload_diagnostic.response_code')=0
                RETURNING id""").fetchall()
            self.db.executemany('INSERT INTO events VALUES (?,?,?)',
                [(time.time(), ident, 'upload_destination_blocked') for ident, in moved])
        self.db.commit()

    def save(self, ident, state, data, *, observation=False):
        # Tokens, cookies, signed upload policies and passwords never enter ledger.
        def sanitize(value):
            if isinstance(value, dict):
                return {k: sanitize(v) for k, v in value.items() if k not in
                        ('csrf', 'password', 'policy', 'cookie', 'signature', 'callback', 'accessid')}
            if isinstance(value, list):
                return [sanitize(v) for v in value]
            return value
        clean = sanitize(data)
        previous = self.state(ident)
        if self.compact_records and isinstance(clean.get('artifact'), dict):
            # Keep identity, hashes, license proof and diagnostics, not a second
            # copy of publisher metadata or the full acquisition event transcript.
            clean['artifact'].pop('metadata', None)
            clean['artifact'].pop('events', None)
        with self.db:
            updated = previous[1] if observation and previous and previous[0] == state else time.time()
            self.db.execute('INSERT OR REPLACE INTO jobs VALUES (?,?,?,?)', (ident, state, updated, json.dumps(clean)))
            if not self.compact_records or previous is None or previous[0] != state:
                self.db.execute('INSERT INTO events VALUES (?,?,?)', (time.time(), ident, state))

    def state(self, ident):
        return self.db.execute('SELECT state,updated FROM jobs WHERE id=?', (ident,)).fetchone()

    def attempted_today(self):
        today = datetime.now(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0).timestamp()
        return self.db.execute("SELECT COUNT(DISTINCT id) FROM events WHERE state='posting_uncertain' AND at>=?", (today,)).fetchone()[0]

    def round_statistics(self):
        if self.help_round is None:
            return 0, 0, 0
        # One jobs row per post. Readback changes that same row, keeping the
        # original attempt's round even if confirmation arrives in a later one.
        return self.db.execute("""
            SELECT COUNT(*), COALESCE(SUM(COALESCE(json_extract(data,'$.reward_points'),10)),0),
                   COUNT(*) - COUNT(json_extract(data,'$.reward_points'))
            FROM jobs WHERE state='uploaded' AND json_extract(data,'$.help_round')=?
        """, (self.help_round,)).fetchone()

    def summary(self):
        return dict(self.db.execute('SELECT state,COUNT(*) FROM jobs GROUP BY state'))

    @staticmethod
    def detail_retry_due(state, updated, data, now):
        if state not in ('detail_schema_review', 'detail_page_deferred'):
            return False
        try:
            if state == 'detail_page_deferred':
                attempts = json.loads(data).get('detail_page_attempts', 6)
                return type(attempts) is int and 0 < attempts < 6 and now - updated >= 300
            attempts = json.loads(data).get('detail_attempts', 3)
            return type(attempts) is int and 0 < attempts < 3 and now - updated >= 300
        except (ValueError, TypeError, AttributeError):
            return False

    @staticmethod
    def retry_interval(state, data):
        if state in ('lookup_timeout','lookup_failed'):
            return 300
        try:
            artifact=json.loads(data).get('artifact',{})
            if artifact.get('diagnostics',{}).get('transient_failure'):
                return 300
            failures=artifact.get('metadata_failures',[])
            if state=='metadata_lookup_failed' and any(e.get('http_status') in (None,429,500,502,503,504) for e in failures):
                return 300
        except (ValueError,TypeError,AttributeError):
            pass
        return 21600

    def runnable(self, ident, live, now=None):
        previous = self.db.execute('SELECT state,updated,data FROM jobs WHERE id=?',(ident,)).fetchone()
        if previous is None:
            return True
        state, updated, data = previous
        return (self.detail_retry_due(state, updated, data, time.time() if now is None else now) or
                state in ('run_deadline','slow_lookup_pending') or
                (state == 'download_incomplete' and (time.time() if now is None else now)-updated >= 120) or (live and state == 'ready') or
                (state in ('no_verified_pdf', 'lookup_timeout', 'lookup_failed', 'metadata_lookup_failed')
                 and (time.time() if now is None else now) - updated >= self.retry_interval(state,data)))

    def candidates(self, fresh, live, limit, now=None, retry_failed=False, retry_before=None, retry_file_license=False):
        """Resume saved work even after the request disappears from the first page."""
        now = time.time() if now is None else now
        # Only potential resumable work, never materialize the complete ledger.
        saved = self.db.execute("SELECT id,state,updated,data FROM jobs WHERE state IN "
            "('run_deadline','slow_lookup_pending','download_incomplete','ready','file_license_not_confirmed',"
            "'no_verified_pdf','lookup_timeout','lookup_failed','metadata_lookup_failed','detail_schema_review','detail_page_deferred') "
            "ORDER BY updated,id")
        from itertools import islice
        saved = list(islice((row for row in saved if (self.detail_retry_due(row[1],row[2],row[3],now) or
            row[1] in ('run_deadline','slow_lookup_pending') or
            (row[1] == 'download_incomplete' and now-row[2] >= 120) or
            (live and row[1] == 'ready') or
            (retry_file_license and row[1] == 'file_license_not_confirmed' and (retry_before is None or row[2] < retry_before)) or
            (row[1] in ('no_verified_pdf','lookup_timeout','lookup_failed','metadata_lookup_failed') and
             ((retry_failed and (retry_before is None or row[2] < retry_before)) or now-row[2] >= self.retry_interval(row[1],row[3]))))), limit))
        rows = {ident: (state, updated,data) for ident, state, updated,data in saved}

        def runnable(ident):
            previous = rows.get(ident) or self.db.execute('SELECT state,updated,data FROM jobs WHERE id=?',(ident,)).fetchone()
            if previous is None:
                return True
            state, updated, data = previous
            return (self.detail_retry_due(state,updated,data,now) or state in ('run_deadline','slow_lookup_pending') or (state == 'download_incomplete' and now-updated >= 120) or (live and state == 'ready') or
                    (retry_file_license and state == 'file_license_not_confirmed' and
                     (retry_before is None or updated < retry_before)) or
                    (state in ('no_verified_pdf', 'lookup_timeout', 'lookup_failed', 'metadata_lookup_failed') and
                     ((retry_failed and (retry_before is None or updated < retry_before)) or now - updated >= self.retry_interval(state,data))))

        ordered = [{'id': ident} for ident, _, _, _ in saved if runnable(ident)] + fresh
        unique = {}
        for entry in ordered:
            if runnable(entry['id']):
                unique.setdefault(entry['id'], entry)
        return list(unique.values())[:limit]


def lookup_child(root, doi, deadline, lookup_seconds=180, unverified_sharing=False):
    """Stop a lookup on SIGTERM promptly; never orphan a long PDF parser process."""
    entry = [] if getattr(sys, 'frozen', False) else [str(Path(__file__).resolve())]
    command = [sys.executable, *entry, 'resolve',
               '--work-dir', str(root), '--doi', doi, '--lookup-seconds', str(lookup_seconds)]
    if unverified_sharing:
        command.append('--unverified-sharing')
    end = min(deadline, time.monotonic() + lookup_seconds)
    if STOP.is_set():
        raise StopRequested('stopped')
    if time.monotonic() >= end:
        return {'status': 'run_deadline' if time.monotonic() >= deadline else 'lookup_timeout'}
    from lookup_protocol import child_environment, read_result, release_child_slots
    child_env, result_path = child_environment(root)
    from platform_runtime import hidden_process
    child = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                             encoding='utf-8', env=child_env, **hidden_process())
    try:
        while True:
            if STOP.is_set():
                raise StopRequested('stopped')
            published = read_result(result_path)
            if published is not None and isinstance(published.get('status'),str):
                return published
            remaining = end - time.monotonic()
            if remaining <= 0:
                from lookup_evidence import describe
                try:
                    summary = json.loads((Path(root)/'lookup-summary.json').read_text())
                except (OSError, ValueError):
                    summary = {}
                return {'status': 'run_deadline' if time.monotonic() >= deadline else 'lookup_timeout',
                        'diagnostics': summary, 'reason': describe(summary)}
            try:
                stdout, stderr = child.communicate(timeout=min(0.5, remaining))
            except subprocess.TimeoutExpired:
                continue
            if child.returncode != 0:
                reason = 'child_process_failed'
                try:
                    candidate = json.loads(stderr.strip().splitlines()[-1]).get('reason', '')
                    if isinstance(candidate, str) and re.fullmatch(r'[A-Za-z0-9_]{1,100}', candidate):
                        reason = candidate
                except (ValueError, IndexError, AttributeError):
                    pass
                return {'status': 'lookup_failed', 'reason': reason}
            try:
                result = json.loads(stdout)
                if not isinstance(result, dict) or not isinstance(result.get('status'), str):
                    raise ValueError()
                return result
            except (ValueError, TypeError):
                return {'status': 'lookup_failed'}
    finally:
        if child.poll() is None:
            child.terminate()
            try:
                child.communicate(timeout=3)
            except subprocess.TimeoutExpired:
                child.kill()
                child.communicate()
        release_child_slots(child_env,result_path)
        result_path.unlink(missing_ok=True)


def reconcile_record(site, ledger, ident, state, record, own_id=None):
    owner = record.get('uploader_id') or own_id
    expected = record.get('artifact', {}).get('doi')
    # Incomplete legacy records or a different logged-in account cannot be cleared.
    if not owner or (own_id and owner != own_id) or not record.get('filename') or not expected:
        record['upload_followup_reason']='upload_identity_missing'
        ledger.save(ident,state,record,observation=True)
        return {'id': ident, 'local_state': state, 'reason': 'upload_identity_missing'}
    current = site.detail(ident, owner=owner, filename=record['filename'])
    observation = dict(current.get('upload_observation') or {})
    observation.update(checked_at=time.time(), request_state=current['state'],
                       doi_matches=bool(expected and current['doi'] == expected))
    observation.setdefault('acceptance', 'not_verified')
    observation.setdefault('points_earned', None)
    if observation['doi_matches'] and record.get('reward_points') is None:
        record['reward_points'] = current.get('reward_points')
    first_inactive = record.pop('inactive_observed_since', observation['checked_at'])
    if state in (*PENDING_UPLOADS, INACTIVE_UPLOAD) and observation['doi_matches']:
        if observation.get('upload_attribution') == 'account_and_filename_confirmed':
            state = 'uploaded'
            record['upload_method'] = 'confirmed_by_readback'
        elif (current['state'] == 'closed_or_uploaded' and
              observation.get('other_upload_blocks_request') is True):
            state = 'superseded_unconfirmed'
        elif current['state'] == 'closed_or_uploaded' and current.get('inactive_reason') in ('skip_closed','skip_answered'):
            # Only a recognized badge and matching identity count. Repeated GET
            # failures and old attempt counters provide no evidence of closure.
            record['inactive_observed_since'] = first_inactive
            if observation['checked_at'] - first_inactive >= UPLOAD_FOLLOWUP['inactive_confirmation_seconds']:
                state = INACTIVE_UPLOAD
        elif current['state'] == 'waiting' and state == INACTIVE_UPLOAD:
            state = 'upload_quarantined'
    record['remote_observation'] = observation
    if state == INACTIVE_UPLOAD:
        record['upload_followup_reason']='upload_inactive_without_receipt'
    elif 'inactive_observed_since' in record:
        record['upload_followup_reason']='upload_inactive_check_scheduled'
    elif state in PENDING_UPLOADS:
        record['upload_followup_reason']='upload_attribution_unconfirmed'
    else:
        record.pop('upload_followup_reason',None)
    ledger.save(ident, state, record, observation=True)
    progress('upload_readback', request_id=ident, result=state)
    return {'id': ident, 'local_state': state, **observation}


def upload_rate_limit_remaining(ledger):
    """Account-wide observed server cooldown survives process restarts."""
    if not isinstance(ledger, Ledger):
        return 0
    row=ledger.db.execute(
        "SELECT MAX(json_extract(data,'$.reconcile_next_at')) FROM jobs WHERE"
        " json_extract(data,'$.upload_followup_reason') IN ('site_http_429','site_rate_limited')"
        " AND json_type(data,'$.reconcile_next_at') IN ('integer','real')").fetchone()
    until=row[0] if row else 0
    return max(0,until-time.time()) if isinstance(until,(int,float)) and math.isfinite(until) else 0


def reconcile(site, ledger, limit=10, own_id=None, uncertain_only=False, due_only=False, request_ids=None):
    """Observe existing writes only. A closed request does not prove our acceptance."""
    states = PENDING_UPLOADS if uncertain_only else (*PENDING_UPLOADS, 'uploaded')
    if request_ids is not None:
        states = (*states, INACTIVE_UPLOAD)
    # Upgrade only ordinary unchanged observations from the old ten-minute
    # record interval. Explicit read-failure / server cooldowns remain intact.
    due = (" AND (COALESCE(json_extract(data,'$.reconcile_next_at'),0)<=? OR ("
           " COALESCE(json_extract(data,'$.upload_read_failures'),0)=0"
           " AND COALESCE(json_extract(data,'$.upload_checked_at'),0)>0"
           " AND COALESCE(json_extract(data,'$.upload_followup_reason'),'') IN"
           " ('','upload_attribution_unconfirmed','upload_identity_missing')"
           " AND json_extract(data,'$.upload_checked_at')+?<=?))") if due_only else ""
    now=time.time()
    values=list(states)
    if due_only:
        values.extend((now, UPLOAD_FOLLOWUP['record_interval_seconds'], now))
    selected=''
    if request_ids is not None:
        if (not isinstance(request_ids,list) or not 1<=len(request_ids)<=30
                or any(not isinstance(ident,str) or not re.fullmatch(r'[A-Za-z0-9-]{1,64}',ident)
                       for ident in request_ids)):
            raise Halt('invalid_command')
        ids=list(dict.fromkeys(request_ids))
        selected=' AND id IN ('+','.join('?' for _ in ids)+')'
        values.extend(ids)
    cooldown=upload_rate_limit_remaining(ledger)
    if cooldown:
        error=Halt('site_rate_limited'); error.retry_after=cooldown
        raise error
    values.append(limit)
    state_slots = '(' + ','.join('?' for _ in states) + ')'
    rows = ledger.db.execute("SELECT id,state,data FROM jobs WHERE state IN " + state_slots + due + selected +
                             " ORDER BY CASE WHEN state='uploaded' THEN 1 ELSE 0 END,"
                             " COALESCE(json_extract(data,'$.upload_checked_at'),0),updated,id LIMIT ?",
                             values).fetchall()
    result = []
    for ident, state, payload in rows:
        if STOP.is_set():
            break
        record = json.loads(payload)
        # Every observation rotates the queue, including incomplete legacy
        # evidence. Persist before IO so restart cannot replay a missed round.
        record.update(reconcile_attempts=record.get('reconcile_attempts',0)+1,
                      upload_checked_at=time.time(),
                      reconcile_next_at=time.time()+UPLOAD_FOLLOWUP['record_interval_seconds'])
        ledger.save(ident,state,record,observation=True)
        try:
            observation=reconcile_record(site, ledger, ident, state, record, own_id)
            record.update(upload_read_failures=0,
                          reconcile_next_at=time.time()+UPLOAD_FOLLOWUP['record_interval_seconds'])
            if observation['local_state'] == INACTIVE_UPLOAD:
                record.pop('reconcile_next_at', None)
            elif observation.get('reason') != 'upload_identity_missing' and 'inactive_observed_since' in record:
                record['reconcile_next_at'] = max(record['reconcile_next_at'],
                    record['inactive_observed_since'] + UPLOAD_FOLLOWUP['inactive_confirmation_seconds'])
            ledger.save(ident,observation['local_state'],record,observation=True)
            result.append(observation)
        except WrongDetailPage as exc:
            failures=record.get('upload_read_failures',0)+1
            record.update(upload_read_failures=failures,
                          upload_followup_reason='site_wrong_detail_page',
                          reconcile_next_at=time.time()+upload_reconcile_delay(exc,failures),
                          detail_readback_attempts=record.get('detail_readback_attempts',0)+1)
            ledger.save(ident,state,record,observation=True)
            if not getattr(site, 'defer_wrong_detail', False):
                raise
            # A read failure cannot clear or replay a reserved/acknowledged write.
            progress('detail_readback_deferred', request_id=ident, result=state)
            result.append({'id':ident, 'local_state':state, 'reason':'site_wrong_detail_page'})
        except Exception as exc:
            failures=record.get('upload_read_failures',0)+1
            if isinstance(site, Site) and str(exc) in ('site_http_429', 'site_rate_limited'):
                site.hold_rate_limit(exc)
            record.update(upload_read_failures=failures,
                          upload_followup_reason=str(exc) if isinstance(exc,Halt) else type(exc).__name__,
                          reconcile_next_at=time.time()+upload_reconcile_delay(exc,failures))
            ledger.save(ident,state,record,observation=True)
            raise
    return result


def authenticate(site, prompt):
    # Pop even in prompt mode so an inherited secret cannot leak into child jobs.
    supplied = os.environ.pop('ABLESCI_PASSWORD', '')
    if isinstance(site, BrowserSite):
        site.confirm_session()
        progress('authenticated', transport='chrome_session', session_exported=False)
        return
    if prompt and not sys.stdin.isatty():
        raise Halt('login_prompt_requires_private_interactive_terminal')
    username = input('AbleSci email/username: ') if prompt else os.environ.get('ABLESCI_USERNAME', '')
    password = getpass.getpass('AbleSci password (not saved): ') if prompt else supplied
    if not username or not password:
        raise Halt('credentials_required_use_local_prompt_or_secret_injection')
    site.login(username, password)
    progress('authenticated', transport='http', session_persisted=False)


def reconcile_due(site, ledger, limit, own_id, next_at, interval):
    """Bound observation overhead without weakening per-upload revalidation."""
    if time.monotonic() < next_at:
        return next_at
    cooldown=upload_rate_limit_remaining(ledger)
    if cooldown:
        return time.monotonic()+cooldown
    progress('reconcile_started')
    rows = reconcile(site, ledger, limit, own_id=own_id, uncertain_only=True, due_only=True)
    progress('reconcile_finished', inspected=len(rows))
    # Schedule from completion, so a slow observation cannot trigger a tight loop.
    return time.monotonic() + interval


def reconcile_background(site, ledger, own_id, next_at, interval=None):
    """One GET-only readback after a round ends; never start or resume uploads."""
    if interval is None:
        interval=UPLOAD_FOLLOWUP['queue_interval_seconds']
    if STOP.is_set():
        return time.monotonic()+interval
    return reconcile_due(site,ledger,1,own_id,next_at,interval)


def resolve(root, doi, lookup_seconds=180, unverified_sharing=False):
    """Reuse existing free lookup, but require additional redistribution evidence."""
    from free_sources import FreeSources
    from paper_core import cached_crossref, validate_pdf
    from rights import license_assessment, file_license_evidence, supplemental_license
    from pypdf import PdfReader
    started = time.monotonic()
    progress('metadata_lookup', doi=doi)
    try:
        meta, cached = cached_crossref(root, doi)
    except Exception as error:
        # Do not leak raw URLs, query parameters or response bodies into logs.
        failures = getattr(error, 'failures', [])
        reason = '; '.join('%s %s HTTP %s' % (e['source'], e['error'], e.get('http_status')) for e in failures)
        if len(failures)==3 and all(e.get('http_status')==404 for e in failures):
            reason = '三个元数据渠道均未收录此 DOI；可能尚未索引或 DOI 有误，并不等于没有全文。 '+reason
        return dict(status='metadata_lookup_failed', doi=doi, reason=reason or type(error).__name__, metadata_failures=failures)
    if str(meta.get('resource_type','')).lower() in ('dataset','software','collection','image','audiovisual','sound','physicalobject'):
        return dict(status='unsupported_resource', doi=doi, reason='资源类型: '+str(meta['resource_type']),
                    metadata_source=meta.get('metadata_source'))
    decision = (dict(status='license_not_checked', reason='user_requested_test')
                if unverified_sharing else license_assessment(meta))
    proof = decision.get('proof')
    metadata_seconds = round(time.monotonic()-started, 3)
    if not proof and not unverified_sharing:
        # Crossref can omit licenses even when OA registries carry an explicit
        # license. Perform one bounded supplemental check before giving up.
        proof = supplemental_license(meta)
        if proof and proof.get('content_version') == 'vor':
            decision = dict(status='license_metadata_allowed', reason='supplemental_oa_license', proof=proof)
        else:
            return dict(status=decision['status'], doi=doi, reason=decision['reason'],
                        metadata_seconds=metadata_seconds, metadata_cached=cached,
                        supplemental_checked=True)
    # Original unchanged BY-SA copies may be shared under the same license.
    engine = FreeSources(root, seconds=max(1, lookup_seconds - metadata_seconds - 3), require_verified=True)
    progress('source_lookup', doi=doi)
    found = engine.acquire(meta)
    if found.get('status') != 'verified':
        events = found.get('events', [])
        resumable = any(e.get('status') == 'parts_checkpoint' and 0 < e.get('completed', 0) < e.get('total', 0) for e in events)
        checkpoint = next((e for e in reversed(events) if e.get('status') == 'parts_checkpoint'), {})
        from lookup_evidence import summarize, describe
        diagnostics = summarize(events)
        return dict(status='download_incomplete' if resumable else 'no_verified_pdf', doi=doi, events=events,
                    metadata_seconds=metadata_seconds, metadata_cached=cached,
                    diagnostics=diagnostics, reason=describe(diagnostics),
                    completed_parts=checkpoint.get('completed', 0), total_parts=checkpoint.get('total', 0))
    path = Path(found['pdf'])
    # Acquisition just parsed the full PDF. Reuse that proof only while bytes
    # are unchanged; upload() still performs its independent final validation.
    check = found.get('validation', {})
    if (check.get('status') != 'verified' or not check.get('sha256')
            or hashlib.sha256(path.read_bytes()).hexdigest() != check['sha256']):
        check = validate_pdf(path, meta)
    if check['status'] != 'verified' or path.stat().st_size > 50 * 1024 * 1024:
        return dict(status='identity_or_size_needs_review', doi=doi, validation=check)
    # Match the license in the actual file too. A bare OA flag, personal subscription
    # or a license for a different version is not permission to redistribute this PDF.
    reader = PdfReader(path)
    file_proof = None if unverified_sharing else file_license_evidence(reader, proof)
    texts = '\n'.join(p.extract_text() or '' for p in reader.pages)
    compact = re.sub(r'\s+', '', texts).lower()
    if not file_proof and not unverified_sharing:
        return dict(status='file_license_not_confirmed', doi=doi, reason='pdf_missing_matching_license')
    if any(s in compact for s in ('acceptedmanuscript', 'authoracceptedmanuscript', 'uncorrectedproof')):
        return dict(status='version_needs_review', doi=doi)
    from lookup_evidence import summarize
    return dict(status='ready', doi=doi, metadata=meta, pdf=str(path), sha256=check['sha256'],
                diagnostics=summarize(found.get('events',[])),
                metadata_source=meta.get('metadata_source'), metadata_conflicts=meta.get('metadata_conflicts', []),
                reason=('元数据来源冲突，采用 '+str(meta.get('metadata_source'))) if meta.get('metadata_conflicts') else '',
                sharing_policy='user_requested_unverified' if unverified_sharing else 'verified_license',
                license_status='not_checked' if unverified_sharing else 'verified',
                metadata_seconds=metadata_seconds, metadata_cached=cached,
                validation=check, license=proof, file_license=file_proof, source=found.get('source'), source_url=found.get('source_url'),
                repository_id=found.get('repository_id'), source_attribution=found.get('source_attribution'),
                attribution='Unmodified PDF; original authors, copyright and license notices retained.')


def multipart(fields, filename, data):
    boundary = 'scansci-' + uuid.uuid4().hex
    chunks = []
    for k, v in fields.items():
        if not re.fullmatch(r'[A-Za-z0-9_:]+', k):
            raise Halt('invalid_form_field')
        chunks.extend([f'--{boundary}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n'.encode(), str(v).encode(), b'\r\n'])
    chunks.extend([f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="{filename}"\r\nContent-Type: application/pdf\r\n\r\n'.encode(), data, f'\r\n--{boundary}--\r\n'.encode()])
    return b''.join(chunks), 'multipart/form-data; boundary=' + boundary


def upload(site, ledger, item, artifact, own_id, allowed_hosts):
    from paper_core import norm, validate_pdf
    ident = item['id']
    previous = ledger.state(ident)
    if previous and previous[0] in (*PENDING_UPLOADS, 'uploaded', 'superseded_unconfirmed', INACTIVE_UPLOAD, 'upload_destination_blocked', 'skip_user_archived'):
        raise Halt('duplicate_or_uncertain_write')
    current = site.detail(ident)
    reason = skip_reason(current, own_id)
    if reason or current['doi'] != artifact['doi']:
        ledger.save(ident, reason or 'request_no_longer_eligible', current)
        return
    if norm(current['title']) != norm(artifact['metadata']['title']):
        ledger.save(ident, 'title_mismatch', item)
        return
    if not current['upload_form'] or current['login_required'] or not current['csrf']:
        raise Halt('upload_form_or_login_required')
    path = Path(artifact['pdf'])
    checked = validate_pdf(path, artifact['metadata'])
    raw = path.read_bytes()
    if checked['status'] != 'verified' or hashlib.sha256(raw).hexdigest() != artifact['sha256']:
        raise Halt('pdf_changed_since_verification')
    if ((not artifact.get('license') and artifact.get('sharing_policy') != 'user_requested_unverified')
            or len(raw) > 50 * 1024 * 1024):
        raise Halt('rights_or_size_check_failed')
    filename = 'article-' + artifact['sha256'][:20] + '.pdf'
    if artifact.get('source') == 'pmc_cloud':
        # Conspicuous source acknowledgement without altering the original PDF.
        filename = 'Source-NIH-NLM-PMC-' + artifact['sha256'][:20] + '.pdf'
    record = dict(item=item, artifact=artifact, filename=filename, uploader_id=own_id,
                  help_round=ledger.help_round, reward_points=current.get('reward_points'),
                  upload_method=None)
    # /upload-request itself can complete a deduplicated upload (code 10).
    # Record uncertainty BEFORE any potentially committing request.
    ledger.save(ident, 'posting_uncertain', record)
    try:
        res = site.call('/assist/upload-request?t=' + str(int(time.time() * 1000)),
                        {'_csrf': current['csrf'], 'assist_id': ident, 'filename': filename,
                         'file_md5': hashlib.md5(raw).hexdigest(), 'filesize': len(raw)})
    except StopRequested:
        # A browser POST may already have reached the server. Never mark it clean.
        raise Halt('upload_interrupted_needs_review') from None
    if res['code'] == 2:
        raise Halt('upload_verification_required')
    if res['code'] == 0:
        d = res.get('data')
        required = ('host', 'dir', 'randFilename', 'policy', 'accessid', 'callback', 'signature', 'filename', 'assist_id', 'user_id')
        if not isinstance(d, dict) or any(not isinstance(d.get(k), (str, int)) for k in required):
            raise Halt('upload_ticket_schema_changed')
        host = d['host']
        try:
            opener = storage_opener(host, allowed_hosts)
        except UploadDestinationError as exc:
            record['upload_diagnostic'] = dict(exc.diagnostic, response_code=0)
            # Preserve the reservation and prevent automatic reposting. Unlike
            # a lost POST response, this code-0 ticket did not send file bytes.
            ledger.save(ident, 'upload_destination_blocked', record)
            progress('upload_destination_blocked', request_id=ident, **record['upload_diagnostic'])
            raise
        fields = {'key': d['dir'] + d['randFilename'], 'policy': d['policy'], 'OSSAccessKeyId': d['accessid'],
                  'success_action_status': '200', 'callback': d['callback'], 'signature': d['signature'],
                  'x:filename': d['filename'], 'x:assist_id': d['assist_id'], 'x:user_id': d['user_id']}
        body, content_type = multipart(fields, filename, raw)
        if STOP.is_set():
            record['upload_diagnostic'] = dict(phase='storage_destination', reason='stopped_before_transfer',
                                               response_code=0, storage_sent=False)
            ledger.save(ident, 'upload_destination_blocked', record)
            raise StopRequested('stopped')
        # Separate opener: no website cookies/password/CSRF sent to storage host.
        progress('storage_upload', request_id=ident, host=urlparse.urlsplit(host).hostname)
        started = time.monotonic()
        diagnostic = {'phase': 'storage_callback'}
        try:
            with opener.open(request.Request(host, data=body,
                    headers={'Content-Type': content_type, 'User-Agent': 'ScansciAssist/0.1'}), timeout=60) as response:
                status = getattr(response, 'status', None)
                if type(status) is int:
                    diagnostic['http_status'] = status
                reply = response.read(1024 * 1024 + 1)
                diagnostic['response_bytes'] = len(reply)
                if len(reply) > 1024 * 1024:
                    raise Halt('storage_response_oversize')
                uploaded = json.loads(reply)
            code = uploaded.get('code') if isinstance(uploaded, dict) else None
            if type(code) is int:
                diagnostic['response_code'] = code
            if type(code) is not int or code != 0:
                raise Halt('upload_result_uncertain')
        except Exception as exc:
            # Never persist raw response bodies, signed tickets or exception URLs.
            diagnostic['reason'] = str(exc) if isinstance(exc, Halt) else type(exc).__name__
            if isinstance(exc, urllib.error.HTTPError):
                diagnostic['http_status'] = exc.code
            diagnostic['seconds'] = round(time.monotonic() - started, 3)
            record['upload_diagnostic'] = diagnostic
            ledger.save(ident, 'posting_uncertain', record)
            progress('storage_response_uncertain', request_id=ident, **diagnostic)
            # Observe once, never retransmit. Auth/challenge/stop remain terminal.
            if isinstance(exc, Halt) and str(exc) in ('unexpected_redirect', 'browser_verification_required'):
                raise
            if not STOP.is_set():
                try:
                    observed = reconcile_record(site, ledger, ident, 'posting_uncertain', record, own_id)
                    if observed['local_state'] in ('uploaded', 'superseded_unconfirmed'):
                        return
                except Exception as read_error:
                    progress('upload_readback_failed', request_id=ident,
                             reason=str(read_error) if isinstance(read_error, Halt) else type(read_error).__name__)
                    if isinstance(read_error, Halt) and str(read_error) not in (
                            'site_timeout', 'site_transport_error', 'site_http_502', 'site_http_503', 'site_http_504'):
                        raise
            raise Halt('upload_result_uncertain') from None
    elif res['code'] != 10:
        record['upload_diagnostic'] = dict(phase='upload_request', response_code=res['code'])
        ledger.save(ident, 'posting_uncertain', record)
        raise Halt('upload_rejected_needs_review')
    record['upload_method'] = 'md5_fast_upload' if res['code'] == 10 else 'storage_transfer'
    # The server acknowledged the upload. Do not claim acceptance or points yet.
    ledger.save(ident, 'uploaded', record)
    progress('upload_acknowledged', request_id=ident, acceptance='not_verified')
    # Deterministic acknowledgement: remove only this private acquisition
    # artifact. The ledger retains its DOI/hash for duplicate protection.
    for candidate in (Path(artifact['pdf']), Path(artifact['pdf']).with_suffix('.json')):
        try:
            candidate.unlink()
        except FileNotFoundError:
            pass


def upload_limit_reached(ledger, args):
    if ledger.attempted_today() >= args.max_daily_uploads:
        return True
    ceiling = getattr(args, 'max_total_attempts', None)
    return ceiling is not None and ledger.db.execute(
        "SELECT COUNT(DISTINCT id) FROM events WHERE state='posting_uncertain'").fetchone()[0] >= ceiling


def quarantine_upload(ledger, ident, reason):
    """Isolate one reserved write without clearing its history or allowing retry."""
    row = ledger.db.execute('SELECT state,data FROM jobs WHERE id=?', (ident,)).fetchone()
    if not row or row[0] not in ('posting_uncertain', 'submitted_unconfirmed'):
        return False
    record = json.loads(row[1])
    record['quarantine_reason'] = reason
    ledger.save(ident, 'upload_quarantined', record)
    progress('upload_quarantined', request_id=ident, result='upload_quarantined', reason=reason)
    return True


def process_candidates(site, ledger, candidates, end, args):
    """Bounded parallel reads; the owning thread alone checks state and uploads."""
    pending = {}
    scratch = {}
    active_dois = set()
    from collections import deque
    entries = deque(candidates)
    continuous = getattr(args, 'continuous', False)
    scheduler = getattr(args, 'scheduler', None)
    def defer_detail(entry, artifact=None):
        # Only known wrong views are allowed here. A separate account read keeps
        # authentication failures global; a healthy result is reused for 30s.
        checked = getattr(args, 'detail_health_checked_at', 0)
        if not (checked > 0 and 0 <= time.monotonic()-checked < 30):
            site.confirm_account(args.own_user_id)
            args.detail_health_checked_at = time.monotonic()
        ident = entry['id']
        row = ledger.db.execute('SELECT data FROM jobs WHERE id=?',(ident,)).fetchone()
        previous = json.loads(row[0]) if row else {}
        attempts = previous.get('detail_page_attempts',
            previous.get('item',{}).get('_detail_page_attempts', entry.get('_detail_page_attempts', 0)))
        attempts = attempts if type(attempts) is int and 0 <= attempts < 6 else 5
        attempts += 1
        fast_used=previous.get('item',{}).get('_detail_fast_retry_used',entry.get('_detail_fast_retry_used',False))
        fast=bool(scheduler and scheduler.live and args.allow_upload and artifact
                  and artifact.get('status')=='ready' and not fast_used and attempts<6)
        reason = ('网站返回期刊错页；已让位其他论文，5分钟后自动重查' if attempts < 6 else
                  '网站错页已核查6次；仅此篇需人工核对，其他论文继续')
        if fast:
            reason='PDF已核验；5秒后优先重查一次，等待期间继续其他论文'
        saved_item = dict(previous.get('item',{}), **entry)
        saved_item['_detail_page_attempts']=attempts
        saved_item['_detail_fast_retry_used']=bool(fast_used or fast)
        record = dict(item=saved_item, detail_page_attempts=attempts,
                      detail_fast_retry_pending=fast,
                      artifact=dict(artifact or {}, reason=reason))
        ledger.save(ident, 'detail_page_deferred', record)
        if scheduler:
            # Do not invalidate: that would discard a retained verified PDF.
            scheduler.new.pop(ident, None)
            scheduler.old.pop(ident, None)
        progress('detail_deferred', request_id=ident, result='detail_page_deferred', reason=reason)

    def fast_delay():
        return scheduler.next_fast_delay(active_dois) if scheduler and args.allow_upload else None

    args.result_pending = lambda: any(f.done() for f in pending) or fast_delay() is not None
    def discover():
        if args.result_pending():
            return
        if scheduler and time.monotonic() < end and not STOP.is_set():
            scheduler.tick(history=continuous)
            maintenance = getattr(args, 'maintenance', None)
            if maintenance and not any(f.done() for f in pending):
                maintenance()

    def can_work():
        return (not STOP.is_set() and time.monotonic() < end and
                not (args.allow_upload and upload_limit_reached(ledger, args)))

    def fill_slots():
        """Yield to completed lookups before another blocking detail request."""
        from tempfile import TemporaryDirectory
        while len(pending) < args.lookup_workers and can_work():
            if any(f.done() for f in pending):
                return
            # Reserve one bounded upcoming site slot. Starting a 3-4s detail GET
            # just before the PDF retry is due used to turn 5s into 8-9s.
            # In-flight lookups keep running; neither HTTP pacing nor concurrency
            # is changed, and the single-use retry cannot monopolize this lane.
            delay = fast_delay()
            if delay is not None and delay <= 3:
                return
            if not entries and continuous and scheduler:
                entries.extend(scheduler.take(1))
            if not entries:
                return
            entry = entries.popleft()
            if scheduler and args.lookup_workers>=3 and len(pending)>=args.lookup_workers-1:
                old_active=sum(v[0].get('_queue_lane')=='old' for v in pending.values())
                if entry.get('lane')=='old' and old_active>=args.lookup_workers-1:
                    scheduler.add([entry],'old')
                    fresh=scheduler.take(1,fresh_only=True)
                    if not fresh:
                        return
                    entry=fresh[0]
            previous = ledger.state(entry['id'])
            slow = bool(previous and previous[0] == 'slow_lookup_pending')
            if slow and any(value[0].get('_slow_lane') for value in pending.values()):
                if scheduler:
                    scheduler.add([entry], 'old')
                else:
                    entries.append(entry)
                return
            # Preserve explicit CLI retry candidates; only discard terminal work
            # that became stale after it entered this batch.
            if previous and (previous[0].startswith('skip') or previous[0] in (
                    'uploaded', 'posting_uncertain', 'submitted_unconfirmed',
                    'superseded_unconfirmed', 'upload_quarantined', INACTIVE_UPLOAD, 'upload_destination_blocked', 'request_no_longer_eligible')):
                continue
            started = time.monotonic()
            if previous and previous[0] in ('detail_schema_review','detail_page_deferred') and not ledger.runnable(entry['id'], args.allow_upload):
                continue
            try:
                item = site.detail(entry['id'])
            except WrongDetailPage:
                if not getattr(site, 'defer_wrong_detail', False):
                    raise
                defer_detail(entry)
                continue
            except DetailSchemaError as error:
                missing_id = (getattr(args, 'isolate_missing_detail_ids', False)
                              and error.field == 'request_id' and error.count == 0)
                if not getattr(args, 'isolate_detail_errors', False) or not (error.isolatable or missing_id):
                    raise
                if missing_id:
                    # An unknown detail response never becomes an uploadable item.
                    # Only a separate, strict same-account GET allows shelving this
                    # read failure. Auth/challenge/identity conflicts still stop.
                    checked = getattr(args, 'detail_health_checked_at', 0)
                    if not (checked > 0 and 0 <= time.monotonic() - checked < 30):
                        site.confirm_account(args.own_user_id)
                        args.detail_health_checked_at = time.monotonic()
                    progress('detail_health_confirmed', request_id=entry['id'])
                # Only this pre-lookup, read-only boundary is isolated. Errors
                # during upload/readback must retain strict uncertain-write rules.
                prior = ledger.db.execute('SELECT data FROM jobs WHERE id=?', (entry['id'],)).fetchone()
                prior_data = json.loads(prior[0]) if prior else {}
                attempts = prior_data.get('detail_attempts', 0)
                attempts = (attempts if type(attempts) is int and 0 <= attempts < 3 else 2) + 1
                explanation = str(error) + ('；5分钟后可重新核对' if attempts < 3 else '；已核对3次，请人工检查')
                ledger.save(entry['id'], 'detail_schema_review', dict(
                    item={'id':entry['id'], 'title':str(entry.get('title') or prior_data.get('item', {}).get('title', ''))[:300]},
                    detail_attempts=attempts, artifact={'reason':explanation,
                        'detail_identity_verified':not missing_id}))
                progress('detail_isolated', request_id=entry['id'], result='detail_schema_review', reason=explanation)
                if scheduler:
                    scheduler.invalidate(entry['id'])
                failures = set(getattr(args, 'detail_error_ids', ()))
                failures.add(entry['id'])
                args.detail_error_ids = tuple(sorted(failures))
                if len(failures) >= 3:
                    raise Halt('detail_schema_repeated') from None
                continue
            args.detail_error_ids = ()
            prior = ledger.db.execute('SELECT data FROM jobs WHERE id=?',(entry['id'],)).fetchone()
            prior_record = json.loads(prior[0]) if prior else {}
            item['_detail_page_attempts'] = prior_record.get('detail_page_attempts',
                prior_record.get('item',{}).get('_detail_page_attempts',0))
            item['_detail_fast_retry_used'] = prior_record.get('item',{}).get('_detail_fast_retry_used',False)
            item['_slow_lane'] = slow
            item['_queue_lane'] = entry.get('lane','new')
            item['publisher_hint'] = entry.get('publisher_hint','')
            item['timings'] = dict(discovery_delay_seconds=None,
                queue_seconds=round(started-entry.get('discovered_at',started),3),
                detail_seconds=round(time.monotonic()-started,3))
            if not eligible(item, args.own_user_id):
                reason = skip_reason(item, args.own_user_id)
                ledger.save(item['id'], reason, item)
                if scheduler:
                    scheduler.invalidate(item['id'])
                progress('pdf_result', request_id=item['id'], result=reason)
                continue
            doi_key = item['doi'].lower()
            if doi_key in active_dois:
                continue
            if end - time.monotonic() < 5:
                ledger.save(item['id'], 'run_deadline', dict(item=item))
                return
            if scheduler:
                cached = (None if item['id'] in scheduler.verified else scheduler.cached_failure(item['doi']))
                if cached:
                    ledger.save(item['id'], cached['status'], dict(item=item, artifact=cached))
                    progress('lookup_cache_hit', request_id=item['id'], doi=item['doi'])
                    continue
                progress('candidate_started', request_id=item['id'],
                         queue_inclusive_seconds=round(started-entry.get('discovered_at', started), 3),
                         reason=entry.get('lane', 'saved'))
            root = ledger.root / 'papers'
            temporary = None
            reusable = (scheduler.take_verified(item['id'], getattr(args,'unverified_sharing',False))
                        if scheduler and getattr(args,'ephemeral_papers',False) else None)
            if getattr(args, 'ephemeral_papers', False):
                temporary = reusable[0] if reusable else (scheduler.take_partial(item['id']) if scheduler else None)
                temporary = temporary or TemporaryDirectory(prefix='help-run-', dir=ledger.root)
                root = Path(temporary.name)
            try:
                options = {'unverified_sharing': True} if getattr(args, 'unverified_sharing', False) else {}
                lookup_started=time.monotonic()
                if reusable:
                    item['_lookup_reused'] = True
                    future = Future()
                    future.set_result(reusable[1])
                    progress('verified_pdf_reused', request_id=item['id'], doi=item['doi'])
                else:
                    future = pool.submit(lookup_child, root, item['doi'], end,
                                         max(args.lookup_seconds, 75) if slow else args.lookup_seconds, **options)
                def finished(_future, target=item, start=lookup_started):
                    target['_lookup_finished_at'] = time.monotonic()
                    target['timings']['lookup_seconds']=round(target['_lookup_finished_at']-start,3)
                future.add_done_callback(finished)
            except BaseException:
                if temporary:
                    temporary.cleanup()
                raise
            if temporary:
                scratch[future] = temporary
            pending[future] = (item, started)
            active_dois.add(doi_key)
            if scheduler:
                scheduler.active_ids.add(item['id'])
            progress('pdf_lookup', request_id=item['id'], doi=item['doi'])

    def collect(block, allow_writes=True):
        if not pending:
            return
        # Once stopped/deadline-limited, drain children without a zero-timeout
        # busy loop caused by an expired retry that we are not allowed to run.
        delay = fast_delay() if allow_writes and can_work() else None
        timeout = min(.5,delay) if delay is not None else .5
        done, _ = wait(pending, timeout=timeout if block else 0, return_when=FIRST_COMPLETED)
        # A ready file must not wait behind failures/refills or maintenance.
        def result_order(future):
            ready = not future.cancelled() and future.exception() is None and future.result().get('status') == 'ready'
            return (not ready, pending[future][0].get('_lookup_finished_at', float('inf')))
        for future in sorted(done, key=result_order):
            item, started = pending.pop(future)
            item['timings']['result_wait_seconds'] = round(max(0, time.monotonic()-item.get('_lookup_finished_at',time.monotonic())),3)
            try:
                artifact = future.result()
            except StopRequested:
                artifact = {'status': 'run_deadline', 'reason': 'stopped'}
            ident = item['id']
            if not item.get('_lookup_reused'):
                artifact['original_lookup_seconds'] = item['timings'].get('lookup_seconds',0)
            item['timings']['lookup_reused'] = bool(item.get('_lookup_reused'))
            item['timings']['original_lookup_seconds'] = artifact.get('original_lookup_seconds')
            if (not item.get('_slow_lane') and scheduler and
                    artifact['status'] in ('download_incomplete','no_verified_pdf','lookup_timeout') and
                    artifact.get('diagnostics', {}).get('slow_eligible')):
                artifact['status'] = 'slow_lookup_pending'
                artifact['reason'] = '存在分片进展或PDF地址读取超时，转入75秒单路慢查；'+artifact.get('reason','')
            elif item.get('_slow_lane') and artifact['status'] == 'download_incomplete':
                artifact['status'] = 'download_retry_exhausted'
            if artifact['status'] == 'download_incomplete':
                row = ledger.db.execute('SELECT data FROM jobs WHERE id=?', (ident,)).fetchone()
                prior = json.loads(row[0]).get('artifact', {}) if row else {}
                artifact['download_attempts'] = prior.get('download_attempts', 0) + 1
                if artifact['download_attempts'] >= 3:
                    artifact['status'] = 'download_retry_exhausted'
                artifact['reason'] = ('分片 %s/%s；已尝试 %s/3 次' % (
                    artifact.get('completed_parts', 0), artifact.get('total_parts', 0), artifact['download_attempts']))
            if scheduler:
                scheduler.remember(item['doi'], artifact)
            ledger.save(ident, artifact['status'], dict(item=item, artifact=artifact))
            from lookup_evidence import brief
            progress('pdf_result', request_id=ident, result=artifact['status'], reason=artifact.get('reason'),
                     summary=brief(artifact.get('diagnostics',{})),
                     metadata_seconds=artifact.get('metadata_seconds'), metadata_cached=artifact.get('metadata_cached'))
            upload_started=None
            if (allow_writes and artifact['status'] == 'ready' and args.allow_upload and not STOP.is_set()
                    and time.monotonic() < end and not upload_limit_reached(ledger, args)):
                try:
                    upload_started=time.monotonic()
                    upload(site, ledger, item, artifact, args.own_user_id, set(args.upload_host))
                except Halt as error:
                    if (isinstance(error, WrongDetailPage) and getattr(site,'defer_wrong_detail',False)
                            and ledger.state(ident)[0] == 'ready' and not STOP.is_set()):
                        # upload() has not reserved/submitted anything at this point.
                        defer_detail(item, artifact)
                    else:
                        # Desktop opt-in: a single ambiguous write is excluded forever,
                        # not retried. Auth, permission, schema and safety failures stop.
                        local_uncertainty = (isinstance(error, WrongDetailPage) and getattr(site,'defer_wrong_detail',False)) or str(error) in (
                            'upload_result_uncertain', 'upload_rejected_needs_review',
                            'unexpected_json_response', 'site_timeout', 'site_transport_error',
                            'site_http_502', 'site_http_503', 'site_http_504')
                        if (not getattr(args, 'continue_uncertain', False) or STOP.is_set() or
                                not local_uncertainty or not quarantine_upload(ledger, ident, str(error))):
                            raise
            item['timings']['upload_seconds']=round(time.monotonic()-upload_started,3) if upload_started is not None else None
            if scheduler:
                scheduler.publisher_stats.record(item['doi'], item.get('publisher_hint'), artifact['status'],
                    artifact.get('original_lookup_seconds',item['timings'].get('lookup_seconds',0)),
                    ledger.state(ident)[0]=='uploaded', reused=bool(item.get('_lookup_reused')))
            # Update only diagnostics, retaining remote upload identity and state.
            record_row=ledger.db.execute('SELECT data FROM jobs WHERE id=?',(ident,)).fetchone()
            record=json.loads(record_row[0])
            record['timings']=item['timings']
            ledger.save(ident,ledger.state(ident)[0],record)
            progress('item_finished', request_id=ident, timings=item['timings'],
                     summary='排队 %.1f 秒；处理 %.1f 秒（不含排队）' % (
                         item['timings']['queue_seconds'],time.monotonic()-started),
                     reason='发现延迟未知；排队 %.2fs；详情 %.2fs；检索 %.2fs；结果等待 %.2fs；上传 %s' % (
                         item['timings']['queue_seconds'],item['timings']['detail_seconds'],
                         item['timings'].get('lookup_seconds',0),
                         item['timings']['result_wait_seconds'],
                         ('%.2fs'%item['timings']['upload_seconds']) if upload_started is not None else '未执行'),
                     seconds=round(time.monotonic()-started, 3),
                     queue_inclusive_seconds=round(time.monotonic()-started+item['timings']['queue_seconds'], 3),
                     result=ledger.state(ident)[0], timing_scope='candidate_cycle_to_final_state')
            temporary = scratch.pop(future, None)
            if temporary:
                if scheduler and ledger.state(ident)[0] == 'detail_page_deferred' and not STOP.is_set():
                    scheduler.keep_verified(ident, temporary, artifact,
                        fast=record.get('detail_fast_retry_pending') is True)
                elif scheduler and artifact['status'] in ('download_incomplete','slow_lookup_pending') and not STOP.is_set():
                    scheduler.keep_partial(ident, temporary)
                else:
                    temporary.cleanup()
            active_dois.discard(item['doi'].lower())
            if scheduler:
                scheduler.active_ids.discard(ident)
        if allow_writes:
            discover()

    with ThreadPoolExecutor(max_workers=args.lookup_workers) as pool:
        try:
            while True:
                if any(f.done() for f in pending):
                    collect(False, allow_writes=can_work())
                    continue
                if scheduler and can_work() and args.allow_upload:
                    cached=scheduler.take_fast_retry(getattr(args,'unverified_sharing',False),active_dois)
                    if cached:
                        item,temporary,artifact=cached
                        started=time.monotonic()
                        item=dict(item)
                        item['_lookup_reused']=True
                        item['timings']=dict(discovery_delay_seconds=None,queue_seconds=0,
                            detail_seconds=0,lookup_seconds=0)
                        item['_lookup_finished_at']=started
                        future=Future()
                        future.set_result(artifact)
                        scratch[future]=temporary
                        pending[future]=(item,started)
                        active_dois.add(item['doi'].lower())
                        scheduler.active_ids.add(item['id'])
                        progress('detail_fast_retry',request_id=item['id'],reason='复用合格PDF；现在仅重新执行上传前完整核验')
                        # No discovery GET here: upload() performs the one fresh
                        # detail read, then all identity/hash/license/write guards.
                        continue
                fill_slots()
                if not pending:
                    if fast_delay() == 0 and can_work():
                        continue
                    break
                collect(True, allow_writes=can_work())
        except BaseException:
            # Stop/reap lookups, checkpoint them, and preserve the original error.
            # No new writes are permitted while draining an interrupted cycle.
            failed_at = dict(TRACE)
            STOP.set()
            while pending:
                try:
                    collect(True, allow_writes=False)
                except Exception:
                    pass
            TRACE.clear()
            TRACE.update(failed_at)
            raise
        finally:
            # All children have finished/reaped before removing their private files.
            for temporary in scratch.values():
                temporary.cleanup()
            if scheduler:
                scheduler.active_ids.clear()
                # A reserved retry slot can return with undispatched batch items.
                # Preserve their age/order instead of waiting for a later rescan.
                for entry in entries:
                    scheduler.add([entry],entry.get('lane','new'))
                if STOP.is_set():
                    scheduler.close()


def finite_positive(value):
    n = float(value)
    if not math.isfinite(n) or n <= 0:
        raise argparse.ArgumentTypeError('must be positive and finite')
    return n


def require_pdf_runtime():
    """Fail before login rather than marking every lookup failed in a wrong Python."""
    try:
        pdf = importlib.import_module('pypdf')
    except ImportError:
        raise Halt('pdf_runtime_missing_use_python_with_skill_requirements') from None
    try:
        version = tuple(int(n) for n in pdf.__version__.split('.')[:2])
    except (AttributeError, ValueError):
        raise Halt('pdf_runtime_version_unrecognized') from None
    if not (version >= (6, 10) and version < (7, 0)):
        raise Halt('pdf_runtime_version_requires_pypdf_6_10_to_below_7')
    return {'pypdf_version': pdf.__version__}


def main():
    global TRACE_FILE
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('mode', choices=['scan', 'run', 'status', 'resolve', 'login-check', 'reconcile', 'prepare-browser'])
    parser.add_argument('--work-dir', required=True, type=Path)
    parser.add_argument('--doi')
    parser.add_argument('--own-user-id')
    parser.add_argument('--hours', type=finite_positive, default=5)
    parser.add_argument('--lookup-seconds', type=finite_positive, default=25,
                        help='Per-paper fast-path ceiling; default 25 seconds, configurable for slower networks')
    parser.add_argument('--poll-seconds', type=finite_positive, default=30)
    parser.add_argument('--reconcile-seconds', type=finite_positive, default=300,
                        help='Interval between read-only upload observations; default 300, minimum 30')
    parser.add_argument('--max-daily-uploads', type=int, default=10)
    parser.add_argument('--max-items-per-cycle', type=int, default=10)
    parser.add_argument('--lookup-workers', type=int, choices=(1, 2), default=2)
    parser.add_argument('--publisher', action='append', default=[],
                        help='Prioritize a currently advertised waiting-list publisher filter; repeat at most three times')
    parser.add_argument('--allow-upload', action='store_true')
    parser.add_argument('--unverified-sharing', action='store_true',
                        help='Explicit test mode: skip license checks; keep PDF identity, size and duplicate guards')
    parser.add_argument('--retry-lookups', action='store_true',
                        help='Retry failed read-only PDF lookups after fixing a source; never retry uploads')
    parser.add_argument('--retry-file-license', action='store_true',
                        help='Revalidate prior file-license parse failures once; never retry writes')
    parser.add_argument('--upload-host', action='append', default=sorted(APPROVED_UPLOAD_HOSTS))
    parser.add_argument('--prompt-login', action='store_true')
    parser.add_argument('--browser-session', action='store_true', help='Use existing Chrome login on macOS, no clicks or cookie export')
    parser.add_argument('--browser-tab-url', help='Optional exact existing AbleSci tab URL; otherwise pin the first existing AbleSci tab')
    parser.add_argument('--worker-window', action='store_true',
                        help='prepare-browser only: create/reuse a separate minimized Chrome worker window')
    args = parser.parse_args()
    if args.worker_window and args.mode != 'prepare-browser':
        parser.error('--worker-window is only valid with prepare-browser')
    if args.browser_session and args.prompt_login:
        parser.error('--browser-session and --prompt-login are mutually exclusive')
    if len(args.publisher) > 3 or any(not re.fullmatch(r'[a-z0-9-]+',x) for x in args.publisher):
        parser.error('at most three publisher slugs required')
    os.umask(0o077)
    if (args.max_daily_uploads < 1 or args.max_items_per_cycle < 1 or
            args.poll_seconds < 30 or args.reconcile_seconds < 30):
        parser.error('positive limits and poll/reconcile intervals >=30 seconds required')
    if args.mode in ('run', 'resolve', 'reconcile'):
        runtime = require_pdf_runtime()
        if args.mode == 'run':
            print(json.dumps({'stage': 'runtime_ready', **runtime}), flush=True)
    if args.mode == 'resolve':
        from paper_core import doi_normalize
        result = resolve(args.work_dir, doi_normalize(args.doi or ''), args.lookup_seconds,
                         unverified_sharing=args.unverified_sharing)
        from lookup_protocol import publish
        publish(result)
        print(json.dumps(result), flush=True)
        return
    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, lambda *_: STOP.set())
    if args.mode == 'prepare-browser':
        print(json.dumps(BrowserSite.prepare_worker(args.worker_window)))
        return
    ledger = Ledger(args.work_dir)
    try:
        return run_with_ledger(args, parser, ledger)
    finally:
        ledger.db.close()


def run_with_ledger(args, parser, ledger):
    global TRACE_FILE
    if args.mode in ('run', 'login-check', 'reconcile'):
        TRACE_FILE = ledger.root / 'runtime.jsonl'
    if args.mode == 'status':
        print(json.dumps(ledger.summary())); return
    site = BrowserSite(args.browser_tab_url) if args.browser_session else Site()
    if args.mode == 'login-check':
        authenticate(site, args.prompt_login)
        print(json.dumps({'logged_in': True, 'session_persisted': False, 'uploaded': 0})); return
    if args.mode == 'scan':
        print(json.dumps(scan_filtered(site, args.publisher), ensure_ascii=False)); return
    if args.mode == 'run' and (not args.own_user_id or not re.fullmatch(r'[A-Za-z0-9]+', args.own_user_id)):
        parser.error('--own-user-id is required to exclude your own requests')
    # One daemon owns this ledger; kernel releases lock after a crash. No stale lock deletion.
    from platform_runtime import lock_file
    lock = (ledger.root / 'run.lock').open('a')
    try:
        lock_file(lock)
    except BlockingIOError:
        lock.close()
        raise Halt('another_runner_owns_this_work_directory')
    try:
        return run_locked(args, site, ledger)
    finally:
        lock.close()


def run_locked(args, site, ledger):
    if args.mode == 'reconcile':
        print(json.dumps(reconcile(site, ledger, args.max_items_per_cycle, own_id=args.own_user_id))); return
    if args.allow_upload:
        authenticate(site, args.prompt_login)
        site.confirm_account(args.own_user_id)
    end = time.monotonic() + args.hours * 3600
    retry_before = time.time()
    next_reconcile_at = 0.0
    while time.monotonic() < end and not STOP.is_set():
        if args.allow_upload:
            next_reconcile_at = reconcile_due(site, ledger, args.max_items_per_cycle,
                args.own_user_id, next_reconcile_at, args.reconcile_seconds)
        if args.allow_upload and ledger.attempted_today() >= args.max_daily_uploads:
            break
        started = time.monotonic()
        fresh = scan_filtered(site, args.publisher)
        candidates = ledger.candidates(fresh, args.allow_upload, args.max_items_per_cycle,
                                       retry_failed=args.retry_lookups, retry_before=retry_before,
                                       retry_file_license=args.retry_file_license)
        process_candidates(site, ledger, candidates, end, args)
        print(json.dumps({'elapsed_seconds': round(time.monotonic() - started, 2), 'counts': ledger.summary()}), flush=True)
        if args.allow_upload and ledger.attempted_today() >= args.max_daily_uploads:
            break
        STOP.wait(min(args.poll_seconds, max(0, end - time.monotonic())))
    print(json.dumps({'stopped': True, 'counts': ledger.summary()}))


def cli():
    try:
        main()
    except StopRequested:
        log_event({'at': time.time(), 'status': 'stopped', 'reason': 'requested'})
    except Exception as error:
        # Do not print arbitrary response bodies, signed tickets, passwords or URLs.
        log_event({'at': time.time(), 'status': 'needs_review',
                   'reason': str(error) if isinstance(error, Halt) else type(error).__name__, 'context': dict(TRACE)})
        return 2
    return 0


if __name__ == '__main__':
    sys.exit(cli())
