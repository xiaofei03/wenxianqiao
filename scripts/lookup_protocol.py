"""Publish a final lookup result before CPython waits for losing network threads.

Only dedicated read-only subprocesses use this protocol. The parent reaps that
child before touching its private files. A unique path prevents stale results.
"""
import json
import os
from pathlib import Path
import uuid


def child_environment(root):
    root = Path(root)
    result = root/('result-'+uuid.uuid4().hex+'.json')
    env = {k:v for k,v in os.environ.items() if k not in ('ABLESCI_PASSWORD','ABLESCI_USERNAME')}
    env['BOOKBRIDGE_RESULT_FILE'] = str(result)
    env['BOOKBRIDGE_PARALLEL_METADATA'] = '1'
    env.setdefault('BOOKBRIDGE_LOOKUP_STATE', str(root.parent/'lookup-shared-v1'))
    return env, result


def publish(result):
    target = os.environ.get('BOOKBRIDGE_RESULT_FILE')
    if target:
        path = Path(target)
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        temporary = path.with_suffix('.tmp')
        with temporary.open('x', encoding='utf-8') as stream:
            json.dump(result, stream)
        os.replace(temporary, path)


def read_result(path):
    try:
        if path.stat().st_size > 1024*1024:
            return None
        value = json.loads(path.read_text(encoding='utf-8'))
        return value if isinstance(value,dict) else None
    except (OSError, ValueError):
        return None


def release_child_slots(env, result_path):
    import sqlite3
    from lookup_state import LookupState
    folder = env.get('BOOKBRIDGE_LOOKUP_STATE')
    if folder and (Path(folder)/'lookup.sqlite').is_file():
        try:
            LookupState(folder).release_child(result_path)
        except (OSError, sqlite3.Error):
            pass  # Expiring leases are a bounded fallback if disk IO fails.
