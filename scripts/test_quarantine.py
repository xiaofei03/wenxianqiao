"""Per-paper isolation tests: no external HTTP, no real uploads."""
import json
from pathlib import Path
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch

import assist_bot as bot
from desktop_worker import DesktopWorker


class QuarantineTests(unittest.TestCase):
    def setUp(self):
        bot.STOP.clear()

    def tearDown(self):
        bot.STOP.clear()

    def exercise(self, reason, cap=3, opt_in=True, manual_stop=False):
        with tempfile.TemporaryDirectory() as folder:
            ledger=bot.Ledger(folder)
            site=MagicMock()
            site.detail.side_effect=lambda ident:dict(id=ident,state='waiting',doi='10.1234/'+ident,
                title=ident,owner='OTHER',special=False)
            attempted=[]
            def upload(site, ledger, item, artifact, own, hosts):
                ident=item['id']; attempted.append(ident)
                ledger.save(ident,'posting_uncertain',dict(item=item,artifact=artifact,filename='x.pdf',uploader_id='ME'))
                if len(attempted)==1:
                    if manual_stop: bot.STOP.set()
                    raise bot.Halt(reason)
                ledger.save(ident,'uploaded',dict(item=item,artifact=artifact))
            args=SimpleNamespace(lookup_workers=1,allow_upload=True,max_daily_uploads=cap,
                own_user_id='ME',lookup_seconds=2,upload_host=[],continue_uncertain=opt_in)
            caught=None
            with patch('assist_bot.lookup_child',side_effect=lambda root,doi,*a:dict(status='ready',doi=doi)), \
                 patch('assist_bot.upload',side_effect=upload):
                try:
                    bot.process_candidates(site,ledger,[{'id':'FIRST'},{'id':'SECOND'},{'id':'THIRD'}],time.monotonic()+10,args)
                except bot.Halt as error: caught=str(error)
            states=dict(ledger.db.execute('SELECT id,state FROM jobs'))
            self.assertEqual(ledger.attempted_today(),len(attempted))
            self.assertEqual(ledger.candidates([{'id':'FIRST'}],True,5),[])
            ledger.db.close()
            return attempted,states,caught

    def test_ambiguous_write_skips_paper_but_processes_remaining(self):
        for reason in ('upload_result_uncertain','unexpected_json_response','upload_rejected_needs_review',
                       'site_timeout','site_transport_error','site_http_503'):
            with self.subTest(reason=reason):
                attempts,states,caught=self.exercise(reason)
                self.assertEqual(attempts,['FIRST','SECOND','THIRD'])
                self.assertEqual(states,dict(FIRST='upload_quarantined',SECOND='uploaded',THIRD='uploaded'))
                self.assertIsNone(caught)

    def test_unknown_counts_against_cap(self):
        attempts,states,caught=self.exercise('upload_result_uncertain',cap=1)
        self.assertEqual(attempts,['FIRST'])
        self.assertEqual(states['FIRST'],'upload_quarantined')
        self.assertIsNone(caught)

    def test_auth_schema_and_manual_stop_are_not_swallowed(self):
        for reason in ('upload_verification_required','site_http_403','upload_ticket_invalid','pdf_changed_since_verification'):
            with self.subTest(reason=reason):
                bot.STOP.clear()
                attempts,states,caught=self.exercise(reason)
                self.assertEqual(attempts,['FIRST'])
                self.assertEqual(caught,reason)
        bot.STOP.clear()
        self.assertIsNotNone(self.exercise('upload_result_uncertain',manual_stop=True)[2])

    def test_legacy_cli_remains_strict(self):
        self.assertEqual(self.exercise('upload_result_uncertain',opt_in=False)[2],'upload_result_uncertain')

    def test_quarantine_preserves_evidence_and_resolves_only_exact_identity(self):
        with tempfile.TemporaryDirectory() as folder:
            ledger=bot.Ledger(folder)
            record=dict(artifact={'doi':'10.1234/test'},filename='x.pdf',uploader_id='ME')
            ledger.save('ID','posting_uncertain',record)
            self.assertTrue(bot.quarantine_upload(ledger,'ID','lost_ack'))
            saved=json.loads(ledger.db.execute('SELECT data FROM jobs').fetchone()[0])
            self.assertEqual(saved['artifact'],record['artifact'])
            site=MagicMock()
            site.detail.return_value=dict(doi='10.1234/wrong',state='closed_or_uploaded',upload_observation={
                'upload_attribution':'account_and_filename_confirmed'})
            bot.reconcile(site,ledger,own_id='ME',uncertain_only=True)
            self.assertEqual(ledger.state('ID')[0],'upload_quarantined')
            site.detail.return_value['doi']='10.1234/test'
            bot.reconcile(site,ledger,own_id='ME',uncertain_only=True)
            self.assertEqual(ledger.state('ID')[0],'uploaded')
            self.assertEqual(ledger.attempted_today(),1)
            site.call.assert_not_called()
            ledger.db.close()

    def test_auto_reconcile_cooldown_survives_restart_and_manual_bypasses(self):
        with tempfile.TemporaryDirectory() as folder:
            ledger=bot.Ledger(folder)
            record=dict(artifact={'doi':'10.1234/test'},filename='x.pdf',uploader_id='ME')
            ledger.save('ID','upload_quarantined',record)
            ledger.save('DONE','uploaded',record)
            site=MagicMock()
            site.detail.return_value=dict(doi='10.1234/test',state='waiting',upload_observation={})
            with patch('assist_bot.time.time',return_value=1000):
                bot.reconcile(site,ledger,own_id='ME',uncertain_only=True,due_only=True)
            self.assertEqual(site.detail.call_count,1)
            ledger.db.close();ledger=bot.Ledger(folder)
            with patch('assist_bot.time.time',return_value=1001):
                self.assertEqual(bot.reconcile(site,ledger,own_id='ME',uncertain_only=True,due_only=True),[])
            self.assertEqual(site.detail.call_count,1)
            with patch('assist_bot.time.time',return_value=1001):
                bot.reconcile(site,ledger,own_id='ME',uncertain_only=True)
            self.assertEqual(site.detail.call_count,2)
            saved=json.loads(ledger.db.execute("SELECT data FROM jobs WHERE id='ID'").fetchone()[0])
            self.assertEqual(saved['artifact'],record['artifact'])
            self.assertFalse(ledger.runnable('ID',True))
            self.assertEqual(saved['reconcile_next_at'],1121)
            for now in (1121,1241):
                with patch('assist_bot.time.time',return_value=now):
                    bot.reconcile(site,ledger,own_id='ME',uncertain_only=True,due_only=True)
            saved=json.loads(ledger.db.execute("SELECT data FROM jobs WHERE id='ID'").fetchone()[0])
            self.assertEqual(saved['reconcile_next_at'],1361)
            ledger.db.close()

    def test_user_archived_record_is_hidden_and_never_reuploaded(self):
        from desktop_worker import DesktopWorker
        with tempfile.TemporaryDirectory() as folder:
            ledger=bot.Ledger(folder)
            ledger.save('REMOVED','skip_user_archived',dict(reason='user_archived'))
            self.assertFalse(ledger.runnable('REMOVED',True))
            self.assertEqual(ledger.candidates([dict(id='REMOVED')],True,10),[])
            site=MagicMock()
            with self.assertRaisesRegex(bot.Halt,'duplicate_or_uncertain_write'):
                bot.upload(site,ledger,dict(id='REMOVED'),{},'ME',[])
            self.assertEqual(bot.reconcile(site,ledger,own_id='ME',uncertain_only=True),[])
            site.detail.assert_not_called()
            events=[];worker=DesktopWorker(folder,events.append);worker.ledger=ledger
            worker.snapshot()
            self.assertEqual(events[-1]['jobs'],[])
            self.assertFalse(worker.has_uncertain())
            ledger.db.close()

    def test_virtual_seven_day_run_stays_bounded(self):
        # Simulated clock, not a claim of seven-day wall-clock/site stability.
        with tempfile.TemporaryDirectory() as folder:
            events=[]; worker=DesktopWorker(folder,events.append)
            worker.site,worker.owner=MagicMock(),'ME'
            worker.ledger=bot.Ledger(Path(folder)/'account')
            clock=[100.0]
            def advance(seconds): clock[0]+=max(seconds,1800); return False
            with patch('desktop_worker.time.monotonic',side_effect=lambda:clock[0]), \
                 patch.object(bot.STOP,'wait',side_effect=advance), \
                 patch('assist_bot.scan_filtered',return_value=[]) as scan, \
                 patch('assist_bot.process_candidates'), patch('assist_bot.reconcile_due'), \
                 patch.object(worker, 'upload_followup_tick'):
                worker.run(dict(hours=168,max_uploads=10000))
            self.assertEqual(scan.call_count,336)
            self.assertEqual(events[-1]['reason'],'duration_complete')
            self.assertEqual(worker.attempts(),0)
            worker.close_account()
