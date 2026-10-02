"""Install only on an ephemeral GitHub Windows runner, using synthetic data."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import time
sys.path.insert(0,str(Path(__file__).resolve().parents[2]/'scripts'))


def execute(command, timeout=120, env=None):
    result = subprocess.run([str(x) for x in command], timeout=timeout, env=env)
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
    # Qt offscreen has no system font database on this Windows runner. Validate
    # the installed app using its real Windows backend, also for screenshots.
    gui_env = dict(os.environ, QT_QPA_PLATFORM='windows')
    execute([app, '--smoke', '--data-dir', data/'installed-smoke'], timeout=45, env=gui_env)
    gui = json.loads((data/'installed-smoke/gui-smoke-report.json').read_text(encoding='utf-8'))
    from product_contract import RELEASE, CONTRACT
    assert all(gui['checks'].values()) and gui['version'] == RELEASE['product_version'] and gui['engine_version'] == RELEASE['engine_version']
    checks['installed_gui_and_engine_start_exit'] = True
    execute([sys.executable, Path(__file__).with_name('smoke.py'), '--engine',
             target/'engine/helper-engine.exe', '--output', data/'installed-protocol'], timeout=90)
    checks['installed_engine_native_protocol'] = True
    execute([sys.executable, Path(__file__).with_name('lifecycle_smoke.py'), '--engine',
             target/'engine/helper-engine.exe', '--output', data/'installed-lifecycle', '--hold', '10'], timeout=120)
    lifecycle = json.loads((data/'installed-lifecycle/report.json').read_text(encoding='utf-8'))
    assert lifecycle['windows_native'] and lifecycle['frozen_engine'] and all(lifecycle['checks'].values())
    checks['installed_active_engine_lifecycle'] = True
    fixture = Path(__file__).resolve().parents[1]/'parity/ui-fixtures.json'
    execute([app, '--preview-dir', output/'screens', '--data-dir', data/'preview', '--ui-fixture',fixture], timeout=45, env=gui_env)
    screens = output/'screens'
    required = {'help.png', 'request.png', 'settings.png', 'request-small.png'}
    required.update(f'sidebar-{mode}-{size}.png'
                    for mode in ('light', 'dark')
                    for size in ('compact', 'standard', 'tall'))
    rendered = {path.name: path for path in screens.glob('*.png')}
    assert required <= rendered.keys(), sorted(required - rendered.keys())
    assert all(path.stat().st_size > 1000 for path in rendered.values())
    initial_layout = json.loads((screens/'layout-report.json').read_text(encoding='utf-8'))
    assert all(initial_layout['checks'].values()), initial_layout
    checks['native_gui_rendered'] = True
    for scale in ('1','1.25','1.5','2'):
        preview = output/('layout-'+scale)
        execute([app,'--preview-dir',preview,'--data-dir',data/('preview-'+scale),'--ui-fixture',fixture],
                timeout=45,env=dict(gui_env,QT_SCALE_FACTOR=scale))
        layout=json.loads((preview/'layout-report.json').read_text(encoding='utf-8'))
        assert all(layout['checks'].values()) and layout['window_size']==CONTRACT['minimum_client_size'], layout
        assert abs(layout['device_pixel_ratio']-float(scale)) < .01, layout
        checks['sidebar_no_scroll_scale_'+scale] = True
    # Exercise installer guards with the same named mutex as a running app.
    import win32event, win32api
    held = win32event.CreateMutex(None, False, 'Local\\Wenxianqiao.Desktop')
    try:
        blocked = subprocess.run(install+[f'/LOG={output / "running-upgrade.log"}'],timeout=30)
        assert blocked.returncode != 0, 'upgrade_during_active_application_not_blocked'
        checks['running_upgrade_blocked_without_kill'] = True
    finally:
        win32api.CloseHandle(held)
    user_note = target/'synthetic-user-note.txt'
    user_note.write_text('not-owned-by-installer',encoding='utf-8')
    execute(install+[f'/LOG={output / "upgrade.log"}'])
    assert marker.read_text(encoding='utf-8') == 'offline-retention-probe'
    assert user_note.read_text(encoding='utf-8') == 'not-owned-by-installer'
    checks['upgrade_keeps_external_data'] = True
    # Inventory only this disposable test installation before its uninstall.
    paths = [p for p in target.rglob('*') if p.is_file() and p != user_note]
    inventory = dict(reason='Uninstall freshly created synthetic CI installation only',
                     paths=[str(p) for p in paths],count=len(paths),bytes=sum(p.stat().st_size for p in paths))
    (output/'uninstall-inventory.json').write_text(json.dumps(inventory,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps(inventory,ensure_ascii=True),flush=True)
    execute([target/'unins000.exe', '/VERYSILENT', '/SUPPRESSMSGBOXES', '/NORESTART',
             f'/LOG={output / "uninstall.log"}'])
    for _ in range(50):
        if not app.exists():
            break
        time.sleep(.1)
    assert not app.exists()
    assert marker.read_text(encoding='utf-8') == 'offline-retention-probe'
    assert user_note.read_text(encoding='utf-8') == 'not-owned-by-installer'
    checks['uninstall_keeps_external_data'] = True
    checks['uninstall_keeps_unmanaged_file'] = True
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
