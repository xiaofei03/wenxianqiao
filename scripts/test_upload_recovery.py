"""Regression for the observed upload race; no network or real uploads."""
import hashlib
import json
from pathlib import Path
import tempfile
import time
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

    def test_inactive_requires_two_verified_observations_then_leaves_automatic_queue(self):
        with tempfile.TemporaryDirectory() as folder:
            ledger=bot.Ledger(folder)
            record=dict(artifact={'doi':'10.1000/test'},uploader_id='ME',filename='a.pdf',
                        reconcile_attempts=181,remote_observation={'request_state':'closed_or_uploaded'})
            ledger.save('ID','posting_uncertain',record)
            updated=ledger.state('ID')[1]
            site=MagicMock()
            page=dict(doi='10.1000/test',state='closed_or_uploaded',inactive_reason='skip_closed',
                      upload_observation={})
            site.detail.return_value=page
            def read(now,**options):
                with patch('assist_bot.time.time',return_value=now):
                    return bot.reconcile(site,ledger,own_id='ME',uncertain_only=True,**options)
            read(1000,due_only=True)
            self.assertEqual(ledger.state('ID'),('posting_uncertain',updated))
            self.assertEqual(read(2799,due_only=True),[])
            ledger.db.close()
            ledger=bot.Ledger(folder)
            # A targeted check may run earlier; incomplete evidence starts the interval over.
            page['doi']='10.1000/other'
            read(2799,request_ids=['ID'])
            page['doi']='10.1000/test'
            read(2800,request_ids=['ID'])
            self.assertEqual(ledger.state('ID')[0],'posting_uncertain')
            read(4600,due_only=True)
            self.assertEqual(ledger.state('ID')[0],bot.INACTIVE_UPLOAD)
            archived=json.loads(ledger.db.execute('SELECT data FROM jobs').fetchone()[0])
            self.assertNotIn('reconcile_next_at',archived)
            self.assertNotEqual(archived['remote_observation'].get('upload_attribution'),'account_and_filename_confirmed')
            self.assertEqual(read(9000,due_only=True),[])
            self.assertEqual(read(9000),[])
            self.assertFalse(ledger.runnable('ID',True))
            with self.assertRaisesRegex(bot.Halt,'duplicate_or_uncertain_write'):
                bot.upload(site,ledger,{'id':'ID'},{},'ME',set())
            page.update(state='waiting')
            read(9100,request_ids=['ID'])
            self.assertEqual(ledger.state('ID')[0],'upload_quarantined')
            page.update(state='closed_or_uploaded', upload_observation=self.observation('ME','a.pdf'))
            read(9300,due_only=True)
            self.assertEqual(ledger.state('ID')[0],'uploaded')
            self.assertEqual(ledger.attempted_today(),1)
            site.call.assert_not_called()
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

    def test_incomplete_old_records_rotate_instead_of_starving_provable_upload(self):
        with tempfile.TemporaryDirectory() as folder:
            ledger=bot.Ledger(folder)
            for i in range(3):
                ledger.save('BAD'+str(i),'upload_quarantined',dict(artifact={'doi':'10.1000/test'},uploader_id='ME'))
            record=dict(artifact={'doi':'10.1000/test'},uploader_id='ME',filename='a.pdf')
            ledger.save('GOOD','posting_uncertain',record)
            site=MagicMock();site.detail.return_value=dict(doi='10.1000/test',state='closed_or_uploaded',
                                                           upload_observation=self.observation('ME','a.pdf'))
            first=bot.reconcile(site,ledger,limit=3,own_id='ME',uncertain_only=True)
            self.assertEqual({row['id'] for row in first},{'BAD0','BAD1','BAD2'})
            second=bot.reconcile(site,ledger,limit=3,own_id='ME',uncertain_only=True)
            self.assertEqual(second[0]['id'],'GOOD')
            self.assertEqual(ledger.state('GOOD')[0],'uploaded');self.assertEqual(site.detail.call_count,1)
            self.assertEqual(ledger.attempted_today(),1);site.call.assert_not_called()
            self.assertTrue(all(json.loads(row[0]).get('upload_checked_at')
                for row in ledger.db.execute('SELECT data FROM jobs')))
            ledger.db.close()

    def test_six_old_wrong_page_reads_can_recover_after_persisted_cooldown(self):
        with tempfile.TemporaryDirectory() as folder:
            ledger=bot.Ledger(folder)
            record=dict(artifact={'doi':'10.1000/test'},uploader_id='ME',filename='a.pdf',
                        detail_readback_attempts=6,reconcile_next_at=1600)
            ledger.save('ID','posting_uncertain',record);ledger.db.close();ledger=bot.Ledger(folder)
            site=MagicMock();site.detail.return_value=dict(doi='10.1000/test',state='closed_or_uploaded',
                                                           upload_observation=self.observation('ME','a.pdf'))
            with patch('assist_bot.time.time',return_value=1599):
                self.assertEqual(bot.reconcile(site,ledger,own_id='ME',uncertain_only=True,due_only=True),[])
            with patch('assist_bot.time.time',return_value=1600):
                bot.reconcile(site,ledger,own_id='ME',uncertain_only=True,due_only=True)
            self.assertEqual(site.detail.call_count,1);self.assertEqual(ledger.state('ID')[0],'uploaded')
            site.call.assert_not_called();self.assertEqual(ledger.attempted_today(),1)
            ledger.db.close()

    def test_background_readback_checks_one_and_schedules_from_completion(self):
        with tempfile.TemporaryDirectory() as folder:
            ledger=bot.Ledger(folder)
            for ident in ('FIRST','SECOND'):
                ledger.save(ident,'upload_quarantined',dict(artifact={'doi':'10.1000/test'},uploader_id='ME',filename='a.pdf'))
            site=MagicMock();site.detail.return_value=dict(doi='10.1000/test',state='closed_or_uploaded',
                                                           upload_observation=self.observation('ME','a.pdf'))
            with patch('assist_bot.time.monotonic',side_effect=[1000,1040]),patch('assist_bot.time.time',return_value=1000):
                next_at=bot.reconcile_background(site,ledger,'ME',0)
            self.assertEqual(next_at,1045);self.assertEqual(site.detail.call_count,1)
            self.assertEqual(ledger.summary(),{'uploaded':1,'upload_quarantined':1})
            with patch('assist_bot.time.monotonic',return_value=1045),patch('assist_bot.time.time',return_value=1045):
                bot.reconcile_background(site,ledger,'ME',next_at)
            self.assertEqual(ledger.summary(),{'uploaded':2})
            site.call.assert_not_called();ledger.db.close()

    def test_explicit_stop_does_not_restart_uploads_or_clear_stop_for_background_readback(self):
        site=MagicMock();ledger=MagicMock();bot.STOP.set()
        with patch('assist_bot.time.monotonic',return_value=1000),patch.object(bot,'upload') as upload:
            self.assertEqual(bot.reconcile_background(site,ledger,'ME',0),1005)
        self.assertTrue(bot.STOP.is_set());site.detail.assert_not_called();upload.assert_not_called()
        ledger.db.execute.assert_not_called()

    def test_targeted_card_checks_forty_ninth_upload_and_leaves_others_untouched(self):
        with tempfile.TemporaryDirectory() as folder:
            ledger=bot.Ledger(folder)
            record=dict(artifact={'doi':'10.1000/test'},uploader_id='ME',filename='a.pdf')
            for index in range(49):ledger.save('ID'+str(index),'posting_uncertain',record)
            before=ledger.db.execute("SELECT id,state,updated,data FROM jobs WHERE id!='ID48' ORDER BY id").fetchall()
            site=MagicMock();site.detail.return_value=dict(doi='10.1000/test',state='closed_or_uploaded',
                                                           upload_observation=self.observation('ME','a.pdf'))
            result=bot.reconcile(site,ledger,3,own_id='ME',uncertain_only=True,request_ids=['ID48'])
            self.assertEqual([row['id'] for row in result],['ID48'])
            site.detail.assert_called_once_with('ID48',owner='ME',filename='a.pdf')
            self.assertEqual(ledger.state('ID48')[0],'uploaded');self.assertEqual(ledger.attempted_today(),49)
            after=ledger.db.execute("SELECT id,state,updated,data FROM jobs WHERE id!='ID48' ORDER BY id").fetchall()
            self.assertEqual(before,after);site.call.assert_not_called();ledger.db.close()

    def test_target_ids_are_validated_and_unproven_attribution_has_actionable_reason(self):
        with tempfile.TemporaryDirectory() as folder:
            ledger=bot.Ledger(folder)
            record=dict(artifact={'doi':'10.1000/test'},uploader_id='ME',filename='a.pdf')
            ledger.save('ID','posting_uncertain',record);site=MagicMock()
            for invalid in ([],['ID']*31,'ID',["ID'); DROP TABLE jobs; --"],[None]):
                with self.assertRaisesRegex(bot.Halt,'invalid_command'):
                    bot.reconcile(site,ledger,request_ids=invalid)
            site.detail.assert_not_called()
            site.detail.return_value=dict(doi='10.1000/test',state='waiting',upload_observation={})
            bot.reconcile(site,ledger,own_id='ME',request_ids=['ID'])
            saved=json.loads(ledger.db.execute('SELECT data FROM jobs').fetchone()[0])
            self.assertEqual(saved['upload_followup_reason'],'upload_attribution_unconfirmed')
            self.assertEqual(ledger.state('ID')[0],'posting_uncertain');site.call.assert_not_called();ledger.db.close()

    def test_fast_queue_checks_all_forty_nine_before_revisiting_an_unchanged_record(self):
        with tempfile.TemporaryDirectory() as folder:
            ledger=bot.Ledger(folder)
            for index in range(49):
                ledger.save('ID'+str(index),'posting_uncertain',dict(
                    artifact={'doi':'10.1000/test'},uploader_id='ME',filename='a.pdf'))
            site=MagicMock(); site.detail.return_value=dict(doi='10.1000/test',
                state='closed_or_uploaded',upload_observation={})
            next_at=0
            for index in range(49):
                now=1000+5*index
                with patch('assist_bot.time.monotonic',return_value=now), \
                     patch('assist_bot.time.time',return_value=now):
                    next_at=bot.reconcile_background(site,ledger,'ME',next_at)
                self.assertEqual(next_at,now+5)
            checked=[call.args[0] for call in site.detail.call_args_list]
            self.assertEqual(len(set(checked)),49)
            self.assertEqual(ledger.summary(),{'posting_uncertain':49})
            self.assertEqual(ledger.attempted_today(),49)
            for row in ledger.db.execute('SELECT data FROM jobs'):
                data=json.loads(row[0])
                self.assertEqual(data['reconcile_next_at']-data['upload_checked_at'],120)
            site.call.assert_not_called(); ledger.db.close()

    def test_old_normal_interval_is_shortened_but_failed_record_keeps_its_cooldown(self):
        with tempfile.TemporaryDirectory() as folder:
            ledger=bot.Ledger(folder)
            normal=dict(artifact={'doi':'10.1000/test'},uploader_id='ME',filename='a.pdf',
                        upload_checked_at=1000,reconcile_next_at=1600,
                        upload_followup_reason='upload_attribution_unconfirmed')
            failed=dict(normal,upload_read_failures=1,upload_followup_reason='site_wrong_detail_page')
            ledger.save('NORMAL','posting_uncertain',normal)
            ledger.save('FAILED','posting_uncertain',failed)
            site=MagicMock();site.detail.return_value=dict(doi='10.1000/test',state='waiting',upload_observation={})
            with patch('assist_bot.time.time',return_value=1120):
                result=bot.reconcile(site,ledger,own_id='ME',uncertain_only=True,due_only=True)
            self.assertEqual([row['id'] for row in result],['NORMAL'])
            saved=json.loads(ledger.db.execute("SELECT data FROM jobs WHERE id='FAILED'").fetchone()[0])
            self.assertEqual(saved,failed)
            self.assertEqual(ledger.state('NORMAL')[0],'posting_uncertain')
            site.call.assert_not_called();ledger.db.close()

    def test_server_cooldown_survives_restart_and_cannot_be_bypassed_by_manual_target(self):
        with tempfile.TemporaryDirectory() as folder:
            ledger=bot.Ledger(folder)
            normal=dict(artifact={'doi':'10.1000/test'},uploader_id='ME',filename='a.pdf')
            ledger.save('LIMITED','posting_uncertain',dict(normal,upload_checked_at=1000,
                upload_read_failures=1,upload_followup_reason='site_http_429',reconcile_next_at=2800))
            ledger.save('OTHER','posting_uncertain',normal)
            ledger.db.close();ledger=bot.Ledger(folder)
            before=ledger.db.execute('SELECT id,state,updated,data FROM jobs ORDER BY id').fetchall()
            site=MagicMock()
            with patch('assist_bot.time.time',return_value=1005), \
                 patch('assist_bot.time.monotonic',return_value=2000):
                self.assertEqual(bot.reconcile_background(site,ledger,'ME',0),3795)
                with self.assertRaisesRegex(bot.Halt,'site_rate_limited') as result:
                    bot.reconcile(site,ledger,own_id='ME',request_ids=['OTHER'])
            self.assertEqual(result.exception.retry_after,1795)
            self.assertEqual(ledger.db.execute('SELECT id,state,updated,data FROM jobs ORDER BY id').fetchall(),before)
            site.detail.assert_not_called();site.call.assert_not_called()
            site.detail.return_value=dict(doi='10.1000/test',state='waiting',upload_observation={})
            with patch('assist_bot.time.time',return_value=2800):
                bot.reconcile(site,ledger,own_id='ME',request_ids=['OTHER'])
            site.detail.assert_called_once_with('OTHER',owner='ME',filename='a.pdf')
            self.assertEqual(ledger.state('OTHER')[0],'posting_uncertain')
            ledger.db.close()

    def test_error_backoff_and_retry_after_are_independent_of_fast_queue(self):
        self.assertEqual([bot.upload_reconcile_delay(bot.Halt('site_timeout'),n) for n in range(1,8)],
                         [60,120,240,480,600,600,600])
        self.assertEqual(bot.upload_reconcile_delay(bot.Halt('site_rate_limited')),600)
        error=bot.with_retry_after(bot.Halt('site_http_429'),'1800')
        self.assertEqual(bot.upload_reconcile_delay(error),1800)
        with patch('assist_bot.time.time',return_value=1000):
            error=bot.with_retry_after(bot.Halt('site_http_429'),'Thu, 01 Jan 1970 00:33:20 GMT')
        self.assertEqual(bot.upload_reconcile_delay(error),1000)

    def test_http_rate_limit_retains_retry_after_and_blocks_other_requests_without_waiting(self):
        from urllib.error import HTTPError
        site=bot.Site(interval=0)
        site.opener=MagicMock()
        site.opener.open.side_effect=HTTPError(bot.BASE+'/assist/detail?id=ID',429,'rate limited',
                                             {'Retry-After':'1800'},None)
        with patch('assist_bot.time.monotonic',return_value=1000):
            with self.assertRaisesRegex(bot.Halt,'site_http_429') as result:
                site.call('/assist/detail?id=ID')
        self.assertEqual(result.exception.retry_after,1800)
        self.assertEqual(site.rate_limit_until,2800)
        with patch('assist_bot.time.monotonic',return_value=1005):
            with self.assertRaisesRegex(bot.Halt,'site_rate_limited') as result:
                site.call('/assist/upload-request',{'filename':'must-not-upload.pdf'})
        self.assertEqual(result.exception.retry_after,1795)
        self.assertEqual(site.opener.open.call_count,1)

    def test_browser_rate_limit_retains_only_delay_and_never_repeats_request(self):
        with patch('assist_bot.sys.platform','darwin'):
            site=bot.BrowserSite(interval=0)
        site.chrome=MagicMock(side_effect=['started',json.dumps(
            {'done':True,'error':'site_http_429','retryAfter':'900'}),'cleared'])
        with patch('assist_bot.time.monotonic',return_value=1000), \
             patch('assist_bot.STOP.wait',return_value=False):
            with self.assertRaisesRegex(bot.Halt,'site_http_429') as result:
                site.call('/assist/detail?id=ID')
        self.assertEqual(result.exception.retry_after,900)
        self.assertEqual(site.rate_limit_until,1900)
        self.assertEqual(site.chrome.call_count,3)


if __name__ == '__main__':
    unittest.main()
