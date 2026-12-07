"""Bounded, loopback-only Zotero connector adapter; never writes Zotero's DB.

Own connector sessions are persisted before writes. Existing records are never
duplicated to work around the connector's inability to attach to arbitrary items.
"""
import hashlib
import json
from pathlib import Path
import re
import shutil
import tempfile
import time
import urllib.parse
import urllib.request
import uuid

from personal_download import DownloadError
from paper_core import validate_pdf
from paper_core import doi_normalize, citation_locators

BASE = 'http://127.0.0.1:23119'

def citation_item(meta):
    doi=meta['doi']
    kind='report' if re.fullmatch(r'10\.3386/w\d+',doi) or meta.get('resource_type') == 'report' else (
        'preprint' if doi.startswith(('10.48550/arxiv.','10.2139/ssrn.')) or meta.get('resource_type') in ('preprint','posted-content') else 'journalArticle')
    item=dict(itemType=kind,title=meta['title'],DOI=doi,url='https://doi.org/'+doi,
              creators=meta.get('creators') or [dict(creatorType='author',lastName=a) for a in meta.get('authors',[])],
              date=str(meta.get('date') or meta.get('year','')))
    if kind == 'journalArticle':
        pages, number = citation_locators(meta)
        item.update(publicationTitle=meta.get('journal',''),volume=meta.get('volume',''),issue=meta.get('issue',''),
                    pages=pages,ISSN=meta.get('issn',''))
        if number:
            item['extra'] = 'Number: ' + number
    elif kind == 'report':
        item.update(institution=meta.get('publisher',''),pages=meta.get('page_range',''))
        if doi.startswith('10.3386/w'): item.update(reportNumber=doi.split('/w')[1],reportType='Working Paper')
    else:
        item.update(repository=meta.get('publisher',''))
        archive=re.match(r'^(?:10\.48550/arxiv\.|10\.2139/ssrn\.)(.+)$',doi)
        if archive: item['archiveID']=archive[1]
    return item


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        raise DownloadError('zotero_connection_failed')


