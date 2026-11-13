"""Offline regression: defer exact wrong views without replaying remote writes."""
import hashlib
import json
from pathlib import Path
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import assist_bot as bot
from help_scheduler import Scheduler
from test_assist_bot import detail_html
from test_wrong_detail_page import WRONG


class IsolationTests(unittest.TestCase):
    def setUp(self):
        bot.STOP.clear()
        self.addCleanup(bot.STOP.clear)
        self.tmp = self.enterContext(tempfile.TemporaryDirectory())
        self.ledger = bot.Ledger(self.tmp)
        self.addCleanup(self.ledger.db.close)
        self.ledger.compact_records = True
        self.site = bot.Site(interval=0)
        self.site.defer_wrong_detail = True
        self.site.confirm_account = Mock()
        self.site.call = Mock()
        self.s = Scheduler(self.site, self.ledger, True)
        self.addCleanup(self.s.close)
        self.enterContext(patch.object(self.s, 'tick'))
        self.enterContext(patch.object(bot, 'log_event'))
        self.args = SimpleNamespace(lookup_workers=1,lookup_seconds=1,allow_upload=True,
            max_daily_uploads=100,own_user_id='ME',upload_host=[],unverified_sharing=False,
            continue_uncertain=True,isolate_detail_errors=True,isolate_missing_detail_ids=True,
            scheduler=self.s,ephemeral_papers=True)

    def run_ids(self, *ids):
        bot.process_candidates(self.site,self.ledger,[{'id':i} for i in ids],time.monotonic()+10,self.args)

    def record(self, ident):
        return json.loads(self.ledger.db.execute('SELECT data FROM jobs WHERE id=?',(ident,)).fetchone()[0])

    def due(self, ident):
        self.ledger.db.execute('UPDATE jobs SET updated=? WHERE id=?',(time.time()-301,ident))
        self.ledger.db.commit()

    def artifact(self, root, doi, *_, **kwargs):
        pdf = Path(root)/'fixture.pdf'
        pdf.write_bytes(b'%PDF-test-fixture-not-real-upload')
        return dict(status='ready',doi=doi,pdf=str(pdf),sha256=hashlib.sha256(pdf.read_bytes()).hexdigest(),
            metadata={'title':'Example Study'},license={'license_url':'https://creativecommons.org/licenses/by/4.0/'},
            sharing_policy='verified_license')

    def test_desktop_known_wrong_is_one_get_without_inline_delay(self):
        self.site.call.return_value = WRONG
        with patch.object(bot.STOP,'wait') as delay, self.assertRaises(bot.WrongDetailPage):
            self.site.detail('ABC123')
        self.site.call.assert_called_once_with('/assist/detail?id=ABC123')
        delay.assert_not_called()

    def test_many_wrong_pages_do_not_stop_later_valid_paper(self):
        self.site.call.side_effect = [WRONG]*5 + [detail_html()]
        with patch.object(bot,'lookup_child',return_value={'status':'no_verified_pdf'}) as lookup:
            self.run_ids('BAD001','BAD002','BAD003','BAD004','BAD005','ABC123')
        self.site.confirm_account.assert_called_once_with('ME')
        lookup.assert_called_once()
        self.assertEqual(self.ledger.state('ABC123')[0],'no_verified_pdf')
        for i in range(1,6):
            self.assertEqual(self.ledger.state('BAD00'+str(i))[0],'detail_page_deferred')
        self.assertFalse(bot.STOP.is_set())
        self.assertEqual(self.ledger.attempted_today(),0)

    def test_persistent_five_minute_cooldown_and_six_check_limit(self):
        self.site.call.return_value = WRONG
        for attempt in range(1,7):
            self.run_ids('ABC123')
            self.assertEqual(self.record('ABC123')['detail_page_attempts'],attempt)
            self.assertFalse(self.ledger.runnable('ABC123',True))
            self.run_ids('ABC123')  # repeated clicking/re-listing cannot reset cooldown
            self.assertEqual(self.site.call.call_count,attempt)
            self.due('ABC123')
        self.assertFalse(self.ledger.runnable('ABC123',True))
        self.assertEqual(self.ledger.candidates([{'id':'ABC123'}],True,20),[])
        other = bot.Ledger(self.tmp)
        try:
            self.assertFalse(other.runnable('ABC123',True))
        finally:
            other.db.close()
        self.assertFalse(bot.STOP.is_set())

    def test_exact_cooldown_boundary_and_invalid_counters_fail_closed(self):
        for attempts in (1,5):
            data=json.dumps({'detail_page_attempts':attempts})
            self.assertFalse(bot.Ledger.detail_retry_due('detail_page_deferred',100,data,399))
            self.assertTrue(bot.Ledger.detail_retry_due('detail_page_deferred',100,data,400))
        for attempts in (0,6,True,'1',-1,None):
            self.assertFalse(bot.Ledger.detail_retry_due('detail_page_deferred',0,json.dumps({'detail_page_attempts':attempts}),10000))

    def test_precheck_wrong_retains_pdf_then_reuses_once_after_recovery(self):
        self.site.call.side_effect = [detail_html(),WRONG,detail_html(),detail_html(),{'code':10}]
        with patch.object(bot,'lookup_child',side_effect=self.artifact) as lookup, \
             patch('paper_core.validate_pdf',return_value={'status':'verified'}) as validate:
            self.run_ids('ABC123')
            self.assertEqual(self.ledger.state('ABC123')[0],'detail_page_deferred')
            self.assertEqual(self.ledger.attempted_today(),0)
            pdf=Path(self.s.verified['ABC123']['pdf'])
            self.assertTrue(pdf.is_file())
            self.assertIn('metadata',self.s.verified['ABC123'])
            self.assertNotIn('metadata',self.record('ABC123')['artifact'])
            self.due('ABC123')
            self.run_ids('ABC123')
            lookup.assert_called_once()
            validate.assert_called_once()
        self.assertEqual(self.ledger.state('ABC123')[0],'uploaded')
        self.assertEqual(self.ledger.attempted_today(),1)
        posts=[c for c in self.site.call.call_args_list if len(c.args)>1 or c.kwargs]
        self.assertEqual(len(posts),1)
        self.assertNotIn('ABC123',self.s.verified)
        self.assertFalse(pdf.exists())

    def test_counter_survives_ready_checkpoint_and_precheck_failure(self):
        self.ledger.save('ABC123','ready',{'item':{'_detail_page_attempts':4}})
        self.site.call.side_effect=[detail_html(),WRONG]
        with patch.object(bot,'lookup_child',side_effect=self.artifact):
            self.run_ids('ABC123')
        self.assertEqual(self.record('ABC123')['detail_page_attempts'],5)

    def test_cached_pdf_changed_or_closed_request_never_posts(self):
        for changed in (False,True):
            with self.subTest(changed=changed):
                bot.STOP.clear()
                ident='NEW001' if changed else 'NEW002'
                page=detail_html().replace('ABC123',ident)
                self.site.call.side_effect=[page,WRONG,page,
                    page if changed else detail_html(state='closed').replace('ABC123',ident)]
                with patch.object(bot,'lookup_child',side_effect=self.artifact) as lookup, \
                     patch('paper_core.validate_pdf',return_value={'status':'verified'}):
                    self.run_ids(ident)
                    if changed:
                        Path(self.s.verified[ident]['pdf']).write_bytes(b'%PDF-tampered')
                    self.due(ident)
                    if changed:
                        with self.assertRaisesRegex(bot.Halt,'pdf_changed_since_verification'):
                            self.run_ids(ident)
                    else:
                        self.run_ids(ident)
                    lookup.assert_called_once()
                self.assertEqual(self.ledger.attempted_today(),0)

    def test_permission_tightening_relooks_up_instead_of_reusing_unverified_pdf(self):
        def unverified(*args,**kwargs):
            result=self.artifact(*args,**kwargs)
            result.update(license={},sharing_policy='user_requested_unverified')
            return result
        self.args.unverified_sharing=True
        self.site.call.side_effect=[detail_html(),WRONG,detail_html()]
        with patch.object(bot,'lookup_child',side_effect=unverified):
            self.run_ids('ABC123')
        self.args.unverified_sharing=False
        self.due('ABC123')
        with patch.object(bot,'lookup_child',return_value={'status':'file_license_not_confirmed'}) as lookup:
            self.run_ids('ABC123')
            lookup.assert_called_once()
            self.assertNotIn('unverified_sharing',lookup.call_args.kwargs)
        self.assertEqual(self.ledger.attempted_today(),0)

    def test_local_due_sweep_does_not_wait_for_history_network_window(self):
        self.ledger.save('ABC123','detail_page_deferred',{'detail_page_attempts':1,'item':{'title':'Retained'}})
        self.due('ABC123')
        scheduler=Scheduler(self.site,self.ledger,True,lambda:301)
        scheduler.latest_at=scheduler.history_at=301
        with patch.object(bot,'scan_filtered') as scan:
            scheduler.tick(history=True)
        self.assertEqual([i['id'] for i in scheduler.take(1)],['ABC123'])
        scan.assert_not_called()
        self.site.call.assert_not_called()

    def test_cache_byte_cap_evicts_owned_folder(self):
        folder=tempfile.TemporaryDirectory(dir=self.tmp)
        artifact=self.artifact(folder.name,'10.1000/test')
        self.s.keep_verified('ABC123',folder,artifact)
        self.s.partial['ABC123']=(folder,time.monotonic()+1800,201*1024*1024)
        self.s.prune_partials()
        self.assertFalse(self.s.partial)
        self.assertFalse(self.s.verified)
        self.assertFalse(Path(folder.name).exists())

    def test_cache_loss_after_restart_relooks_up_without_resetting_attempts(self):
        self.site.call.side_effect=[detail_html(),WRONG,detail_html(),WRONG]
        with patch.object(bot,'lookup_child',side_effect=self.artifact) as lookup:
            self.run_ids('ABC123')
            self.s.close()  # end of run cache is deliberately not durable
            self.due('ABC123')
            self.run_ids('ABC123')
            self.assertEqual(lookup.call_count,2)
        self.assertEqual(self.record('ABC123')['detail_page_attempts'],2)

    def test_authentication_failure_during_health_check_still_stops(self):
        self.site.call.return_value=WRONG
        self.site.confirm_account.side_effect=bot.Halt('login_required')
        with self.assertRaisesRegex(bot.Halt,'login_required'):
            self.run_ids('ABC123')
        self.assertTrue(bot.STOP.is_set())
        self.assertIsNone(self.ledger.state('ABC123'))

    def test_access_and_identity_guards_are_not_isolated_as_wrong_page(self):
        for page in (WRONG+'<div class="cf-turnstile"></div>',
                     WRONG+'<form id="login-form"></form>',
                     WRONG+'<div class="site-error">请求过于频繁</div>',
                     detail_html().replace('ABC123','OTHER1')):
            with self.subTest(page=page):
                bot.STOP.clear()
                self.site.call.return_value=page
                with self.assertRaises(bot.Halt):
                    self.run_ids('ABC123')
                self.assertIsNone(self.ledger.state('ABC123'))

    def test_post_reservation_wrong_page_is_quarantined_never_replayed(self):
        self.site.call.return_value=detail_html()
        def reserved(site,ledger,item,artifact,*_):
            ledger.save(item['id'],'posting_uncertain',{'filename':'proof.pdf','uploader_id':'ME','artifact':artifact})
            raise bot.WrongDetailPage()
        with patch.object(bot,'lookup_child',side_effect=self.artifact), patch.object(bot,'upload',side_effect=reserved) as upload:
            self.run_ids('ABC123')
            self.assertEqual(self.ledger.state('ABC123')[0],'upload_quarantined')
            self.assertEqual(self.record('ABC123')['filename'],'proof.pdf')
            self.due('ABC123')
            self.run_ids('ABC123')
            upload.assert_called_once()
        self.assertFalse(bot.STOP.is_set())

    def test_reconcile_preserves_evidence_continues_and_bounds_automatic_reads(self):
        for ident in ('BAD001','GOOD01'):
            self.ledger.save(ident,'posting_uncertain',{'filename':'proof.pdf','uploader_id':'ME','artifact':{'doi':'10.1000/test'}})
        def detail(ident,**_):
            if ident=='BAD001': raise bot.WrongDetailPage()
            return {'state':'waiting','doi':'10.1000/test','upload_observation':{'acceptance':'pending'}}
        self.site.detail=Mock(side_effect=detail)
        for attempt in range(1,7):
            before=time.time()
            bot.reconcile(self.site,self.ledger,own_id='ME',due_only=True)
            data=self.record('BAD001')
            self.assertEqual(data['detail_readback_attempts'],attempt)
            delay=bot.upload_reconcile_delay(bot.WrongDetailPage(),attempt)
            self.assertGreaterEqual(data['reconcile_next_at'],before+delay)
            self.assertEqual(data['filename'],'proof.pdf')
            self.assertEqual(self.ledger.state('BAD001')[0],'posting_uncertain')
            data['reconcile_next_at']=0
            self.ledger.save('BAD001','posting_uncertain',data)
        count=self.site.detail.call_count
        bot.reconcile(self.site,self.ledger,own_id='ME',due_only=True)
        self.assertEqual(self.site.detail.call_count,count+1)
        self.assertEqual(self.record('BAD001')['detail_readback_attempts'],7)
        self.assertGreaterEqual(self.record('BAD001')['reconcile_next_at'],time.time()+599)
        bot.reconcile(self.site,self.ledger,own_id='ME',due_only=True)
        self.assertEqual(self.site.detail.call_count,count+1)
        self.assertIn('remote_observation',self.record('GOOD01'))
        self.assertFalse(bot.STOP.is_set())

    def test_verified_cache_permission_expiry_capacity_and_path_guards(self):
        clock=[0]
        self.s.clock=lambda:clock[0]
        for i in range(21):
            folder=tempfile.TemporaryDirectory(dir=self.tmp)
            artifact=self.artifact(folder.name,'10.1000/test')
            self.s.keep_verified(str(i),folder,artifact)
        self.assertEqual(len(self.s.partial),20)
        self.assertEqual(len(self.s.verified),20)
        self.assertNotIn('0',self.s.verified)
        self.s.verified['20']['sharing_policy']='user_requested_unverified'
        self.assertIsNone(self.s.take_verified('20',False))
        self.s.verified['19']['pdf']=str(Path(self.tmp)/'assist.sqlite')
        self.assertIsNone(self.s.take_verified('19',True))
        clock[0]=1801
        self.s.prune_partials()
        self.assertFalse(self.s.partial)
        self.assertFalse(self.s.verified)


if __name__ == '__main__':
    unittest.main()
