"""Check that a second packaged launch cannot start another collector."""
import json
from pathlib import Path
import sqlite3
import subprocess
import time

ROOT = Path(__file__).resolve().parents[1]
data = ROOT / 'build' / 'single-instance-data'
data.mkdir(exist_ok=True)
for name in ('traffic.sqlite3', 'traffic.sqlite3-wal', 'traffic.sqlite3-shm',
             'first.json', 'second.json'):
    (data / name).unlink(missing_ok=True)
exe = ROOT / 'dist' / 'TrafficTracker.exe'


def launch(seconds, report):
    command = subprocess.list2cmdline(['TrackerRuntime.exe', 'boot.py', '--headless-seconds',
                                       str(seconds), '--data-dir', str(data), '--report',
                                       str(data / report)])
    return subprocess.Popen([str(exe), '/Q', '/C:' + command], cwd=ROOT / 'build')


first = launch(12, 'first.json')
deadline = time.monotonic() + 20
while not (data / 'traffic.sqlite3').exists() and time.monotonic() < deadline:
    time.sleep(.1)
if not (data / 'traffic.sqlite3').exists():
    first.terminate()
    raise RuntimeError('First instance did not open the database')
second = launch(4, 'second.json')
second_code = second.wait(timeout=30)
first_code = first.wait(timeout=30)
with sqlite3.connect(data / 'traffic.sqlite3') as db:
    sessions = db.execute('SELECT COUNT(*) FROM sessions').fetchone()[0]
result = {'ok': first_code == 0 and second_code == 0 and sessions == 1
          and (data / 'first.json').exists() and not (data / 'second.json').exists(),
          'sessions': sessions, 'first_exit': first_code, 'second_exit': second_code,
          'second_report_created': (data / 'second.json').exists()}
(ROOT / 'build' / 'single-instance-verification.json').write_text(json.dumps(result, indent=2))
assert result['ok'], result
print(json.dumps(result, indent=2))
