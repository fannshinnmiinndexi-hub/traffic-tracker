"""Verify the real default SFX launch command, without /C or other executable switches."""
import ctypes as C
from ctypes import wintypes as W
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import shutil
import time
import uuid
import psutil
ROOT=Path(__file__).resolve().parents[1]
temp=ROOT/'build'/'normal-launch-temp'
stage=ROOT/'build'/('normal-release-'+uuid.uuid4().hex[:8])
temp.mkdir(exist_ok=True)
stage.mkdir(parents=True)
exe=stage/'TrafficTracker.exe'
shutil.copy2(ROOT/'dist'/'TrafficTracker.exe',exe)
(stage/'portable.flag').write_bytes(b'')
data=stage/'TrafficTracker-data'
data.mkdir(parents=True,exist_ok=True)
(data/'settings.json').write_text('{"minimize_to_tray":false}',encoding='utf-8')
env=os.environ.copy()
env.update(PATH=str(Path(env.get('SystemRoot','C:/Windows'))/'System32'),
           TEMP=str(temp),TMP=str(temp),LOCALAPPDATA=str(ROOT/'build'/'unused-local-appdata'),
           PYTHONHOME='C:/TrafficTracker-no-python',PYTHONPATH='C:/TrafficTracker-no-packages')
process=subprocess.Popen([str(exe)],env=env,cwd=ROOT/'build')
parent=psutil.Process(process.pid)
started=time.monotonic()
user=C.WinDLL('user32',use_last_error=True)
CALLBACK=C.WINFUNCTYPE(W.BOOL,W.HWND,W.LPARAM)
user.GetWindowThreadProcessId.argtypes=[W.HWND,C.POINTER(W.DWORD)]
user.PostMessageW.argtypes=[W.HWND,W.UINT,W.WPARAM,W.LPARAM]
user.GetWindowTextW.argtypes=[W.HWND,W.LPWSTR,C.c_int]
window=None
runtime_pids=set()
rows=0
while time.monotonic()-started<30 and process.poll() is None:
    try:
        runtime_pids.update(c.pid for c in parent.children(recursive=True)
                            if c.name().casefold()=='trackerruntime.exe')
    except psutil.Error:
        pass
    found=[]
    def visit(hwnd,param):
        pid=W.DWORD()
        user.GetWindowThreadProcessId(hwnd,C.byref(pid))
        if pid.value in runtime_pids:
            title=C.create_unicode_buffer(256)
            user.GetWindowTextW(hwnd,title,256)
            if title.value=='TrafficTracker':
                found.append(hwnd)
        return True
    callback=CALLBACK(visit)
    user.EnumWindows(callback,0)
    if found:
        window=found[0]
    if (data/'traffic.sqlite3').exists():
        try:
            with sqlite3.connect(data/'traffic.sqlite3') as db:
                rows=db.execute('SELECT COUNT(*) FROM interfaces').fetchone()[0]
        except sqlite3.Error:
            pass
    if window and rows:
        break
    time.sleep(.5)
if not window or not rows:
    process.terminate()
    raise RuntimeError('Default launch failed: window=%s rows=%s'%(window,rows))
user.PostMessageW(window,0x10,0,0)
exit_code=process.wait(timeout=35)
with sqlite3.connect(data/'traffic.sqlite3') as db:
    integrity=db.execute('PRAGMA quick_check').fetchone()[0]
    completed=db.execute('SELECT COUNT(*) FROM sessions WHERE ended IS NOT NULL').fetchone()[0]
result=dict(ok=integrity=='ok' and completed>0,default_command=True,portable_data=True,sfx_exit_code=exit_code,
            interface_rows=rows,integrity=integrity,completed_sessions=completed,
            launch_and_close_seconds=round(time.monotonic()-started,2))
assert result['ok'],result
(ROOT/'build'/'default-launch-verification.json').write_text(json.dumps(result,indent=2),encoding='utf-8')
print(json.dumps(result,indent=2))
