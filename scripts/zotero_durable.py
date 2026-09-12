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


class DurableZotero:
    def __init__(self, client=None, token_path=None):
        self.client = client or Client()
        self.token_path = Path(token_path or Path.home() / 'Library/Application Support/AbleSci Helper/zotero-bridge.token')

    def call(self, action, **values):
        try:
            info = self.token_path.lstat()
            if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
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

    def ensure(self, meta, collection, item_key=None):
        if meta.get('article_number') and self.probe(collection).get('metadata_schema',0) < 3:
            raise DownloadError('zotero_metadata_extension_update')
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

    def existing_pdf(self, meta):
        matches = self.client.matches(meta)
        if len(matches) > 1:
            raise DownloadError('zotero_duplicates_review')
        if matches:
            return self.client.verified_attachment(matches[0], meta, None)
        return None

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
        return dict(**verified, pages=validation['pages'], validation=validation['status'])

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
        verified = self.client.verified_attachment(item, task['metadata'], digest)
        if (not verified or verified['zotero_attachment'] != task['attachment_key']
                or verified['path'] != str(file) or task['collection'] not in item['data'].get('collections', [])):
            raise DownloadError('zotero_import_pending')
        return digest
