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


def license_assessment(meta):
    """Explain the decision without equating missing evidence to prohibition."""
    proof = license_evidence(meta)
    if proof:
        return dict(status='license_metadata_allowed', reason='effective_vor_license', proof=proof)
    if meta.get('metadata_source') != 'Crossref' or not meta.get('doi'):
        return dict(status='license_metadata_invalid', reason='metadata_identity_or_source')
    entries = meta.get('licenses', [])
    if not isinstance(entries, list) or any(not isinstance(x, dict) for x in entries):
        return dict(status='license_metadata_invalid', reason='license_records_invalid')
    if not entries:
        return dict(status='license_metadata_missing', reason='crossref_has_no_license_records')
    current = [x for x in entries if x.get('content-version') == 'vor']
    if not current:
        return dict(status='license_other_version', reason='no_explicit_vor_license')
    findings = []
    for entry in current:
        try:
            p = urlsplit(entry.get('URL', ''))
        except (ValueError, TypeError):
            findings.append(('license_metadata_invalid', 'license_url_invalid')); continue
        if (p.scheme not in ('http', 'https') or p.netloc != 'creativecommons.org'
                or p.query or p.fragment):
            findings.append(('license_terms_review', 'publisher_or_unrecognized_terms')); continue
        if re.fullmatch(r'/licenses/(?:by-nc(?:-sa|-nd)?|by-nd)/(?:1\.0|2\.0|2\.5|3\.0|4\.0)/?', p.path):
            findings.append(('license_conditional', 'cc_' + p.path.split('/')[2].replace('-', '_'))); continue
        if not re.fullmatch(r'/(?:licenses/by(?:-sa)?/(?:1\.0|2\.0|2\.5|3\.0|4\.0)|publicdomain/zero/1\.0)/?', p.path):
            findings.append(('license_terms_review', 'unrecognized_cc_terms')); continue
        try:
            parts = entry['start']['date-parts'][0]
            if len(parts) != 3: raise ValueError()
            start = datetime(*parts, tzinfo=timezone.utc)
        except (KeyError, TypeError, ValueError, IndexError):
            findings.append(('license_date_missing', 'effective_date_incomplete')); continue
        if start > datetime.now(timezone.utc):
            findings.append(('license_not_effective', 'license_starts_in_future'))
    # Prefer specific explanations over an unrelated generic publisher terms link.
    priority = ['license_not_effective', 'license_date_missing', 'license_conditional',
                'license_terms_review', 'license_metadata_invalid']
    status, reason = min(findings or [('license_metadata_invalid','unclassified_license_record')],
                         key=lambda pair: priority.index(pair[0]))
    return dict(status=status, reason=reason)
