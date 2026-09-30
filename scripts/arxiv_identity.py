"""Strict repository identifiers, not fuzzy DOI/title substitution."""
import re
from urllib.parse import urlsplit

ID = r'(?:\d{4}\.\d{4,5}|[a-z][a-z.\-]+/\d{7})(?:v[1-9]\d*)?'

def normalize(value):
    value = str(value or '').strip().lower()
    return value if re.fullmatch(ID, value) else None

def from_doi(doi):
    prefix = '10.48550/arxiv.'
    return normalize(doi[len(prefix):]) if doi.lower().startswith(prefix) else None

def matches(expected, actual):
    expected, actual = normalize(expected), normalize(actual)
    if not expected or not actual:
        return False
    return expected == actual if re.search(r'v\d+$', expected) else expected == re.sub(r'v\d+$', '', actual)

def page_matches(doi, values, final):
    wanted = from_doi(doi)
    url = urlsplit(final)
    path_id = normalize(url.path.removeprefix('/abs/')) if url.path.startswith('/abs/') else None
    return bool(wanted and url.scheme == 'https' and url.netloc in ('arxiv.org', 'www.arxiv.org', 'export.arxiv.org')
                and not url.query and matches(wanted, path_id)
                and matches(wanted, values.get('citation_arxiv_id')))

def opening_ids(text):
    return set(m.group(1).lower() for m in re.finditer(r'\barxiv\s*:\s*(' + ID + r')(?![\w./])', text, re.I))
