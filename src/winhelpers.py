"""Native shell helpers: executable icons, tray lifecycle, elevation."""
import ctypes as C
from ctypes import wintypes as W
import os
from pathlib import Path
import queue
import subprocess
import sys
import threading


def is_admin():
    return bool(C.windll.shell32.IsUserAnAdmin())


def elevate(data_dir=None, tray=False):
    exe = os.environ.get('TRAFFICTRACKER_EXE')
    arguments = []
    if not exe:
        exe = sys.executable
        arguments.append(str(Path(__file__).with_name('main.py')))
    portable = bool(os.environ.get('TRAFFICTRACKER_EXE') and
                    (Path(exe).parent/'portable.flag').exists())
    if data_dir is not None and not portable:
        arguments.extend(('--data-dir', str(data_dir)))
    if tray:
        arguments.append('--tray')
    if os.environ.get('TRAFFICTRACKER_EXE'):
        # IExpress accepts app arguments only through its /C: launch command.
        command = 'TrackerRuntime.exe boot.py ' + subprocess.list2cmdline(arguments)
        args = subprocess.list2cmdline(['/Q', '/C:' + command])
    else:
        args = subprocess.list2cmdline(arguments)
    shell = C.WinDLL('shell32',use_last_error=True)
    shell.ShellExecuteW.argtypes = [W.HWND,W.LPCWSTR,W.LPCWSTR,W.LPCWSTR,W.LPCWSTR,C.c_int]
    shell.ShellExecuteW.restype = C.c_void_p
    return int(shell.ShellExecuteW(None,'runas',exe,args,str(Path(exe).parent),1) or 0) > 32


class SHINFO(C.Structure):
    _fields_ = [('hIcon',W.HICON),('iIcon',C.c_int),('dwAttributes',W.DWORD),
                ('szDisplayName',W.WCHAR*260),('szTypeName',W.WCHAR*80)]


def icon_ppm(path):
    if not path or not Path(path).is_file():
        return None
    shell,user,gdi = C.WinDLL('shell32'),C.WinDLL('user32'),C.WinDLL('gdi32')
    shell.SHGetFileInfoW.argtypes = [W.LPCWSTR,W.DWORD,C.POINTER(SHINFO),W.UINT,W.UINT]
    shell.SHGetFileInfoW.restype = C.c_size_t
    info = SHINFO()
    if not shell.SHGetFileInfoW(path,0,C.byref(info),C.sizeof(info),0x101):
        return None
    for api,name,args,ret in [
        (gdi,'CreateCompatibleDC',[W.HDC],W.HDC),
        (gdi,'CreateDIBSection',[W.HDC,C.c_void_p,W.UINT,C.POINTER(C.c_void_p),W.HANDLE,W.DWORD],W.HBITMAP),
        (gdi,'SelectObject',[W.HDC,W.HANDLE],W.HANDLE),
        (gdi,'DeleteObject',[W.HANDLE],W.BOOL),(gdi,'DeleteDC',[W.HDC],W.BOOL),
        (user,'DrawIconEx',[W.HDC,C.c_int,C.c_int,W.HICON,C.c_int,C.c_int,W.UINT,W.HBRUSH,W.UINT],W.BOOL),
        (user,'DestroyIcon',[W.HICON],W.BOOL)]:
        fn = getattr(api,name)
        fn.argtypes,fn.restype = args,ret
    # 32-bit top-down DIB. Flatten icon transparency against the table background.
    import struct
    header = struct.pack('<IiiHHIIiiII',40,20,-20,1,32,0,1600,0,0,0,0)
    memory = C.create_string_buffer(header)
    bits = C.c_void_p()
    dc = gdi.CreateCompatibleDC(None)
    bmp = gdi.CreateDIBSection(dc,memory,0,C.byref(bits),None,0)
    old = gdi.SelectObject(dc,bmp)
    C.memmove(bits,bytes([0x27,0x1e,0x16,0xff])*400,1600)
    user.DrawIconEx(dc,0,0,info.hIcon,20,20,0,None,3)
    raw = C.string_at(bits,1600)
    rgb = bytearray()
    for i in range(0,len(raw),4):
        rgb.extend((raw[i+2],raw[i+1],raw[i]))
    gdi.SelectObject(dc,old)
    gdi.DeleteObject(bmp)
    gdi.DeleteDC(dc)
    user.DestroyIcon(info.hIcon)
    return b'P6\n20 20\n255\n'+rgb


