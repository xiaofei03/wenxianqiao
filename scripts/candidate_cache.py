"""Public candidate reuse shared by metadata and full-text discovery.

Never store credentials, signed/query URLs, PDF bytes or permission conclusions.
The caller must have parsed the response and verified its DOI before publishing.
"""
import re
from urllib.parse import urlsplit


def cache_key(source, meta, keyed=False):
    from paper_core import norm
    version = 'candidates-v4' if source == 'openalex' else 'candidates-v3'
    return ':'.join((version, source, 'keyed' if keyed else 'public',
                     meta['doi'], norm(meta['title'])))


def publish(state, key, doi, candidates):
    if state is None:
        return
    try:
        safe = [c for c in candidates if c.get('pmcid') or (
            urlsplit(c['url']).scheme in ('http', 'https') and
            urlsplit(c['url']).hostname and not urlsplit(c['url']).query and
            not urlsplit(c['url']).username and not urlsplit(c['url']).password)]
    except (KeyError, TypeError, ValueError):
        return
    # Do not publish an incomplete list as a negative or lose signed alternatives.
    if len(safe) == len(candidates) and len(safe) <= 64:
        public = [{k:v for k,v in c.items() if k in ('source','url','version','pmcid')} for c in safe]
        state.put(key, dict(doi=doi, candidates=public), 86400 if safe else 900)


def openalex_candidates(record):
    from pmc_cloud import pmcid_from_url
    found = []
    locations = record.get('locations')
    if not isinstance(locations,list):
        raise ValueError('invalid_locations')
    for loc in locations:
        if loc is not None and not isinstance(loc,dict):
            raise ValueError('invalid_location')
        if not loc or loc.get('is_oa') is not True:
            continue
        url = loc.get('pdf_url')
        pmcid = pmcid_from_url(loc.get('landing_page_url')) or pmcid_from_url(url)
        if pmcid:
            found.append(dict(source='pmc_cloud', pmcid=pmcid, version='unknown'))
        elif url:
            found.append(dict(source='openalex', url=url, version=loc.get('version', 'unknown')))
    work = re.fullmatch(r'https://openalex\.org/(W\d+)', record.get('id') or '')
    if (work and (record.get('open_access') or {}).get('is_oa') is True
            and (record.get('has_content') or {}).get('pdf') is True):
        url = 'https://content.openalex.org/works/' + work[1] + '.pdf'
        if (record.get('content_urls') or {}).get('pdf') == url:
            found.append(dict(source='openalex_content', url=url, version='unknown'))
    return found
