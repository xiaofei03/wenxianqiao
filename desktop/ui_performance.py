"""Offscreen live-update regression; never opens or connects to a real account."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import time

p = argparse.ArgumentParser()
p.add_argument('app', type=Path)
p.add_argument('--output', required=True, type=Path)
p.add_argument('--offscreen-window', action='store_true')
args = p.parse_args()
args.output.mkdir(parents=True, exist_ok=True)
env = {k: os.environ[k] for k in ('HOME', 'TMPDIR', 'USER', 'LOGNAME') if k in os.environ}
env.update(PATH='/usr/bin:/bin:/usr/sbin:/sbin', LANG='en_US.UTF-8',
           HELPER_TEST_DIR=str(args.output.resolve()), HELPER_TEST_SCENE='library-stress')
if args.offscreen_window:
    env['HELPER_TEST_PRESENT'] = 'offscreen'
started = time.monotonic()
samples = []
with (args.output/'stderr.txt').open('w') as errors:
    child = subprocess.Popen([str(args.app/'Contents/MacOS/AbleSciHelper'), '--self-test'],
                             env=env, stdout=subprocess.DEVNULL, stderr=errors)
    while child.poll() is None and time.monotonic()-started < 20:
        result = subprocess.run(['ps', '-p', str(child.pid), '-o', '%cpu=,rss='], capture_output=True, text=True)
        values = result.stdout.split()
        if len(values) == 2:
            samples.append([round(time.monotonic()-started, 2), float(values[0]), int(values[1])])
        time.sleep(.2)
    timed_out = child.poll() is None
    if timed_out:
        child.terminate()
        try:
            child.wait(timeout=3)
        except subprocess.TimeoutExpired:
            child.kill()
            child.wait()
checks_file = args.output/'ui-checks.json'
checks = json.loads(checks_file.read_text()) if checks_file.exists() else {}
report = dict(seconds=round(time.monotonic()-started, 2), timed_out=timed_out,
              exit_code=child.returncode, checks=checks,
              peak_rss_mb=round(max((s[2] for s in samples), default=0)/1024, 2),
              samples=samples, visible_window=False, live_requests=0)
report['pass'] = (not timed_out and child.returncode == 0 and bool(checks)
                  and all(checks.values()) and report['peak_rss_mb'] < 500)
(args.output/'performance.json').write_text(json.dumps(report, indent=2), encoding='utf-8')
print(json.dumps({k:v for k,v in report.items() if k not in ('samples','checks')}))
raise SystemExit(0 if report['pass'] else 1)
