"""Read-only metadata and PDF validation; no Zotero or requester code."""
import hashlib,json,re,unicodedata,urllib.parse,urllib.request
import os,time,uuid
from pathlib import Path
from pypdf import PdfReader
MAX_BYTES=60*1024*1024

def norm(text):
    return re.sub(r'[^\w]', '', unicodedata.normalize('NFKD', text).lower())

def doi_normalize(value):
    value = re.sub(r'^https?://(?:dx\.)?doi\.org/', '', value.strip(), flags=re.I)
    if not re.fullmatch(r'10\.\d{4,9}/\S+', value, re.I):
        raise ValueError('Invalid DOI')
    return value.lower()

def http(url, body=None, headers=None, timeout=30):
    req = urllib.request.Request(url, data=body, headers={
        'User-Agent': 'ResearchPDFPipeline/0.1 (personal research)', **(headers or {})})
    with urllib.request.urlopen(req, timeout=timeout) as res:
        data = res.read(MAX_BYTES + 1)
        if len(data) > MAX_BYTES:
            raise ValueError('response exceeds 60 MB limit')
        return data, res.geturl(), res.status

def remote_json(url):
    return json.loads(http(url, timeout=8)[0])

def crossref(doi):
    m = remote_json('https://api.crossref.org/works/' + urllib.parse.quote(doi, safe=''))['message']
    if doi_normalize(m['DOI']) != doi:
        raise ValueError('Crossref DOI mismatch')
    return dict(doi=doi, title=m['title'][0],
                authors=[a.get('family', '') for a in m.get('author', [])],
                creators=[dict(creatorType='author', firstName=a.get('given', ''), lastName=a.get('family', ''))
                          for a in m.get('author', []) if a.get('family')],
                journal=(m.get('container-title') or [''])[0], publisher=m.get('publisher', ''),
                year=str((m.get('published', {}).get('date-parts') or [['']])[0][0]),
                url=m.get('resource', {}).get('primary', {}).get('URL') or m['URL'],
                page_range=m.get('page', ''), metadata_source='Crossref',
                links=m.get('link', []), licenses=m.get('license', []))

def cached_crossref(root, doi, ttl=86400):
    """Reuse only DOI-matching recent metadata; failed queries are never cached."""
    folder=Path(root)/'metadata-cache'
    path=folder/(hashlib.sha256(doi.encode()).hexdigest()+'.json')
    try:
        entry=json.loads(path.read_text(encoding='utf-8'))
        meta=entry['metadata']; age=time.time()-entry['at']
        if (0 <= age <= ttl and meta['doi']==doi and meta['metadata_source']=='Crossref'
                and isinstance(meta.get('title'),str) and isinstance(meta.get('licenses'),list)):
            return meta, True
    except (OSError, ValueError, KeyError, TypeError):
        pass
    meta=crossref(doi)
    # Process-safe atomic publication; metadata contains no API keys or sessions.
    folder.mkdir(parents=True,exist_ok=True,mode=0o700)
    temp=folder/(path.name+'.'+uuid.uuid4().hex+'.tmp')
    with temp.open('x',encoding='utf-8') as stream:
        json.dump(dict(at=time.time(),metadata=meta),stream)
    os.replace(temp,path)
    return meta, False

def validate_pdf(path, meta):
    result = dict(status='rejected', path=str(path))
    if not path.is_file() or path.stat().st_size < 1000:
        return {**result, 'reason': 'missing_or_too_small'}
    with path.open('rb') as f:
        if f.read(5) != b'%PDF-':
            return {**result, 'reason': 'not_pdf'}
    try:
        reader = PdfReader(str(path))
        if reader.is_encrypted:
            return {**result, 'reason': 'encrypted'}
        texts = [p.extract_text() or '' for p in reader.pages]
    except Exception as e:
        return {**result, 'reason': 'unreadable_' + type(e).__name__}
    result.update(pages=len(texts), sha256=hashlib.sha256(path.read_bytes()).hexdigest())
    if len(texts) < 2 or sum(len(t.strip()) for t in texts) < 1000:
        return {**result, 'reason': 'short_or_scan_needs_review'}
    # Match the opening, never a DOI found only in the references.
    front = norm(texts[0] + texts[1][:1500])
    title_ok = norm(meta['title']) in front
    doi_tokens={d.rstrip('.,;:)]}').lower() for d in re.findall(r'10\.\d{4,9}/[^\s<>"\u201c\u201d]+',texts[0]+'\n'+texts[1][:1500],re.I)}
    doi_ok = meta['doi'].lower() in doi_tokens
    doi_method = 'opening_text' if doi_ok else None
    if not doi_ok:
        # Typeset PDFs can insert spaces inside visible DOI glyphs. The actual
        # front-page URI is exact machine-readable evidence, not fuzzy matching.
        for page in reader.pages[:2]:
            for ref in page.get('/Annots', []):
                annotation = ref.get_object()
                action = annotation.get('/A')
                if action is None:
                    continue
                action = action.get_object()
                uri = action.get('/URI')
                if action.get('/S') != '/URI' or not isinstance(uri, str):
                    continue
                try:
                    u = urllib.parse.urlsplit(uri)
                    matched = (u.scheme in ('http', 'https') and u.netloc in ('doi.org', 'dx.doi.org')
                               and not u.query and not u.fragment and
                               doi_normalize(urllib.parse.unquote(u.path.lstrip('/'))) == meta['doi'].lower())
                except ValueError:
                    matched = False
                if matched:
                    doi_ok, doi_method = True, 'opening_uri_annotation'
    author_ok = bool(meta['authors']) and norm(meta['authors'][0]) in front
    result.update(title_match=title_ok, doi_match=doi_ok, doi_match_method=doi_method, first_author_match=author_ok)
    opening_dois={d.rstrip('.,;:)]}').lower() for d in re.findall(r'10\.\d{4,9}/[^\s<>"\u201c\u201d]+',texts[0],re.I)}
    if opening_dois and not doi_ok:
        return {**result,'status':'needs_review','reason':'opening_doi_conflicts',
                'opening_dois':sorted(opening_dois)}
    page_range = re.fullmatch(r'(\d+)\s*[-–]\s*(\d+)', meta.get('page_range', ''))
    if page_range and len(texts) < int(page_range[2]) - int(page_range[1]) + 1:
        review=meta.get('reviewed_author_version',{})
        # This is a hash-bound, explicit review outcome, never an automatic
        # inference that a short file must be a complete author manuscript.
        if (review.get('user_approved') is True and review.get('sha256')==result['sha256']
                and review.get('pages')==len(texts) and review.get('review_notes')
                and review.get('pagination_checked') is True
                and review.get('ending_checked') is True
                and title_ok and author_ok
                and all(norm(a) in front for a in meta['authors'])):
            return {**result,'status':'probably_correct','version':'author_manuscript',
                    'warning':'User-approved, hash-bound reviewed author version; not publisher typeset version',
                    'version_review':review}
        return {**result, 'reason': 'fewer_pages_than_published_range'}
    if title_ok and author_ok:
        return {**result, 'status': 'verified' if doi_ok else 'probably_correct',
                'warning': 'automated identity/readability check; not a page-by-page completeness certification'}
    return {**result, 'status': 'needs_review', 'reason': 'opening_identity_not_confirmed'}
