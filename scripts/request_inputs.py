"""Bounded personal input admission; never posts, imports, or guesses a DOI.

URL inputs are deliberately narrow. A publisher page must contain a DOI in its
path; SSRN has a fixed identifier contract. Public PDF links need independent
DOI metadata and the same PDF identity checks used by the download queue.
"""
from concurrent.futures import ThreadPoolExecutor
import hashlib
from io import BytesIO
from pathlib import Path
import re
import time
from urllib.parse import parse_qs, unquote, urlsplit

from pypdf import PdfReader
from free_sources import public_url, download_bytes
from paper_core import cached_crossref, doi_normalize, opening_doi_tokens, validate_pdf
from personal_download import DownloadError

MAX_INPUTS = 30


def classify(value):
    if not isinstance(value, str) or not value or len(value) > 2048:
        raise DownloadError('invalid_doi')
    if not value.lower().startswith(('http://', 'https://')):
        try:
            return dict(kind='doi', doi=doi_normalize(value))
        except ValueError:
            pass
    try:
        parsed = urlsplit(public_url(value))
        if parsed.port not in (None, 443, 80):
            raise ValueError()
        path = unquote(parsed.path)
        host = parsed.hostname.lower()
        if host in ('www.ablesci.com', 'ablesci.com') and path == '/assist/detail':
            match = re.fullmatch(r'id=([A-Za-z0-9]{4,20})', parsed.query)
            if parsed.scheme != 'https' or parsed.port not in (None,443) or not match:
                raise DownloadError('input_url_unsupported')
            return dict(kind='original', request_id=match[1])
        if host in ('doi.org', 'dx.doi.org'):
            return dict(kind='doi', doi=doi_normalize(path.lstrip('/')))
        if host in ('ssrn.com', 'www.ssrn.com', 'papers.ssrn.com'):
            ids = parse_qs(parsed.query).get('abstract_id', [])
            match = re.fullmatch(r'/abstract=(\d{4,10})/?', path)
            if match:
                ids.append(match[1])
            if len(ids) == 1 and re.fullmatch(r'\d{4,10}', ids[0]):
                return dict(kind='doi', doi='10.2139/ssrn.'+ids[0])
            raise DownloadError('input_url_unsupported')
        match = re.search(r'/(10\.\d{4,9}/[^\s]+)$', path, re.I)
        if match and not path.lower().endswith('.pdf'):
            return dict(kind='doi', doi=doi_normalize(match[1]))
        if parsed.scheme == 'https' and path.lower().endswith('.pdf'):
            return dict(kind='pdf', url=value)
    except DownloadError:
        raise
    except (ValueError, TypeError, AttributeError):
        pass
    raise DownloadError('input_url_unsupported' if '://' in value else 'invalid_doi')


def entries(value):
    raw = (value if isinstance(value, list) else re.split(r'[\s,;，；]+', value.strip())
           if isinstance(value, str) else [])
    if not raw or len(raw) > 100:
        raise DownloadError('batch_input_invalid')
    result, rejected, seen = [], [], set()
    for number, token in enumerate(raw, 1):
        try:
            entry = classify(token)
            key = entry.get('doi') or entry.get('request_id') or entry['url']
            if key not in seen:
                result.append(dict(entry, number=number))
                seen.add(key)
        except DownloadError as error:
            rejected.append(dict(number=number, reason=str(error)))
    if len(result) + len(rejected) > MAX_INPUTS:
        raise DownloadError('batch_input_invalid')
    return result, rejected


def identify_pdf(url, root, stop=None):
    root = Path(root)
    if root.is_symlink():
        raise DownloadError('download_filesystem_error')
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    if stop is not None and stop.is_set():
        raise DownloadError('download_cancelled')
    try:
        data, _ = download_bytes(url, {}, time.monotonic()+20, 60*1024*1024,
                                 timeout=12, expect_pdf=True)
        if not data.startswith(b'%PDF-'):
            raise ValueError()
        reader = PdfReader(BytesIO(data))
        if reader.is_encrypted or not reader.pages:
            raise ValueError()
        front = (reader.pages[0].extract_text() or '')
        if len(reader.pages) > 1:
            front += '\n'+(reader.pages[1].extract_text() or '')[:1500]
        identifiers = opening_doi_tokens(front)
        if len(identifiers) != 1:
            raise DownloadError('input_pdf_identity_required')
        doi = identifiers.pop()
        meta, _ = cached_crossref(root, doi)
        path = root/(hashlib.sha256(data).hexdigest()+'.pdf')
        if path.is_symlink():
            raise ValueError()
        if not path.exists():
            with path.open('xb') as stream:
                stream.write(data)
        validation = validate_pdf(path, meta)
        if validation['status'] not in ('verified', 'probably_correct'):
            raise DownloadError('input_pdf_identity_failed')
        if stop is not None and stop.is_set():
            raise DownloadError('download_cancelled')
        return dict(doi=doi, pdf=str(path.resolve()), metadata=meta)
    except DownloadError:
        raise
    except Exception:
        # No response body, tokenized URL, or raw server error enters UI/logs.
        raise DownloadError('input_pdf_unavailable') from None


def prepare_inputs(value, root, stop=None, resolver=identify_pdf, resolve_original=None):
    if stop is not None and stop.is_set():
        raise DownloadError('download_cancelled')
    accepted, rejected = entries(value)
    sources, rows, originals, ambiguous = {}, {}, {}, set()
    pdfs = [entry for entry in accepted if entry['kind'] == 'pdf']
    with ThreadPoolExecutor(max_workers=2, thread_name_prefix='input-pdf') as pool:
        jobs = {entry['number']: pool.submit(resolver, entry['url'], root, stop) for entry in pdfs}
        for entry in accepted:
            if stop is not None and stop.is_set():
                raise DownloadError('download_cancelled')
            try:
                if entry['kind'] == 'pdf':
                    source = jobs[entry['number']].result()
                    doi = doi_normalize(source['doi'])
                    sources[doi] = source
                elif entry['kind']=='original':
                    if resolve_original is None:
                        raise DownloadError('request_login_required')
                    ident=entry['request_id']
                    doi=doi_normalize(resolve_original(ident))
                    if doi in originals and originals[doi]!=ident:
                        ambiguous.add(doi)
                    originals[doi]=ident
                else:
                    doi = entry['doi']
                rows.setdefault(doi,[]).append(entry['number'])
            except Exception as error:
                reason = 'request_status_unconfirmed' if entry['kind']=='original' else 'input_pdf_unavailable'
                if isinstance(error,DownloadError):
                    reason=str(error)
                if entry['kind']=='original' and reason in ('browser_verification_required','login_required','request_login_required'):
                    raise DownloadError(reason) from None
                rejected.append(dict(number=entry['number'], reason=reason))
    if stop is not None and stop.is_set():
        raise DownloadError('download_cancelled')
    for doi in ambiguous:
        rejected.extend(dict(number=n,reason='request_duplicate_review') for n in rows.pop(doi))
        originals.pop(doi)
        sources.pop(doi,None)
    return dict(dois=list(rows), rejected_inputs=sorted(rejected, key=lambda r:r['number']),
                input_pdfs=sources, original_posts=originals)
