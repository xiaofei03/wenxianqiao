"""Bounded read-only title discovery, using existing metadata providers.

No AbleSci session, payment, automatic selection, or PDF retrieval. Shares the
download engine's host quotas, Retry-After handling and credential scoping.
"""
import concurrent.futures as futures
import html
import json
import re
import time
import unicodedata
from urllib.parse import urlencode
from free_sources import FreeSources
from paper_core import doi_normalize, norm

def query_text(value):
    if not isinstance(value, str) or not 3 <= len(value.strip()) <= 300 or any(ord(c) < 32 and c not in '\t\n\r' for c in value):
        raise ValueError('invalid_title_query')
    return ' '.join(value.split())

def clean(value, limit=600):
    return ' '.join(re.sub(r'<[^>]*>', '', html.unescape(str(value or ''))).split())[:limit]

def candidate(doi, title, authors, year, journal, source, kind):
    try:
        doi = doi_normalize(str(doi or ''))
    except ValueError:
        return None
    title = clean(title)
    if not title or len(doi) > 512:
        return None
    return dict(doi=doi, title=title, authors=clean(authors,240), year=clean(year,20),
                journal=clean(journal,160), source=source, kind=clean(kind,60))

def records(source, data):
    result = []
    if source == 'crossref':
        for item in data.get('message', {}).get('items', [])[:10]:
            parts = (item.get('published') or {}).get('date-parts', [[]])
            result.append(candidate(item.get('DOI'), next(iter(item.get('title') or []), ''),
                '; '.join(' '.join(filter(None,[a.get('given'),a.get('family')])) for a in (item.get('author') or [])[:3]),
                parts[0][0] if parts and parts[0] else '', next(iter(item.get('container-title') or []), ''),
                'Crossref', item.get('type')))
    elif source == 'datacite':
        for entry in data.get('data', [])[:10]:
            item = entry.get('attributes') or {}
            result.append(candidate(item.get('doi'), next(iter(item.get('titles') or [{}]), {}).get('title'),
                '; '.join(a.get('name','') for a in (item.get('creators') or [])[:3]), item.get('publicationYear'),
                (item.get('container') or {}).get('title') or item.get('publisher'), 'DataCite',
                (item.get('types') or {}).get('resourceTypeGeneral')))
    else:
        for item in data.get('results', [])[:10]:
            result.append(candidate(item.get('doi'), item.get('display_name'),
                '; '.join((a.get('author') or {}).get('display_name','') for a in (item.get('authorships') or [])[:3]),
                item.get('publication_year'), ((item.get('primary_location') or {}).get('source') or {}).get('display_name'),
                'OpenAlex', item.get('type')))
    return [item for item in result if item]

def ranked(query, items):
    def tokens(text):
        return set(re.findall(r'\w+',unicodedata.normalize('NFKD',text).lower()))
    terms = tokens(query)
    def score(item):
        title = norm(item['title'])
        words = tokens(item['title'])
        return (title == norm(query), len(terms & words)/max(1,len(terms | words)))
    unique = {}
    for item in items:
        old = unique.get(item['doi'])
        if old is None or score(item) > score(old):
            unique[item['doi']] = item
    return sorted(unique.values(), key=lambda item: (score(item), item['doi']), reverse=True)[:15]

def search(root, query, fetch=None, seconds=8):
    query = query_text(query)
    started = time.monotonic(); deadline = started + seconds
    client = FreeSources(root)
    fetch = fetch or client.fetch
    # Quoted DataCite phrase, never interpret the user's input as Lucene syntax.
    phrase = query.replace('\\', '\\\\').replace('"', '\\"')
    calls = [
        ('crossref', 'https://api.crossref.org/works?' + urlencode({'query.title':query,'rows':10,
            'select':'DOI,title,author,published,container-title,type'}), {}),
        ('datacite', 'https://api.datacite.org/dois?' + urlencode({'query':'titles.title:"'+phrase+'"','page[size]':10}), {}),
        ('openalex', 'https://api.openalex.org/works?' + urlencode({'search':query,'per-page':10,
            'select':'doi,display_name,publication_year,authorships,primary_location,type'}),
            {'Authorization':'Bearer '+client.config['openalex_api_key']} if client.config.get('openalex_api_key') else {})]
    def run(call):
        source, url, headers = call
        events = []
        try:
            reply = fetch(source, url, headers, deadline, events)
            if not reply:
                return [], dict(source=source, status=events[-1].get('status','unavailable') if events else 'unavailable')
            found = records(source, json.loads(reply[0]))
            return found, dict(source=source, status='ok', count=len(found))
        except Exception:
            return [], dict(source=source, status='invalid_response')
    pool = futures.ThreadPoolExecutor(max_workers=3)
    pending = {pool.submit(run, call):call[0] for call in calls}
    items, statuses = [], []
    try:
        done, waiting = futures.wait(pending, timeout=max(0,deadline-time.monotonic()))
        for future in done:
            found, status = future.result(); items.extend(found); statuses.append(status)
        for future in waiting:
            future.cancel(); statuses.append(dict(source=pending[future],status='timeout'))
    finally:
        pool.shutdown(wait=False, cancel_futures=True)
    return dict(results=ranked(query,items), providers=sorted(statuses,key=lambda x:x['source']),
                seconds=round(time.monotonic()-started,2))

def cli(args):
    from lookup_protocol import publish
    try:
        result = search(args[0], args[1])
    except Exception:
        result = dict(error='title_search_failed')
    publish(result)
    print(json.dumps(result), flush=True)
    return int('error' in result)
