"""Development-only visual QA, with explicitly labeled synthetic history."""
import argparse
from pathlib import Path
import sys
import time
import uuid
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
from model import Store, load_settings
from ui import Application
import tkinter as tk
from window_capture import capture

rootdir=Path(__file__).resolve().parents[1]
directory=rootdir/'build'/('qa-fixture-'+uuid.uuid4().hex[:8])
directory.mkdir(parents=True)
store=Store(directory/'traffic.sqlite3')
now=int(time.time())//60*60
apps=[('qa-browser','[QA fixture] Browser',sys.executable),
      ('qa-sync','[QA fixture] Sync',''),('qa-media','[QA fixture] Media','')]
flows=[]
for minute in range(100):
    ts=now-(99-minute)*60
    for i,(key,name,path) in enumerate(apps):
        rx=(i+1)*42000+(minute%12)*7300
        tx=(i+1)*1200
        flows.append((ts,key,f'{100+i}:1793100000',100+i,'8.8.8.8',443,'TCP',rx,tx))
store.record([(now-minute*60,'Mihomo',80000+(minute%8)*10000,14000,60) for minute in range(100)],flows,apps,
             ('qa-fixture',now-6000,now,0,0))
store.close()
root=tk.Tk()
args=argparse.Namespace(exit_after=None,ui_test=str(rootdir/'build'/'qa-ui-report.json'))
app=Application(root,directory,load_settings(directory),args)
errors=[]
def on_error(kind,value,tb):
    errors.append(str(value))
    import traceback
    traceback.print_exception(kind,value,tb)
root.report_callback_exception=on_error

def screenshot(name):
    root.update_idletasks()
    capture(root,rootdir/'build'/name)

def inspect():
    screenshot('qa-overview.png')
    if app.apps.get_children():
        app.apps.selection_set(app.apps.get_children()[0])
        app.open_selected()
        root.update()
        d=app.dialogs[0]
        capture(d.window,rootdir/'build'/'qa-detail.png')
        d.close()
    app.navigate('Settings')
    root.update_idletasks()
    screenshot('qa-settings.png')
    app.navigate('Interfaces')
    root.update_idletasks()
    screenshot('qa-interfaces.png')
    app.navigate('Overview')
root.after(6500,inspect)
root.mainloop()
if errors:
    raise RuntimeError(errors)
print('Visual QA completed:',args.ui_test)
