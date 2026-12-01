"""Bounded lawful PDF lookup. No browser, Zotero writes, cookies or paid requests.

Credentials come from the environment or a private user config, never job records.
Network deadlines are cooperative: DNS/one blocking socket read may overrun them.
"""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor, Future, as_completed, wait, FIRST_COMPLETED
from collections import deque
import getpass
import hashlib
from html.parser import HTMLParser
import ipaddress
import json
import os
from pathlib import Path
import re
import socket
import ssl
import threading
import tempfile
import time
import urllib.error
import urllib.parse as urlparse
import urllib.request as request

CONFIG = Path.home() / '.config/ablesci-helper/config.json'
ENV = {'email': 'SCANSCI_EMAIL', 'openalex_api_key': 'OPENALEX_API_KEY',
       'elsevier_api_key': 'ELSEVIER_API_KEY', 'elsevier_insttoken': 'ELSEVIER_INSTTOKEN',
       'core_api_key': 'CORE_API_KEY', 'semantic_scholar_api_key':'SEMANTIC_SCHOLAR_API_KEY'}
SECRET_HEADERS = ('X-els-apikey', 'X-els-insttoken', 'Authorization', 'X-api-key')


def settings(path=None):
    path = Path(path or os.environ.get('SCANSCI_CONFIG', CONFIG)).expanduser()
    data = json.loads(path.read_text(encoding='utf-8')) if path.exists() else {}
    out = {key: os.environ.get(env, data.get(key, '')).strip() for key, env in ENV.items()}
    if out['email'] and not re.fullmatch(r'[^\s@]+@[^\s@]+\.[^\s@]+', out['email']):
        raise ValueError('Invalid contact email in private scansci config')
    return out


def configure():
    path = Path(os.environ.get('SCANSCI_CONFIG', CONFIG)).expanduser()
    data = settings(path)
    print('Private local configuration. Enter keeps existing values; - clears a value.')
    for key in ENV:
        prompt = f'{key} ({"configured" if data[key] else "not configured"}): '
        value = input(prompt) if key == 'email' else getpass.getpass(prompt)
        if value.strip(): data[key] = '' if value.strip() == '-' else value.strip()
    if data['email'] and not re.fullmatch(r'[^\s@]+@[^\s@]+\.[^\s@]+', data['email']):
        raise ValueError('Invalid email; configuration not changed')
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.is_symlink(): raise ValueError('Refusing symlink configuration target')
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    if hasattr(os, 'fchmod'):
        os.fchmod(fd, 0o600)
    with os.fdopen(fd, 'w', encoding='utf-8') as f:
        json.dump(data, f, indent=2)
    print(f'Saved private config: {path}. Do not upload this file or its values.')


def public_url(url):
    p = urlparse.urlsplit(url)
    if p.scheme not in ('http', 'https') or not p.hostname or p.username or p.password:
        raise ValueError('unsupported_url')
    host = p.hostname.lower()
    if host == 'localhost' or host.endswith(('.localhost', '.local')):
        raise ValueError('nonpublic_url')
    try:
        if not ipaddress.ip_address(host).is_global: raise ValueError('nonpublic_url')
    except ValueError as e:
        if str(e) == 'nonpublic_url': raise
    return urlparse.urlunsplit(p._replace(fragment=''))


class SafeRedirect(request.HTTPRedirectHandler):
    def __init__(self, allowed_hosts=None, on_response=None):
        self.allowed_hosts = allowed_hosts
        self.on_response = on_response

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if self.on_response: self.on_response(req.full_url,code,headers)
        public_url(newurl)
        if self.allowed_hosts is not None: source_url(newurl, self.allowed_hosts)
        result = super().redirect_request(req, fp, code, msg, headers, newurl)
        old, new = urlparse.urlsplit(req.full_url), urlparse.urlsplit(newurl)
        if old.netloc != new.netloc or old.scheme != new.scheme:
            for h in SECRET_HEADERS: result.remove_header(h)
            # Never follow a provider key copied into a cross-origin redirect.
            if any(k.lower() in ('api_key', 'apikey', 'insttoken', 'access_token')
                   for k, _ in urlparse.parse_qsl(new.query)):
                raise ValueError('credential_redirect_blocked')
        return result


def source_url(url, allowed_hosts):
    p = urlparse.urlsplit(public_url(url))
    if p.scheme != 'https' or p.hostname not in allowed_hosts or p.port not in (None,443):
        raise ValueError('source_url_not_allowed')


