"""Bounded command framing and OS-native pipe reads. No secret-bearing logs."""
import json
import os
import select
import sys

LIMIT = 16384


def pipe_reader(fd, closing):
    if os.name != 'nt':
        def read():
            if not select.select([fd], [], [], .2)[0]:
                return None
            return os.read(fd, LIMIT + 1)
        return read, lambda: None
    # Read the actual Windows byte pipe, not CRT text-mode stdin. Peek keeps
    # shutdown interruptible; zero-byte writes are not mistaken for pipe EOF.
    import msvcrt
    import win32api
    import win32con
    import win32file
    import win32pipe
    process = win32api.GetCurrentProcess()
    handle = win32api.DuplicateHandle(process, msvcrt.get_osfhandle(fd), process,
                                     0, False, win32con.DUPLICATE_SAME_ACCESS)
    def read():
        try:
            _, available, _ = win32pipe.PeekNamedPipe(handle, 0)
            if not available:
                closing.wait(.05)
                return None
            _, data = win32file.ReadFile(handle, min(available, LIMIT + 1))
            return bytes(data) or None
        except Exception as exc:
            if getattr(exc, 'winerror', None) in (109, 232):
                return b''
            raise
    return read, handle.Close


def read_commands(worker, read=None):
    """EOF/errors are transport failures unless shutdown was explicitly requested."""
    pending = b''
    close = lambda: None
    interruptions = 0
    try:
        if read is None:
            read, close = pipe_reader(sys.stdin.fileno(), worker.closing)
        while not worker.closing.is_set():
            try:
                chunk = read()
            except InterruptedError as exc:
                interruptions += 1
                if interruptions > 3:
                    worker.control_failed('control_read_failed', exc)
                    return
                worker.lifecycle('control_read_interrupted', attempt=interruptions)
                worker.closing.wait(.05)
                continue
            if chunk is None:
                continue
            interruptions = 0
            if not chunk:
                if not worker.closing.is_set():
                    worker.control_failed('control_truncated' if pending else 'control_eof')
                return
            pending += chunk
            while b'\n' in pending:
                line, pending = pending.split(b'\n', 1)
                if len(line) > LIMIT:
                    worker.control_failed('command_too_large')
                    return
                try:
                    command = json.loads(line)
                except (ValueError, UnicodeError):
                    worker.emit('error', reason='invalid_command')
                    continue
                worker.accept(command)
                if worker.closing.is_set():
                    return
            if len(pending) > LIMIT:
                worker.control_failed('command_too_large')
                return
    except Exception as exc:
        if not worker.closing.is_set():
            worker.control_failed('control_read_failed', exc)
    finally:
        close()


def diagnostic_event(path, stage, **fields):
    """Persist ONLY codes/numbers, bounded to two 128 KiB segments; never payloads."""
    import re
    import time
    from pathlib import Path
    event = dict(at=time.time(), stage=stage)
    for key in ('reason', 'error_type', 'errno', 'winerror', 'exit_code', 'crashed',
                'attempt', 'bytes', 'source', 'pid'):
        value = fields.get(key)
        if isinstance(value, (int, bool)) or (isinstance(value, str) and
                re.fullmatch(r'[A-Za-z0-9_.:-]{1,100}', value)):
            event[key] = value
    try:
        with _DIAGNOSTIC_LOCK:
            path = Path(path)
            if path.exists() and path.stat().st_size > 128 * 1024:
                os.replace(path, path.with_suffix('.previous.jsonl'))
            with path.open('a', encoding='utf-8') as stream:
                stream.write(json.dumps(event, ensure_ascii=True) + '\n')
    except OSError:
        pass
    return event


import threading
_DIAGNOSTIC_LOCK = threading.Lock()
