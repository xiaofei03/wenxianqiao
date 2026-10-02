"""Regression for the observed upload race; no network or real uploads."""
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import MagicMock, patch

import assist_bot as bot
from desktop_worker import DesktopWorker
from test_assist_bot import detail_html


class UploadRecoveryTests(unittest.TestCase):
    def setUp(self):
        bot.STOP.clear()

    def tearDown(self):
        bot.STOP.clear()

    def observation(self, who='OTHER', filename='other.pdf', locked=True):
        text = ('已经有人上传了文献，该状态下其他人无法上传' if locked else '')
        text += (f'<div class="timeline-body"><p class="timeline-user">'
                 f'<a data-id="{who}">User</a>上传了文件</p>待审核 {filename}</div>')
        return bot.upload_observation(text, 'ME', 'a.pdf')

    def test_competing_evidence_requires_lock_and_excludes_own_unknown_file(self):
        self.assertTrue(self.observation()['other_upload_blocks_request'])
        self.assertFalse(self.observation(locked=False)['other_upload_blocks_request'])
        self.assertFalse(self.observation(who='ME')['other_upload_blocks_request'])
        self.assertEqual(self.observation('ME', 'a.pdf')['upload_attribution'], 'account_and_filename_confirmed')
        self.assertEqual(self.observation('ME', 'a.pdf.extra')['upload_attribution'], 'not_verified')

    def test_readback_transitions_preserve_attempt_count_and_never_invent_success(self):
        cases = [
            (self.observation('ME', 'a.pdf'), '10.1000/test', 'closed_or_uploaded', 'uploaded'),
            (self.observation(), '10.1000/test', 'closed_or_uploaded', 'superseded_unconfirmed'),
            (self.observation(), '10.1000/wrong', 'closed_or_uploaded', 'posting_uncertain'),
            (self.observation(), '10.1000/test', 'waiting', 'posting_uncertain'),
            ({}, '10.1000/test', 'closed_or_uploaded', 'posting_uncertain'),
        ]
        for observation, doi, remote_state, expected in cases:
            with self.subTest(expected=expected, doi=doi, state=remote_state), tempfile.TemporaryDirectory() as folder:
                ledger = bot.Ledger(folder)
                record = dict(artifact={'doi': '10.1000/test'}, uploader_id='ME', filename='a.pdf')
                ledger.save('ID', 'posting_uncertain', record)
                site = MagicMock()
                site.detail.return_value = dict(doi=doi, state=remote_state, upload_observation=observation)
                bot.reconcile(site, ledger, own_id='ME', uncertain_only=True)
                self.assertEqual(ledger.state('ID')[0], expected)
                self.assertEqual(ledger.attempted_today(), 1)
                self.assertEqual(ledger.candidates([{'id':'ID'}], True, 10), [])
                self.assertIsNone(json.loads(ledger.db.execute('SELECT data FROM jobs').fetchone()[0])['remote_observation']['points_earned'])
                site.call.assert_not_called()
                ledger.db.close()

    def test_wrong_account_or_missing_filename_never_clears_unknown(self):
        with tempfile.TemporaryDirectory() as folder:
            ledger = bot.Ledger(folder)
            site = MagicMock()
            for owner, filename in [('OTHER', 'a.pdf'), ('ME', '')]:
                record = dict(artifact={'doi':'10.1000/test'}, uploader_id=owner, filename=filename)
                ledger.save('ID', 'posting_uncertain', record)
                bot.reconcile(site, ledger, own_id='ME', uncertain_only=True)
                self.assertEqual(ledger.state('ID')[0], 'posting_uncertain')
            site.detail.assert_not_called()
            ledger.db.close()

    def test_manual_reconcile_does_not_start_lookup_or_upload(self):
        with tempfile.TemporaryDirectory() as folder:
            worker = DesktopWorker(folder, lambda _: None)
            worker.invitation_check = MagicMock(return_value=True)
            worker.site, worker.owner = MagicMock(), 'ME'
            worker.ledger = bot.Ledger(Path(folder)/'account')
            worker.ledger.save('ID','posting_uncertain',dict(artifact={'doi':'10.1000/test'},uploader_id='ME',filename='a.pdf'))
            worker.site.detail.return_value = dict(doi='10.1000/test',state='closed_or_uploaded',upload_observation=self.observation())
            with patch('assist_bot.scan_filtered') as scan, patch('assist_bot.upload') as upload:
                worker.dispatch({'action':'reconcile'})
            self.assertEqual(worker.state,'ready')
            self.assertFalse(worker.has_uncertain())
            scan.assert_not_called()
            upload.assert_not_called()
            worker.close_account()

    def test_storage_error_records_safe_diagnostic_and_reads_once_without_repost(self):
        for evidence, expected in [(self.observation(),'superseded_unconfirmed'),
                                   (self.observation('ME','a.pdf'),'uploaded'), ({},'posting_uncertain')]:
            with self.subTest(expected=expected), tempfile.TemporaryDirectory() as folder:
                path = Path(folder)/'article.pdf'
                path.write_bytes(b'%PDF-' + b'x'*2000)
                sha = hashlib.sha256(path.read_bytes()).hexdigest()
                artifact = dict(doi='10.1000/test',pdf=str(path),sha256=sha,metadata={'title':'Example Study'},license={'license_url':'cc'})
                item = bot.detail_page(detail_html(), 'ABC123')
                site = MagicMock()
                site.detail.side_effect = [item,dict(doi='10.1000/test',state='closed_or_uploaded',upload_observation=evidence)]
                site.call.return_value = {'code':0,'data':dict(host='https://storage.example/',dir='folder/',randFilename='file.pdf',policy='SECRET_POLICY',accessid='SECRET_ACCESS',callback='SECRET_CALLBACK',signature='SECRET_SIGNATURE',filename='article.pdf',assist_id=123,user_id=456)}
                response = MagicMock()
                response.__enter__.return_value.status = 200
                response.__enter__.return_value.read.return_value = b'{"code":4,"msg":"SECRET_RESPONSE"}'
                opener = MagicMock()
                opener.open.return_value = response
                ledger = bot.Ledger(folder)
                with patch('paper_core.validate_pdf',return_value={'status':'verified'}), patch('assist_bot.safe_host',return_value='https://storage.example/'), patch('assist_bot.request.build_opener',return_value=opener):
                    if expected == 'posting_uncertain':
                        with self.assertRaisesRegex(bot.Halt,'upload_result_uncertain'):
                            bot.upload(site,ledger,item,artifact,'ME',{'storage.example'})
                    else:
                        bot.upload(site,ledger,item,artifact,'ME',{'storage.example'})
                self.assertEqual(ledger.state('ABC123')[0],expected)
                self.assertEqual(opener.open.call_count,1)
                self.assertEqual(site.call.call_count,1)
                self.assertEqual(site.detail.call_count,2)
                data = ledger.db.execute('SELECT data FROM jobs').fetchone()[0]
                self.assertNotIn('SECRET_',data)
                self.assertEqual(json.loads(data)['upload_diagnostic']['response_code'],4)
                self.assertEqual(ledger.attempted_today(),1)
                ledger.db.close()


if __name__ == '__main__':
    unittest.main()
