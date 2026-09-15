#!/usr/bin/env python3
"""Offline old/new waste benchmark. Never predicts real-world hit rate.

Compare the exact requested git revision against current Python source using
fixed timeout arrivals, a synthetic HTML body and a PDF reuse statistics record.
All HTTP is mocked; no credentials, user database or remote writes are used.
"""
import argparse
import inspect
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import types
from unittest.mock import MagicMock, patch

repo = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(repo/'scripts'))
import free_sources
import lookup_state
import publisher_priority


def baseline(name, revision):
    source = subprocess.check_output(['git','show',revision+':scripts/'+name+'.py'],cwd=repo,text=True)
    module = types.ModuleType('baseline_'+name)
    exec(compile(source,name+'.py','exec'),module.__dict__)
    return module


def failing_provider(source_module, state_module):
    now = [1000.0]
    attempts = []
    def timeout(*args,**kwargs):
        attempts.append(now[0])
        now[0] += 8
        raise TimeoutError('fixture')
    with tempfile.TemporaryDirectory() as root, patch.dict(os.environ,{},clear=True), \
         patch('time.time',side_effect=lambda:now[0]), \
         patch('time.monotonic',side_effect=lambda:now[0]), \
         patch.object(source_module,'download_bytes',side_effect=timeout):
        outcomes = {}
        for index in range(47):
            now[0] = 1000+index*12
            source = source_module.FreeSources(root,config={})
            source.shared = state_module.LookupState(Path(root)/'shared')
            events = []
            source.fetch('unpaywall','https://api.unpaywall.org/v2/fixture',{},now[0]+8,events)
            state = events[-1]['status']
            outcomes[state] = outcomes.get(state,0)+1
        return dict(tasks=47,request_attempts=len(attempts),
                    accumulated_simulated_socket_seconds=8*len(attempts),outcomes=outcomes)


def html_read(module):
    body = b'<!DOCTYPE html><html>'+b'x'*(1024*1024)
    position = [0]
    response = MagicMock()
    response.__enter__.return_value = response
    response.status = 200
    response.headers = {'Content-Type':'text/html'}
    response.geturl.return_value = 'https://example.org/fixture'
    def read(size):
        chunk = body[position[0]:position[0]+size]
        position[0] += len(chunk)
        return chunk
    response.read1.side_effect = read
    with patch.object(module.request,'build_opener') as opener:
        opener.return_value.open.return_value = response
        options = {'expect_pdf':True} if 'expect_pdf' in inspect.signature(module._download_bytes).parameters else {}
        try:
            module._download_bytes('https://example.org/fixture',{},float('inf'),2*1024*1024,2,**options)
        except ValueError as error:
            assert type(error).__name__ == 'NotPDFResponse'
    return dict(response_bytes=len(body),read_bytes=position[0],read_calls=response.read1.call_count)


def reuse_stats(module):
    db = sqlite3.connect(':memory:')
    try:
        stats = module.PublisherStats(db)
        stats.record('10.1234/fixture','Fixture','ready',14.54)
        options = {'reused':True} if 'reused' in inspect.signature(stats.record).parameters else {}
        stats.record('10.1234/fixture','Fixture','ready',0,True,**options)
        return stats.summary()['fixture']
    finally:
        db.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--baseline',default='b5f3c31')
    parser.add_argument('--output',type=Path,required=True)
    args = parser.parse_args()
    old_source = baseline('free_sources',args.baseline)
    report = dict(baseline=args.baseline,scope='Offline synthetic comparison; not a live hit-rate or end-to-end speed estimate',
                  live_requests=0,live_writes=0,points_spent=0)
    report['failing_provider'] = dict(old=failing_provider(old_source,baseline('lookup_state',args.baseline)),
                                     new=failing_provider(free_sources,lookup_state))
    report['html_pdf_response'] = dict(old=html_read(old_source),new=html_read(free_sources))
    report['reuse_lookup_statistics'] = dict(old=reuse_stats(baseline('publisher_priority',args.baseline)),
                                             new=reuse_stats(publisher_priority))
    assert report['failing_provider']['new']['request_attempts'] < report['failing_provider']['old']['request_attempts']
    assert report['html_pdf_response']['new']['read_bytes'] < report['html_pdf_response']['old']['read_bytes']
    assert report['reuse_lookup_statistics']['new']['mean_seconds'] == 14.54
    args.output.parent.mkdir(parents=True,exist_ok=True)
    args.output.write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps(report,ensure_ascii=False))


if __name__ == '__main__': main()