def candidate_key(url):
    """Only RFC-equivalent host/default-port/fragment duplicates.

    Do not strip/sort query parameters, fold paths, merge http/https or guess
    repository versions. The original URL is still used for the actual GET.
    """
    p=urlparse.urlsplit(public_url(url))
    host=p.hostname.lower()
    if ':' in host: host='['+host+']'
    if p.port is not None and p.port != {'http':80,'https':443}[p.scheme]:
        host+=':'+str(p.port)
    return urlparse.urlunsplit((p.scheme,host,p.path or '/',p.query,''))


class NotPDFResponse(ValueError):
    """An explicitly HTML response to a PDF GET; no response content is logged."""


def _download_bytes(url, headers, deadline, limit, timeout, context=None, allowed_hosts=None, on_response=None, expect_pdf=False):
    public_url(url)
    if allowed_hosts is not None: source_url(url, allowed_hosts)
    remaining = deadline - time.monotonic()
    if remaining <= 0: raise TimeoutError('lookup_deadline')
    req = request.Request(url, headers={'User-Agent': 'ScansciPDF/0.2 (personal research)', **headers})
    handlers = [SafeRedirect(allowed_hosts,on_response)]
    if context is not None: handlers.append(request.HTTPSHandler(context=context))
    with request.build_opener(*handlers).open(req, timeout=min(timeout, remaining)) as r:
        if on_response: on_response(r.geturl(),r.status,r.headers)
        if 'Range' in headers:
            wanted = re.fullmatch(r'bytes=(\d+)-(\d+)', headers['Range'])
            actual = re.fullmatch(r'bytes (\d+)-(\d+)/(\d+)', r.headers.get('Content-Range', ''))
            if (r.status != 206 or not wanted or not actual or wanted.groups() != actual.groups()[:2]
                    or int(actual[3]) <= int(actual[2])):
                raise ValueError('invalid_partial_response')
            limit = min(limit, int(wanted[2]) - int(wanted[1]) + 1)
        parts, count, prefix = [], 0, b''
        while True:
            if time.monotonic() >= deadline: raise TimeoutError('lookup_deadline')
            chunk = r.read1(min(65536, limit + 1 - count))
            if not chunk: break
            count += len(chunk)
            if count > limit: raise ValueError('response_too_large')
            parts.append(chunk)
            if expect_pdf and not any(k.lower() == 'range' for k in headers) and len(prefix) < 1024:
                prefix = (prefix+chunk)[:1024]
                # MIME alone is unreliable. Inspect bounded actual bytes, including
                # split first reads; never reject PDF bytes with an HTML MIME label.
                probe = prefix.lstrip(b'\xef\xbb\xbf \t\r\n').lower()
                if probe.startswith((b'<!doctype html',b'<html',b'<head',b'<body')):
                    raise NotPDFResponse('html_instead_of_pdf')
        return b''.join(parts), r.geturl()


def tls_record_failure(error):
    """Only the observed record-protocol failure; never a certificate/identity error."""
    cause = getattr(error, 'reason', None)
    cause = cause if isinstance(cause, BaseException) else error
    return (isinstance(cause, ssl.SSLError) and
            not isinstance(cause, ssl.SSLCertVerificationError) and
            'record layer failure' in str(cause).lower())


def download_bytes(url, headers, deadline, limit, timeout=12, transport_events=None, allowed_hosts=None, on_response=None, expect_pdf=False):
    try:
        return _download_bytes(url, headers, deadline, limit, timeout, allowed_hosts=allowed_hosts,on_response=on_response,expect_pdf=expect_pdf)
    except (ssl.SSLError, urllib.error.URLError) as error:
        if not tls_record_failure(error) or time.monotonic() >= deadline: raise
        # Narrow per-request compatibility retry, no global TLS/proxy/CA change.
        # Keep system trust roots, certificate verification and hostname checking.
        context = ssl.create_default_context()
        context.minimum_version = ssl.TLSVersion.TLSv1_2
        context.maximum_version = ssl.TLSVersion.TLSv1_2
        if transport_events is not None:
            transport_events.append(dict(status='tls12_retry', reason='tls_record_error'))
        # Discard any partial bytes. Same deadline/limits and safe redirect handler.
        return _download_bytes(url, headers, deadline, limit, timeout, context=context, allowed_hosts=allowed_hosts,on_response=on_response,expect_pdf=expect_pdf)


def identity(value):
    return re.sub(r'^https?://(?:dx\.)?doi\.org/', '', value or '', flags=re.I).lower()


