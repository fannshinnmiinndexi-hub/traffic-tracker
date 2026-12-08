"""Run the one-file executable with no development directories on PATH."""
import json
import os
from pathlib import Path
import subprocess
import time
import uuid
ROOT=Path(__file__).resolve().parents[1]
# The newest versioned build (TrafficTracker-v1.1.exe), else the old fixed name.
EXE=max(ROOT.glob('dist/TrafficTracker-v*.exe'),key=lambda p:p.stat().st_mtime,default=ROOT/'dist'/'TrafficTracker.exe')
temp=ROOT/'build'/'package-temp'
temp.mkdir(exist_ok=True)
report=ROOT/'build'/'packaged-smoke.json'
report.unlink(missing_ok=True)
data=ROOT/'build'/('packaged-smoke-data-'+uuid.uuid4().hex[:8])
env=os.environ.copy()
env['PATH']=str(Path(env.get('SystemRoot','C:/Windows'))/'System32')
env['TEMP']=env['TMP']=str(temp)
env['PYTHONHOME']='C:/TrafficTracker-intentionally-missing-python'
env['PYTHONPATH']='C:/TrafficTracker-intentionally-missing-packages'
command='TrackerRuntime.exe boot.py --headless-seconds 4 --data-dir '+str(data)+' --report '+str(report)
started=time.monotonic()
process=subprocess.Popen([str(EXE),'/Q','/C:'+command],env=env,cwd=ROOT)
try:
    code=process.wait(timeout=90)
except subprocess.TimeoutExpired:
    process.terminate()
    raise RuntimeError('Packaged application did not exit in 90 seconds')
if not report.exists():
    raise RuntimeError('No runtime report produced; SFX exit code '+str(code))
result=json.loads(report.read_text(encoding='utf-8-sig'))
assert result['ok'],result
assert result['runtime_isolated'],result
assert Path(result['portable_executable']).resolve()==EXE.resolve(),result
assert 'Programs\\Python' not in result['python_executable'],result
assert result['interface_rows']>0,result
result['sfx_exit_code']=code
result['launch_and_test_seconds']=round(time.monotonic()-started,2)
(ROOT/'build'/'package-verification.json').write_text(json.dumps(result,indent=2),encoding='utf-8')
result['clash']=result['latest'].get('clash')
print(json.dumps({k:result[k] for k in ('clash','version','ok','sfx_exit_code','runtime_isolated','python_executable','portable_executable','interface_rows','launch_and_test_seconds')},indent=2))
