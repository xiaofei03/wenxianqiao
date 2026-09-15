#!/usr/bin/env python3
"""Offline packaged-engine latency checks, using synthetic local tasks only."""
import argparse
import json
import os
from pathlib import Path
import queue
import statistics
import subprocess
import sys
import threading
import time

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
from library_tasks import Store

parser=argparse.ArgumentParser()
parser.add_argument('app',type=Path)
parser.add_argument('--output',required=True,type=Path)
args=parser.parse_args()
root=args.output.resolve()
if len(os.fsencode(root/'control.sock')) >= 104:
    parser.error('Choose a shorter --output directory: macOS Unix socket path limit is 103 bytes.')
root.mkdir(parents=True,exist_ok=True)
store=Store(root)
for i in range(1000):
    store.save(dict(id=f'{i:032x}',account='local',doi=f'10.1234/latency-{i}',
                    title=f'Synthetic latency fixture {i}',state='complete',mode='local',
                    created=i,path='',reserved=0))
store.close()
engine=args.app.resolve()/'Contents/Resources/engine/helper-engine'
env={k:os.environ[k] for k in ('HOME','USER','TMPDIR','LOGNAME') if k in os.environ}
env.update(PATH='/usr/bin:/bin:/usr/sbin:/sbin',LANG='en_US.UTF-8')
events=queue.Queue()
process=subprocess.Popen([str(engine),'--data-dir',str(root)],stdin=subprocess.PIPE,
                         stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,text=True,env=env)
def read():
    for line in process.stdout:
        events.put(json.loads(line))
reader=threading.Thread(target=read,daemon=True);reader.start()
def send(value):
    process.stdin.write(json.dumps(value)+'\n');process.stdin.flush()
def until(predicate):
    deadline=time.monotonic()+10
    while time.monotonic()<deadline:
        event=events.get(timeout=max(.01,deadline-time.monotonic()))
        if predicate(event):return event
    raise TimeoutError('fixture event missing')
try:
    until(lambda e:e['type']=='idle')
    send(dict(action='library_view',filter='all',page=0))
    until(lambda e:e['type']=='library_tasks')
    durations=[]
    for i in range(50):
        category='complete' if i%2==0 else 'missing_pdf'
        begin=time.perf_counter()
        send(dict(action='library_view',filter=category,page=0))
        event=until(lambda e:e['type']=='library_tasks' and e['filter']==category)
        durations.append((time.perf_counter()-begin)*1000)
        assert event['counts']['all']==1000 and len(event['tasks'])==100
    send(dict(action='mcp_config',enabled=True,request_settings=dict(enable_request=True,
              reward=10,point_cap=120,batch_cap=200,wait_minutes=5,fast=True,auto_reward=True)))
    until(lambda e:e['type']=='mcp_configured' and e['enabled'])
    begin=time.perf_counter();send(dict(action='shutdown'))
    until(lambda e:e['type']=='bye')
    assert process.wait(timeout=5)==0
    shutdown_ms=(time.perf_counter()-begin)*1000
    assert max(durations)<1000 and shutdown_ms<2000
    report=dict(synthetic_tasks=1000,filter_switches=50,
                filter_median_ms=round(statistics.median(durations),2),
                filter_max_ms=round(max(durations),2),idle_shutdown_with_mcp_ms=round(shutdown_ms,2),
                scope='Offline cached list; idle shutdown, not an in-flight paid upload',
                live_site_writes=0,live_zotero_writes=0)
    (root/'performance.json').write_text(json.dumps(report,indent=2),encoding='utf-8')
    print(json.dumps(report))
finally:
    if process.poll() is None:
        process.terminate();process.wait(timeout=10)
    reader.join(timeout=1)