class Client:
    def __init__(self):
        self.opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())
        self.version = ''

    def call(self, route, payload=None, raw=None, headers=None):
        data = raw if raw is not None else (json.dumps(payload).encode() if payload is not None else None)
        req = urllib.request.Request(BASE + route, data=data, headers={
            'Content-Type': 'application/json', 'Zotero-Connector-API-Version': '3', **(headers or {})})
        try:
            with self.opener.open(req, timeout=20) as response:
                self.version = response.headers.get('X-Zotero-Version', self.version)
                body = response.read(4 * 1024 * 1024 + 1)
            if len(body) > 4 * 1024 * 1024:
                raise ValueError()
            if not body:
                return None
            try:
                return json.loads(body)
            except ValueError:
                return body.decode().strip()
        except urllib.error.HTTPError as exc:
            if route == '/wenxianqiao/v1':
                if exc.code == 404:
                    raise DownloadError('zotero_extension_required') from None
                if exc.code in (401, 403):
                    raise DownloadError('zotero_bridge_access_denied') from None
            if route.startswith('/api/') and exc.code in (401, 403):
                raise DownloadError('zotero_api_required') from None
            if exc.code == 404 and route.endswith('/file/view/url'):
                return None
            raise DownloadError('zotero_connection_failed') from None
        except (urllib.error.URLError, TimeoutError, ConnectionError):
            raise DownloadError('zotero_service_unavailable') from None
        except Exception:
            raise DownloadError('zotero_connection_failed') from None

    def rows(self, route):
        rows = []
        for start in range(0, 10000, 100):
            page = self.call(route + ('&' if '?' in route else '?') + f'limit=100&start={start}')
            if not isinstance(page, list):
                raise DownloadError('zotero_api_required')
            rows.extend(page)
            if len(page) < 100:
                return rows
        raise DownloadError('zotero_library_too_large')

    def probe(self):
        self.call('/api/users/0/collections?limit=1')
        selected = self.call('/connector/getSelectedCollection', {})
        rows = self.rows('/api/users/0/collections')
        by_key = {r['key']: r['data'] for r in rows}
        def path(key, seen=()):
            if key in seen or key not in by_key:
                raise DownloadError('zotero_collection_changed')
            row = by_key[key]
            parent = row.get('parentCollection')
            return (path(parent, (*seen, key)) if parent else ()) + (row['name'],)
        paths = {}
        for key in by_key:
            paths.setdefault(path(key), []).append(key)
        targets = []
        library = None
        stack = []
        # Numeric connector IDs and API keys are joined by the full hierarchy,
        # never just a name. Ambiguous paths are deliberately not selectable.
        for target in selected.get('targets', []):
            level = target.get('level', 0)
            if level == 0:
                library = target['id']
                stack = []
                continue
            stack = stack[:level-1] + [target['name']]
            keys = paths.get(tuple(stack), [])
            if library == 'L1' and target.get('filesEditable') and len(keys) == 1:
                targets.append(dict(id=target['id'], key=keys[0], name=' / '.join(stack)))
        return dict(version=self.version, targets=targets, selected=selected)

    def target(self, target_id, key):
        if not re.fullmatch(r'C[0-9]+', str(target_id)) or not re.fullmatch(r'[A-Z0-9]{8}', str(key)):
            raise DownloadError('zotero_collection_required')
        info = self.probe()
        if not any(t['id'] == target_id and t['key'] == key for t in info['targets']):
            raise DownloadError('zotero_collection_changed')
        # Connector initially creates in the active library, then moves our own
        # session to the chosen collection. Never create in an unrelated group.
        selected = info['selected']
        if selected.get('libraryID') != 1 or not selected.get('filesEditable'):
            raise DownloadError('zotero_select_personal_library')
        return info

    def matches(self, meta):
        found = {}
        norm = lambda text: re.sub(r'\W+', '', text).casefold()
        for query in filter(None, (meta['doi'], meta.get('title'))):
            for row in self.rows('/api/users/0/items/top?qmode=everything&q=' + urllib.parse.quote(query, safe='')):
                d = row['data']
                doi = re.sub(r'^https?://(?:dx\.)?doi\.org/', '', d.get('DOI', '').strip(), flags=re.I).lower()
                if not d.get('deleted') and (doi == meta['doi'].lower() or
                        not doi and meta.get('title') and norm(d.get('title', '')) == norm(meta['title'])):
                    found[row['key']] = row
        return list(found.values())

    def inspect_doi(self, doi, item_key=None):
        if item_key:
            item = self.call('/api/users/0/items/' + item_key)
            data = item.get('data', {})
            try:
                same = doi_normalize(data.get('DOI', '')) == doi
            except ValueError:
                same = False
            if not same or data.get('deleted') or item.get('key') != item_key:
                raise DownloadError('zotero_item_changed')
        else:
            matches = self.matches({'doi': doi})
            if len(matches) > 1:
                raise DownloadError('zotero_duplicates_review')
            if not matches:
                return None
            item = matches[0]
            data = item['data']
        creators = [c for c in data.get('creators', []) if c.get('creatorType') == 'author']
        meta = dict(doi=doi, title=data.get('title', ''), creators=creators,
                    authors=[c.get('lastName') or c.get('name', '') for c in creators],
                    page_range=data.get('pages', ''), journal=data.get('publicationTitle', ''),
                    date=data.get('date', ''), volume=data.get('volume', ''), issue=data.get('issue', ''))
        attachment = self.verified_attachment(item, meta, None, allow_linked=True) if meta['title'] else None
        return dict(item_key=item['key'], collections=data.get('collections', []),
                    metadata=meta, attachment=attachment)

    def verified_attachment(self, item, meta, digest, *, allow_linked=False):
        uncertain = False
        for row in self.rows('/api/users/0/items/' + item['key'] + '/children'):
            d = row['data']
            mode = d.get('linkMode')
            looks_pdf = (d.get('contentType') == 'application/pdf' or
                         str(d.get('filename') or d.get('path') or '').casefold().endswith('.pdf'))
            if (d.get('deleted') or not looks_pdf or
                    mode not in ('imported_file', 'imported_url') and not (allow_linked and mode == 'linked_file')):
                continue
            url = self.call('/api/users/0/items/' + row['key'] + '/file/view/url')
            if not url:
                continue
            parsed = urllib.parse.urlsplit(url)
            if parsed.scheme != 'file' or parsed.netloc not in ('', 'localhost'):
                continue
            from platform_runtime import decode_file_url
            try:
                file = Path(decode_file_url(url))
            except ValueError:
                continue
            if not file.is_file() or file.is_symlink():
                continue
            if digest and hashlib.sha256(file.read_bytes()).hexdigest() != digest:
                continue
            validation = validate_pdf(file, meta)
            if validation['status'] in ('verified', 'probably_correct'):
                return dict(path=str(file), zotero_item=item['key'], zotero_attachment=row['key'],
                            sha256=validation['sha256'], pages=validation['pages'], link_mode=mode)
            if allow_linked and validation.get('pages',0) > 1:
                # Scanned papers and differently paginated author versions can
                # already be complete. Check the remaining children before review.
                uncertain |= (validation.get('reason') in ('short_or_scan_needs_review', 'opening_identity_not_confirmed') or
                              validation.get('reason') == 'fewer_pages_than_published_range'
                              and validation.get('title_match') and validation.get('first_author_match'))
        if uncertain:
            raise DownloadError('zotero_pdf_needs_review')
        return None

    def attach_original(self, file, meta, collection, item_key):
        from platform_runtime import data_root
        from zotero_durable import DurableZotero
        bridge = DurableZotero(client=self)
        bridge.ensure(meta, collection, item_key)
        stage = data_root() / 'library-staging'
        stage.mkdir(mode=0o700, parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=stage) as directory:
            source = Path(directory) / 'provided.pdf'
            shutil.copyfile(file, source)
            return bridge.attach(source, meta, collection, item_key)


