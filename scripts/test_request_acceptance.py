import tempfile
import threading
import unittest
from pathlib import Path
import request_acceptance as ra
import request_download as rd
import personal_download as pd
from test_request_download import FakeSite, META, DOI, detail


def page(accepted=False, file_id='FILE12', owner='owner1'):
    html=detail(files=False,waiting=False,owner=owner).replace('>status<','>已完结<' if accepted else '>待确认<')
    return html + '<meta name="csrf-token" content="TEST_CSRF">' + f'''
    <li><input class="assist-file-id" value="{file_id}">
    <span class="assistfile-badge">{'已采纳' if accepted else '待审核'}</span>
    {'' if accepted else '<button class="btn-handle-file" data-type="accept">采纳文件</button>'}</li>'''


class AcceptanceTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.site=FakeSite(); self.site.html=page()
        self.store=rd.Requests(Path(self.temp.name),self.site,'owner1',threading.Event())
        self.store.save(dict(doi=DOI,request_id='REQ123',reserved=32,files={'FILE12':{'token_uncertain':False}}))
        self.task=dict(doi=DOI,request_id='REQ123',metadata=META)
        self.posts=[]; self.outcome='success'
        original=self.site.call
        def call(path,fields=None):
            if path!='/assist/file-handle': return original(path,fields)
            self.posts.append(fields)
            if self.outcome=='timeout': raise TimeoutError()
            if self.outcome=='reject': return dict(code=1,subcode=1)
            if self.outcome=='success': self.site.html=page(True)
            return dict(code=0)
        self.site.call=call
    def tearDown(self):
        self.store.close();self.temp.cleanup()
    def confirm(self): return ra.confirm(self.store,self.task,'FILE12','a'*64)
    def test_exact_file_post_and_readback(self):
        self.assertEqual(self.confirm(),'confirmed')
        self.assertEqual(self.posts,[dict(_csrf='TEST_CSRF',assist_file_id='FILE12',type='accept',note='')])
        job=self.store.load(DOI)
        self.assertEqual(job['reserved'],32)
        self.assertNotIn('TEST_CSRF',str(job))
        self.assertEqual(self.confirm(),'confirmed')
        self.assertEqual(len(self.posts),1)
    def test_timeout_across_restart_never_reposts(self):
        self.outcome='timeout'
        with self.assertRaisesRegex(pd.DownloadError,'uncertain'):self.confirm()
        self.store.close()
        self.store=rd.Requests(Path(self.temp.name),self.site,'owner1',threading.Event())
        with self.assertRaisesRegex(pd.DownloadError,'uncertain'):self.confirm()
        self.assertEqual(len(self.posts),1)
        self.site.html=page(True)
        self.assertEqual(self.confirm(),'confirmed')
        self.assertEqual(len(self.posts),1)
    def test_success_response_without_changed_page_is_not_confirmation(self):
        self.outcome='stale'
        with self.assertRaisesRegex(pd.DownloadError,'uncertain'):self.confirm()
        with self.assertRaisesRegex(pd.DownloadError,'uncertain'):self.confirm()
        self.assertEqual(len(self.posts),1)
    def test_extra_confirmation_never_sets_ignore_alert(self):
        self.outcome='reject'
        with self.assertRaisesRegex(pd.DownloadError,'review'):self.confirm()
        with self.assertRaisesRegex(pd.DownloadError,'review'):self.confirm()
        self.assertEqual(len(self.posts),1)
        self.assertNotIn('ignore_alert',self.posts[0])
    def test_wrong_owner_file_and_duplicate_row_never_write(self):
        for html in (page(owner='other'),page(file_id='OTHER1'),page()+page(),page().replace('data-type="accept"','data-type="reject"')):
            self.site.html=html
            with self.assertRaises((pd.DownloadError,rd.bot.Halt)):self.confirm()
            self.assertEqual(self.posts,[])
    def test_changed_digest_or_unknown_download_receipt_never_write(self):
        job=self.store.load(DOI)
        job['files']['FILE12']['token_uncertain']=True;self.store.save(job)
        with self.assertRaisesRegex(pd.DownloadError,'token_uncertain'):self.confirm()
        job['files']['FILE12']['token_uncertain']=False
        job['acceptance']=dict(file_id='FILE12',sha256='b'*64,state='confirming');self.store.save(job)
        with self.assertRaisesRegex(pd.DownloadError,'file_changed'):self.confirm()
        self.assertEqual(self.posts,[])
