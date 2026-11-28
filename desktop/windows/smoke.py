"""Offline Windows-native acceptance probes; never logs credentials or calls sites."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import queue
import socket
import subprocess
import sys
import threading
import time
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT/'scripts'))
import platform_runtime as runtime
from personal_download import rename_exclusive
from library_mcp import validate_tool
from windows_control import WindowsServer, call


def run(output, engine=None):
    output = Path(output).resolve()
    output.mkdir(parents=True,exist_ok=True)
    runtime.protect_path(output)
    checks = {}
    native = os.name == 'nt'
    if native:
        private = output/'native-vault.dpapi'
        runtime.save_private_json(private,{'probe':'local-synthetic-value'},encrypted=True)
        assert runtime.load_private_json(private,encrypted=True) == {'probe':'local-synthetic-value'}
        assert b'local-synthetic-value' not in private.read_bytes()
        assert runtime.private_file(private)
        try:
            runtime.unseal(private.read_bytes()[:-10]+b'bad')
        except Exception:
            checks['dpapi_tamper_rejected'] = True
        else:
            raise AssertionError('corrupt_credentials_accepted')
        checks['native_dpapi_acl_roundtrip'] = True
    lock = (output/'probe.lock').open('a')
    other = (output/'probe.lock').open('a')
    try:
        runtime.lock_file(lock)
        try:
            runtime.lock_file(other)
        except BlockingIOError:
            checks['duplicate_instance_rejected'] = True
        else:
            raise AssertionError('duplicate_lock_accepted')
    finally:
        other.close()
        lock.close()
    source,target = output/'源文件.partial',output/'目标文件.pdf'
    source.write_bytes(b'first')
    rename_exclusive(source,target)
    source.write_bytes(b'second')
    try:
        rename_exclusive(source,target)
    except FileExistsError:
        pass
    else:
        raise AssertionError('file_overwritten')
    assert target.read_bytes() == b'first' and source.read_bytes() == b'second'
    checks['unicode_no_overwrite'] = True
    if native:
        path = output/'control.sock'
        executed = []
        server = WindowsServer(path,lambda c:executed.append(c) or {'ok':c['name']},validate_tool)
        try:
            info = runtime.load_private_json(server.path,encrypted=True)
            with socket.create_connection(('127.0.0.1',info['port']),timeout=3) as bad:
                bad.sendall(b'{"token":"wrong","name":"status","arguments":{}}\n')
                assert bad.recv(100) == b''
            assert not executed
            assert call(path,'status',{}) == {'ok':'status'}
            checks['native_authenticated_mcp'] = True
        finally:
            server.close()
    command = [str(engine)] if engine else [sys.executable,str(ROOT/'scripts/desktop_worker.py')]
    root = output/'engine-data'
    env = dict(os.environ,PYTHONUTF8='1')
    for key in ('SCANSCI_EMAIL','OPENALEX_API_KEY','ELSEVIER_API_KEY','CORE_API_KEY','SEMANTIC_SCHOLAR_API_KEY','BOOKBRIDGE_LOOKUP_STATE'):
        env.pop(key,None)
    started = time.perf_counter()
    child = subprocess.Popen(command+['--data-dir',str(root)],stdin=subprocess.PIPE,stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,env=env,**runtime.hidden_process())
    events = queue.Queue()
    def read():
        for line in child.stdout:
            events.put(json.loads(line))
    reader = threading.Thread(target=read,daemon=True)
    reader.start()
    def until(kind):
        deadline = time.monotonic()+15
        while time.monotonic() < deadline:
            event = events.get(timeout=max(.01,deadline-time.monotonic()))
            if event['type'] == kind:
                return event
        raise TimeoutError(kind)
    try:
        until('idle')
        ready = time.perf_counter()-started
        child.stdin.write(json.dumps(dict(action='configure',SCANSCI_EMAIL='offline@example.invalid')).encode()+b'\n')
        child.stdin.flush()
        until('configured')
        until('idle')
        checks['packaged_protocol_utf8_configuration'] = True
        stop = time.perf_counter()
        child.stdin.write(b'{"action":"shutdown"}\n')
        child.stdin.flush()
        child.stdin.close()
        until('bye')
        assert child.wait(timeout=10) == 0
        stopped = time.perf_counter()-stop
        checks['graceful_engine_exit'] = True
    finally:
        if child.poll() is None:
            child.terminate()  # Only this synthetic test child, never the installed app.
            child.wait(timeout=10)
        reader.join(timeout=2)
        child.stdout.close()
    mcp = subprocess.run(command+['mcp',str(output/'unconnected.sock')],input=b'{"jsonrpc":"2.0","id":1,"method":"tools/list"}\n',
        stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,env=env,timeout=15,**runtime.hidden_process())
    assert mcp.returncode == 0 and {t['name'] for t in json.loads(mcp.stdout)['result']['tools']} == {'status','list_tasks','list_collections','submit_dois','cancel_task','retry_task','reconcile_tasks','archive_tasks','restore_tasks','set_followup_paused'}
    checks['packaged_mcp_tool_schema'] = True
    report = dict(platform=sys.platform,windows_native=native,checks=checks,engine_ready_seconds=round(ready,3),
        idle_shutdown_seconds=round(stopped,3),live_site_writes=0,live_zotero_writes=0)
    runtime.save_private_json(output/'report.json',report)
    return report


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--engine',type=Path)
    parser.add_argument('--output',type=Path,required=True)
    args = parser.parse_args()
    print(json.dumps(run(args.output,args.engine),ensure_ascii=False,indent=2))
