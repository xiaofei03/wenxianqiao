import tempfile
import unittest
import time
import threading
from types import SimpleNamespace
from unittest.mock import Mock, patch
import assist_bot as bot
from help_scheduler import Scheduler
from publisher_priority import lower_bound, priority_weight

class PriorityTests(unittest.TestCase):
    def setUp(self):
        bot.STOP.clear()
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.ledger=bot.Ledger(self.tmp.name)
        self.addCleanup(self.ledger.db.close)
        self.now=0
        self.s=Scheduler(Mock(),self.ledger,False,lambda:self.now)
        self.addCleanup(self.s.close)

    def test_aging_not_reset_by_repoll(self):
        self.s.add([{'id':'A'}],'new')
        self.now=61
        self.s.add([{'id':'A'},{'id':'B'}],'new')
        self.assertNotIn('A',self.s.new)
        self.assertEqual(self.s.old['A']['discovered_at'],0)
        self.assertEqual(self.s.take(1,fresh_only=True)[0]['id'],'B')

    def test_direct_hint_priority_and_exploration(self):
        self.s.add([{'id':'A'},{'id':'B','pdf_hint':True}],'new')
        self.s.add([{'id':'old'}],'old')
        self.assertEqual(self.s.take(1)[0]['id'],'B')
        self.s.turn=4
        self.assertEqual(self.s.take(1)[0]['id'],'old')

    def test_publisher_doi_dedup_and_conservative_threshold(self):
        stats=self.s.publisher_stats
        for i in range(50):
            stats.record('10.1234/'+str(i),'Publisher','ready',2)
        stats.record('10.1234/0','Publisher','ready',2,True)
        row=stats.summary()['publisher']
        self.assertEqual(row['samples'],50)
        self.assertEqual(row['uploaded'],1)
        self.assertTrue(row['high_confidence'])
        self.assertLess(lower_bound(9,10),.9)
        stats.record('10.1234/skip','Publisher','skip_answered',2)
        self.assertEqual(stats.summary()['publisher']['samples'],50)

    def test_old_tasks_cannot_fill_all_three_slots(self):
        site=Mock()
        site.detail.side_effect=lambda ident:dict(id=ident,doi='10.1234/'+ident,title=ident,state='waiting',owner='OTHER',special=False)
        self.s.site=site
        self.s.tick=Mock()
        args=SimpleNamespace(scheduler=self.s,continuous=True,ephemeral_papers=True,lookup_workers=3,
                             allow_upload=False,lookup_seconds=25,own_user_id='ME')
        active=[0,0]; lock=threading.Lock()
        def lookup(*args):
            with lock:
                active[0]+=1; active[1]=max(active)
            time.sleep(.03)
            with lock: active[0]-=1
            return {'status':'no_verified_pdf'}
        with patch('assist_bot.lookup_child',side_effect=lookup):
            bot.process_candidates(site,self.ledger,[dict(id=str(i),lane='old') for i in range(5)],time.monotonic()+10,args)
        self.assertEqual(active[1],2)

    def test_weights_are_bounded_and_shrink_small_samples(self):
        self.assertEqual(priority_weight({}),0)
        self.assertLess(priority_weight(dict(samples=1,pdf_rate=1)),.2)
        self.assertLess(priority_weight(dict(samples=10000,pdf_rate=1)),5)
        self.assertGreater(priority_weight(dict(samples=10000,pdf_rate=0)),-5)

    def test_publisher_weight_does_not_override_direct_pdf_or_aging(self):
        self.s.performance={'good':dict(samples=100,pdf_rate=1),'bad':dict(samples=100,pdf_rate=0)}
        direct=dict(id='direct',pdf_hint=True,publisher_hint='bad',discovered_at=0)
        favored=dict(id='favored',publisher_hint='good',discovered_at=0)
        self.assertGreater(self.s.rank(direct),self.s.rank(favored))
        self.now=40
        old=dict(id='old',publisher_hint='bad',discovered_at=0)
        fresh=dict(favored,discovered_at=40)
        self.assertGreater(self.s.rank(old),self.s.rank(fresh))
