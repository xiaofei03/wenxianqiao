"""Exercise the frozen engine through Qt's real command pipe, entirely offline."""
import argparse
import json
import os
from pathlib import Path
import sys
import time
from PySide6.QtCore import QCoreApplication, QProcess

ROOT = Path(__file__).resolve().parents[2]


def run(output, engine=None, hold=20):
    app = QCoreApplication.instance() or QCoreApplication([])
    output = Path(output).resolve()
    output.mkdir(parents=True,exist_ok=False)
    command = [str(engine)] if engine else [sys.executable,str(ROOT/'scripts/desktop_worker.py')]
    checks = {}
    started = time.monotonic()
    child = QProcess()
    events = []
    pending = b''
    stderr_bytes = 0
    def stdout():
        nonlocal pending
        pending += bytes(child.readAllStandardOutput())
        while b'\n' in pending:
            line,pending = pending.split(b'\n',1)
            events.append(json.loads(line))
    def stderr():
        nonlocal stderr_bytes
        stderr_bytes += len(bytes(child.readAllStandardError()))
    child.readyReadStandardOutput.connect(stdout)
    child.readyReadStandardError.connect(stderr)
    def until(predicate,timeout=20):
        end = time.monotonic()+timeout
        while time.monotonic()<end:
            app.processEvents()
            if predicate():return
            if child.state()==QProcess.NotRunning:
                raise AssertionError('engine_exited_before_expected_event')
            time.sleep(.01)
        raise TimeoutError('lifecycle_event_timeout')
    def send(value):
        body = json.dumps(value,ensure_ascii=False).encode()+b'\n'
        assert child.write(body)==len(body)
    def saw(kind,after=0):
        return any(e['type']==kind for e in events[after:])
    try:
        child.start(command[0],command[1:]+['--offline-probe','--data-dir',str(output/'probe-data')])
        until(lambda:saw('idle'))
        # Match GUI's QProcess pipe; test multiple writes and split UTF-8 bytes.
        body=json.dumps(dict(action='configure',SCANSCI_EMAIL='offline@example.invalid',note='中文'),ensure_ascii=False).encode()+b'\n'
        split=body.index('中文'.encode())+1
        child.write(body[:split]); app.processEvents(); child.write(body[split:])
        until(lambda:saw('configured'))
        until(lambda:events[-1]['type']=='idle')
        checks['qt_pipe_fragmented_utf8'] = True
        for cycle in range(3):
            begin=len(events)
            send(dict(action='start',hours=.03,allow_upload=False,max_uploads=1))
            until(lambda:sum(e['type']=='probe_lookup' for e in events[begin:])==3,30)
            alive_until=time.monotonic()+(hold if cycle==0 else 1)
            until(lambda:time.monotonic()>=alive_until,hold+5)
            assert not any(e.get('state') in ('stopped','completed') for e in events[begin:])
            send(dict(action='stop',source='ui_stop'))
            until(lambda:saw('idle',begin))
            assert child.state()==QProcess.Running
            assert any(e.get('state')=='stopped' and e.get('reason')=='ui_stop' for e in events[begin:])
        checks['nine_real_lookup_children_parent_stays_alive'] = True
        checks['three_start_stop_restart_cycles'] = True
        begin=len(events)
        send(dict(action='start',hours=.03,allow_upload=False,max_uploads=1))
        until(lambda:any(e.get('state')=='running' for e in events[begin:]))
        stop=time.monotonic()
        send(dict(action='shutdown',source='ui_close'))
        child.closeWriteChannel()
        end=time.monotonic()+15
        while child.state()!=QProcess.NotRunning and time.monotonic()<end:
            app.processEvents(); time.sleep(.01)
        assert child.state()==QProcess.NotRunning and child.exitCode()==0
        assert child.exitStatus()==QProcess.NormalExit and stderr_bytes==0
        checks['close_during_active_run_graceful'] = True
        shutdown_seconds=round(time.monotonic()-stop,3)
        events.clear();pending=b''
        child.start(command[0],command[1:]+['--offline-probe','--data-dir',str(output/'broken-pipe')])
        until(lambda:saw('idle'))
        child.closeWriteChannel()
        end=time.monotonic()+10
        while child.state()!=QProcess.NotRunning and time.monotonic()<end:
            app.processEvents();time.sleep(.01)
        assert child.state()==QProcess.NotRunning and child.exitCode()==74
        assert any(e.get('reason')=='control_eof' for e in events)
        checks['unexpected_eof_diagnostic_and_nonzero_exit'] = True
    finally:
        if child.state()!=QProcess.NotRunning:
            child.kill();child.waitForFinished(5000)  # This synthetic probe only.
    report=dict(platform=sys.platform,windows_native=os.name=='nt',frozen_engine=bool(engine),checks=checks,
                continuous_hold_seconds=hold,busy_shutdown_seconds=shutdown_seconds,
                total_seconds=round(time.monotonic()-started,3),live_network_calls=0,live_uploads=0)
    (output/'report.json').write_text(json.dumps(report,indent=2),encoding='utf-8')
    print(json.dumps(report,indent=2),flush=True)
    return report


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('--engine',type=Path)
    parser.add_argument('--output',required=True,type=Path)
    parser.add_argument('--hold',type=int,default=20)
    args=parser.parse_args()
    run(args.output,args.engine,args.hold)
