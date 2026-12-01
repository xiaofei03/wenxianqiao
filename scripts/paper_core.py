"""Read-only metadata and PDF validation; no Zotero or requester code."""
import hashlib,json,re,unicodedata,urllib.parse,urllib.request
from io import BytesIO
from html.parser import HTMLParser
from html import unescape
import os,time,uuid
from pathlib import Path
from pypdf import PdfReader
MAX_BYTES=60*1024*1024

def plain_title(value):
    """Crossref titles may contain inline JATS/HTML, never show/post its markup."""
    if not isinstance(value, str):
        raise ValueError('Invalid title')
    # Crossref/cached titles can encode the markup itself, sometimes twice.
    # Decode a bounded number of layers before parsing the inline elements.
    for _ in range(4):
        decoded = unescape(value)
        if decoded == value:
            break
        value = decoded
    class Title(HTMLParser):
        def __init__(self):
            super().__init__(convert_charrefs=True)
            self.parts = []
        def handle_data(self, text):
            self.parts.append(text)
    parser = Title()
    parser.feed(value)
    parser.close()
    return re.sub(r'\s+', ' ', ''.join(parser.parts)).strip()

def clean_metadata(meta):
    """Also normalize old cache reads without altering their identity/provenance."""
    return dict(meta, title=plain_title(meta['title']))

def citation_locators(meta):
    """Do not infer article identifiers from digit count or DOI suffixes."""
    pages = str(meta.get('page_range') or '').strip()
    number = str(meta.get('article_number') or '').strip()
    if '\n' in number or '\r' in number or len(number) > 160:
        raise ValueError('invalid article number')
    if number and pages == number:
        pages = ''
    return pages, number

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
    from lookup_state import configured_state, retry_delay
    shared = configured_state() if body is None else None
    host = urllib.parse.urlsplit(url).hostname
    lease = None
    if shared:
        end=time.monotonic()+min(1,timeout)
        lease,reason=shared.admit(host,timeout+5)
        while reason=='shared_host_busy' and time.monotonic()<end:
            time.sleep(.05)
            lease,reason=shared.admit(host,timeout+5)
        if reason:
            raise TimeoutError(reason)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as res:
            data = res.read(MAX_BYTES + 1)
            if len(data) > MAX_BYTES:
                raise ValueError('response exceeds 60 MB limit')
            if shared:
                shared.observe_host(host,'received')
            return data, res.geturl(), res.status
    except Exception as error:
        if shared:
            code = getattr(error,'code',None)
            outcome = {400:'bad_request',404:'not_found',429:'rate_limited'}.get(code)
            if code and code >= 500: outcome = 'server_error'
            if isinstance(error,TimeoutError) or isinstance(getattr(error,'reason',None),TimeoutError):
                outcome = 'timeout'
            if outcome:
                shared.observe_host(host,outcome,
                    error.headers.get('Retry-After','') if getattr(error,'headers',None) else '')
        if shared and getattr(error,'code',None) in (401,429,503):
            shared.cooldown(host,retry_delay(error.headers.get('Retry-After','') if error.headers else ''))
        raise
    finally:
        if lease:
            shared.release(lease)

def remote_json(url):
    return json.loads(http(url, timeout=8)[0])

def crossref(doi):
    m = remote_json('https://api.crossref.org/works/' + urllib.parse.quote(doi, safe=''))['message']
    if doi_normalize(m['DOI']) != doi:
        raise ValueError('Crossref DOI mismatch')
    return dict(doi=doi, title=plain_title(m['title'][0]),
                authors=[a.get('family', '') for a in m.get('author', [])],
                creators=[dict(creatorType='author', firstName=a.get('given', ''), lastName=a.get('family', ''))
                          for a in m.get('author', []) if a.get('family')],
                journal=(m.get('container-title') or [''])[0], publisher=m.get('publisher', ''),
                year=str((m.get('published', {}).get('date-parts') or [['']])[0][0]),
                url=m.get('resource', {}).get('primary', {}).get('URL') or m['URL'],
                page_range=m.get('page', ''), volume=m.get('volume',''), issue=m.get('issue',''),
                article_number=m.get('article-number',''), issn=(m.get('ISSN') or [''])[0],
                date='-'.join(str(v).zfill(2) if i else str(v) for i,v in enumerate((m.get('published',{}).get('date-parts') or [[]])[0])),
                metadata_schema=2, metadata_source='Crossref',
                links=m.get('link', []), licenses=m.get('license', []), resource_type=m.get('type', 'unknown'))

