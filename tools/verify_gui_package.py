"""Exercise the packaged desktop UI and record its observed resource usage."""
import json
import os
from pathlib import Path
import subprocess
import time
import uuid
import psutil
ROOT=Path(__file__).resolve().parents[1]
temp=ROOT/'build'/'package-ui-temp'
temp.mkdir(exist_ok=True)
report=ROOT/'build'/'packaged-ui.json'
report.unlink(missing_ok=True)
data=ROOT/'build'/('packaged-ui-data-'+uuid.uuid4().hex[:8])
env=os.environ.copy()
env['PATH']=str(Path(env.get('SystemRoot','C:/Windows'))/'System32')
env['TEMP']=env['TMP']=str(temp)
env['PYTHONHOME']='C:/TrafficTracker-intentionally-missing-python'
env['PYTHONPATH']='C:/TrafficTracker-intentionally-missing-packages'
command=subprocess.list2cmdline(['TrackerRuntime.exe','boot.py','--tray','--data-dir',str(data),'--ui-test',str(report)])
process=subprocess.Popen([str(ROOT/'dist'/'TrafficTracker.exe'),'/Q','/C:'+command],env=env,cwd=ROOT)
parent=psutil.Process(process.pid)
started=time.monotonic()
peak=0
cpu=0
runtime_seen=False
while process.poll() is None and time.monotonic()-started<75:
    try:
        for child in parent.children(recursive=True):
            if child.name().casefold()=='trackerruntime.exe':
                runtime_seen=True
                peak=max(peak,child.memory_info().rss)
                timing=child.cpu_times()
                cpu=max(cpu,timing.user+timing.system)
    except psutil.Error:
        pass
    time.sleep(.5)
if process.poll() is None:
    process.terminate()
    raise RuntimeError('Packaged UI did not finish its test')
if not report.exists():
    raise RuntimeError('Packaged UI produced no report; exit '+str(process.returncode))
result=json.loads(report.read_text(encoding='utf-8-sig'))
assert result['ok'],result
assert len(result['periods_tested'])==6,result
assert result['database_integrity']=='ok',result
assert result['ui_errors']==0,result
assert result['tray_requested'],result
result['sfx_exit_code']=process.returncode
result['runtime_seen']=runtime_seen
result['peak_runtime_working_set_bytes']=peak
result['runtime_cpu_seconds']=cpu
result['verification_elapsed_seconds']=round(time.monotonic()-started,2)
report.write_text(json.dumps(result,indent=2),encoding='utf-8')
print(json.dumps(result,indent=2))
