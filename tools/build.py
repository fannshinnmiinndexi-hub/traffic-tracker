"""Offline Windows one-file packaging using the OS IExpress cabinet launcher."""
import argparse
import ctypes as C
from ctypes import wintypes as W
import hashlib
import json
import os
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import zipfile

ROOT = Path(__file__).resolve().parents[1]
STAGE = ROOT/'build'/'runtime'
DIST = ROOT/'dist'


def update_icon(exe, icon):
    data = icon.read_bytes()
    count = struct.unpack_from('<H',data,4)[0]
    kernel = C.WinDLL('kernel32',use_last_error=True)
    kernel.BeginUpdateResourceW.argtypes = [W.LPCWSTR,W.BOOL]
    kernel.BeginUpdateResourceW.restype = W.HANDLE
    kernel.UpdateResourceW.argtypes = [W.HANDLE,C.c_void_p,C.c_void_p,W.WORD,C.c_void_p,W.DWORD]
    kernel.UpdateResourceW.restype = W.BOOL
    kernel.EndUpdateResourceW.argtypes = [W.HANDLE,W.BOOL]
    handle = kernel.BeginUpdateResourceW(str(exe),False)
    if not handle:
        raise C.WinError(C.get_last_error())
    group = struct.pack('<HHH',0,1,count)
    try:
        for i in range(count):
            entry = data[6+i*16:22+i*16]
            size,offset = struct.unpack_from('<II',entry,8)
            blob = C.create_string_buffer(data[offset:offset+size])
            if not kernel.UpdateResourceW(handle,C.c_void_p(3),C.c_void_p(i+1),1033,blob,size):
                raise C.WinError(C.get_last_error())
            group += entry[:12]+struct.pack('<H',i+1)
        blob = C.create_string_buffer(group)
        if not kernel.UpdateResourceW(handle,C.c_void_p(14),C.c_void_p(101),1033,blob,len(group)):
            raise C.WinError(C.get_last_error())
    except Exception:
        kernel.EndUpdateResourceW(handle,True)
        raise
    if not kernel.EndUpdateResourceW(handle,False):
        raise C.WinError(C.get_last_error())


def build():
    STAGE.mkdir(parents=True,exist_ok=True)
    DIST.mkdir(exist_ok=True)
    # Release files and existing history are intentionally left in place.
    if not (DIST/'portable.flag').exists():
        (DIST/'portable.flag').write_bytes(b'')
    python = Path(sys.base_prefix)
    shutil.copy2(python/'pythonw.exe',STAGE/'TrackerRuntime.exe')
    for p in python.glob('*.dll'):
        shutil.copy2(p,STAGE/p.name)
    for p in (python/'DLLs').iterdir():
        if p.suffix.lower() in ('.pyd','.dll'):
            shutil.copy2(p,STAGE/p.name)
    (STAGE/'python312._pth').write_text('python312.zip\n.\n',encoding='ascii')
    excluded = {'site-packages','test','tests','__pycache__','idlelib','ensurepip','venv','turtledemo'}
    with zipfile.ZipFile(STAGE/'python312.zip','w',zipfile.ZIP_DEFLATED,compresslevel=6) as archive:
        for directory,children,filenames in os.walk(python/'Lib'):
            children[:] = sorted(name for name in children if name not in excluded)
            for name in sorted(filenames):
                if name.endswith('.py'):
                    p=Path(directory)/name
                    archive.write(p,p.relative_to(python/'Lib').as_posix())
    import psutil
    with zipfile.ZipFile(STAGE/'resources.zip','w',zipfile.ZIP_DEFLATED,compresslevel=6) as archive:
        for sub in ('tcl8.6','tk8.6','tcl8'):
            for p in sorted((python/'tcl'/sub).rglob('*')):
                if p.is_file():
                    archive.write(p,'tcl/'+p.relative_to(python/'tcl').as_posix())
        package = Path(psutil.__file__).parent
        for p in package.rglob('*'):
            if p.is_file() and '__pycache__' not in p.parts:
                archive.write(p,'psutil/'+p.relative_to(package).as_posix())
        for p in sorted((ROOT/'src').glob('*')):
            if p.suffix in ('.py','.ico'):
                archive.write(p,'app/'+p.name)
        for name in ('README.md','THIRD_PARTY_NOTICES.txt'):
            if (ROOT/name).exists():
                archive.write(ROOT/name,'app/'+name)
    shutil.copy2(ROOT/'tools'/'boot.py',STAGE/'boot.py')
    # Package filenames are fixed and flat; directory resources are extracted by boot.py.
    files = sorted(p.name for p in STAGE.iterdir() if p.is_file())
    # Each build gets its own versioned name (her rule): TrafficTracker-v1.1.exe.
    sys.path.insert(0,str(ROOT/'src'))
    from model import VERSION
    target = DIST/('TrafficTracker-v%s.exe' % '.'.join(VERSION.split('.')[:2]))
    sed = ['[Version]','Class=IEXPRESS','SEDVersion=3','[Options]',
        'PackagePurpose=InstallApp','ShowInstallProgramWindow=1','HideExtractAnimation=1',
        'UseLongFileName=1','InsideCompressed=0','CAB_FixedSize=0','CAB_ResvCodeSigning=0',
        'RebootMode=N','InstallPrompt=%InstallPrompt%','DisplayLicense=%DisplayLicense%',
        'FinishMessage=%FinishMessage%','TargetName=%TargetName%','FriendlyName=%FriendlyName%',
        'AppLaunched=%AppLaunched%','PostInstallCmd=%PostInstallCmd%',
        'AdminQuietInstCmd=%AdminQuietInstCmd%','UserQuietInstCmd=%UserQuietInstCmd%',
        'SourceFiles=SourceFiles','[Strings]','InstallPrompt=','DisplayLicense=',
        'FinishMessage=',f'TargetName={target}','FriendlyName=TrafficTracker',
        'AppLaunched=TrackerRuntime.exe boot.py','PostInstallCmd=<None>',
        'AdminQuietInstCmd=TrackerRuntime.exe boot.py','UserQuietInstCmd=TrackerRuntime.exe boot.py']
    sed.extend(f'FILE{i}="{name}"' for i,name in enumerate(files))
    sed.extend(['[SourceFiles]',f'SourceFiles0={STAGE}\\','[SourceFiles0]'])
    sed.extend(f'%FILE{i}%=' for i in range(len(files)))
    specification = ROOT/'build'/'TrafficTracker.sed'
    specification.write_text('\n'.join(sed)+'\n',encoding='ascii')
    print('Packaging',len(files),'files...',flush=True)
    result = subprocess.run(['iexpress.exe','/N','/Q',str(specification)],cwd=ROOT/'build',timeout=180)
    if result.returncode or not target.exists():
        raise RuntimeError('IExpress did not produce the executable. Exit '+str(result.returncode))
    if (ROOT/'src'/'app.ico').exists():
        update_icon(target,ROOT/'src'/'app.ico')
    manifest = dict(name=target.name,bytes=target.stat().st_size,
        sha256=hashlib.sha256(target.read_bytes()).hexdigest(),python=sys.version,
        bundled_runtime=True,build_method='Windows IExpress + isolated Python 3.12/Tk',
        dependencies={'psutil':psutil.__version__},portable_data='TrafficTracker-data')
    (DIST/'build-manifest.json').write_text(json.dumps(manifest,indent=2),encoding='utf-8')
    print(json.dumps(manifest,indent=2),flush=True)

if __name__=='__main__':
    build()