class MetadataLookupError(Exception):
    def __init__(self, failures):
        super().__init__('metadata_sources_failed')
        self.failures = failures

def fallback_metadata(doi, first_error, only=None):
    failures = [dict(source='Crossref', error=type(first_error).__name__,
                     http_status=getattr(first_error, 'code', None))]
    quoted = urllib.parse.quote(doi, safe='')
    for source, url in [('DataCite', 'https://api.datacite.org/dois/'+quoted),
                        ('OpenAlex', 'https://api.openalex.org/works/https://doi.org/'+quoted)]:
        if only and source != only:
            continue
        try:
            headers = {}
            if source == 'OpenAlex' and os.environ.get('OPENALEX_API_KEY'):
                headers['Authorization'] = 'Bearer '+os.environ['OPENALEX_API_KEY']
            record = json.loads(http(url, headers=headers, timeout=5)[0])
            if source == 'DataCite':
                m = record['data']['attributes']
                actual = m['doi']; title = m['titles'][0]['title']
                authors = [a.get('familyName') or a.get('name', '') for a in m.get('creators', [])]
                creators = [dict(creatorType='author',firstName=a.get('givenName',''),lastName=a['familyName'])
                            if a.get('familyName') else dict(creatorType='author',name=a.get('name',''))
                            for a in m.get('creators',[]) if a.get('familyName') or a.get('name')]
                kind = m.get('types', {}).get('resourceTypeGeneral', 'unknown')
                landing = m.get('url') or 'https://doi.org/'+doi
                year = str(m.get('publicationYear', ''))
                publisher = m.get('publisher', '')
            else:
                m = record
                actual = re.sub(r'^https?://doi.org/', '', m['doi'], flags=re.I)
                title = m.get('title') or m['display_name']
                authors = [a['author']['display_name'] for a in m.get('authorships', [])]
                creators = [dict(creatorType='author',name=a) for a in authors if a]
                kind = m.get('type', 'unknown'); year = str(m.get('publication_year', ''))
                landing = (m.get('primary_location') or {}).get('landing_page_url') or 'https://doi.org/'+doi
                publisher = ''
            if doi_normalize(actual) != doi or not isinstance(title, str) or not title.strip():
                raise ValueError('metadata_identity_mismatch')
            if source == 'OpenAlex':
                # The exact same work response includes all full-text locations.
                # Reuse it only under this DOI AND title; conflicting metadata
                # cannot suppress a later query for the selected primary title.
                from candidate_cache import cache_key, publish, openalex_candidates
                from lookup_state import configured_state
                try:
                    candidates = openalex_candidates(m)
                except (ValueError,TypeError,AttributeError):
                    candidates = None
                if candidates is not None:
                    publish(configured_state(), cache_key('openalex', dict(doi=doi,title=title)),
                            doi, candidates)
            container = m.get('container') or {} if source == 'DataCite' else {}
            biblio = m.get('biblio') or {} if source == 'OpenAlex' else {}
            first = container.get('firstPage') or biblio.get('first_page') or ''
            last = container.get('lastPage') or biblio.get('last_page') or ''
            return dict(doi=doi, title=plain_title(title), authors=authors, creators=creators,
                        journal=container.get('title','') if source == 'DataCite' else ((m.get('primary_location') or {}).get('source') or {}).get('display_name',''),
                        volume=container.get('volume') or biblio.get('volume') or '',
                        issue=container.get('issue') or biblio.get('issue') or '',
                        publisher=publisher, year=year, date=str(m.get('publication_date') or year), url=landing,
                        page_range=str(first)+('-'+str(last) if last and last != first else ''), metadata_schema=2,
                        metadata_source=source, resource_type=kind,
                        links=[{'URL':loc['pdf_url'],'content-type':'application/pdf','source':'openalex'}
                               for loc in (m.get('locations') or []) if source=='OpenAlex' and isinstance(loc,dict)
                               and loc.get('is_oa') and isinstance(loc.get('pdf_url'),str)], licenses=[],
                        metadata_failures=failures)
        except Exception as error:
            failures.append(dict(source=source, error=type(error).__name__, http_status=getattr(error,'code',None)))
    raise MetadataLookupError(failures)