def candidate_priority(candidate):
    """Rank only already-discovered evidence, not publisher reputation.

    Stable sorting retains arrival order within a tier. No wait for more metadata,
    no extra requests, no override of version/identity/license verification.
    """
    verified_repository = candidate.get('source') == 'pmc_cloud' and bool(candidate.get('expected_md5'))
    try:
        direct = bool(re.search(r'(?:/pdf|\.pdf)$',urlparse.urlsplit(candidate.get('url','')).path,re.I))
    except (ValueError,TypeError,AttributeError):
        # A malformed alternative must not abort sorting of other candidates.
        # Admission still validates/rejects it before any network request.
        direct = False
    return (bool(candidate.get('fallback_only')),not verified_repository,
            candidate.get('version') != 'publishedVersion',not direct)


class MetaTags(HTMLParser):
    def __init__(self):
        super().__init__(); self.values = {}
    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == 'meta': self.values[(a.get('name') or a.get('property') or '').lower()] = a.get('content', '')


class FreeSources:
    def __init__(self, root, config=None, seconds=75, require_verified=False):
        self.root = Path(root) / 'free_sources'
        self.root.mkdir(parents=True, exist_ok=True)
        self.config = settings() if config is None else {k: config.get(k, '') for k in ENV}
        self.seconds = seconds
        self.require_verified = require_verified
        self.lock = threading.Lock()
        self.host_locks, self.cooldowns = {}, {}
        self.challenge_hosts = set()
        from lookup_state import configured_state
        self.shared = configured_state()
        self.core_state = self.shared
        self.semantic_state = self.shared
        if self.config.get('core_api_key') and self.core_state is None:
            from lookup_state import LookupState
            self.core_state = LookupState(self.root.parent/'core-coordination')
        if self.config.get('semantic_scholar_api_key') and self.semantic_state is None:
            from lookup_state import LookupState
            self.semantic_state = LookupState(self.root.parent/'s2-coordination')

    def fetch(self, source, url, headers, deadline, events, pdf=False):
        host = urlparse.urlsplit(url).hostname or ''
        with self.lock:
            semaphore = self.host_locks.setdefault(host, threading.BoundedSemaphore(2))
            cooldown = self.cooldowns.get(host, 0)
            challenged = host in self.challenge_hosts
        if challenged:
            events.append(dict(source=source, status='challenge_host_skipped', host=host)); return None
        if cooldown > time.monotonic():
            events.append(dict(source=source, status='host_cooldown', host=host)); return None
        start = time.monotonic()
        if not semaphore.acquire(timeout=max(0, deadline-start)):
            events.append(dict(source=source, status='deadline')); return None
        transport_events = []
        lease = None
        core_api = source == 'core' and host == 'api.core.ac.uk'
        s2_api = source == 'semantic_scholar' and host == 'api.semanticscholar.org' and bool(self.config.get('semantic_scholar_api_key'))
        coordinator = self.core_state if core_api else self.semantic_state if s2_api else self.shared
        coordination_host = ('s2-key:'+coordinator.key(self.config['semantic_scholar_api_key'])) if s2_api else host
        try:
            if coordinator:
                # Share host admission across short-lived lookup subprocesses.
                # Busy providers yield quickly to other sources, not an 8s queue.
                def admit():
                    duration=max(30,deadline-time.monotonic()+5)
                    return (coordinator.admit_core(self.config['core_api_key'],duration) if core_api
                            else coordinator.admit(coordination_host,lease_seconds=duration))
                lease, reason = admit()
                admission_end = min(deadline, start+(8 if core_api and pdf else 5 if s2_api else 2))
                while reason in ('shared_host_busy','core_rate_deferred') and time.monotonic() < admission_end:
                    # If a known quota start is outside this bounded window,
                    # polling cannot help. Yield now; never send an extra GET.
                    delay = coordinator.scheduled_delay(coordination_host,
                        self.config['core_api_key'] if core_api else None)
                    if delay > admission_end-time.monotonic():
                        break
                    time.sleep(min(.1,max(0,admission_end-time.monotonic())))
                    lease, reason = admit()
                if reason:
                    events.append(dict(source=source, status=reason, host=host))
                    return None
            restricted = None
            if s2_api:
                restricted = {'api.semanticscholar.org'}
                source_url(url,restricted)
            if source.startswith('pmc_cloud'):
                restricted = {'pmc-oa-opendata.s3.amazonaws.com'}
                source_url(url, restricted)
            options={}
            if core_api:
                def observe(response_url,status,response_headers):
                    if urlparse.urlsplit(response_url).hostname == 'api.core.ac.uk':
                        coordinator.observe_core(self.config['core_api_key'],status,response_headers)
                options['on_response']=observe
            data, final = download_bytes(url, headers, deadline, 60*1024*1024 if pdf else 4*1024*1024,
                                         transport_events=transport_events, allowed_hosts=restricted,expect_pdf=pdf,**options)
            if coordinator and not pdf and not core_api:
                coordinator.observe_host(coordination_host,'received')
            events.append(dict(source=source, status='received', host=host, bytes=len(data),
                               seconds=round(time.monotonic()-start, 3), phase='pdf' if pdf else 'discovery'))
            return data, final
        except Exception as e:
            code = getattr(e, 'code', None)
            if core_api and code:
                coordinator.observe_core(self.config['core_api_key'],code,getattr(e,'headers',{}) or {})
            reason = ({400:'bad_request', 401:'authentication_required', 403:'access_denied', 404:'not_found',
                       429:'rate_limited'}.get(code) or
                      ('server_error' if code and code >= 500 else
                       'timeout' if isinstance(e, (TimeoutError, socket.timeout)) or
                       isinstance(getattr(e, 'reason', None), (TimeoutError, socket.timeout)) else 'network_or_format_error'))
            cause = getattr(e, 'reason', None)
            cause = cause if isinstance(cause, BaseException) else e
            detail = {}
            if isinstance(e, NotPDFResponse):
                reason = 'not_pdf'
            if isinstance(cause, ssl.SSLCertVerificationError):
                reason = 'tls_certificate_error'
                detail['certificate_verify_code'] = cause.verify_code
            elif isinstance(cause, ssl.SSLError):
                reason = 'tls_record_error' if tls_record_failure(cause) else 'tls_handshake_error'
            if code == 403 and getattr(e, 'headers', None) and e.headers.get('cf-mitigated', '').lower() == 'challenge':
                reason = 'browser_verification_required'
                with self.lock:
                    self.challenge_hosts.add(host)
                    # On redirected requests, avoid mislabelling only the origin host.
                    final_host = urlparse.urlsplit(e.geturl()).hostname
                    if final_host: self.challenge_hosts.add(final_host)
                detail['action'] = 'use_other_source_or_user_verification'
                if coordinator and not core_api:
                    coordinator.cooldown(coordination_host, 300)
                    if final_host and final_host != host:
                        coordinator.cooldown(final_host, 300)
            if coordinator and not pdf and not core_api:
                coordinator.observe_host(coordination_host,reason,
                    e.headers.get('Retry-After','') if getattr(e,'headers',None) else '')
            if code in (401, 429, 503) and not core_api:
                raw = e.headers.get('Retry-After', '') if getattr(e, 'headers', None) else ''
                from lookup_state import retry_delay
                delay = retry_delay(raw)
                with self.lock: self.cooldowns[host] = time.monotonic()+delay
                if coordinator:
                    coordinator.cooldown(coordination_host, max(300,delay) if s2_api and code==401 else delay)
            if source == 'elsevier_api' and isinstance(e, urllib.error.HTTPError):
                try:
                    raw = e.read(8192)
                    try:
                        body = json.loads(raw)
                        error = body.get('error-response', body.get('service-error', {}).get('status', {}))
                    except json.JSONDecodeError:
                        import xml.etree.ElementTree as ET
                        error = {x.tag.rsplit('}',1)[-1]:x.text for x in ET.fromstring(raw).iter()}
                    message = str(error.get('error-message', error.get('statusText', '')))
                    for secret in self.config.values():
                        if secret: message = message.replace(secret, '[redacted]')
                    detail['provider_message'] = re.sub(r'https?://\S+', '[url]', message)[:240]
                    error_code = str(error.get('error-code', error.get('statusCode', '')))
                    if re.fullmatch(r'[A-Z_0-9-]{1,60}', error_code): detail['provider_error_code'] = error_code
                except Exception: pass
            events.append(dict(source=source, status=reason, http_status=code, host=host, phase='pdf' if pdf else 'discovery', **detail,
                               error_type=type(e).__name__, reason_type=type(getattr(e, 'reason', None)).__name__,
                               seconds=round(time.monotonic()-start, 3)))
            return None
        finally:
            events.extend(dict(source=source, host=host, **event) for event in transport_events)
            semaphore.release()
            if lease:
                coordinator.release(lease)

    def provider(self, source, meta, deadline):
        if source == 'core':
            from core_api import search_candidates
            return search_candidates(self.fetch,meta,self.config.get('core_api_key',''),deadline)
        events, candidates = [], []
        doi = meta['doi']; cfg = self.config
        quoted = urlparse.quote(doi, safe='')
        if source == 'unpaywall' and not cfg['email']:
            return [], [dict(source=source, status='not_configured')]
        headers = {}
        if source == 'openalex':
            url = 'https://api.openalex.org/works/https://doi.org/' + quoted
            if cfg['openalex_api_key']: headers['Authorization'] = 'Bearer '+cfg['openalex_api_key']
        elif source == 'unpaywall':
            url = 'https://api.unpaywall.org/v2/' + quoted + '?' + urlparse.urlencode({'email':cfg['email']})
        elif source == 'semantic_scholar':
            url = 'https://api.semanticscholar.org/graph/v1/paper/DOI:'+quoted+'?fields=externalIds,openAccessPdf'
            if cfg.get('semantic_scholar_api_key'):
                key = cfg['semantic_scholar_api_key']
                if len(key)>2048 or any(c in key for c in '\r\n'):
                    return [],[dict(source=source,status='invalid_configuration')]
                headers['x-api-key'] = key
                events.append(dict(source=source,status='api_key_configured'))
        else: url = meta['url']
        result = self.fetch(source, url, headers, deadline, events)
        if not result: return candidates, events
        try:
            data, final = result
            if source == 'publisher_metadata':
                from paper_core import norm
                parser = MetaTags(); parser.feed(data.decode('utf-8', errors='replace'))
                v = parser.values
                from arxiv_identity import page_matches
                arxiv_ok = page_matches(doi, v, final)
                if (v.get('citation_doi') and identity(v['citation_doi']) != doi) or (identity(v.get('citation_doi')) != doi and not arxiv_ok) or norm(v.get('citation_title', '')) != norm(meta['title']):
                    raise ValueError('identity_mismatch')
                if v.get('citation_pdf_url'):
                    pdf_url = urlparse.urljoin(final, v['citation_pdf_url'])
                    if arxiv_ok:
                        from arxiv_identity import from_doi, matches
                        pdf = urlparse.urlsplit(pdf_url)
                        if pdf.scheme != 'https' or pdf.netloc != 'arxiv.org' or not pdf.path.startswith('/pdf/') or not matches(from_doi(doi), pdf.path[5:].removesuffix('.pdf')):
                            raise ValueError('identity_mismatch')
                    candidates.append(dict(source=source, url=pdf_url, version='submittedVersion' if arxiv_ok else 'unknown'))
            else:
                record = json.loads(data)
                if source == 'semantic_scholar':
                    if identity((record.get('externalIds') or {}).get('DOI')) != doi:
                        raise ValueError('identity_mismatch')
                    pdf = (record.get('openAccessPdf') or {}).get('url')
                    events.append(dict(source=source,status='candidates',count=int(bool(pdf))))
                    return ([dict(source=source,url=pdf,version='unknown')] if pdf else []), events
                if identity(record.get('doi')) != doi: raise ValueError('identity_mismatch')
                if source == 'openalex':
                    from candidate_cache import openalex_candidates
                    candidates = openalex_candidates(record)
                    events.append(dict(source=source,status='candidates',count=len(candidates)))
                    return candidates, events
                locations = (record.get('locations', []) if source == 'openalex' else
                             [record.get('best_oa_location')] + record.get('oa_locations', []))
                for loc in locations:
                    if not loc or (source == 'openalex' and not loc.get('is_oa')): continue
                    u = loc.get('pdf_url') if source == 'openalex' else loc.get('url_for_pdf')
                    from pmc_cloud import pmcid_from_url
                    landing = loc.get('landing_page_url') if source == 'openalex' else loc.get('url_for_landing_page')
                    pmcid = pmcid_from_url(landing) or pmcid_from_url(u)
                    if pmcid:
                        candidates.append(dict(source='pmc_cloud', pmcid=pmcid, version='unknown'))
                    elif u:
                        candidates.append(dict(source=source, url=u, version=loc.get('version', 'unknown')))
            events.append(dict(source=source, status='candidates', count=len(candidates)))
        except Exception:
            events.append(dict(source=source, status='invalid_metadata_or_identity'))
        return candidates, events

    def cached_provider(self, source, meta, deadline):
        if source == 'core':
            return self.cached_core(meta,deadline)
        from candidate_cache import cache_key, publish
        keyed = source == 'semantic_scholar' and bool(self.config.get('semantic_scholar_api_key'))
        key = cache_key(source, meta, keyed)
        state = self.shared or (self.semantic_state if keyed else None)
        if state is None:
            return self.provider(source,meta,deadline)
        def cached_result():
            cached = state.get(key)
            if cached and cached.get('doi') == meta['doi']:
                return cached['candidates'], [dict(source=source,status='candidate_cache_hit'),
                    dict(source=source,status='candidates',count=len(cached['candidates']))]
        hit = cached_result()
        if hit: return hit
        # Coalesce concurrent same-paper reads across both workbenches/children.
        # A waiter never issues a duplicate on expiry; other channels keep going.
        token = state.claim(key,max(15,deadline-time.monotonic()+5))
        if not token:
            end = min(deadline,time.monotonic()+2)
            while time.monotonic() < end:
                time.sleep(min(.05,max(0,end-time.monotonic())))
                hit = cached_result()
                if hit: return hit
            return [],[dict(source=source,status='query_in_progress')]
        try:
            hit = cached_result()
            if hit: return hit
            found, events = self.provider(source,meta,deadline)
            # Authentication/throttling/identity errors are NOT negative results.
            if any(e.get('status')=='candidates' for e in events):
                publish(state,key,meta['doi'],found)
            return found, events
        finally:
            state.release(token)

    def cached_core(self,meta,deadline):
        if not self.config.get('core_api_key'): return self.provider('core',meta,deadline)
        state=self.core_state
        from paper_core import norm
        cache_key='core-candidates-v2:'+meta['doi']+':'+norm(meta['title'])
        def cached():
            value=state.get(cache_key)
            if value and value.get('doi')==meta['doi']:
                return value['candidates'],[dict(source='core',status='candidate_cache_hit'),
                         dict(source='core',status='candidates',count=len(value['candidates']))]
        hit=cached()
        if hit: return hit
        token=state.claim(cache_key,15)
        if not token:
            end=min(deadline,time.monotonic()+2)
            while time.monotonic()<end:
                time.sleep(.05)
                hit=cached()
                if hit:return hit
            return [],[dict(source='core',status='core_query_in_progress')]
        try:
            hit=cached()
            if hit:return hit
            found,events=self.provider('core',meta,deadline)
            if any(e.get('status')=='candidates' for e in events):
                state.put(cache_key,dict(doi=meta['doi'],candidates=found),86400 if found else 900)
            return found,events
        finally:state.release(token)

    def acquire(self, meta):
        from paper_core import validate_pdf
        start = time.monotonic(); deadline = start + self.seconds
        from lookup_evidence import EvidenceEvents
        events, candidates = EvidenceEvents(self.root.parent), []
        # Cached bytes still pass the same identity/version checks on every reuse.
        doi_dir = self.root / hashlib.sha256(meta['doi'].encode()).hexdigest()[:20]
        doi_dir.mkdir(exist_ok=True)
        for path in sorted(doi_dir.glob('*.pdf')):
            info = path.with_suffix('.json')
            if not info.exists(): continue
            try:
                cached = json.loads(info.read_text(encoding='utf-8'))
                check = validate_pdf(path, meta)
                if check['status'] in (('verified',) if self.require_verified else ('verified','probably_correct')):
                    if cached.get('source') == 'pmc_cloud':
                        from pmc_cloud import candidates as from_pmc
                        pmcid = (cached.get('repository_id') or '').split('.')[0]
                        fresh = from_pmc(self.fetch, pmcid, meta, deadline, events)
                        if (len(fresh) != 1 or fresh[0]['url'] != cached.get('source_url')
                                or hashlib.md5(path.read_bytes()).hexdigest() != fresh[0]['expected_md5']):
                            continue
                    return dict(status='verified', pdf=str(path), validation=check, source=cached['source'],
                                source_url=cached['source_url'], source_version=cached.get('source_version','unknown'),
                                repository_id=cached.get('repository_id'), source_attribution=cached.get('source_attribution'),
                                events=events+[dict(source='cache',status='verified')], seconds=round(time.monotonic()-start,3))
            except (ValueError, KeyError): pass
        candidates += [dict(source='openalex' if x.get('source')=='openalex' else 'publisher', url=x['URL'], version='unknown')
                       for x in meta.get('links', []) if isinstance(x.get('URL'), str) and
                       (x.get('content-type') == 'application/pdf' or
                        (x.get('content-type') in (None, '', 'unspecified') and
                         re.search(r'(?:/pdf|\.pdf)$', urlparse.urlsplit(x['URL']).path, re.I)))]
        if self.config['elsevier_api_key'] and ('elsevier' in meta.get('publisher','').lower() or
                urlparse.urlsplit(meta['url']).hostname in ('www.sciencedirect.com','sciencedirect.com','linkinghub.elsevier.com')):
            candidates.append(dict(source='elsevier_api', url='https://api.elsevier.com/content/article/doi/'+
                                   urlparse.quote(meta['doi'],safe='/'), version='publishedVersion'))
        # Prefer reported publisher versions; never change PDF identity gates for a repository copy.
        candidates.sort(key=candidate_priority)
        for source in sorted({c['source'] for c in candidates}):
            events.append(dict(source=source, status='candidates', count=sum(c['source']==source for c in candidates)))
        sources=['unpaywall','openalex','publisher_metadata','semantic_scholar']
        if self.config.get('core_api_key'):sources.append('core')
        discovery_pool = ThreadPoolExecutor(max_workers=len(sources))
        # A 15-paper controlled replay found no request savings from staged
        # discovery. Retain streaming parallelism rather than delaying fast hits.
        discovery_deadline = min(deadline, time.monotonic()+8)
        discovery_jobs = {discovery_pool.submit(self.cached_provider, source, meta, discovery_deadline)
                          for source in sources}
        winner = []
        validations = {}
        cancelled = threading.Event()
        def attempt(c):
            if cancelled.is_set():
                return None
            url = c['url']
            headers = {'Accept':'application/pdf'}
            if c['source'] == 'openalex_content':
                if not re.fullmatch(r'https://content\.openalex\.org/works/W\d+\.pdf', url):
                    return None
                if self.config.get('openalex_api_key'):
                    headers['Authorization'] = 'Bearer '+self.config['openalex_api_key']
            if c['source']=='core' and urlparse.urlsplit(url).hostname=='api.core.ac.uk':
                from core_api import api_headers
                headers.update(api_headers(url,self.config['core_api_key'],pdf=True))
            if c['source'] == 'elsevier_api':
                source_url(url, {'api.elsevier.com'})
                headers['X-ELS-APIKey'] = self.config['elsevier_api_key']
                if self.config['elsevier_insttoken']: headers['X-ELS-Insttoken'] = self.config['elsevier_insttoken']
            if c['source'] == 'pmc_cloud':
                from pmc_cloud import download_pdf
                result = download_pdf(self, c, deadline, events)
            else:
                budget=25 if c['source']=='core' and urlparse.urlsplit(url).hostname=='api.core.ac.uk' else 12
                result = self.fetch(c['source'], url, headers, min(deadline, time.monotonic()+budget), events, pdf=True)
            if not result: return None
            data, final = result
            if cancelled.is_set():
                return None
            if c.get('expected_md5') and hashlib.md5(data).hexdigest() != c['expected_md5']:
                events.append(dict(source=c['source'], status='checksum_mismatch')); return None
            if not data.startswith(b'%PDF-'):
                events.append(dict(source=c['source'], status='not_pdf')); return None
            # Different channels often return identical bytes under different
            # URLs. Parse the full PDF once per hash *within this same metadata
            # lookup*. A future merges concurrent validators, including rejects.
            # No reuse across papers/metadata changes; final upload checks remain.
            digest=hashlib.sha256(data).hexdigest()
            path = doi_dir / (digest + '.pdf')
            with self.lock:
                reused=digest in validations
                proof=validations.setdefault(digest,Future())
            if not reused:
                try:
                    proof.set_result(validate_pdf(path, meta, data=data))
                except BaseException as error:
                    proof.set_exception(error)
                    raise
            check=proof.result(timeout=max(0,deadline-time.monotonic()))
            if reused:
                events.append(dict(source=c['source'],status='identical_pdf_validation_reused'))
            events.append(dict(source=c['source'], status='validation', result=check['status'], reason=check.get('reason')))
            if check['status'] not in (('verified',) if self.require_verified else ('verified','probably_correct')): return None
            # Do not persist keys, email, signed URLs or arbitrary provider query values.
            p = urlparse.urlsplit(final)
            safe_url = urlparse.urlunsplit(p._replace(query='', fragment=''))
            out = dict(status='verified', pdf=str(path), validation=check, source=c['source'],
                       source_url=safe_url, source_version=c['version'])
            for key in ('repository_id', 'source_attribution'):
                if c.get(key): out[key] = c[key]
            result = {**out, 'events':events, 'seconds':round(time.monotonic()-start,3)}
            with self.lock:
                if not winner and not cancelled.is_set():
                    # Only the selected, validated download becomes a recovery file.
                    # Use a unique sibling so readers never see incomplete PDF bytes.
                    with tempfile.NamedTemporaryFile(dir=doi_dir, delete=False) as tmp:
                        temporary = Path(tmp.name)
                    try:
                        temporary.write_bytes(data)
                        temporary.replace(path)
                    finally:
                        temporary.unlink(missing_ok=True)
                    # Same bytes share one file. Only the selected winner writes
                    # provenance, so parallel alternatives cannot race/truncate it.
                    path.with_suffix('.json').write_text(json.dumps({k:out[k] for k in ('source','source_url','source_version','repository_id','source_attribution') if k in out}), encoding='utf-8')
                    winner.append(result)
            return result
        seen, downloads, visited_pmc = set(), set(), set()
        download_urls={}; finished_urls=set(); core_backups=[]
        queue = deque(candidates)
        pool = ThreadPoolExecutor(max_workers=2)
        def expand_pmc(candidate):
            from pmc_cloud import candidates as from_pmc
            records = []
            found = from_pmc(self.fetch, candidate['pmcid'], meta, deadline, records)
            return found, records
        try:
            while time.monotonic() < deadline:
                for backup in list(core_backups):
                    if backup['_fallback_keys']<=finished_urls:
                        queue.append(backup);core_backups.remove(backup)
                # Re-rank pending choices only; do not preempt downloads or wait
                # for a preferred provider. Each request still shares host limits.
                queue = deque(sorted(queue,key=candidate_priority))
                while queue and len(downloads) < 2 and len(seen) < 12:
                    c = queue.popleft()
                    if c.get('fallback_only'):
                        try:
                            c={**c,'_fallback_keys':{candidate_key(u) for u in c.get('fallback_after',[])}}
                        except (ValueError,TypeError,AttributeError):
                            events.append(dict(source=c.get('source','unknown'),status='invalid_fallback_candidate'))
                            continue
                        if not c['_fallback_keys']<=finished_urls:
                            core_backups.append(c);continue
                    if c.get('source') == 'pmc_cloud' and 'url' not in c:
                        if c['pmcid'] not in visited_pmc:
                            visited_pmc.add(c['pmcid'])
                            discovery_jobs.add(discovery_pool.submit(expand_pmc, c))
                        continue
                    try: url = candidate_key(c['url'])
                    except (ValueError,TypeError,AttributeError): continue
                    if url in seen:
                        events.append(dict(source=c.get('source','unknown'),status='duplicate_candidate_skipped'))
                        continue
                    seen.add(url)
                    future=pool.submit(attempt,c)
                    downloads.add(future);download_urls[future]=url
                active = downloads | discovery_jobs
                if not active:
                    break
                done, _ = wait(active, timeout=max(0,deadline-time.monotonic()),return_when=FIRST_COMPLETED)
                # Consume completed downloads first; discovery never delays a winner.
                for future in done & downloads:
                    downloads.remove(future)
                    finished_urls.add(download_urls.pop(future))
                    try:
                        result = future.result()
                    except Exception as error:
                        events.append(dict(source='download',status='validation_error',error_type=type(error).__name__))
                        continue
                    if result:
                        return {**winner[0], 'events':list(events), 'seconds':round(time.monotonic()-start,3)}
                for future in done & discovery_jobs:
                    discovery_jobs.remove(future)
                    try:
                        found, records = future.result()
                        events.extend(records)
                        queue.extend(found[:64])
                    except Exception as error:
                        events.append(dict(source='discovery',status='provider_error',error_type=type(error).__name__))
        finally:
            cancelled.set()
            # Only the dedicated, parent-reaped read-only child may abandon socket
            # waits. Standalone/in-process users retain normal joined cleanup.
            join = not bool(os.environ.get('BOOKBRIDGE_RESULT_FILE'))
            pool.shutdown(wait=join, cancel_futures=True)
            discovery_pool.shutdown(wait=join, cancel_futures=True)
            events.seal()
        return dict(status='unresolved', events=events, seconds=round(time.monotonic()-start,3),
                    deadline_reached=time.monotonic() >= deadline)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--configure', action='store_true')
    p.add_argument('--status', action='store_true')
    p.add_argument('--doi', action='append', default=[])
    p.add_argument('--work-dir')
    args = p.parse_args()
    if args.configure: configure(); return
    cfg = settings()
    if args.status:
        print(json.dumps({k:bool(v) for k,v in cfg.items()})); return
    if not args.doi or not args.work_dir: p.error('provide --doi and --work-dir, or --configure/--status')
    from paper_core import crossref, doi_normalize
    engine = FreeSources(args.work_dir, cfg)
    # Read-only metadata/PDF test: never modifies Zotero or creates AbleSci requests.
    metas = [crossref(doi_normalize(d)) for d in args.doi]
    with ThreadPoolExecutor(max_workers=3) as pool:
        results = list(pool.map(engine.acquire, metas))
    for meta, result in zip(metas, results):
        print(json.dumps({'doi':meta['doi'], **result}, ensure_ascii=False))


if __name__ == '__main__': main()
