"""Redistribution license evidence, not an acquisition service."""
from datetime import datetime, timezone
import re
from urllib.parse import urlsplit
import json, os, urllib.parse, urllib.request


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


def supplemental_license(meta, timeout=8):
    """Use independent OA metadata as a second check when Crossref is silent.

    This is deliberately conservative: only an explicit CC-BY/CC-BY-SA/CC0
    license from OpenAlex/Unpaywall, attached to a published/open version, is
    converted into upload evidence. An OA location alone is not permission.
    """
    doi = meta.get('doi')
    if not doi:
        return None
    sources = [('openalex', 'https://api.openalex.org/works/https://doi.org/' + urllib.parse.quote(doi, safe=''))]
    email = os.environ.get('SCANSCI_EMAIL', '')
    if email:
        sources.append(('unpaywall', 'https://api.unpaywall.org/v2/' + urllib.parse.quote(doi, safe='') + '?' + urllib.parse.urlencode({'email': email})))
    for provider, url in sources:
        try:
            request = urllib.request.Request(url, headers={'User-Agent':'AbleSciHelper/0.1 personal research'})
            if provider == 'openalex' and os.environ.get('OPENALEX_API_KEY'):
                request.add_header('Authorization', 'Bearer ' + os.environ['OPENALEX_API_KEY'])
            with urllib.request.urlopen(request, timeout=timeout) as response:
                record = json.loads(response.read(4 * 1024 * 1024))
            if provider == 'openalex':
                if str(record.get('doi','')).rstrip('/').lower() != ('https://doi.org/' + doi).lower():
                    continue
                candidates = [record.get('primary_location')] + list(record.get('locations') or [])
                for location in candidates:
                    license_url = (location or {}).get('license')
                    version = (location or {}).get('version')
                    if license_url in ('cc-by','cc-by-sa','cc0') and version in ('publishedVersion','acceptedVersion'):
                        path = {'cc-by':'licenses/by/4.0/','cc-by-sa':'licenses/by-sa/4.0/','cc0':'../publicdomain/zero/1.0/'}[license_url]
                        return dict(provider='OpenAlex', doi=doi, license_url='https://creativecommons.org/' + path,
                                    content_version='vor' if version == 'publishedVersion' else 'am',
                                    source_version=version)
            else:
                if str(record.get('doi','')).lower() != doi.lower():
                    continue
                best = record.get('best_oa_location') or {}
                license_url = best.get('license')
                version = best.get('version')
                if license_url in ('cc-by','cc-by-sa','cc0') and version in ('publishedVersion','acceptedVersion'):
                    path = {'cc-by':'licenses/by/4.0/','cc-by-sa':'licenses/by-sa/4.0/','cc0':'../publicdomain/zero/1.0/'}[license_url]
                    return dict(provider='Unpaywall', doi=doi, license_url='https://creativecommons.org/' + path,
                                content_version='vor' if version == 'publishedVersion' else 'am', source_version=version)
        except Exception:
            continue
    return None