def parallel_metadata(doi):
    from concurrent.futures import ThreadPoolExecutor, as_completed
    records, failures = {}, []
    with ThreadPoolExecutor(max_workers=3) as pool:
        futures = {pool.submit(crossref, doi): 'Crossref'}
        for source in ('DataCite', 'OpenAlex'):
            futures[pool.submit(fallback_metadata, doi, LookupError(), source)] = source
        for future in as_completed(futures):
            source = futures[future]
            try:
                records[source] = future.result()
            except Exception as error:
                failures.append(dict(source=source, error=type(error).__name__,
                    http_status=(getattr(error,'failures',[{}])[-1].get('http_status') if isinstance(error,MetadataLookupError) else getattr(error,'code',None))))
    if not records:
        raise MetadataLookupError(failures)
    primary = next(records[s] for s in ('Crossref','DataCite','OpenAlex') if s in records)
    def kind(m):
        value = str(m.get('resource_type','unknown')).lower()
        return 'article' if value in ('journal-article','journalarticle','article') else value
    conflicts = [s for s,m in records.items() if norm(m['title']) != norm(primary['title']) or
                 (kind(m) != 'unknown' and kind(primary) != 'unknown' and kind(m) != kind(primary))]
    primary['metadata_conflicts'] = conflicts
    primary['metadata_failures'] = failures
    primary['metadata_checked_sources'] = list(records)
    # Only agreement permits enrichment. Never override authoritative populated
    # fields, DOI, title, type or licenses with a secondary source.
    enriched = {}
    for source in ('DataCite','OpenAlex'):
        other = records.get(source)
        if not other or other is primary or source in conflicts or other.get('doi') != doi:
            continue
        for field in ('creators','authors','journal','volume','issue','page_range','issn'):
            if not primary.get(field) and other.get(field):
                primary[field] = other[field]
                enriched[field] = source
        links = primary.setdefault('links',[])
        known = {link.get('URL') for link in links}
        for link in other.get('links',[]):
            if link.get('URL') not in known:
                links.append(link)
                known.add(link.get('URL'))
    primary['metadata_enriched_fields'] = enriched
    return primary

def cached_crossref(root, doi, ttl=86400):
    """Reuse only DOI-matching recent metadata; failed queries are never cached."""
    from lookup_state import configured_state
    shared = configured_state()
    if shared:
        entry = shared.get('metadata-v3:'+doi)
        if (entry and entry.get('doi')==doi and entry.get('metadata_schema')==2
                and entry.get('metadata_source') in ('Crossref','DataCite','OpenAlex')
                and isinstance(entry.get('title'),str) and entry['title'].strip()
                and isinstance(entry.get('licenses'),list)):
            return clean_metadata(entry), True
    folder=Path(root)/'metadata-cache'
    path=folder/(hashlib.sha256(doi.encode()).hexdigest()+'.json')
    try:
        entry=json.loads(path.read_text(encoding='utf-8'))
        meta=entry['metadata']; age=time.time()-entry['at']
        if (0 <= age <= ttl and meta['doi']==doi and meta['metadata_source'] in ('Crossref','DataCite','OpenAlex')
                and isinstance(meta.get('title'),str) and isinstance(meta.get('licenses'),list)):
            return clean_metadata(meta), True
    except (OSError, ValueError, KeyError, TypeError):
        pass
    if os.environ.get('BOOKBRIDGE_PARALLEL_METADATA') == '1':
        meta=parallel_metadata(doi)
    else:
        try:
            meta=crossref(doi)
        except Exception as error:
            meta=fallback_metadata(doi, error)
    if shared:
        # Public bibliographic fields only. Signed/parameterized download URLs
        # are deliberately not reused across tasks or persisted in this cache.
        public = {k:v for k,v in meta.items() if k in (
            'doi','title','authors','creators','journal','publisher','year','url','page_range',
            'volume','issue','article_number','issn','date','metadata_schema','metadata_source',
            'licenses','resource_type','metadata_conflicts','metadata_checked_sources','metadata_enriched_fields')}
        public['links'] = [link for link in meta.get('links',[]) if isinstance(link.get('URL'),str)
                           and not urllib.parse.urlsplit(link['URL']).query]
        if public.get('url'):
            parts=urllib.parse.urlsplit(public['url'])
            public['url']=urllib.parse.urlunsplit(parts._replace(query='',fragment=''))
        shared.put('metadata-v3:'+doi,public,ttl)
        return meta, False
    # Process-safe atomic publication; metadata contains no API keys or sessions.
    folder.mkdir(parents=True,exist_ok=True,mode=0o700)
    temp=folder/(path.name+'.'+uuid.uuid4().hex+'.tmp')
    with temp.open('x',encoding='utf-8') as stream:
        json.dump(dict(at=time.time(),metadata=meta),stream)
    os.replace(temp,path)
    return meta, False

