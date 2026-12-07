import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch
from zotero_durable import DurableZotero
from personal_download import DownloadError
from platform_runtime import protect_path, private_file

class DurableTests(unittest.TestCase):
    def test_acceptance_receipt_requires_exact_attachment_hash_and_collection(self):
        from test_library_tasks import make_pdf
        from test_request_download import META
        pdf=self.root/'paper.pdf';make_pdf(pdf)
        task=dict(path=str(pdf),metadata=META,item_key='ITEMKEY1',attachment_key='ATTACH01',collection='TESTKEY1')
        self.client.call.return_value={'data':{'collections':['TESTKEY1']}}
        self.client.verified_attachment.return_value=dict(path=str(pdf),zotero_attachment='ATTACH01')
        digest=self.bridge.verify_receipt(task)
        self.assertEqual(len(digest),64)
        task['source_sha256']='0'*64
        with self.assertRaisesRegex(DownloadError,'identity_failed'):self.bridge.verify_receipt(task)
        task['source_sha256']=digest
        self.client.verified_attachment.return_value['zotero_attachment']='OTHER001'
        with self.assertRaisesRegex(DownloadError,'import_pending'):self.bridge.verify_receipt(task)
        self.client.verified_attachment.return_value['zotero_attachment']='ATTACH01'
        self.client.call.return_value={'data':{'collections':[]}}
        with self.assertRaisesRegex(DownloadError,'import_pending'):self.bridge.verify_receipt(task)

    def test_missing_managed_file_blocks_confirmation_before_api(self):
        with self.assertRaisesRegex(DownloadError,'import_pending'):
            self.bridge.verify_receipt(dict(path=str(self.root/'absent.pdf')))
        self.client.call.assert_not_called()

    def test_metadata_repair_requires_new_extension(self):
        self.client.call.return_value=dict(version='0.2.3',metadata_schema=2)
        with self.assertRaisesRegex(DownloadError,'zotero_metadata_extension_update'):
            self.bridge.repair(dict(doi='10.1234/a'),'TESTKEY1','ITEMKEY1')
        self.client.call.assert_called_once()

    def test_article_number_import_blocks_older_misrouting_extension(self):
        self.client.call.return_value=dict(metadata_schema=2)
        with self.assertRaisesRegex(DownloadError,'zotero_metadata_extension_update'):
            self.bridge.ensure(dict(doi='10.1234/a',article_number='113160'),'TESTKEY1')
        self.client.call.assert_called_once()

    def test_locator_mapping_is_verified_by_readback(self):
        receipt=dict(item_key='ITEMKEY1',metadata_schema=3,
                     locator_mapping=dict(pages_before='113160',pages_after='',number='113160'))
        for pages,extra,ok in [('', 'My note\nNumber: 113160',True),
                               ('113160','Number: 113160',False),('', 'Number: wrong',False)]:
            self.client.call.side_effect=[dict(metadata_schema=3),receipt,
                dict(data=dict(DOI='10.1234/a',itemType='journalArticle',collections=['TESTKEY1'],pages=pages,extra=extra))]
            if ok:
                self.assertEqual(self.bridge.repair(dict(doi='10.1234/a'),'TESTKEY1','ITEMKEY1'),receipt)
            else:
                with self.assertRaisesRegex(DownloadError,'zotero_locator_conflict'):
                    self.bridge.repair(dict(doi='10.1234/a'),'TESTKEY1','ITEMKEY1')

    def test_metadata_repair_reads_back_identity_and_membership(self):
        self.client.call.side_effect=[dict(metadata_schema=3),dict(item_key='ITEMKEY1',metadata_schema=3),
                                      dict(data=dict(DOI='10.1234/a',collections=['TESTKEY1']))]
        self.bridge.repair(dict(doi='10.1234/a'),'TESTKEY1','ITEMKEY1')
        self.assertEqual(self.client.call.call_args.args[0],'/api/users/0/items/ITEMKEY1')

    def test_metadata_repair_rejects_wrong_readback(self):
        self.client.call.side_effect=[dict(metadata_schema=3),dict(item_key='ITEMKEY1',metadata_schema=3),
                                      dict(data=dict(DOI='10.1234/wrong',collections=['TESTKEY1']))]
        with self.assertRaisesRegex(DownloadError,'zotero_item_changed'):
            self.bridge.repair(dict(doi='10.1234/a'),'TESTKEY1','ITEMKEY1')

    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(); self.root=Path(self.tmp.name)
        self.token=self.root/'token'; self.token.write_text('a'*64); protect_path(self.token)
        self.assertTrue(private_file(self.token))
        self.client=Mock(); self.bridge=DurableZotero(self.client,self.token)
        self.client.matches.return_value=[]
    def tearDown(self): self.tmp.cleanup()
    def test_bridge_distinguishes_transport_absent_endpoint_and_refused_token(self):
        from urllib.error import HTTPError, URLError
        from zotero_bridge import Client
        client = Client()
        bridge = DurableZotero(client, self.token)
        client.opener = Mock()
        for error, expected in (
                (URLError(ConnectionRefusedError()), 'zotero_service_unavailable'),
                (TimeoutError(), 'zotero_service_unavailable'),
                (HTTPError('',404,'missing',{},None), 'zotero_extension_required'),
                (HTTPError('',403,'denied',{},None), 'zotero_bridge_access_denied')):
            with self.subTest(expected=expected):
                client.opener.open.side_effect = error
                with self.assertRaisesRegex(DownloadError, expected):
                    bridge.probe('TESTKEY1')

    def test_missing_extension_token_does_not_call_network(self):
        self.bridge.token_path=self.root/'missing'
        with self.assertRaisesRegex(DownloadError,'extension_required'): self.bridge.probe('TESTKEY1')
        self.client.call.assert_not_called()
    def test_world_readable_or_symlink_token_rejected(self):
        if os.name == 'nt':
            import win32security as security
            descriptor=security.GetNamedSecurityInfo(str(self.token),security.SE_FILE_OBJECT,security.DACL_SECURITY_INFORMATION)
            acl=descriptor.GetSecurityDescriptorDacl()
            acl.AddAccessAllowedAce(security.ACL_REVISION,0x120089,security.ConvertStringSidToSid('S-1-1-0'))
            security.SetNamedSecurityInfo(str(self.token),security.SE_FILE_OBJECT,security.DACL_SECURITY_INFORMATION,None,None,acl,None)
        else:
            self.token.chmod(0o644)
        self.assertFalse(private_file(self.token))
        with self.assertRaises(DownloadError): self.bridge.probe('TESTKEY1')
        protect_path(self.token)
        link=self.root/'link'; link.symlink_to(self.token); self.bridge.token_path=link
        with self.assertRaises(DownloadError): self.bridge.probe('TESTKEY1')
        self.client.call.assert_not_called()
    def test_token_in_header_not_payload(self):
        self.client.call.return_value=dict(version='0.2.0')
        self.bridge.probe('TESTKEY1')
        args=self.client.call.call_args
        self.assertNotIn('a'*64,str(args.args))
        self.assertEqual(args.kwargs['headers']['X-Wenxianqiao-Token'],'a'*64)
    def test_error_allowlist(self):
        self.client.call.return_value={'error':'SECRET unsafe internal error'}
        with self.assertRaisesRegex(DownloadError,'^zotero_import_pending$'): self.bridge.probe('TESTKEY1')
    def test_existing_duplicates_never_reused(self):
        self.client.matches.return_value=[{},{}]
        with self.assertRaisesRegex(DownloadError,'duplicates_review'): self.bridge.inspect_metadata({},'TESTKEY1')
    def test_title_only_record_reuses_verified_file_without_changing_parent(self):
        meta=dict(doi='10.1234/a',title='The title')
        self.client.matches.return_value=[dict(key='ITEMKEY1',data=dict(collections=['TESTKEY1']))]
        self.client.verified_attachment.return_value=dict(zotero_attachment='FILEKEY1')
        record=self.bridge.inspect_metadata(meta,'TESTKEY1')
        self.assertEqual(record['item_key'],'ITEMKEY1')
        self.assertEqual(record['attachment']['zotero_attachment'],'FILEKEY1')
        self.client.call.assert_not_called()
        self.client.verified_attachment.return_value=None
        with self.assertRaisesRegex(DownloadError,'existing_needs_review'):
            self.bridge.inspect_metadata(meta,'TESTKEY1')
    def test_ensure_reads_back_exact_membership(self):
        self.client.call.side_effect=[dict(item_key='ITEMKEY1'),dict(data=dict(collections=['OTHERKEY']))]
        with self.assertRaisesRegex(DownloadError,'collection_changed'):
            self.bridge.ensure(dict(doi='10.1234/a'),'TESTKEY1')

if __name__=='__main__': unittest.main()
