import json
from pathlib import Path
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch

import assist_bot as bot
from help_scheduler import Scheduler


class ContinuousTests(unittest.TestCase):
    def setUp(self):
        bot.STOP.clear()
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.ledger = bot.Ledger(self.tmp.name)
        self.addCleanup(self.ledger.db.close)
        self.addCleanup(bot.STOP.clear)
        self.site = MagicMock()
        self.site.detail.side_effect = lambda ident: dict(id=ident,title=ident,doi='10.1234/'+ident,
            state='waiting',special=False,owner='OTHER')
        self.s = Scheduler(self.site,self.ledger,True)
        self.s.tick = MagicMock()

    def args(self, workers=3, live=False):
        return SimpleNamespace(continuous=True,scheduler=self.s,ephemeral_papers=True,
            lookup_workers=workers,allow_upload=live,lookup_seconds=25,own_user_id='ME',
            upload_host=[],max_daily_uploads=100,max_total_attempts=100,continue_uncertain=True)

    def test_refill_before_slow_peer_and_before_upload(self):
        third_started = threading.Event()
        slow_released = threading.Event()
        self.s.add([{'id':'C'}],'new')
        def lookup(root,doi,*_):
            if doi.endswith('/A'):
                if not third_started.wait(2): raise AssertionError('batch barrier')
                slow_released.wait(2)
            elif doi.endswith('/B'):
                time.sleep(.03)
            else:
                third_started.set()
            return dict(status='ready',doi=doi)
        def upload(site,ledger,item,*_):
            if item['id']=='B':
                self.assertTrue(third_started.wait(2), 'refill must precede upload')
                slow_released.set()
            ledger.save(item['id'],'uploaded',{})
        with patch('assist_bot.lookup_child',side_effect=lookup), patch('assist_bot.upload',side_effect=upload):
            bot.process_candidates(self.site,self.ledger,[{'id':'A'},{'id':'B'}],time.monotonic()+10,self.args(2,True))
        self.assertEqual(self.ledger.summary(),{'uploaded':3})
        self.assertEqual(list(Path(self.tmp.name).glob('help-run-*')),[])

    def test_three_workers_bounded_and_each_file_released(self):
        mutex=threading.Lock()
        counts=[0,0,0]
        roots=[]
        self.s.add([{'id':str(i)} for i in range(18)],'new')
        def lookup(root,doi,*_):
            with mutex:
                counts[0]+=1; counts[1]=max(counts[1],counts[0])
                roots.append(Path(root))
                counts[2]=max(counts[2],sum(p.exists() for p in roots))
            Path(root,'partial.pdf').write_bytes(b'x'*1024)
            time.sleep(.035)
            with mutex: counts[0]-=1
            return dict(status='no_verified_pdf',doi=doi)
        with patch('assist_bot.lookup_child',side_effect=lookup):
            bot.process_candidates(self.site,self.ledger,[],time.monotonic()+10,self.args())
        self.assertEqual(counts[1],3)
        self.assertLessEqual(counts[2],4)
        self.assertEqual(len(roots),18)
        self.assertFalse(any(p.exists() for p in roots))
        self.assertEqual(len(self.s.active_ids),0)

    def test_cap_stops_uploads_even_with_prefetched_results(self):
        self.s.add([{'id':str(i)} for i in range(12)],'new')
        args=self.args(live=True); args.max_total_attempts=1
        def upload(site,ledger,item,*_):
            ledger.save(item['id'],'posting_uncertain',{})
            ledger.save(item['id'],'uploaded',{})
        with patch('assist_bot.lookup_child',side_effect=lambda root,doi,*_:dict(status='ready',doi=doi)), \
             patch('assist_bot.upload',side_effect=upload) as post:
            bot.process_candidates(self.site,self.ledger,[],time.monotonic()+10,args)
        self.assertEqual(post.call_count,1)
        self.assertEqual(list(Path(self.tmp.name).glob('help-run-*')),[])

    def test_active_request_not_requeued_while_ready_uploading(self):
        self.s.active_ids.add('A')
        self.ledger.save('A','ready',{})
        self.s.add([{'id':'A'}],'new')
        self.assertEqual(self.s.take(),[])

    def test_controlled_two_vs_three_timing(self):
        timings={}
        for workers in (2,3):
            self.s=Scheduler(self.site,self.ledger,False)
            self.s.tick=MagicMock()
            self.s.add([{'id':f'{workers}-{i}'} for i in range(12)],'new')
            def lookup(root,doi,*_):
                time.sleep(.08)
                return dict(status='no_verified_pdf',doi=doi)
            started=time.monotonic()
            with patch('assist_bot.lookup_child',side_effect=lookup):
                bot.process_candidates(self.site,self.ledger,[],started+10,self.args(workers))
            timings[workers]=round(time.monotonic()-started,3)
        # Report only; noisy host timings must not masquerade as site speed proof.
        print('CONTROLLED_PIPELINE_SECONDS='+json.dumps(timings),flush=True)
        self.assertEqual(sum(self.ledger.summary().values()),24)
