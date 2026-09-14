"""Personal DOI downloads. No AbleSci session, upload ledger or sharing gate."""
import ctypes
import errno
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import time
from platform_runtime import hidden_process

from free_sources import FreeSources
from paper_core import cached_crossref, doi_normalize, validate_pdf, parallel_metadata


class DownloadError(Exception):
    pass


def resolve(root, doi, seconds=75):
    meta, _ = cached_crossref(root, doi)
    result = FreeSources(Path(root), seconds=seconds).acquire(meta)
    if result.get('status') not in ('verified', 'probably_correct'):
        raise DownloadError('no_verified_pdf')
    return dict(pdf=result['pdf'], metadata=meta, source=result.get('source', ''),
                version=result.get('source_version', 'unknown'))


def metadata_lookup(root, doi, stop):
    return lookup(root, doi, stop, seconds=30, mode='metadata-resolve')['metadata']


def lookup(root, doi, stop, seconds=90, mode='personal-resolve'):
    if stop.is_set():
        raise DownloadError('download_cancelled')
    args = [sys.executable]
    if not getattr(sys, 'frozen', False):
        args.append(str(Path(__file__).with_name('desktop_worker.py')))
    args += [mode, str(root), doi]
    # Output never contains credentials, signed URLs or raw server exceptions.
    from lookup_protocol import child_environment, read_result, release_child_slots
    env, result_path = child_environment(root)
    with tempfile.TemporaryFile() as output:
        child = subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=output,
                                 stderr=subprocess.DEVNULL, env=env, **hidden_process())
        deadline = time.monotonic() + seconds
        try:
            while child.poll() is None:
                result = read_result(result_path)
                if result is not None:
                    if stop.is_set():
                        raise DownloadError('download_cancelled')
                    if result.get('error'):
                        raise DownloadError(result['error'])
                    return result
                if stop.wait(.1):
                    raise DownloadError('download_cancelled')
                if time.monotonic() >= deadline:
                    raise DownloadError('lookup_timeout')
            output.seek(0)
            result = json.loads(output.read(262145))
            if child.returncode or result.get('error'):
                raise DownloadError(result.get('error', 'lookup_failed'))
            return result
        finally:
            if child.poll() is None:
                child.terminate()
                try:
                    child.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    child.kill()
                    child.wait(timeout=2)
            release_child_slots(env,result_path)
            result_path.unlink(missing_ok=True)


def rename_exclusive(source, target):
    """Atomic same-volume publication that NEVER replaces an existing file."""
    if os.name == 'nt':
        os.rename(source, target)  # Windows rename fails when destination exists.
        return
    libc = ctypes.CDLL(None, use_errno=True)
    function = libc.renamex_np
    function.argtypes = [ctypes.c_char_p, ctypes.c_char_p, ctypes.c_uint]
    function.restype = ctypes.c_int
    if function(os.fsencode(source), os.fsencode(target), 4):  # RENAME_EXCL
        code = ctypes.get_errno()
        raise OSError(code, os.strerror(code), str(target))


def save_verified(source, folder, doi, digest):
    stem = re.sub(r'[^a-zA-Z0-9._-]', '_', doi)[:160]
    stage = None
    for index in range(10000):
        target = folder / (stem + (f' ({index})' if index else '') + '.pdf')
        if target.is_symlink():
            continue
        if target.exists():
            if (stage is None and target.is_file() and target.stat().st_size == source.stat().st_size
                    and hashlib.sha256(target.read_bytes()).hexdigest() == digest):
                return target, True
            continue
        if stage is None:
            fd, path = tempfile.mkstemp(prefix='.research-download-', suffix='.partial', dir=folder)
            stage = Path(path)
            with os.fdopen(fd, 'wb') as out, source.open('rb') as incoming:
                shutil.copyfileobj(incoming, out)
                out.flush()
                os.fsync(out.fileno())
        try:
            rename_exclusive(stage, target)
            return target, False
        except OSError as exc:
            if exc.errno == errno.EEXIST:
                continue
            # Retain this uniquely named partial for recovery, never delete user files.
            raise DownloadError('save_failed_partial_retained') from exc
    raise DownloadError('save_name_conflict')


def download(root, value, destination, stop, resolver=lookup, progress=lambda _: None):
    started = time.monotonic()
    try:
        if not isinstance(value, str) or len(value) > 2048:
            raise ValueError()
        doi = doi_normalize(value)
    except (ValueError, TypeError):
        raise DownloadError('invalid_doi')
    if not isinstance(destination, str) or not destination.strip():
        raise DownloadError('invalid_download_directory')
    folder = Path(destination).expanduser()
    if not folder.is_absolute() or not folder.is_dir() or not os.access(folder, os.W_OK):
        raise DownloadError('invalid_download_directory')
    folder = folder.resolve()
    root = Path(root).resolve()
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    if stop.is_set():
        raise DownloadError('download_cancelled')
    progress('finding_pdf')
    result = resolver(root, doi, stop)
    if stop.is_set():
        raise DownloadError('download_cancelled')
    source = Path(result['pdf']).resolve()
    meta = result['metadata']
    if not source.is_relative_to(root) or meta.get('doi') != doi:
        raise DownloadError('download_identity_failed')
    progress('validating_pdf')
    validation = validate_pdf(source, meta)
    if validation['status'] not in ('verified', 'probably_correct'):
        raise DownloadError('download_identity_failed')
    if stop.is_set():
        raise DownloadError('download_cancelled')
    progress('saving_pdf')
    target, reused = save_verified(source, folder, doi, validation['sha256'])
    return dict(path=str(target), doi=doi, title=meta['title'], pages=validation['pages'],
                validation=validation['status'], source=result.get('source', ''),
                version=result.get('version', 'unknown'), reused=reused,
                seconds=round(time.monotonic()-started, 2), _metadata=meta)


def cli(args, metadata_only=False):
    try:
        result = (dict(metadata=parallel_metadata(doi_normalize(args[1]))) if metadata_only
                  else resolve(Path(args[0]), doi_normalize(args[1])))
        from lookup_protocol import publish
        publish(result)
        print(json.dumps(result), flush=True)
        return 0
    except Exception as exc:
        reason = str(exc) if isinstance(exc, DownloadError) else 'lookup_failed'
        print(json.dumps(dict(error=reason)))
        return 1