def import_pdf(root, file, meta, target_id, key, stop, client=None, original_key=None):
    client = client or Client()
    client.target(target_id, key)
    if stop.is_set():
        raise DownloadError('download_cancelled')
    digest = hashlib.sha256(file.read_bytes()).hexdigest()
    receipt = Path(root) / 'import.json'
    job = json.loads(receipt.read_text(encoding='utf-8')) if receipt.exists() else {}
    if job and (job.get('doi') != meta['doi'] or job.get('collection') != key):
        raise DownloadError('zotero_import_pending')
    def save(state):
        job['state'] = state
        temporary = receipt.with_suffix('.new')
        temporary.write_text(json.dumps(job), encoding='utf-8')
        temporary.replace(receipt)
    matches = client.matches(meta)
    if len(matches) > 1:
        raise DownloadError('zotero_duplicates_review')
    if original_key and (not matches or matches[0]['key'] != original_key):
        raise DownloadError('zotero_item_changed')
    if matches:
        item = matches[0]
        if key in item['data'].get('collections', []):
            verified = client.verified_attachment(item, meta, None if not job else digest)
            if verified:
                return dict(**verified, reused=True)
        if not job and hasattr(client, 'attach_original'):
            result = client.attach_original(file, meta, key, item['key'])
            return {**result, 'zotero_item':item['key'], 'reused':False}
        if not job or item['key'] != job.get('item_key'):
            raise DownloadError('zotero_existing_needs_review')
    else:
        if job:
            raise DownloadError('zotero_import_pending')
        job = dict(doi=meta['doi'], collection=key, session=str(uuid.uuid4()), connector=str(uuid.uuid4()))
        save('creating')  # No blind retry after a timeout or process death.
        client.call('/connector/saveItems', dict(sessionID=job['session'], uri='https://doi.org/' + meta['doi'], items=[dict(
            id=job['connector'], **citation_item(meta), attachments=[], tags=[])]))
        matches = client.matches(meta)
        if len(matches) != 1:
            raise DownloadError('zotero_import_pending')
        item = matches[0]
        job['item_key'] = item['key']
        save('created')
    client.target(target_id, key)
    client.call('/connector/updateSession', dict(sessionID=job['session'], target=target_id))
    item = client.call('/api/users/0/items/' + job['item_key'])
    if key not in item['data'].get('collections', []):
        raise DownloadError('zotero_collection_changed')
    verified = client.verified_attachment(item, meta, digest)
    if not verified:
        if job['state'] == 'attaching':
            raise DownloadError('zotero_import_pending')
        if stop.is_set():
            raise DownloadError('download_cancelled')
        save('attaching')
        client.call('/connector/saveAttachment', raw=file.read_bytes(), headers={
            'Content-Type': 'application/pdf', 'X-Metadata': json.dumps(dict(
                sessionID=job['session'], parentItemID=job['connector'], title='Full Text PDF',
                url='https://doi.org/' + meta['doi']))})
        verified = client.verified_attachment(item, meta, digest)
    if not verified:
        raise DownloadError('zotero_import_pending')
    save('complete')
    return dict(**verified, reused=False)


