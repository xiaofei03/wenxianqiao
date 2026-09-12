#!/usr/bin/env python3
"""Reproducible offline old/new retrieval benchmark; all external IO is mocked."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import types
from unittest.mock import Mock, patch

repo=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(repo/'scripts'))
import assist_bot
import free_sources
from test_lookup_deep import race


def baseline(name, ref):
    source=subprocess.check_output(['git','show',ref+':scripts/'+name+'.py'],cwd=repo,text=True)
    module=types.ModuleType('baseline_'+name)
    module.__file__=str(repo/'scripts'/name)+'.py'
    exec(compile(source,module.__file__,'exec'),module.__dict__)
    return module


def ready_delay(bot):
    with tempfile.TemporaryDirectory() as folder:
        ledger=bot.Ledger(folder)
        done_at=[]; upload_at=[]
        site=Mock()
        def detail(ident):
            if ident!='A': time.sleep(.06)
            return dict(id=ident,title=ident,doi='10.1234/'+ident,state='waiting' if ident=='A' else 'closed',
                        special=False,owner='OTHER',inactive_reason='skip_closed')
        site.detail.side_effect=detail
        def lookup(*args,**kwargs):
            time.sleep(.015); done_at.append(time.monotonic())
            return dict(status='ready',doi='10.1234/A')
        def upload(site,ledger,item,*args):
            upload_at.append(time.monotonic()); ledger.save(item['id'],'uploaded',{})
        args=types.SimpleNamespace(continuous=False,ephemeral_papers=True,lookup_workers=2,
            lookup_seconds=25,allow_upload=True,own_user_id='ME',upload_host=[],max_daily_uploads=100,
            max_total_attempts=100,continue_uncertain=True)
        bot.STOP.clear()
        try:
            with patch.object(bot,'lookup_child',side_effect=lookup), patch.object(bot,'upload',side_effect=upload), \
                 patch.object(bot,'progress'):
                bot.process_candidates(site,ledger,[dict(id='A')]+[dict(id=str(i)) for i in range(8)],time.monotonic()+10,args)
            assert ledger.summary()=={'uploaded':1,'skip_closed':8}
            return round(upload_at[0]-done_at[0],4)
        finally:
            ledger.db.close()


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--baseline',default='028d446')
    parser.add_argument('--output',required=True,type=Path)
    args=parser.parse_args()
    old_sources=baseline('free_sources',args.baseline)
    old_bot=baseline('assist_bot',args.baseline)
    report=dict(baseline=args.baseline,scope='Synthetic deterministic timings; not a live hit-rate estimate',
                live_site_writes=0,points_spent=0)
    with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ,{},clear=True):
        old,elapsed_old=race(old_sources.FreeSources(folder+'/old',{}),delay=1.2)
        with patch.dict(os.environ,{'BOOKBRIDGE_RESULT_FILE':folder+'/result.json'}):
            new,elapsed_new=race(free_sources.FreeSources(folder+'/new',{}),delay=1.2)
            time.sleep(1.3)  # Fixture thread cleanup only, outside measured time.
        assert old['validation']['status']==new['validation']['status']=='verified'
        assert elapsed_new < elapsed_old*.65
        report['fast_pdf_seconds']=dict(old=round(elapsed_old,4),new=round(elapsed_new,4))
        old_wait,new_wait=ready_delay(old_bot),ready_delay(assist_bot)
        assert new_wait < old_wait*.5
        report['ready_behind_stale_details_seconds']=dict(old=old_wait,new=new_wait)
    args.output.parent.mkdir(parents=True,exist_ok=True)
    args.output.write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps(report,ensure_ascii=False))


if __name__=='__main__': main()
