#!/usr/bin/env python3
"""Exercise the actual packaged app + engine without credentials/live uploads."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import queue
import statistics
import subprocess
import threading
import time
from reportlab.pdfgen import canvas

parser=argparse.ArgumentParser()
parser.add_argument('app',type=Path)
parser.add_argument('--output',required=True,type=Path)
parser.add_argument('--offscreen-window',action='store_true')
args=parser.parse_args()
args.output.mkdir(parents=True,exist_ok=True)
engine=args.app/'Contents/Resources/engine/helper-engine'
ui=args.app/'Contents/MacOS/AbleSciHelper'
# No development Python, Node, Codex paths, API keys or browser profile injection.
env={key:os.environ[key] for key in ('HOME','TMPDIR','USER','LOGNAME') if key in os.environ}
env['PATH']='/usr/bin:/bin:/usr/sbin:/sbin'
env['LANG']='en_US.UTF-8'
report={'engine':[],'ui':[],'live_uploads':0,'browser_used':False}

# A cached, synthetic paper exercises the actual bundled subprocess, validator
# and filesystem publication without contacting a publisher or uploading anything.
doi='10.1234/desktop-fixture'
cache=args.output/'protocol'/'downloads'
metadata=cache/'metadata-cache'
metadata.mkdir(parents=True,exist_ok=True)
meta=dict(doi=doi,title='Desktop Download Fixture',authors=['Smith'],licenses=[],metadata_source='Crossref')
(metadata/(hashlib.sha256(doi.encode()).hexdigest()+'.json')).write_text(json.dumps(dict(at=time.time(),metadata=meta)))
pdf_folder=cache/'free_sources'/hashlib.sha256(doi.encode()).hexdigest()[:20]
pdf_folder.mkdir(parents=True,exist_ok=True)
pdf=pdf_folder/'fixture.pdf'
c=canvas.Canvas(str(pdf))
c.drawString(20,800,'Desktop Download Fixture Smith '+doi)
for _ in range(2):
    for y in range(40,750,20):
        c.drawString(20,y,'Synthetic test results methods evidence. '*3)
    c.showPage()
c.save()
pdf.with_suffix('.json').write_text(json.dumps(dict(source='publisher',source_url='https://example.org/fixture.pdf',source_version='publishedVersion')))
destination=args.output/'personal-output'
destination.mkdir(exist_ok=True)

for index in range(10):
    started=time.monotonic()
    p=subprocess.Popen([str(engine),'--data-dir',str(args.output/'protocol')],
                       stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True,env=env)
    replies=queue.Queue()
    def reader():
        for line in p.stdout:
            replies.put(json.loads(line))
    thread=threading.Thread(target=reader,daemon=True)
    thread.start()
    try:
        def until(kind, state=None):
            deadline=time.monotonic()+8
            while time.monotonic()<deadline:
                event=replies.get(timeout=max(.01,deadline-time.monotonic()))
                if event['type']==kind and (state is None or event.get('state')==state):
                    return event
            raise TimeoutError('no expected event')
        hello=until('hello')
        assert hello['ai_required'] is False and hello['browser_required'] is False
        until('state','signed_out')
        # Exercise actual protocol validation without a network call.
        p.stdin.write(json.dumps({'action':'login','username':'','password':'TEST_SECRET_NEVER_LOG'})+'\n')
        p.stdin.flush()
        event=until('state','needs_review')
        assert event['reason']=='credentials_required'
        p.stdin.write(json.dumps({'action':'personal_download','doi':'invalid','destination':str(args.output)})+'\n')
        p.stdin.flush()
        event=until('state','download_failed')
        assert event['reason']=='invalid_doi'
        p.stdin.write(json.dumps({'action':'personal_download','doi':doi,'destination':str(destination.absolute())})+'\n')
        p.stdin.flush()
        result=until('personal_result')
        saved=Path(result['path'])
        assert saved.parent==destination.resolve() and saved.read_bytes()==pdf.read_bytes()
        assert result['validation']=='verified' and result['pages']==2
        assert result['reused']==(index>0)
        assert not list((args.output/'protocol').rglob('assist.sqlite'))
        p.stdin.write('{"action":"shutdown"}\n');p.stdin.flush()
        until('bye')
        p.stdin.close()
        code=p.wait(timeout=8)
        assert code==0, p.stderr.read()
        report['engine'].append({'pass':True,'seconds':round(time.monotonic()-started,3)})
    finally:
        if p.poll() is None:
            p.terminate();p.wait(timeout=8)
        thread.join(timeout=2)

for scene in ('login','compact','running','error','dark','recovery','personal','personal-result','request','request-compact','request-dark','providers','zotero','library','library-compact','library-dark','library-title','library-title-compact','library-title-dark','library-options','library-wide','library-stress','library-acceptance','library-filter','library-filter-empty','library-missing','sidebar-hidden','sidebar-hidden-error','sidebar-hidden-request','header-error-compact','sidebar-wide','logs-expanded','logs-tall','parity-request','parity-request-compact'):
    folder=args.output/scene
    folder.mkdir(exist_ok=True)
    started=time.monotonic()
    run=subprocess.run([str(ui),'--self-test'],env={**env,'HELPER_TEST_DIR':str(folder),'HELPER_TEST_SCENE':scene,
                       'HELPER_TEST_UI_FIXTURE':str(Path(__file__).resolve().parent/'parity/ui-fixtures.json'),
                       **({'HELPER_TEST_PRESENT':'offscreen'} if args.offscreen_window else {}),
                       'HELPER_TEST_THEME':'dark' if 'dark' in scene else 'light'},
                       capture_output=True,text=True,timeout=20)
    checks=json.loads((folder/'ui-checks.json').read_text())
    assert run.returncode==0 and all(checks.values()), (scene,run.returncode,checks)
    assert (folder/'ui.png').stat().st_size>1000
    report['ui'].append({'scene':scene,'pass':True,'checks':checks,'seconds':round(time.monotonic()-started,3)})

for file in args.output.rglob('*.log'):
    assert 'TEST_SECRET_NEVER_LOG' not in file.read_text()
report['engine_median_seconds']=round(statistics.median(row['seconds'] for row in report['engine']),3)
report['secret_log_check']=True
report['personal_cached_fixture_end_to_end']=True
(args.output/'report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
print(json.dumps(report,ensure_ascii=False))
