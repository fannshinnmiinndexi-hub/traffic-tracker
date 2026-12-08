"""Bootstrap for the embedded runtime. Executed from IExpress' private temp directory."""
import ctypes
import os
from pathlib import Path
import sys
import traceback
import zipfile

base = Path(__file__).resolve().parent
try:
    with zipfile.ZipFile(base/'resources.zip') as archive:
        for entry in archive.infolist():
            target = (base/entry.filename).resolve()
            if not target.is_relative_to(base):
                raise RuntimeError('Invalid packaged resource path')
        archive.extractall(base)
    os.environ['TCL_LIBRARY'] = str(base/'tcl'/'tcl8.6')
    os.environ['TK_LIBRARY'] = str(base/'tcl'/'tk8.6')
    sys.path.insert(0,str(base/'app'))
    import psutil
    # The SFX waits for this process. Its image path remains the original portable exe.
    for ancestor in psutil.Process().parents()[:4]:
        try:
            command = ancestor.cmdline()
            candidates = ([command[0]] if command else []) + [ancestor.exe()]
            image = next((Path(value).resolve() for value in candidates
                          # TrafficTracker.exe or a versioned TrafficTracker-v1.1.exe
                          if Path(value).name.casefold().startswith('traffictracker')
                          and Path(value).suffix.casefold()=='.exe' and Path(value).is_file()), None)
            if image is not None:
                os.environ['TRAFFICTRACKER_EXE'] = str(image)
                break
        except (OSError,psutil.Error):
            pass
    from main import main
    raise SystemExit(main())
except SystemExit:
    raise
except Exception:
    text = traceback.format_exc()
    try:
        (base/'startup-error.txt').write_text(text,encoding='utf-8')
    except OSError:
        pass
    ctypes.windll.user32.MessageBoxW(None,text,'TrafficTracker could not start',0x10)
    raise