def deliver(root, command, stop, downloader, progress, client=None):
    """Exactly one final destination. Failed imports retain a bounded recovery PDF."""
    client = client or Client()
    target, key = command.get('zotero_target'), command.get('zotero_collection')
    client.target(target, key)  # Fail before lookup or paid request.
    if stop.is_set():
        raise DownloadError('download_cancelled')
    try:
        doi = doi_normalize(command.get('doi', ''))
    except Exception:
        raise DownloadError('invalid_doi') from None
    base = Path(root) / 'zotero-recovery'
    base.mkdir(parents=True, exist_ok=True, mode=0o700)
    folder = base / hashlib.sha256((doi + ':' + str(key)).encode()).hexdigest()[:24]
    ready = folder / 'download.json'
    started = time.monotonic()
    original = client.inspect_doi(doi)
    if original and original['attachment'] and not ready.exists():
        if key not in original['collections']:
            from zotero_durable import DurableZotero
            DurableZotero(client=client).ensure(original['metadata'], key, original['item_key'])
        return dict(**original['attachment'], doi=doi, title=original['metadata']['title'],
                    destination_mode='zotero', seconds=round(time.monotonic()-started,2), reused=True)
    if not ready.exists() and sum(p.stat().st_size for p in base.rglob('*') if p.is_file()) > 256 * 1024 * 1024:
        raise DownloadError('zotero_recovery_full')
    folder.mkdir(exist_ok=True, mode=0o700)
    if ready.exists():
        result = json.loads(ready.read_text(encoding='utf-8'))
    else:
        result = downloader(folder)
        temporary = ready.with_suffix('.new')
        temporary.write_text(json.dumps(result), encoding='utf-8')
        temporary.replace(ready)
    source = Path(result['path']).resolve()
    if not source.is_relative_to(folder.resolve()) or result.get('doi') != doi:
        raise DownloadError('download_identity_failed')
    meta = result['_metadata']
    if meta.get('doi') != doi or validate_pdf(source, meta)['status'] not in ('verified', 'probably_correct'):
        raise DownloadError('download_identity_failed')
    progress('importing_zotero')
    try:
        imported = import_pdf(folder, source, meta, target, key, stop, client,
                              original_key=original['item_key'] if original else None)
    except DownloadError:
        progress('zotero_recovery', path=str(folder))
        raise
    result.pop('_metadata', None)
    result.update(imported, destination_mode='zotero', seconds=round(time.monotonic()-started, 2))
    # Enumerate scoped files before cleanup. No user download directory or Zotero
    # storage is ever a cleanup target; only this app-owned completed transaction.
    files = [p for p in folder.rglob('*') if p.is_file()]
    progress('zotero_cleanup', paths=[str(p) for p in files], count=len(files),
             bytes=sum(p.stat().st_size for p in files))
    try:
        shutil.rmtree(folder)
    except OSError:
        result['cleanup_pending'] = True
    return result
