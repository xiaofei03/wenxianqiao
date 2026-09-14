"""Install only on an ephemeral GitHub Windows runner, using synthetic data."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import time


def execute(command, timeout=120):
    result = subprocess.run([str(x) for x in command], timeout=timeout)
    if result.returncode != 0:
        raise RuntimeError(f'acceptance_command_failed:{Path(command[0]).name}:{result.returncode}')


def run(build_root, output):
    if sys.platform != 'win32' or os.environ.get('GITHUB_ACTIONS') != 'true':
        raise RuntimeError('requires_ephemeral_GitHub_Windows_runner')
    installers = list(build_root.glob('*/*-Setup.exe'))
    if len(installers) != 1:
        raise RuntimeError('expected_exactly_one_installer')
    setup = installers[0].resolve()
    output = output.resolve()
    output.mkdir(parents=True, exist_ok=False)
    target = output/'安装 空间'/'Wenxianqiao'
    data = output/'任务数据'
    data.mkdir()
    marker = data/'synthetic-retention.txt'
    marker.write_text('offline-retention-probe', encoding='utf-8')
    checks = {}
    started = time.perf_counter()
    install = [setup, '/VERYSILENT', '/SUPPRESSMSGBOXES', '/NORESTART', '/SP-', f'/DIR={target}']
    execute(install+[f'/LOG={output / "install.log"}'])
    app = target/'Wenxianqiao.exe'
    assert app.is_file() and (target/'engine/helper-engine.exe').is_file()
    checks['install_to_unicode_selected_path'] = True
    execute([app, '--smoke', '--data-dir', data/'installed-smoke'], timeout=45)
    checks['installed_gui_and_engine_start_exit'] = True
    execute([sys.executable, Path(__file__).with_name('smoke.py'), '--engine',
             target/'engine/helper-engine.exe', '--output', data/'installed-protocol'], timeout=90)
    checks['installed_engine_native_protocol'] = True
    execute([app, '--preview-dir', output/'screens', '--data-dir', data/'preview'], timeout=45)
    assert len(list((output/'screens').glob('*.png'))) == 4
    checks['native_gui_rendered'] = True
    execute(install+[f'/LOG={output / "upgrade.log"}'])
    assert marker.read_text(encoding='utf-8') == 'offline-retention-probe'
    checks['upgrade_keeps_external_data'] = True
    execute([target/'unins000.exe', '/VERYSILENT', '/SUPPRESSMSGBOXES', '/NORESTART',
             f'/LOG={output / "uninstall.log"}'])
    for _ in range(50):
        if not app.exists():
            break
        time.sleep(.1)
    assert not app.exists()
    assert marker.read_text(encoding='utf-8') == 'offline-retention-probe'
    checks['uninstall_keeps_external_data'] = True
    with setup.open('rb') as stream:
        digest = hashlib.file_digest(stream, 'sha256').hexdigest()
    report = dict(platform=sys.platform, windows_native=True, checks=checks,
                  installer=setup.name, bytes=setup.stat().st_size, sha256=digest,
                  seconds=round(time.perf_counter()-started,3), live_site_writes=0,
                  live_zotero_writes=0, signed=False)
    (output/'report.json').write_text(json.dumps(report, indent=2), encoding='utf-8')
    print(json.dumps(report, indent=2))


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--build-root', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    run(args.build_root, args.output)
