"""Native candidate evidence only. Does NOT grant a parity/release pass."""
import hashlib
import json
import os
from pathlib import Path
import platform
import subprocess
import sys

ROOT=Path(__file__).resolve().parents[2]
OUT=ROOT/'_work/parity-candidate'


def run(name,command,timeout=1800):
    with (OUT/(name+'.log')).open('w',encoding='utf-8') as stream:
        result=subprocess.run([str(x) for x in command],cwd=ROOT,stdout=stream,stderr=subprocess.STDOUT,timeout=timeout)
    print(f'{name}: exit={result.returncode}',flush=True)
    if result.returncode:
        print((OUT/(name+'.log')).read_text(encoding='utf-8',errors='replace')[-12000:])
        raise RuntimeError(name+'_failed')


def main():
    OUT.mkdir(parents=True,exist_ok=False)
    run('contract-policy',[sys.executable,'scripts/check_release_parity.py','--check-policy'])
    run('invitation-service-tests',[sys.executable,'-m','unittest','discover','-s','invitation_service','-p','test_*.py'])
    run('engine-tests',[sys.executable,'-m','unittest','discover','-s','scripts','-p','test_*.py'])
    run('qt-tests',[sys.executable,'-m','unittest','discover','-s','desktop/windows','-p','test_*.py'])
    if sys.platform=='win32':
        run('build',[sys.executable,'desktop/windows/build.py','--output-root','_work/windows-build'])
        run('installed',[sys.executable,'desktop/windows/installer_smoke.py','--build-root','_work/windows-build',
                         '--output',OUT/'installed'])
        packages=list((ROOT/'_work/windows-build').glob('*/*-Setup.exe'))
        identities=list((ROOT/'_work/windows-build').glob('*/dist/Wenxianqiao/build_identity.json'))
        engines=list((ROOT/'_work/windows-build').glob('*/dist/Wenxianqiao/engine/helper-engine.exe'))
    elif sys.platform=='darwin':
        run('build',[sys.executable,'desktop/build.py','--python',sys.executable])
        apps=list((ROOT/'_work/desktop-build').glob('*/*.app'))
        assert len(apps)==1
        app=apps[0]
        run('packaged-smoke',[sys.executable,'desktop/smoke_test.py',app,'--output',OUT/'smoke','--offscreen-window'])
        archive=OUT/'Wenxianqiao-macos-candidate.zip'
        run('archive',['ditto','-c','-k','--sequesterRsrc','--keepParent',app,archive])
        packages=[archive]
        identities=[app/'Contents/Resources/build_identity.json']
        engines=[app/'Contents/Resources/engine/helper-engine']
    else:
        raise RuntimeError('native_mac_or_windows_required')
    assert len(packages)==len(identities)==1
    assert len(engines)==1, 'packaged engine path must be unambiguous'
    run('packaged-tls',[engines[0],'--tls-probe'])
    identity=json.loads(identities[0].read_text(encoding='utf-8'))
    assert not identity['source_dirty'], 'candidate must come from clean commit'
    assert identity['source_commit']==os.environ['GITHUB_SHA']
    report=dict(platform=sys.platform,architecture=platform.machine(),identity=identity,
        artifact=packages[0].name,sha256=hashlib.sha256(packages[0].read_bytes()).hexdigest(),
        ui_fixture_sha256=hashlib.sha256((ROOT/'desktop/parity/ui-fixtures.json').read_bytes()).hexdigest(),
        status='candidate_only',synchronized_release='blocked',
        missing=['same-fixture full UI review','native Zotero isolated-library acceptance',
                 '900-second installed app soak and 30-sample UI performance acceptance'])
    (OUT/'candidate-report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps(report,ensure_ascii=False),flush=True)


if __name__=='__main__':
    main()
