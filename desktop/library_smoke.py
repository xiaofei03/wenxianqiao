#!/usr/bin/env python3
"""Packaged persistent-queue + MCP check. Synthetic cached PDF, no site calls.

All data lives under --output. No installed app or user Zotero is touched.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import queue
import subprocess
import sys
import threading
import time

from reportlab.pdfgen import canvas
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
from library_tasks import Store

parser=argparse.ArgumentParser()
parser.add_argument('app',type=Path)
parser.add_argument('--output',required=True,type=Path)
args=parser.parse_args()
root=args.output.resolve(); root.mkdir(parents=True,exist_ok=True)
stage=root/'library-staging'/('a'*32)
cache=stage/'metadata-cache'; cache.mkdir(parents=True,exist_ok=True)
doi='10.1234/persistent-fixture'
meta=dict(doi=doi,title='Persistent Queue Fixture',authors=['Smith'],licenses=[],metadata_source='Crossref')
(cache/(hashlib.sha256(doi.encode()).hexdigest()+'.json')).write_text(json.dumps(dict(at=time.time(),metadata=meta)))
pdfdir=stage/'free_sources'/hashlib.sha256(doi.encode()).hexdigest()[:20]; pdfdir.mkdir(parents=True,exist_ok=True)
pdf=pdfdir/'fixture.pdf'; c=canvas.Canvas(str(pdf))
c.drawString(20,800,meta['title']+' Smith '+doi)
for _ in range(2):
    for y in range(40,750,20): c.drawString(20,y,'Synthetic methods results references. '*3)
    c.showPage()
c.save(); digest=hashlib.sha256(pdf.read_bytes()).hexdigest()
pdf.with_suffix('.json').write_text(json.dumps(dict(source='publisher',source_url='https://example.org/fixture.pdf',source_version='publishedVersion')))
destination=root/'output'; destination.mkdir(exist_ok=True)
store=Store(root)
store.save(dict(id='a'*32,batch='b'*32,batch_cap=50,batch_size=1,account='local',doi=doi,
                mode='local',collection='',destination=str(destination),binding={},paid=False,
                settings=dict(reward=10,cap=50,seconds=300,fast=False),state='queued',created=time.time(),
                next_check=time.time(),reserved=0,failures=0))
store.close()
engine=args.app.resolve()/'Contents/Resources/engine/helper-engine'
env={k:os.environ[k] for k in ('HOME','USER','TMPDIR','LOGNAME') if k in os.environ}
env.update(PATH='/usr/bin:/bin:/usr/sbin:/sbin',LANG='en_US.UTF-8')
checks={}
for run in range(2):
    process=subprocess.Popen([str(engine),'--data-dir',str(root)],stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True,env=env)
    events=queue.Queue()
    def read():
        for line in process.stdout: events.put(json.loads(line))
    reader=threading.Thread(target=read,daemon=True); reader.start()
    def send(command): process.stdin.write(json.dumps(command)+'\n'); process.stdin.flush()
    def until(predicate):
        deadline=time.monotonic()+20
        while time.monotonic()<deadline:
            event=events.get(timeout=max(.01,deadline-time.monotonic()))
            if predicate(event): return event
        raise TimeoutError('missing_event')
    try:
        until(lambda e:e['type']=='idle')
        send(dict(action='configure',SCANSCI_EMAIL='fixture@example.org',CORE_API_KEY='CORE_TEST_SECRET_NEVER_LOG'))
        until(lambda e:e['type']=='configured')
        checks['packaged_core_configuration']=True
        event=until(lambda e:e['type']=='library_tasks' and any(r['state']=='complete' for r in e['tasks']))
        checks['durable_complete_'+str(run)]=True
        send(dict(action='shutdown'))
        until(lambda e:e['type']=='bye')
        assert process.wait(timeout=10)==0
    finally:
        if process.poll() is None: process.terminate(); process.wait(timeout=10)
        reader.join(timeout=2)
files=list(destination.glob('*.pdf'))
assert len(files)==1 and hashlib.sha256(files[0].read_bytes()).hexdigest()==digest
checks['single_pdf_after_restart']=True
assert not list(stage.rglob('*.pdf'))
checks['staging_pdfs_removed']=True
messages=[dict(jsonrpc='2.0',id=1,method='initialize',params=dict(protocolVersion='2025-06-18')),
          dict(jsonrpc='2.0',method='notifications/initialized'),dict(jsonrpc='2.0',id=2,method='tools/list')]
mcp=subprocess.run([str(engine),'mcp',str(root/'unconnected.sock')],input=''.join(json.dumps(m)+'\n' for m in messages),capture_output=True,text=True,env=env,timeout=10)
replies=[json.loads(line) for line in mcp.stdout.splitlines()]
assert mcp.returncode==0 and len(replies)==2 and {t['name'] for t in replies[1]['result']['tools']}=={'status','list_tasks','list_collections','submit_dois','cancel_task','retry_task','reconcile_tasks','archive_tasks','restore_tasks','set_followup_paused'}
checks['packaged_mcp_stdio']=True
assert all('CORE_TEST_SECRET_NEVER_LOG' not in p.read_text() for p in root.rglob('*.log'))
checks['core_key_not_logged']=True
report=dict(checks=checks,live_site_writes=0,live_zotero_writes=0)
(root/'report.json').write_text(json.dumps(report,indent=2))
print(json.dumps(report))
