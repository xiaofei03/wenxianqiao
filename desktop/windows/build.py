"""Build on Windows x64; export a strictly allowlisted source bundle on any OS."""
import argparse
import hashlib
import importlib.metadata
import json
import os
from pathlib import Path
import platform
import shutil
import subprocess
import sys
import time
import zipfile

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT/'scripts'))
from product_contract import RELEASE, CONTRACT_PATH
VERSION = RELEASE['product_version']


def source_files():
    result = list((ROOT/'scripts').glob('*.py'))
    result.append(CONTRACT_PATH)
    result.append(ROOT/'desktop/assets/BookBridgeWarm.png')
    result += list((ROOT/'desktop'/'windows').glob('*.py'))
    result += [ROOT/name for name in ('desktop/windows/BUILD.cmd','desktop/windows/requirements.txt',
        'desktop/windows/README.md','desktop/windows/installer.iss','desktop/build_extension.py','desktop/build_identity.py',
        'zotero-extension/manifest.json','zotero-extension/bootstrap.js','requirements.txt')]
    result += list((ROOT/'zotero-extension'/'icons').glob('*.png'))
    return sorted(set(result))


def bundle(destination):
    destination = Path(destination)
    destination.parent.mkdir(parents=True, exist_ok=True)
    manifest = {}
    with zipfile.ZipFile(destination, 'x', zipfile.ZIP_DEFLATED) as archive:
        for path in source_files():
            if path.is_symlink() or not path.resolve().is_relative_to(ROOT):
                raise ValueError('invalid_source_path')
            name = path.relative_to(ROOT).as_posix()
            body = path.read_bytes()
            manifest[name] = hashlib.sha256(body).hexdigest()
            archive.writestr('Wenxianqiao-Windows/'+name, body)
        archive.writestr('Wenxianqiao-Windows/SOURCE-MANIFEST.json',json.dumps(manifest,indent=2))
    return dict(path=str(destination.resolve()),files=len(manifest),bytes=destination.stat().st_size,
                sha256=hashlib.sha256(destination.read_bytes()).hexdigest(),type='source-build-kit-not-exe')


def run(command, **kwargs):
    subprocess.run([str(x) for x in command], check=True, **kwargs)


def find_compiler(explicit=None):
    """Developer tool only: never assume that D: or a particular folder exists."""
    if explicit:
        path = Path(explicit).expanduser().resolve()
        if not path.is_file():
            raise FileNotFoundError(f'Inno Setup compiler not found: {path}')
        return path
    candidates = [shutil.which('ISCC.exe')]
    for variable in ('ProgramFiles(x86)', 'ProgramFiles', 'LOCALAPPDATA'):
        base = os.environ.get(variable)
        if base:
            base = Path(base)/'Programs' if variable == 'LOCALAPPDATA' else Path(base)
            candidates.append(base/'Inno Setup 6'/'ISCC.exe')
    for candidate in candidates:
        if candidate and Path(candidate).is_file():
            return Path(candidate).resolve()
    raise FileNotFoundError('Install Inno Setup 6.3+ on the build PC and pass --iscc PATH if needed. '
                            'End users do not need this compiler. --portable-only builds only a ZIP.')


def compile_installer(compiler, app, output, icon):
    expected = output/f'Wenxianqiao-{VERSION}-windows-x64-Setup.exe'
    if expected.exists():
        raise FileExistsError(expected)
    run([compiler, f'/DAppSource={app.resolve()}', f'/DPackageOutput={output.resolve()}',
         f'/DAppVersion={VERSION}', f'/DIconFile={icon.resolve()}',
         ROOT/'desktop/windows/installer.iss'])
    if not expected.is_file() or expected.stat().st_size < 1024:
        raise RuntimeError('installer_output_missing_or_empty')
    with expected.open('rb') as stream:
        if stream.read(2) != b'MZ':
            raise RuntimeError('installer_not_windows_executable')
    return expected


