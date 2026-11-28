#!/usr/bin/env python3
"""Build a self-contained, ad-hoc signed macOS app without user config or secrets."""
import argparse
import json
from pathlib import Path
import plistlib
import platform
import shutil
import subprocess
import sys
import time
import zipfile
from build_icon import build_icon
from build_extension import build_extension
from build_identity import write_identity
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
from product_contract import RELEASE, CONTRACT_PATH

root = Path(__file__).resolve().parents[1]
parser = argparse.ArgumentParser()
parser.add_argument('--python', required=True, type=Path)
parser.add_argument('--sdk', type=Path, help='Use an explicit installed macOS SDK without changing xcode-select')
args = parser.parse_args()
if args.sdk is not None and not (args.sdk / 'SDKSettings.json').is_file():
    parser.error('--sdk must point to an installed macOS SDK')
build = root / '_work' / 'desktop-build' / time.strftime('%Y%m%d-%H%M%S')
build.mkdir(parents=True)
python = str(args.python.absolute())
subprocess.run([python, '-m', 'PyInstaller', '--onedir', '--name', 'helper-engine',
    '--distpath', str(build / 'dist'), '--workpath', str(build / 'work'),
    '--specpath', str(build), '--paths', str(root / 'scripts'),
    '--add-data', str(CONTRACT_PATH)+':.',
    '--exclude-module', 'PIL',
    '--collect-all', 'pypdf', '--hidden-import', 'free_sources', '--hidden-import', 'core_api', '--hidden-import', 'rights',
    '--hidden-import', 'paper_core', str(root / 'scripts' / 'desktop_worker.py')], check=True)
app = build / '文献桥.app'
contents = app / 'Contents'
resources = contents / 'Resources'
(contents / 'MacOS').mkdir(parents=True)
resources.mkdir()
shutil.copy2(CONTRACT_PATH,resources/'product_contract.json')
write_identity(root,resources/'build_identity.json')
shutil.copy2(root/'desktop/assets/BookBridgeWarm.png',resources/'BookBridgeWarm.png')
build_icon(root / 'desktop' / 'assets' / 'BookBridgeWarm.png', build,
           resources / 'AppIcon.icns')
shutil.copytree(build / 'dist' / 'helper-engine', resources / 'engine')
subprocess.run(['swiftc', '-swift-version', '5', '-O', '-target', platform.machine()+'-apple-macosx14.0',
    *(['-sdk', str(args.sdk.absolute())] if args.sdk else []),
    '-module-cache-path', str(build / 'swift-cache'), str(root / 'desktop' / 'HelperApp.swift'), str(root / 'desktop' / 'LocalVault.swift'), str(root/'desktop/ProductContract.swift'), str(root/'desktop/UploadCelebration.swift'),
    '-o', str(contents / 'MacOS' / 'AbleSciHelper')], check=True)
info = dict(CFBundleName='文献桥', CFBundleDisplayName='文献桥',
    CFBundleIdentifier='org.ablescihelper.desktop', CFBundleVersion=str(RELEASE['build']),
    CFBundleShortVersionString=RELEASE['product_version'], CFBundleExecutable='AbleSciHelper',
    CFBundlePackageType='APPL', CFBundleIconFile='AppIcon.icns',
    LSMinimumSystemVersion='14.0', NSHighResolutionCapable=True,
    NSHumanReadableCopyright='Independent research helper. Not affiliated with AbleSci.')
with (contents / 'Info.plist').open('wb') as stream:
    plistlib.dump(info, stream)
shutil.copy2(root / 'desktop' / 'README.md', resources / 'README.md')
build_extension(root/'zotero-extension', resources/'wenxianqiao-zotero.xpi')
# Carry license notices for the embedded runtime and libraries, never user config.
notices = resources / 'Licenses'
notices.mkdir()
license_paths = json.loads(subprocess.check_output([python, '-c',
    'import importlib.metadata as m,json,sys;from pathlib import Path;'
    'out={name+"-"+Path(p).name:str(m.distribution(name).locate_file(p)) '
    'for name in ("pypdf","pyinstaller","playwright","greenlet","pyee") for p in m.distribution(name).files if "/licenses/" in str(p) or (".dist-info/" in str(p) and Path(p).name.startswith("LICENSE"))};'
    'out["Python-LICENSE.txt"]=str(Path(sys.base_prefix)/("lib/python%d.%d/LICENSE.txt"%sys.version_info[:2]));'
    'print(json.dumps(out))'], text=True))
for name, path in license_paths.items():
    shutil.copy2(path, notices / name)
subprocess.run(['codesign', '--force', '--deep', '--sign', '-', str(app)], check=True)
subprocess.run(['codesign', '--verify', '--deep', '--strict', str(app)], check=True)
print(app)
