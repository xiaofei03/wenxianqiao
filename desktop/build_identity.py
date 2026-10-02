"""Record source provenance inside candidate packages, without user data."""
import hashlib
import json
from pathlib import Path
import subprocess


def write_identity(root, destination):
    root=Path(root)
    commit=subprocess.check_output(['git','rev-parse','HEAD'],cwd=root,text=True).strip()
    dirty=bool(subprocess.check_output(['git','status','--porcelain','--untracked-files=normal'],cwd=root,text=True).strip())
    files=sorted(p for p in (root/'scripts').glob('*.py') if not p.name.startswith('test_'))
    files.append(root/'scripts/product_contract.json')
    hashes={p.relative_to(root).as_posix():hashlib.sha256(p.read_bytes()).hexdigest() for p in files}
    record=dict(source_commit=commit,source_dirty=dirty,engine_files=hashes,
                engine_source_sha256=hashlib.sha256(json.dumps(hashes,sort_keys=True).encode()).hexdigest())
    Path(destination).write_text(json.dumps(record,indent=2)+'\n',encoding='utf-8')
    return record