def build(output, compiler=None):
    if sys.platform != 'win32' or platform.machine().lower() not in ('amd64','x86_64') or sys.maxsize < 2**32:
        raise RuntimeError('Build requires Windows x64 with 64-bit Python; no cross-compilation claim.')
    # PyInstaller resolves icon paths relative to its generated spec directory.
    # Absolute outputs prevent a relative --output-root being prepended twice.
    output = output.resolve()
    output.mkdir(parents=True, exist_ok=False)
    from brand_icon import render_brand_image
    icon = output/'BookBridge.ico'
    image = render_brand_image(256)
    if not image.save(str(icon),'ICO'):
        raise RuntimeError('icon_conversion_failed')
    common = [sys.executable,'-m','PyInstaller','--onedir','--noconfirm',
              '--distpath',output/'dist','--workpath',output/'work','--specpath',output,
              '--paths',ROOT/'scripts','--hidden-import','win32crypt','--hidden-import','win32security',
              '--add-data',str(CONTRACT_PATH)+os.pathsep+'.',
              '--hidden-import','win32api','--hidden-import','win32event',
              '--hidden-import','win32file','--hidden-import','win32pipe']
    run(common+['--name','helper-engine','--exclude-module','PySide6','--exclude-module','PIL',
        '--collect-all','pypdf','--hidden-import','core_api',ROOT/'scripts/desktop_worker.py'])
    run(common+['--windowed','--name','Wenxianqiao','--icon',icon,
        '--add-data',str(ROOT/'desktop/assets/BookBridgeWarm.png')+os.pathsep+'.',ROOT/'desktop/windows/app.py'])
    app = output/'dist'/'Wenxianqiao'
    shutil.copytree(output/'dist'/'helper-engine', app/'engine')
    sys.path.insert(0,str(ROOT/'desktop'))
    from build_extension import build_extension
    from build_identity import write_identity
    write_identity(ROOT,app/'build_identity.json')
    build_extension(ROOT/'zotero-extension',app/'wenxianqiao-zotero.xpi')
    shutil.copy2(ROOT/'desktop/windows/README.md',app/'README.md')
    licenses = app/'Licenses'
    licenses.mkdir()
    for name in ('PySide6','PySide6_Essentials','PySide6_Addons','shiboken6','pypdf','pywin32','pyinstaller','playwright','greenlet','pyee'):
        distribution = importlib.metadata.distribution(name)
        for member in distribution.files or []:
            if any(part.lower().startswith(('license','copying')) for part in member.parts) and distribution.locate_file(member).is_file():
                target = licenses/name/str(member).replace('..','_')
                target.parent.mkdir(parents=True,exist_ok=True)
                shutil.copy2(distribution.locate_file(member),target)
    for candidate in (Path(sys.base_prefix)/'LICENSE.txt',Path(sys.base_prefix)/'LICENSE'):
        if candidate.is_file():
            shutil.copy2(candidate,licenses/'Python-LICENSE.txt')
            break
    # Keep replaceable Qt libraries and corresponding application source in distribution.
    bundle(app/'Source-build-kit.zip')
    run([sys.executable,ROOT/'desktop/windows/smoke.py','--engine',app/'engine/helper-engine.exe',
         '--output',output/'smoke'])
    run([sys.executable,ROOT/'desktop/windows/lifecycle_smoke.py','--engine',app/'engine/helper-engine.exe',
         '--output',output/'lifecycle-smoke','--hold','60'],timeout=180)
    run([app/'Wenxianqiao.exe','--smoke','--data-dir',output/'gui-smoke'],timeout=30,
        env=dict(os.environ,QT_QPA_PLATFORM='offscreen'))
    archive = output/f'Wenxianqiao-{VERSION}-windows-x64.zip'
    with zipfile.ZipFile(archive,'x',zipfile.ZIP_DEFLATED) as zipout:
        for path in sorted(app.rglob('*')):
            if path.is_file():
                zipout.write(path,path.relative_to(app.parent))
    result = dict(app=str(app),archive=str(archive),sha256=hashlib.sha256(archive.read_bytes()).hexdigest())
    if compiler:
        installer = compile_installer(compiler, app, output, icon)
        result.update(installer=str(installer),installer_sha256=hashlib.sha256(installer.read_bytes()).hexdigest())
    print(json.dumps(result,indent=2))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--source-bundle',type=Path)
    parser.add_argument('--output-root',type=Path,default=ROOT/'_work/windows-build')
    parser.add_argument('--bootstrap',action='store_true')
    parser.add_argument('--iscc',type=Path,help='Developer-only path to Inno Setup 6.3+ ISCC.exe')
    parser.add_argument('--portable-only',action='store_true',help='Explicitly skip the graphical installer')
    args = parser.parse_args()
    if args.source_bundle:
        print(json.dumps(bundle(args.source_bundle),indent=2))
        return
    if sys.platform != 'win32':
        parser.error('Windows EXE must be built on Windows. Use --source-bundle here.')
    compiler = None if args.portable_only else find_compiler(args.iscc)
    if args.bootstrap:
        venv = args.output_root/'build-venv'
        if not (venv/'Scripts/python.exe').is_file():
            run([sys.executable,'-m','venv',venv])
        python = venv/'Scripts/python.exe'
        run([python,'-m','pip','install','-r',ROOT/'desktop/windows/requirements.txt'])
        options = ['--portable-only'] if args.portable_only else ['--iscc',compiler]
        run([python,Path(__file__),'--output-root',args.output_root]+options)
        return
    build(args.output_root/time.strftime('%Y%m%d-%H%M%S'),compiler)


if __name__ == '__main__':
    main()
