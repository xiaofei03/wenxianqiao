"""Redistribution license evidence, not an acquisition service."""
from datetime import datetime, timezone
import re
from urllib.parse import urlsplit


def file_license_evidence(reader, proof):
    """Read actual PDF text and URI annotations; never open or execute a link."""
    expected = urlsplit(proof['license_url']).path.rstrip('/')
    pages = sorted({0, min(1, len(reader.pages)-1), max(0, len(reader.pages)-2), len(reader.pages)-1})
    for index in pages:
        page = reader.pages[index]
        text = re.sub(r'\s+', '', page.extract_text() or '').lower()
        if 'creativecommons.org' + expected in text:
            return {'method': 'pdf_text', 'page': index+1, 'license_url': proof['license_url']}
        parts = expected.strip('/').split('/')
        if (len(parts) == 3 and parts[0] == 'licenses' and parts[1] in ('by','by-sa')
                and '©' in text and 'authors' in text and 'publishedbyelsevier' in text):
            marker = 'cc_' + parts[1].replace('-', '_') + '_' + parts[2]
            if re.search(r'(?<![a-z0-9_])'+re.escape(marker)+r'(?![a-z0-9_])', text):
                return {'method': 'pdf_license_identifier', 'page': index+1, 'license_url': proof['license_url']}
        for ref in page.get('/Annots', []):
            obj = ref.get_object()
            action = obj.get('/A')
            if action is None:
                continue
            action = action.get_object()
            if action.get('/S') != '/URI':
                continue
            uri = action.get('/URI')
            if not isinstance(uri, str):
                continue
            try:
                parsed = urlsplit(uri)
            except ValueError:
                continue
            if (parsed.scheme in ('https', 'http') and parsed.netloc == 'creativecommons.org'
                    and not parsed.query and not parsed.fragment and parsed.path.rstrip('/') == expected):
                return {'method': 'pdf_uri_annotation', 'page': index+1, 'license_url': uri}
    return None

def license_evidence(meta):
    if meta.get('metadata_source') != 'Crossref': return None
    entries=meta.get('licenses', [])
    if not isinstance(entries,list) or not meta.get('doi'): return None
    for entry in entries:
        if not isinstance(entry,dict) or entry.get('content-version') != 'vor': continue
        url = entry.get('URL','')
        if not isinstance(url,str): continue
        try: p = urlsplit(url)
        except ValueError: continue
        if (p.scheme not in ('http','https') or p.netloc != 'creativecommons.org' or p.query or p.fragment): continue
        if not re.fullmatch(r'/(?:licenses/by(?:-sa)?/(?:1\.0|2\.0|2\.5|3\.0|4\.0)|publicdomain/zero/1\.0)/?',p.path): continue
        try:
            parts = entry['start']['date-parts'][0]
            if len(parts) != 3: continue
            start = datetime(*parts, tzinfo=timezone.utc)
            if start > datetime.now(timezone.utc): continue
        except (KeyError, TypeError, ValueError, IndexError): continue
        return dict(provider='Crossref', doi=meta['doi'], license_url=url,
                    content_version='vor', effective_date=start.date().isoformat())
    return None
