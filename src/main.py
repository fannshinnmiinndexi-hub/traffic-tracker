"""Windows desktop entrypoint and packaged runtime smoke diagnostics."""
import argparse
import ctypes
import json
import logging
from logging.handlers import RotatingFileHandler
import msvcrt
import os
from pathlib import Path
import sys
import time
import traceback
from model import VERSION, data_directory, load_settings


def main():
    parser = argparse.ArgumentParser(description='TrafficTracker local network analytics')
    parser.add_argument('--data-dir')
    parser.add_argument('--headless-seconds',type=float)
    parser.add_argument('--report')
    parser.add_argument('--exit-after',type=float)
    parser.add_argument('--ui-test')
    parser.add_argument('--tray', action='store_true', help='Start collecting with the window hidden in the tray')
    args = parser.parse_args()
    directory = data_directory(args.data_dir)
    # One writer per data folder, including an elevated replacement instance.
    lock = open(directory/'instance.lock','a+b')
    lock.seek(0)
    acquired = False
    for _ in range(40):
        try:
            lock.seek(0)
            msvcrt.locking(lock.fileno(),msvcrt.LK_NBLCK,1)
            acquired = True
            break
        except OSError:
            time.sleep(.1)
    if not acquired:
        lock.close()
        return 0
    try:
        handler = RotatingFileHandler(directory/'TrafficTracker.log',maxBytes=1_000_000,backupCount=2,encoding='utf-8')
        logging.basicConfig(level=logging.INFO,handlers=[handler],format='%(asctime)s %(levelname)s %(message)s')
        settings = load_settings(directory)
        if args.headless_seconds:
            from collector import Collector
            from model import Store
            from winhelpers import is_admin
            collector = Collector(directory,settings)
            collector.start()
            collector.request('Today',[])
            time.sleep(max(2,min(120,args.headless_seconds)))
            latest = dict(collector.latest)
            alive = collector.is_alive()
            collector.stop()
            store = Store(directory/'traffic.sqlite3')
            integrity = store.db.execute('PRAGMA quick_check').fetchone()[0]
            rows = store.db.execute('SELECT COUNT(*) FROM interfaces').fetchone()[0]
            store.close()
            report = dict(version=VERSION,ok=alive and not collector.storage_error and integrity=='ok',
                admin=is_admin(),integrity=integrity,interface_rows=rows,latest=latest,
                python_executable=sys.executable,python_path=sys.path,python_prefix=sys.prefix,
                portable_executable=os.environ.get('TRAFFICTRACKER_EXE'),runtime_isolated=bool(sys.flags.isolated))
            if args.report:
                Path(args.report).write_text(json.dumps(report,indent=2),encoding='utf-8')
            return 0 if report['ok'] else 2
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except Exception:
            pass
        import tkinter as tk
        from ui import Application
        root = tk.Tk()
        def on_error(kind,value,tb):
            logging.error('UI callback failed',exc_info=(kind,value,tb))
        root.report_callback_exception = on_error
        app = Application(root,directory,settings,args)
        root.mainloop()
        if not app.closed:
            app.quit()
        return 0
    except Exception:
        logging.exception('Fatal application error')
        ctypes.windll.user32.MessageBoxW(None,traceback.format_exc(),'TrafficTracker error',0x10)
        return 2
    finally:
        lock.seek(0)
        msvcrt.locking(lock.fileno(),msvcrt.LK_UNLCK,1)
        lock.close()

if __name__=='__main__':
    raise SystemExit(main())
