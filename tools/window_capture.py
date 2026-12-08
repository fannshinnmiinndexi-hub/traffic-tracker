"""Capture only an application window using PrintWindow (never a desktop grab)."""
import ctypes as C
from ctypes import wintypes as W
from PIL import Image


def capture(window,path):
    window.update()
    user,gdi=C.WinDLL('user32',use_last_error=True),C.WinDLL('gdi32',use_last_error=True)
    signatures=[(user,'GetAncestor',[W.HWND,W.UINT],W.HWND),
        (user,'GetWindowRect',[W.HWND,C.POINTER(W.RECT)],W.BOOL),
        (user,'GetDC',[W.HWND],W.HDC),(user,'ReleaseDC',[W.HWND,W.HDC],C.c_int),
        (user,'PrintWindow',[W.HWND,W.HDC,W.UINT],W.BOOL),
        (gdi,'CreateCompatibleDC',[W.HDC],W.HDC),
        (gdi,'CreateDIBSection',[W.HDC,C.c_void_p,W.UINT,C.POINTER(C.c_void_p),W.HANDLE,W.DWORD],W.HBITMAP),
        (gdi,'SelectObject',[W.HDC,W.HANDLE],W.HANDLE),
        (gdi,'DeleteObject',[W.HANDLE],W.BOOL),(gdi,'DeleteDC',[W.HDC],W.BOOL)]
    for api,name,args,ret in signatures:
        fn=getattr(api,name)
        fn.argtypes,fn.restype=args,ret
    hwnd=user.GetAncestor(window.winfo_id(),2)
    rect=W.RECT()
    user.GetWindowRect(hwnd,C.byref(rect))
    width,height=rect.right-rect.left,rect.bottom-rect.top
    import struct
    header=C.create_string_buffer(struct.pack('<IiiHHIIiiII',40,width,-height,1,32,0,width*height*4,0,0,0,0))
    bits=C.c_void_p()
    dc=user.GetDC(hwnd)
    memory=gdi.CreateCompatibleDC(dc)
    bmp=gdi.CreateDIBSection(dc,header,0,C.byref(bits),None,0)
    old=gdi.SelectObject(memory,bmp)
    try:
        if not user.PrintWindow(hwnd,memory,2):
            raise C.WinError(C.get_last_error())
        raw=C.string_at(bits,width*height*4)
        Image.frombytes('RGB',(width,height),raw,'raw','BGRX').save(path)
    finally:
        gdi.SelectObject(memory,old)
        gdi.DeleteObject(bmp)
        gdi.DeleteDC(memory)
        user.ReleaseDC(hwnd,dc)