class Tray:
    def __init__(self, icon_path, events):
        self.icon_path,self.events = str(icon_path),events
        self.hwnd = None
        self.available = False
        self.error = ''
        self.ready = threading.Event()
        self.thread = threading.Thread(target=self._run,daemon=True,name='Shell notification icon')
        self.thread.start()
        self.ready.wait(2)

    def _run(self):
        user,shell,kernel = C.WinDLL('user32',use_last_error=True),C.WinDLL('shell32',use_last_error=True),C.WinDLL('kernel32',use_last_error=True)
        PROC = C.WINFUNCTYPE(C.c_ssize_t,W.HWND,W.UINT,W.WPARAM,W.LPARAM)
        class WC(C.Structure):
            _fields_ = [('style',W.UINT),('proc',PROC),('clsExtra',C.c_int),('wndExtra',C.c_int),
                ('instance',W.HINSTANCE),('icon',W.HICON),('cursor',W.HANDLE),
                ('brush',W.HBRUSH),('menu',W.LPCWSTR),('name',W.LPCWSTR)]
        class NID(C.Structure):
            _fields_ = [('size',W.DWORD),('hwnd',W.HWND),('id',W.UINT),('flags',W.UINT),
                ('callback',W.UINT),('icon',W.HICON),('tip',W.WCHAR*128),
                ('state',W.DWORD),('stateMask',W.DWORD),('info',W.WCHAR*256),
                ('version',W.UINT),('title',W.WCHAR*64),('infoFlags',W.DWORD),
                ('guid',C.c_ubyte*16),('balloonIcon',W.HICON)]
        user.DefWindowProcW.argtypes = [W.HWND,W.UINT,W.WPARAM,W.LPARAM]
        user.DefWindowProcW.restype = C.c_ssize_t
        user.CreateWindowExW.argtypes = [W.DWORD,W.LPCWSTR,W.LPCWSTR,W.DWORD,C.c_int,C.c_int,
            C.c_int,C.c_int,W.HWND,W.HMENU,W.HINSTANCE,C.c_void_p]
        user.CreateWindowExW.restype = W.HWND
        user.LoadImageW.argtypes = [W.HINSTANCE,W.LPCWSTR,W.UINT,C.c_int,C.c_int,W.UINT]
        user.LoadImageW.restype = W.HANDLE
        user.DestroyWindow.argtypes = [W.HWND]
        user.DestroyIcon.argtypes = [W.HICON]
        shell.Shell_NotifyIconW.argtypes = [W.DWORD,C.POINTER(NID)]
        kernel.GetModuleHandleW.argtypes = [W.LPCWSTR]
        kernel.GetModuleHandleW.restype = W.HMODULE
        taskbar_created = user.RegisterWindowMessageW('TaskbarCreated')
        def proc(hwnd,msg,wp,lp):
            if msg == taskbar_created and hasattr(self,'nid'):
                shell.Shell_NotifyIconW(0,C.byref(self.nid))
            if msg == 0x8001:
                if lp in (0x202,0x203):
                    self.events.put('show')
                elif lp == 0x205:
                    self.events.put('menu')
                return 0
            if msg == 0x10:
                shell.Shell_NotifyIconW(2,C.byref(self.nid))
                user.DestroyWindow(hwnd)
                return 0
            if msg == 2:
                user.PostQuitMessage(0)
                return 0
            return user.DefWindowProcW(hwnd,msg,wp,lp)
        self.callback = PROC(proc)
        name = 'TrafficTrackerTray'+str(os.getpid())
        wc = WC(0,self.callback,0,0,kernel.GetModuleHandleW(None),None,None,None,None,name)
        user.RegisterClassW(C.byref(wc))
        self.hwnd = user.CreateWindowExW(0,name,name,0,0,0,0,0,None,None,wc.instance,None)
        self.nid = NID()
        self.nid.size,self.nid.hwnd,self.nid.id = C.sizeof(NID),self.hwnd,1
        self.nid.flags,self.nid.callback = 1|2|4,0x8001
        self.nid.icon = user.LoadImageW(None,self.icon_path,1,16,16,0x10)
        self.nid.tip = 'TrafficTracker • Click to open; right-click for menu'
        self.available = bool(shell.Shell_NotifyIconW(0,C.byref(self.nid)))
        if not self.available:
            self.error = 'Shell notification icon unavailable (Windows error %s)' % C.get_last_error()
        self.ready.set()
        msg = W.MSG()
        while user.GetMessageW(C.byref(msg),None,0,0) > 0:
            user.TranslateMessage(C.byref(msg))
            user.DispatchMessageW(C.byref(msg))
        if self.nid.icon:
            user.DestroyIcon(self.nid.icon)

    def stop(self):
        if self.hwnd:
            user = C.WinDLL('user32')
            user.PostMessageW.argtypes = [W.HWND,W.UINT,W.WPARAM,W.LPARAM]
            user.PostMessageW(self.hwnd,0x10,0,0)
        self.thread.join(2)
