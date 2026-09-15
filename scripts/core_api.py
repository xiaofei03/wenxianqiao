"""CORE v3 candidate adapter. No credentials, full text or signed URLs are logged.

CORE access is not permission
to redistribute a paper. The caller must retain PDF identity/version/license gates.
"""
import json
import re
import time
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from urllib.parse import urlencode, urlsplit

from paper_core import doi_normalize, norm
from free_sources import public_url

API = 'https://api.core.ac.uk'
USER_AGENT = 'Wenxianqiao-CORE/0.1 (research client)'


def api_headers(url, key, pdf=False):
    """Never forward the user's CORE bearer token to a repository or redirect."""
    p = urlsplit(url)
    if (p.scheme != 'https' or p.hostname != 'api.core.ac.uk' or
            p.port not in (None, 443) or p.username or p.password or
            not re.fullmatch(r'/v3/(?:search/outputs/|outputs/[0-9]+/download)', p.path)):
        raise ValueError('core_api_url_not_allowed')
    if not key or any(c in key for c in '\r\n'):
        raise ValueError('core_key_missing_or_invalid')
    return {'Authorization': 'Bearer '+key, 'User-Agent': USER_AGENT,
            'Accept': 'application/pdf' if pdf else 'application/json'}


def retry_seconds(headers, now=None):
    """CORE returns ISO timestamps as well as standard Retry-After headers."""
    now = time.time() if now is None else now
    values = {k.lower(): v for k,v in headers.items()}
    raw = values.get('retry-after') or values.get('x-ratelimit-retry-after')
    if not raw:
        return 60
    try:
        delay = float(raw)
    except (TypeError, ValueError):
        try:
            date = datetime.fromisoformat(raw.replace('Z', '+00:00'))
        except (TypeError, ValueError):
            try:
                date = parsedate_to_datetime(raw)
            except (TypeError, ValueError, OverflowError):
                return 60
        if date.tzinfo is None:
            date = date.replace(tzinfo=timezone.utc)
        delay = date.timestamp()-now
    import math
    return max(1,delay) if math.isfinite(delay) else 60


def _core_host(host):
    return host == 'core.ac.uk' or host.endswith('.core.ac.uk')


def _original_pdf(url, explicit=False):
    try:
        url = public_url(url)
        p = urlsplit(url)
        if _core_host(p.hostname) or p.query:
            return None  # avoid caching signed URLs and bypassing CORE's API
        if explicit or p.path.lower().endswith('.pdf') or (
                p.hostname == 'hal.science' and p.path.endswith('/document')):
            return url
    except (TypeError, ValueError, AttributeError):
        pass
    return None


def parse_outputs(payload, meta):
    """Return verified *record identities*, not verified PDF claims.

    Search outputs directly: one request exposes repository alternatives, whereas
    search works followed by N output requests multiplies latency and quota use.
    CORE copies are marked fallback_only; use only after original sources fail.
    """
    rows = payload.get('results') if isinstance(payload, dict) else None
    if not isinstance(rows, list):
        raise ValueError('core_invalid_response')
    expected = doi_normalize(meta['doi'])
    originals, backups, seen = [], [], set()
    matched = 0
    rejected = dict(invalid_record=0,disabled_record=0,doi_missing=0,doi_mismatch=0,
                    title_missing=0,title_mismatch=0)
    for row in rows[:5]:
        if not isinstance(row, dict):
            rejected['invalid_record'] += 1
            continue
        if row.get('disabled') or row.get('deleted'):
            rejected['disabled_record'] += 1
            continue
        if not isinstance(row.get('doi'),str) or not row['doi'].strip():
            rejected['doi_missing'] += 1
            continue
        try:
            if doi_normalize(row['doi']) != expected:
                rejected['doi_mismatch'] += 1
                continue
        except ValueError:
            rejected['doi_mismatch'] += 1
            continue
        if not isinstance(row.get('title'),str) or not row['title'].strip():
            rejected['title_missing'] += 1
            continue
        if norm(row['title']) != norm(meta['title']):
            rejected['title_mismatch'] += 1
            continue
        matched += 1
        direct = row.get('downloadUrl') or row.get('download_url')
        sources = row.get('sourceFulltextUrls') or row.get('source_fulltext_urls') or []
        if not isinstance(sources, list): sources = []
        dependencies=[]
        for url, explicit in [(direct,True)] + [(u,False) for u in sources[:20]]:
            url = _original_pdf(url,explicit)
            if url: dependencies.append(url)
            if url and url not in seen:
                seen.add(url)
                originals.append(dict(source='core',url=url,version='unknown',fallback_only=False))
        identifier = str(row.get('id',''))
        # Do not invent downloads for metadata-only outputs. An API-supplied CORE
        # download URL is evidence of a stored copy; the identifier comes from JSON.
        if isinstance(direct,str) and re.fullmatch(r'[0-9]+',identifier):
            try:
                stored = urlsplit(public_url(direct))
                if _core_host(stored.hostname) and re.fullmatch(r'/download/(?:pdf/)?'+identifier+r'\.pdf',stored.path):
                    url = API+'/v3/outputs/'+identifier+'/download'
                    if url not in seen:
                        seen.add(url)
                        backups.append(dict(source='core',url=url,version='unknown',fallback_only=True,
                                            fallback_after=sorted(set(dependencies))))
            except (ValueError,TypeError):
                pass
    return (originals+backups)[:12], {'matched_records':matched,'original_candidates':len(originals),
                                    'api_fallbacks':len(backups),'returned_records':len(rows),**rejected}


def search_candidates(fetch, meta, key, deadline):
    """fetch uses the app's bounded transport and returns (bytes, final_url)."""
    if not key:
        return [], [dict(source='core',status='not_configured')]
    doi = doi_normalize(meta['doi'])
    quoted = doi.replace('\\', '\\\\').replace('"', '\\"')
    url = API+'/v3/search/outputs/?'+urlencode({'q':'doi:"'+quoted+'"','limit':5})
    events = []
    result = fetch('core',url,api_headers(url,key),min(deadline,time.monotonic()+8),events)
    if not result:
        return [], events
    reason = 'invalid_json'
    try:
        payload = json.loads(result[0])
        reason = 'invalid_schema'
        found, stats = parse_outputs(payload,meta)
        if stats['returned_records'] and not stats['matched_records']:
            events.append(dict(source='core',status='invalid_metadata_or_identity',
                               reason_code='identity_mismatch',**stats))
            return [], events
        events.append(dict(source='core',status='candidates',count=len(found),**stats))
        return found, events
    except (ValueError,TypeError,KeyError):
        events.append(dict(source='core',status='invalid_metadata_or_identity',reason_code=reason))
        return [], events
