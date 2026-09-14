"""Small OS boundary. No installed-app state or credentials at import time."""
import json
import os
from pathlib import Path
import stat
import subprocess
import tempfile
from urllib.parse import urlsplit, unquote


def decode_file_url(url, windows=None):
    """Zotero local file URLs: retain drive letters, decode UTF-8 exactly once."""
    parsed = urlsplit(url)
    if parsed.scheme != 'file' or parsed.netloc not in ('', 'localhost') or parsed.query or parsed.fragment:
        raise ValueError('not_local_file')
    use_windows = windows if windows is not None else os.name == 'nt'
    if use_windows:
        from nturl2path import url2pathname
        from pathlib import PureWindowsPath
        path = url2pathname(parsed.path)
        drive = PureWindowsPath(path).drive
        if len(drive) != 2 or not drive.endswith(':') or not PureWindowsPath(path).is_absolute():
            raise ValueError('not_local_drive')
        return path
    return unquote(parsed.path)


def data_root():
    if os.name == 'nt':
        base = os.environ.get('LOCALAPPDATA')
        if not base or not Path(base).is_absolute():
            raise RuntimeError('local_app_data_required')
        return Path(base) / 'AbleSci Helper'
    return Path.home() / 'Library/Application Support/AbleSci Helper'


def lock_file(stream):
    """Nonblocking kernel lock, released by close/crash, never delete stale locks."""
    if os.name == 'nt':
        import msvcrt
        stream.seek(0)
        try:
            msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError as exc:
            raise BlockingIOError('directory_in_use') from exc
    else:
        import fcntl
        fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)


def hidden_process():
    return {'creationflags': subprocess.CREATE_NO_WINDOW} if os.name == 'nt' else {}


def installer_guard(role):
    """Hold the returned Windows handle until exit so Setup asks, never kills."""
    if role not in ('Desktop', 'Engine'):
        raise ValueError('invalid_installer_role')
    if os.name != 'nt':
        return None
    import win32event
    return win32event.CreateMutex(None, False, 'Local\\Wenxianqiao.' + role)


def _windows_security():
    import win32api
    import win32con
    import win32security as security
    token = security.OpenProcessToken(win32api.GetCurrentProcess(), win32con.TOKEN_QUERY)
    try:
        user = security.GetTokenInformation(token, security.TokenUser)[0]
    finally:
        token.Close()
    allowed = [user, security.ConvertStringSidToSid('S-1-5-18'),
               security.ConvertStringSidToSid('S-1-5-32-544')]
    return security, allowed


def protect_path(path):
    """Current user/SYSTEM/admin ACL on Windows; private POSIX permissions elsewhere."""
    path = Path(path)
    if path.is_symlink() or getattr(path, 'is_junction', lambda:False)():
        raise ValueError('unsafe_private_path')
    if os.name != 'nt':
        path.chmod(0o700 if path.is_dir() else 0o600)
        return
    security, allowed = _windows_security()
    acl = security.ACL()
    flags = 3 if path.is_dir() else 0  # OBJECT_INHERIT_ACE | CONTAINER_INHERIT_ACE
    for sid in allowed:
        acl.AddAccessAllowedAceEx(security.ACL_REVISION, flags, 0x1F01FF, sid)
    security.SetNamedSecurityInfo(str(path), security.SE_FILE_OBJECT,
        security.DACL_SECURITY_INFORMATION | security.PROTECTED_DACL_SECURITY_INFORMATION,
        None, None, acl, None)


def private_file(path):
    path = Path(path)
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or path.is_symlink():
        return False
    if os.name != 'nt':
        return info.st_uid == os.getuid() and not info.st_mode & 0o077
    security, allowed = _windows_security()
    descriptor = security.GetNamedSecurityInfo(str(path), security.SE_FILE_OBJECT,
        security.OWNER_SECURITY_INFORMATION | security.DACL_SECURITY_INFORMATION)
    if descriptor.GetSecurityDescriptorOwner() not in allowed:
        return False
    acl = descriptor.GetSecurityDescriptorDacl()
    if acl is None:
        return False
    for index in range(acl.GetAceCount()):
        ace = acl.GetAce(index)
        # Fail closed for unfamiliar/object-specific ACEs and broad allow entries.
        if ace[0][0] != security.ACCESS_ALLOWED_ACE_TYPE or ace[2] not in allowed:
            return False
    return True


def seal(data):
    if os.name != 'nt':
        raise RuntimeError('windows_credentials_only')
    import win32crypt
    return win32crypt.CryptProtectData(data, 'Wenxianqiao', None, None, None, 1)


def unseal(data):
    if os.name != 'nt':
        raise RuntimeError('windows_credentials_only')
    import win32crypt
    return win32crypt.CryptUnprotectData(data, None, None, None, 1)[1]


def save_private_json(path, value, encrypted=False):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    protect_path(path.parent)
    raw = json.dumps(value, ensure_ascii=False).encode('utf-8')
    if encrypted:
        raw = seal(raw)  # No plaintext fallback on encryption error.
    fd, temp = tempfile.mkstemp(prefix='.write-', dir=path.parent)
    try:
        protect_path(temp)
        with os.fdopen(fd, 'wb') as stream:
            fd = None
            stream.write(raw)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp, path)
    finally:
        if fd is not None:
            os.close(fd)
        Path(temp).unlink(missing_ok=True)


def load_private_json(path, encrypted=False):
    if not private_file(path) or Path(path).stat().st_size > 131072:
        raise ValueError('unsafe_private_file')
    raw = Path(path).read_bytes()
    return json.loads(unseal(raw) if encrypted else raw)
