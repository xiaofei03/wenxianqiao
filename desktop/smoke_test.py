#!/usr/bin/env python3
"""Exercise the actual packaged app + engine without credentials/live uploads."""
import argparse
import json
import os
from pathlib import Path
import queue
import statistics
import subprocess
import threading
import time

DEFAULT_SCENES = ('login','compact','running','error','dark','recovery','personal','personal-result','request','request-compact','request-dark','providers','invitation','zotero','library','library-compact','library-dark','library-title','library-title-compact','library-title-dark','library-options','library-wide','library-stress','library-acceptance','library-filter','library-filter-empty','library-missing','sidebar-hidden','sidebar-hidden-error','sidebar-hidden-request','header-error-compact','sidebar-wide','logs-expanded','logs-tall','parity-request','parity-request-compact',
                  'theme-light','theme-dark','theme-login-compact','theme-pending-compact','theme-tall-light','theme-tall-dark','theme-celebration-light','theme-celebration-dark',
                  'help-details-unknown-compact','help-details-uploaded-compact','help-details-pending-compact','help-details-accepted-compact',
                  'help-details-updated-compact')
COLUMN_SCENES = ('columns-help','columns-help-compact','columns-library','columns-library-compact')

parser=argparse.ArgumentParser()
parser.add_argument('app',type=Path)
parser.add_argument('--output',required=True,type=Path)
parser.add_argument('--offscreen-window',action='store_true')
parser.add_argument('--scenes',help='Comma-separated focused UI scenes; omitted runs the full existing scene matrix')
args=parser.parse_args()
scenes = DEFAULT_SCENES if args.scenes is None else tuple(dict.fromkeys(value.strip() for value in args.scenes.split(',') if value.strip()))
unknown = set(scenes) - set(DEFAULT_SCENES + COLUMN_SCENES)
if not scenes or unknown:
    parser.error('Select known scenes: '+', '.join(DEFAULT_SCENES + COLUMN_SCENES))
args.output.mkdir(parents=True,exist_ok=True)
engine=args.app/'Contents/Resources/engine/helper-engine'
ui=args.app/'Contents/MacOS/AbleSciHelper'
# No development Python, Node, Codex paths, API keys or browser profile injection.
env={key:os.environ[key] for key in ('HOME','TMPDIR','USER','LOGNAME') if key in os.environ}
env['PATH']='/usr/bin:/bin:/usr/sbin:/sbin'
env['LANG']='en_US.UTF-8'
report={'engine':[],'ui':[],'live_uploads':0,'browser_used':False,
        'ui_matrix':'full' if args.scenes is None else 'focused','selected_scenes':list(scenes)}

# Packaged protocol checks must stay unlicensed and offline. Authorized PDF
# acquisition is exercised separately with an activated test installation.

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
        # No invitation: fail closed before account login or any paper lookup.
        p.stdin.write(json.dumps({'action':'login','username':'','password':'TEST_SECRET_NEVER_LOG'})+'\n')
        p.stdin.flush()
        event=until('state','needs_review')
        assert event['reason']=='invitation_required'
        p.stdin.write(json.dumps({'action':'personal_download','doi':'10.1234/desktop-fixture',
                                  'destination':str(args.output)})+'\n')
        p.stdin.flush()
        event=until('state','needs_review')
        assert event['reason']=='invitation_required'
        assert not list(args.output.rglob('*.pdf'))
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

for scene in scenes:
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
report['unlicensed_operations_blocked']=True
(args.output/'report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
print(json.dumps(report,ensure_ascii=False))
