"""Publish only the pinned successful build; no rebuilding or binary replacement."""
import hashlib
import json
import os
from pathlib import Path
import subprocess

RUN = '34829371413'
COMMIT = '51148c1a7de94465370de93784b8eee029d3472e'
SHA256 = '1bea12f697c0f25dc67630441cefbe7c11b5796cce04f7f542e4f4edd0c3f557'


def main():
    if os.environ.get('GITHUB_ACTIONS') != 'true':
        raise RuntimeError('cloud_release_only')
    info = json.loads(subprocess.check_output(['gh','run','view',RUN,'--json','conclusion,headSha']))
    if info != {'conclusion':'success','headSha':COMMIT}:
        raise RuntimeError('not_the_verified_build')
    output = Path('_work/release-artifact')
    if output.exists():
        raise FileExistsError(output)
    subprocess.run(['gh','run','download',RUN,'--name','Windows-Setup','--dir',str(output)],check=True)
    files = list(output.rglob('*-Setup.exe'))
    if len(files) != 1:
        raise RuntimeError('expected_one_installer')
    installer = files[0]
    assert installer.stat().st_size == 44396877
    with installer.open('rb') as stream:
        assert stream.read(2) == b'MZ'
        stream.seek(0)
        assert hashlib.file_digest(stream,'sha256').hexdigest() == SHA256
    subprocess.run(['gh','release','create','v0.3.0-preview2',str(installer),
                    '--target',COMMIT,'--prerelease','--title','文献桥 Windows 0.3.0-preview2',
                    '--notes-file','docs/windows-preview2-validation.md'], check=True)


if __name__ == '__main__':
    main()
