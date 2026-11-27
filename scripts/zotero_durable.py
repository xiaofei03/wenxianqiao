"""Opt-in local Zotero extension bridge. Credentials never enter task records.

The extension grants only personal-library collection/metadata/attachment writes.
No arbitrary JavaScript, SQL, web URLs, deletes or credential export are exposed.
"""
import hashlib
import json
import os
import re
from pathlib import Path
import stat

from personal_download import DownloadError
from paper_core import validate_pdf
from zotero_bridge import Client
from platform_runtime import data_root, private_file


class DurableZotero:
    def __init__(self, client=None, token_path=None):
        self.client = client or Client()
        self.token_path = Path(token_path or data_root() / 'zotero-bridge.token')

    def call(self, action, **values):
        try:
            if not private_file(self.token_path):
                raise ValueError()
            token = self.token_path.read_text().strip()
            if len(token) < 32 or len(token) > 128:
                raise ValueError()
        except (OSError, ValueError):
            raise DownloadError('zotero_extension_required') from None
        try:
            result = self.client.call('/wenxianqiao/v1', dict(action=action, **values),
                                      headers={'X-Wenxianqiao-Token': token})
        except DownloadError:
            raise DownloadError('zotero_extension_required') from None
        if not isinstance(result, dict) or result.get('error'):
            allowed = {'zotero_duplicates_review', 'zotero_collection_changed', 'zotero_item_changed',
                       'zotero_attachment_conflict', 'zotero_extension_required', 'zotero_locator_conflict'}
            reason = result.get('error') if isinstance(result, dict) else None
            raise DownloadError(reason if reason in allowed else 'zotero_import_pending')
        return result

    def probe(self, collection):
        return self.call('probe', collection=collection)

    def inspect_doi(self, doi, item_key=None):
        return self.client.inspect_doi(doi, item_key)

    def ensure(self, meta, collection, item_key=None):
        if meta.get('article_number') and self.probe(collection).get('metadata_schema',0) < 3:
            raise DownloadError('zotero_metadata_extension_update')
        if not item_key:
            matches = self.client.matches(meta)
            if len(matches) > 1:
                raise DownloadError('zotero_duplicates_review')
            if matches:
                item_key = matches[0]['key']
                if not matches[0]['data'].get('DOI'):
                    raise DownloadError('zotero_existing_needs_review')
        result = self.call('ensure', metadata=meta, collection=collection, item_key=item_key)
        item = self.client.call('/api/users/0/items/' + result['item_key'])
        if collection not in item['data'].get('collections', []):
            raise DownloadError('zotero_collection_changed')
        return result['item_key']

    def repair(self, meta, collection, item_key):
        info = self.probe(collection)
        if info.get('metadata_schema',0) < 3:
            raise DownloadError('zotero_metadata_extension_update')
        result = self.call('repair',metadata=meta,collection=collection,item_key=item_key)
        if result.get('item_key') != item_key or result.get('metadata_schema') != 3:
            raise DownloadError('zotero_import_pending')
        item = self.client.call('/api/users/0/items/' + item_key)
        data = item.get('data',{})
        if collection not in data.get('collections',[]) or data.get('DOI','').lower() != meta['doi'].lower():
            raise DownloadError('zotero_item_changed')
        mapping = result.get('locator_mapping')
        if isinstance(mapping, dict):
            numbers = re.findall(r'^[ \t]*number[ \t]*:[ \t]*(.*?)[ \t]*$', data.get('extra',''), re.I|re.M)
            if ((data.get('pages') or '') != mapping.get('pages_after')
                    or (mapping.get('number') and numbers != [mapping['number']])):
                raise DownloadError('zotero_locator_conflict')
        elif data.get('itemType') == 'journalArticle':
            raise DownloadError('zotero_import_pending')
        return result

    def inspect_metadata(self, meta, collection):
        """A catalog record may have only a title. Verify its file against the requested work."""
        matches = self.client.matches(meta)
        if len(matches) > 1:
            raise DownloadError('zotero_duplicates_review')
        if not matches:
            return None
        item = matches[0]
        collections = item['data'].get('collections', [])
        attachment = self.client.verified_attachment(item, meta, None, allow_linked=True)
        if not item['data'].get('DOI') and (not attachment or collection not in collections):
            raise DownloadError('zotero_existing_needs_review')
        return dict(item_key=item['key'], collections=collections, metadata=meta, attachment=attachment)

    def attach(self, file, meta, collection, item_key):
        validation = validate_pdf(file, meta)
        if validation['status'] not in ('verified', 'probably_correct'):
            raise DownloadError('download_identity_failed')
        result = self.call('attach', metadata=meta, collection=collection, item_key=item_key,
                           path=str(Path(file).resolve()), sha256=validation['sha256'])
        item = self.client.call('/api/users/0/items/' + item_key)
        verified = self.client.verified_attachment(item, meta, validation['sha256'])
        if not verified or collection not in item['data'].get('collections', []):
            raise DownloadError('zotero_import_pending')
        return {**verified, 'pages':validation['pages'], 'validation':validation['status']}

    def verify_receipt(self, task):
        """Read back exact managed attachment/collection before website acceptance."""
        file = Path(task['path'])
        if not file.is_file() or file.is_symlink():
            raise DownloadError('zotero_import_pending')
        check = validate_pdf(file, task['metadata'])
        if check['status'] not in ('verified', 'probably_correct'):
            raise DownloadError('download_identity_failed')
        digest = check['sha256']
        if task.get('source_sha256') and digest != task['source_sha256']:
            raise DownloadError('download_identity_failed')
        item = self.client.call('/api/users/0/items/' + task['item_key'])
        if task.get('reused_pdf'):
            verified = self.client.verified_attachment(item, task['metadata'], digest, allow_linked=True)
        else:
            verified = self.client.verified_attachment(item, task['metadata'], digest)
        if (not verified or verified['zotero_attachment'] != task['attachment_key']
                or verified['path'] != str(file) or task['collection'] not in item['data'].get('collections', [])):
            raise DownloadError('zotero_import_pending')
        return digest
