import hashlib
import json
from pathlib import Path
import shutil
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import Mock, patch
from reportlab.pdfgen import canvas
import zotero_bridge as z


class FakeClient:
    def __init__(self, root):
        self.root=root
        self.version='9.0.6'
        self.item=None
        self.calls=[]
        self.fail_attach=False
        self.attached=False
    def target(self, target, key):
        if (target,key) != ('C29','COLL0001'):
            raise z.DownloadError('zotero_collection_changed')
    def matches(self, meta): return [self.item] if self.item else []
    def inspect_doi(self, doi):
        if not self.item: return None
        return dict(item_key=self.item['key'],collections=self.item['data'].get('collections',[]),
                    metadata=dict(doi=doi,title='Zotero Fixture Paper'),
                    attachment=self.verified_attachment(self.item,{},None))
    def verified_attachment(self,item,meta,digest):
        if self.attached:
            return dict(path=str(self.root/'managed.pdf'),zotero_item='ITEM0001',zotero_attachment='FILE0001')
    def call(self, route, payload=None, raw=None, headers=None):
        self.calls.append(route)
        if route.endswith('saveItems'):
            self.item=dict(key='ITEM0001',data=dict(DOI='10.1234/zotero',collections=[]))
        elif route.endswith('updateSession'):
            self.item['data']['collections']=['COLL0001']
        elif route.endswith('saveAttachment'):
            if self.fail_attach: raise z.DownloadError('zotero_connection_failed')
            (self.root/'managed.pdf').write_bytes(raw)
            self.attached=True
        elif '/items/' in route: return self.item


class ZoteroTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(); self.root=Path(self.temp.name)
        self.stop=threading.Event(); self.client=FakeClient(self.root)
        self.meta=dict(doi='10.1234/zotero',title='Zotero Fixture Paper',authors=['Smith'])
        self.command=dict(doi=self.meta['doi'],zotero_target='C29',zotero_collection='COLL0001')
        self.calls=0
    def tearDown(self): self.temp.cleanup()
    def download(self, folder):
        self.calls+=1
        file=folder/'paper.pdf'
        pdf=canvas.Canvas(str(file))
        for page in range(2):
            pdf.drawString(20,800,'Zotero Fixture Paper Smith 10.1234/zotero')
            for y in range(40,750,20): pdf.drawString(20,y,'Methods results conclusions and research evidence. '*2)
            pdf.showPage()
        pdf.save()
        return dict(path=str(file),doi=self.meta['doi'],title=self.meta['title'],pages=2,validation='verified',_metadata=self.meta)
    def deliver(self):
        return z.deliver(self.root,self.command,self.stop,self.download,lambda *a,**kw:None,self.client)
    def test_success_one_managed_file_cleanup(self):
        result=self.deliver()
        self.assertTrue(Path(result['path']).is_file())
        self.assertEqual(result['destination_mode'],'zotero')
        self.assertEqual(list((self.root/'zotero-recovery').iterdir()),[])
        self.assertNotIn('_metadata',result)
    def test_repeat_reuses_existing_attachment(self):
        self.deliver(); result=self.deliver()
        self.assertTrue(result['reused'])
        self.assertEqual(self.calls,1)
        self.assertEqual(list((self.root/'zotero-recovery').iterdir()),[])
        self.assertEqual(self.client.calls.count('/connector/saveItems'),1)
        self.assertEqual(self.client.calls.count('/connector/saveAttachment'),1)
    def test_unknown_upload_retains_pdf_no_second_write_or_download(self):
        self.client.fail_attach=True
        with self.assertRaises(z.DownloadError): self.deliver()
        self.assertEqual(len(list((self.root/'zotero-recovery').rglob('paper.pdf'))),1)
        self.client.fail_attach=False
        with self.assertRaisesRegex(z.DownloadError,'zotero_import_pending'): self.deliver()
        self.assertEqual(self.calls,1)
        self.assertEqual(self.client.calls.count('/connector/saveAttachment'),1)
    def test_unknown_receipt_readback_success_cleans_up(self):
        self.client.fail_attach=True
        with self.assertRaises(z.DownloadError): self.deliver()
        self.client.attached=True
        (self.root/'managed.pdf').write_bytes(b'fixture acknowledged')
        self.deliver()
        self.assertEqual(self.calls,1)
    def test_target_change_before_lookup(self):
        self.command['zotero_collection']='OTHER001'
        with self.assertRaises(z.DownloadError): self.deliver()
        self.assertEqual(self.calls,0)
    def test_existing_without_attachment_no_duplicate(self):
        self.client.item=dict(key='ITEM0001',data=dict(collections=['COLL0001']))
        with self.assertRaisesRegex(z.DownloadError,'zotero_existing_needs_review'): self.deliver()
        self.assertEqual(self.client.calls,[])
    def test_cancel_no_zotero_writes(self):
        self.stop.set()
        with self.assertRaises(z.DownloadError): self.deliver()
        self.assertEqual(self.client.calls,[])
    def test_hierarchy_maps_same_leaf_names(self):
        client=z.Client()
        rows=[dict(key='PARENT01',data=dict(name='A')),dict(key='PARENT02',data=dict(name='B')),
              dict(key='CHILD001',data=dict(name='Same',parentCollection='PARENT01')),
              dict(key='CHILD002',data=dict(name='Same',parentCollection='PARENT02'))]
        client.rows=Mock(return_value=rows)
        client.call=Mock(side_effect=[[],dict(targets=[
            dict(id='L1',level=0,name='My Library'),dict(id='C1',level=1,name='A',filesEditable=True),
            dict(id='C2',level=2,name='Same',filesEditable=True),dict(id='C3',level=1,name='B',filesEditable=True),
            dict(id='C4',level=2,name='Same',filesEditable=True)])])
        targets=client.probe()['targets']
        self.assertEqual([t['key'] for t in targets],['PARENT01','CHILD001','PARENT02','CHILD002'])
    def test_unmanaged_or_wrong_hash_not_accepted(self):
        folder=self.root/'stage'; folder.mkdir(); result=self.download(folder)
        client=z.Client(); file=Path(result['path'])
        client.rows=Mock(return_value=[dict(key='FILE0001',data=dict(contentType='application/pdf',linkMode='linked_file'))])
        client.call=Mock(return_value=file.as_uri())
        self.assertIsNone(client.verified_attachment(dict(key='ITEM0001'),self.meta,None))
        existing=client.verified_attachment(dict(key='ITEM0001'),self.meta,None,allow_linked=True)
        self.assertEqual(existing['zotero_attachment'],'FILE0001')
        client.rows.return_value[0]['data']['linkMode']='imported_file'
        self.assertIsNone(client.verified_attachment(dict(key='ITEM0001'),self.meta,'wrong'))
        self.assertIsNotNone(client.verified_attachment(dict(key='ITEM0001'),self.meta,hashlib.sha256(file.read_bytes()).hexdigest()))

    def test_original_item_search_uses_doi_in_all_fields_and_filters_reference_hits(self):
        client=z.Client()
        item=dict(key='ITEM0001',data=dict(DOI='https://doi.org/10.1234/zotero',title='My article'))
        unrelated=dict(key='UNREL001',data=dict(DOI='10.1234/other',title='Other article'))
        client.rows=Mock(return_value=[unrelated,item])
        client.verified_attachment=Mock(return_value=None)
        self.assertEqual(client.inspect_doi('10.1234/zotero')['item_key'],'ITEM0001')
        self.assertIn('qmode=everything',client.rows.call_args.args[0])
        client.call=Mock(return_value=unrelated)
        with self.assertRaisesRegex(z.DownloadError,'item_changed'):
            client.inspect_doi('10.1234/zotero','ITEM0001')

    def test_loopback_binary_connector_and_managed_file_readback(self):
        state=self.client; root=self.root; meta=self.meta
        class Handler(BaseHTTPRequestHandler):
            def log_message(self,*args): pass
            def respond(self, body, status=200, kind='application/json'):
                data=json.dumps(body).encode() if kind=='application/json' else body.encode()
                self.send_response(status); self.send_header('Content-Type',kind)
                self.send_header('X-Zotero-Version','9.0.6'); self.send_header('Content-Length',str(len(data)))
                self.end_headers(); self.wfile.write(data)
            def do_GET(self):
                if '/collections' in self.path:
                    return self.respond([dict(key='COLL0001',data=dict(name='Test'))])
                if '/items/top' in self.path:
                    return self.respond([state.item] if state.item else [])
                if '/children' in self.path:
                    return self.respond([dict(key='FILE0001',data=dict(contentType='application/pdf',linkMode='imported_file'))] if state.attached else [])
                if '/file/view/url' in self.path:
                    return self.respond((root/'managed.pdf').as_uri(),kind='text/plain')
                self.respond(state.item)
            def do_POST(self):
                body=self.rfile.read(int(self.headers.get('Content-Length','0')))
                if self.path.endswith('getSelectedCollection'):
                    return self.respond(dict(libraryID=1,filesEditable=True,targets=[
                        dict(id='L1',level=0,name='My Library'),dict(id='C29',level=1,name='Test',filesEditable=True)]))
                if self.path.endswith('saveAttachment'):
                    metadata=json.loads(self.headers['X-Metadata'])
                    if not metadata.get('sessionID') or not body.startswith(b'%PDF-'):
                        return self.respond({},400)
                    state.call(self.path,raw=body)
                else:
                    payload=json.loads(body)
                    state.call(self.path,payload)
                    if self.path.endswith('saveItems'):
                        state.item['data']['title']=meta['title']
                self.respond({},201 if 'save' in self.path else 200)
        server=ThreadingHTTPServer(('127.0.0.1',0),Handler)
        thread=threading.Thread(target=server.serve_forever,daemon=True); thread.start()
        try:
            with patch.object(z,'BASE',f'http://127.0.0.1:{server.server_port}'):
                client=z.Client()
                self.assertEqual(client.probe()['version'],'9.0.6')
                result=z.deliver(self.root,self.command,self.stop,self.download,lambda *a,**kw:None,client)
                self.assertTrue(Path(result['path']).is_file())
                self.assertEqual(result['zotero_item'],'ITEM0001')
                self.assertEqual(list((self.root/'zotero-recovery').iterdir()),[])
        finally:
            server.shutdown(); server.server_close(); thread.join()