def opening_doi_tokens(text):
    """Extract exact opening DOIs, respecting paired citation delimiters.

    HAL uses U+27E8/U+27E9 around a DOI. Remove a closing delimiter only
    when the matching opener immediately precedes that DOI; never fuzzy-match
    an arbitrary suffix. Balanced ASCII parentheses can belong to valid DOIs.
    """
    tokens=set()
    pairs={'⟨':'⟩','〈':'〉','《':'》'}
    for match in re.finditer(r'10\.\d{4,9}/[^\s<>"\u201c\u201d]+',text,re.I):
        value=match.group().rstrip('.,;:')
        opener=text[match.start()-1:match.start()] if match.start() else ''
        if opener in pairs and value.endswith(pairs[opener]):
            value=value[:-1]
        closing={')':'(',']':'[','}':'{'}
        while value and value[-1] in closing and value.count(value[-1])>value.count(closing[value[-1]]):
            value=value[:-1]
        tokens.add(value.lower())
    return tokens


def validate_pdf(path, meta, *, data=None):
    result = dict(status='rejected', path=str(path))
    if data is None:
        if not path.is_file():
            return {**result, 'reason': 'missing_or_too_small'}
        data = path.read_bytes()
    if len(data) < 1000:
        return {**result, 'reason': 'missing_or_too_small'}
    if not data.startswith(b'%PDF-'):
        return {**result, 'reason': 'not_pdf'}
    try:
        reader = PdfReader(BytesIO(data))
        if reader.is_encrypted:
            return {**result, 'reason': 'encrypted'}
        texts = [p.extract_text() or '' for p in reader.pages]
    except Exception as e:
        return {**result, 'reason': 'unreadable_' + type(e).__name__}
    result.update(pages=len(texts), sha256=hashlib.sha256(data).hexdigest())
    if len(texts) < 2 or sum(len(t.strip()) for t in texts) < 1000:
        return {**result, 'reason': 'short_or_scan_needs_review'}
    # Match the opening, never a DOI found only in the references.
    front = norm(texts[0] + texts[1][:1500])
    title_ok = norm(meta['title']) in front
    doi_tokens=opening_doi_tokens(texts[0]+'\n'+texts[1][:1500])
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
    opening_dois=opening_doi_tokens(texts[0])
    from arxiv_identity import from_doi, opening_ids, matches
    arxiv_id = from_doi(meta['doi'])
    arxiv_ids = opening_ids(texts[0]) if arxiv_id else set()
    arxiv_ok = bool(arxiv_ids) and all(matches(arxiv_id, ident) for ident in arxiv_ids)
    if arxiv_id:
        result.update(arxiv_match=arxiv_ok, arxiv_ids=sorted(arxiv_ids))
        if arxiv_ids and not arxiv_ok:
            return {**result, 'status':'needs_review', 'reason':'opening_arxiv_conflicts'}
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
        return {**result, 'status': 'verified' if doi_ok or arxiv_ok else 'probably_correct',
                'identity_match_method': doi_method if doi_ok else 'opening_arxiv_id' if arxiv_ok else 'title_and_author',
                'warning': 'automated identity/readability check; not a page-by-page completeness certification'}
    return {**result, 'status': 'needs_review', 'reason': 'opening_identity_not_confirmed'}
