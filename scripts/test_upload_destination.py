"""Destination compatibility and pre-transfer diagnostics; no real writes."""
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import MagicMock, patch
import assist_bot as bot
from desktop_worker import DesktopWorker
from test_assist_bot import detail_html

class UploadDestinationTests(unittest.TestCase):
    def test_observed_buckets_are_exact_and_empty_allowlist_fails_closed(self):
        with patch('assist_bot.socket.getaddrinfo',return_value=[(0,0,0,'',('8.8.8.8',443))]):
            for host in bot.APPROVED_UPLOAD_HOSTS:
                url='https://'+host+'/'
                self.assertEqual(bot.safe_host(url,bot.APPROVED_UPLOAD_HOSTS),url)
            for host in ('foreign.oss-cn-shanghai.aliyuncs.com',
                         'ableb1.oss-cn-shanghai.aliyuncs.com.evil.example'):
                with self.assertRaises(bot.UploadDestinationError):
                    bot.safe_host('https://'+host+'/',bot.APPROVED_UPLOAD_HOSTS)
            with self.assertRaises(bot.UploadDestinationError):
                bot.safe_host('https://ableb1.oss-cn-shanghai.aliyuncs.com/',set())

    def test_new_bucket_reaches_one_isolated_transport_and_acknowledges(self):
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/'test.pdf';path.write_bytes(b'%PDF-'+b'x'*2000)
            artifact=dict(doi='10.1000/test',pdf=str(path),sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
                          metadata={'title':'Example Study'},license={'license_url':'cc'})
            item=bot.detail_page(detail_html(),'ABC123')
            site=MagicMock();site.detail.return_value=item
            site.call.return_value={'code':0,'data':dict(host='https://ableb1.oss-cn-shanghai.aliyuncs.com/',
                dir='folder/',randFilename='file.pdf',policy='ticket',accessid='ticket',callback='ticket',
                signature='ticket',filename='file.pdf',assist_id=123,user_id=456)}
            ledger=bot.Ledger(folder)
            opener=MagicMock();response=opener.open.return_value.__enter__.return_value
            response.status=200;response.read.return_value=b'{"code":0}'
            with patch('paper_core.validate_pdf',return_value={'status':'verified'}), \
                 patch('assist_bot.socket.getaddrinfo',return_value=[(0,0,0,'',('8.8.8.8',443))]), \
                 patch('assist_bot.request.build_opener',return_value=opener) as factory,patch('assist_bot.progress'):
                bot.upload(site,ledger,item,artifact,'ME',bot.APPROVED_UPLOAD_HOSTS)
            self.assertEqual(site.call.call_count,1);self.assertEqual(opener.open.call_count,1)
            self.assertIsInstance(factory.call_args.args[0],bot.NoRedirect)
            self.assertEqual(len(factory.call_args.args),1)
            req=opener.open.call_args.args[0]
            self.assertEqual(req.full_url,'https://ableb1.oss-cn-shanghai.aliyuncs.com/')
            self.assertFalse({'cookie','authorization'} & {k.lower() for k in req.headers})
            self.assertEqual(ledger.state('ABC123')[0],'uploaded')
            ledger.db.close()

    def test_safe_diagnostics_do_not_contain_url_secrets(self):
        cases = [
            ('https://foreign.example/', 'host_not_approved'),
            ('http://storage.example/', 'https_required'),
            ('https://storage.example:444/', 'port_not_approved'),
            ('https://USER:SECRET@storage.example/', 'url_credentials_or_parameters'),
            ('https://storage.example/?signature=SECRET', 'url_credentials_or_parameters'),
            ('https://storage.example/#SECRET', 'url_credentials_or_parameters'),
            ('https://storage.example:bad/', 'invalid_url'),
            ('https://storage.example/\nSECRET', 'invalid_url'),
            (3,'invalid_url'),
        ]
        for url, reason in cases:
            with self.subTest(reason=reason), patch('assist_bot.socket.getaddrinfo') as dns:
                with self.assertRaises(bot.UploadDestinationError) as caught:
                    bot.safe_host(url, {'storage.example'})
                self.assertEqual(caught.exception.diagnostic['reason'],reason)
                self.assertNotIn('SECRET',json.dumps(caught.exception.diagnostic))
                dns.assert_not_called()

    def test_dns_and_address_failures_are_explicit(self):
        with patch('assist_bot.socket.getaddrinfo',side_effect=OSError('SECRET')):
            with self.assertRaisesRegex(bot.UploadDestinationError,'dns_failed'):
                bot.safe_host('https://storage.example/',{'storage.example'})
        for ip in ('127.0.0.1','10.1.2.3','198.18.0.1','::1'):
            with self.subTest(ip=ip), patch('assist_bot.socket.getaddrinfo',return_value=[(0,0,0,'',(ip,443))]):
                with self.assertRaisesRegex(bot.UploadDestinationError,'nonpublic_address'):
                    bot.safe_host('https://storage.example/',{'storage.example'})

    def test_ticket_rejected_before_transport_retains_reservation_and_precise_display(self):
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/'test.pdf';path.write_bytes(b'%PDF-'+b'x'*2000)
            artifact=dict(doi='10.1000/test',pdf=str(path),sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
                          metadata={'title':'Example Study'},license={'license_url':'cc'})
            item=bot.detail_page(detail_html(),'ABC123')
            site=MagicMock();site.detail.return_value=item
            site.call.return_value={'code':0,'data':dict(host='https://foreign.example/?signature=SECRET',
                dir='folder/',randFilename='file.pdf',policy='SECRET',accessid='SECRET',callback='SECRET',
                signature='SECRET',filename='file.pdf',assist_id=123,user_id=456)}
            ledger=bot.Ledger(folder)
            with patch('paper_core.validate_pdf',return_value={'status':'verified'}), \
                 patch('assist_bot.request.build_opener') as opener,patch('assist_bot.progress') as progress:
                with self.assertRaises(bot.UploadDestinationError):
                    bot.upload(site,ledger,item,artifact,'ME',{'storage.example'})
                opener.assert_not_called();self.assertEqual(site.call.call_count,1)
                self.assertNotIn('SECRET',str(progress.call_args_list))
                with self.assertRaisesRegex(bot.Halt,'duplicate_or_uncertain_write'):
                    bot.upload(site,ledger,item,artifact,'ME',{'storage.example'})
            self.assertEqual(ledger.attempted_today(),1)
            stored=ledger.db.execute('SELECT data FROM jobs').fetchone()[0]
            self.assertNotIn('SECRET',stored)
            self.assertFalse(json.loads(stored)['upload_diagnostic']['storage_sent'])
            events=[];worker=DesktopWorker(Path(folder)/'worker',events.append);worker.ledger=ledger
            worker.snapshot()
            self.assertEqual(events[-1]['jobs'][0]['state'],'upload_destination_blocked')
            self.assertEqual(ledger.state('ABC123')[0],'upload_destination_blocked')
            self.assertFalse(worker.has_uncertain())
            self.assertEqual(bot.reconcile(site,ledger,uncertain_only=True),[])
            ledger.db.close()

if __name__=='__main__':unittest.main()
