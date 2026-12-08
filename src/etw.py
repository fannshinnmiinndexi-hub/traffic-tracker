"""Owned real-time Windows ETW session. No drivers or packet payload collection."""
import ctypes as C
from ctypes import wintypes as W
import socket
import struct
import threading
import uuid

class GUID(C.Structure):
    _fields_ = [('a', W.DWORD), ('b', W.WORD), ('c', W.WORD), ('d', C.c_ubyte * 8)]
    @classmethod
    def parse(cls, value):
        return cls.from_buffer_copy(uuid.UUID(value).bytes_le)

class WNODE(C.Structure):
    _fields_ = [('BufferSize', W.ULONG), ('ProviderId', W.ULONG), ('HistoricalContext', C.c_uint64),
                ('TimeStamp', C.c_int64), ('Guid', GUID), ('ClientContext', W.ULONG), ('Flags', W.ULONG)]

class PROPERTIES(C.Structure):
    _fields_ = [('Wnode', WNODE)] + [(n, W.ULONG) for n in
        ('BufferSize','MinimumBuffers','MaximumBuffers','MaximumFileSize','LogFileMode',
         'FlushTimer','EnableFlags')] + [('AgeLimit', W.LONG)] + [(n, W.ULONG) for n in
        ('NumberOfBuffers','FreeBuffers','EventsLost','BuffersWritten','LogBuffersLost',
         'RealTimeBuffersLost')] + [('LoggerThreadId', W.HANDLE),
         ('LogFileNameOffset', W.ULONG), ('LoggerNameOffset', W.ULONG)]

class DESCRIPTOR(C.Structure):
    _fields_ = [('Id', W.WORD), ('Version', C.c_ubyte), ('Channel', C.c_ubyte),
        ('Level', C.c_ubyte), ('Opcode', C.c_ubyte), ('Task', W.WORD), ('Keyword', C.c_uint64)]

class HEADER(C.Structure):
    _fields_ = [('Size', W.WORD), ('HeaderType', W.WORD), ('Flags', W.WORD),
        ('EventProperty', W.WORD), ('ThreadId', W.DWORD), ('ProcessId', W.DWORD),
        ('TimeStamp', C.c_int64), ('ProviderId', GUID), ('EventDescriptor', DESCRIPTOR),
        ('ProcessorTime', C.c_uint64), ('ActivityId', GUID)]

class RECORD(C.Structure):
    _fields_ = [('EventHeader', HEADER), ('BufferContext', W.DWORD),
        ('ExtendedDataCount', W.WORD), ('UserDataLength', W.WORD),
        ('ExtendedData', C.c_void_p), ('UserData', C.c_void_p), ('UserContext', C.c_void_p)]

class TRACE_HEADER(C.Structure):
    _fields_ = [('Size', W.WORD), ('FieldTypeFlags', W.WORD), ('Version', W.DWORD),
        ('ThreadId', W.DWORD), ('ProcessId', W.DWORD), ('TimeStamp', C.c_int64),
        ('Guid', GUID), ('ProcessorTime', C.c_uint64)]

class TRACE(C.Structure):
    _fields_ = [('Header', TRACE_HEADER), ('InstanceId', W.ULONG), ('ParentInstanceId', W.ULONG),
        ('ParentGuid', GUID), ('MofData', C.c_void_p), ('MofLength', W.ULONG), ('ClientContext', W.ULONG)]

class TIMEZONE(C.Structure):
    _fields_ = [('Bias', W.LONG), ('StandardName', W.WCHAR * 32),
        ('StandardDate', (W.WORD * 8)), ('StandardBias', W.LONG),
        ('DaylightName', W.WCHAR * 32), ('DaylightDate', (W.WORD * 8)), ('DaylightBias', W.LONG)]

class LOG_HEADER(C.Structure):
    _fields_ = [(n, W.ULONG) for n in ('BufferSize','Version','ProviderVersion','NumberOfProcessors')] + [
        ('EndTime', C.c_int64)] + [(n, W.ULONG) for n in ('TimerResolution','MaximumFileSize',
        'LogFileMode','BuffersWritten','StartBuffers','PointerSize','EventsLost','CpuSpeedInMHz')] + [
        ('LoggerName', W.LPWSTR), ('LogFileName', W.LPWSTR), ('TimeZone', TIMEZONE),
        ('BootTime', C.c_int64), ('PerfFreq', C.c_int64), ('StartTime', C.c_int64),
        ('ReservedFlags', W.ULONG), ('BuffersLost', W.ULONG)]

CALLBACK = C.WINFUNCTYPE(None, C.POINTER(RECORD))

class LOGFILE(C.Structure):
    _fields_ = [('LogFileName', W.LPWSTR), ('LoggerName', W.LPWSTR), ('CurrentTime', C.c_int64),
        ('BuffersRead', W.ULONG), ('ProcessTraceMode', W.ULONG), ('CurrentEvent', TRACE),
        ('LogfileHeader', LOG_HEADER), ('BufferCallback', C.c_void_p), ('BufferSize', W.ULONG),
        ('Filled', W.ULONG), ('EventsLost', W.ULONG), ('EventRecordCallback', CALLBACK),
        ('IsKernelTrace', W.ULONG), ('Context', C.c_void_p)]

EVENTS = {10: ('TCP',False,False), 11: ('TCP',True,False),
    26: ('TCP',False,True), 27: ('TCP',True,True),
    42: ('UDP',False,False), 43: ('UDP',True,False),
    58: ('UDP',False,True), 59: ('UDP',True,True)}


def decode(event_id, data):
    """Manifest send/receive common prefix: payload PID,size,daddr,saddr,dport,sport.

    Never use header PID: kernel receive operations can run in another thread.
    Connection/copy/retransmit events are excluded to prevent duplicate counts.
    """
    kind = EVENTS.get(event_id)
    if kind is None:
        return None
    proto, received, v6 = kind
    width = 16 if v6 else 4
    if len(data) < 12 + width * 2:
        raise ValueError('Truncated network event')
    pid, size = struct.unpack_from('<II', data)
    family = socket.AF_INET6 if v6 else socket.AF_INET
    dest = socket.inet_ntop(family, data[8:8+width])
    source = socket.inet_ntop(family, data[8+width:8+width*2])
    dport, sport = struct.unpack_from('!HH', data, 8+width*2)
    return (pid, size, source if received else dest, sport if received else dport,
            proto, received, dest if received else source)


class NetworkTrace:
    def __init__(self, sink):
        import os
        self.sink = sink
        self.name = 'TrafficTracker-%s-%s' % (os.getpid(), uuid.uuid4().hex[:8])
        self.session = C.c_uint64()
        self.consumer = None
        self.error = ''
        self.decode_errors = self.events = self.lost = 0
        self.running = False
        self._stop = threading.Event()
        self.api = C.WinDLL('advapi32', use_last_error=True)
        signatures = {
            'StartTraceW': ([C.POINTER(C.c_uint64), W.LPCWSTR, C.POINTER(PROPERTIES)], W.ULONG),
            'ControlTraceW': ([C.c_uint64, W.LPCWSTR, C.POINTER(PROPERTIES), W.ULONG], W.ULONG),
            'EnableTraceEx2': ([C.c_uint64, C.POINTER(GUID), W.ULONG, C.c_ubyte,
                              C.c_uint64, C.c_uint64, W.ULONG, C.c_void_p], W.ULONG),
            'OpenTraceW': ([C.POINTER(LOGFILE)], C.c_uint64),
            'ProcessTrace': ([C.POINTER(C.c_uint64), W.ULONG, C.c_void_p, C.c_void_p], W.ULONG),
            'CloseTrace': ([C.c_uint64], W.ULONG)}
        for name, (args, restype) in signatures.items():
            fn = getattr(self.api, name)
            fn.argtypes, fn.restype = args, restype
        self._memory = C.create_string_buffer(C.sizeof(PROPERTIES) + 2048)
        self.props = C.cast(self._memory, C.POINTER(PROPERTIES))
        p = self.props.contents
        p.Wnode.BufferSize = C.sizeof(self._memory)
        p.Wnode.Flags, p.Wnode.ClientContext = 0x20000, 1
        p.Wnode.Guid = GUID.parse(str(uuid.uuid4()))
        p.BufferSize, p.MinimumBuffers, p.MaximumBuffers = 64, 16, 128
        p.LogFileMode, p.FlushTimer = 0x100, 1
        p.LoggerNameOffset = C.sizeof(PROPERTIES)
        self.callback = CALLBACK(self._event)
        self.thread = None

    def start(self):
        code = self.api.StartTraceW(C.byref(self.session), self.name, self.props)
        if code:
            self.error = ('Administrator access is required for application traffic.'
                          if code == 5 else 'StartTrace failed: Windows error %s' % code)
            return False
        provider = GUID.parse('7dd42a49-5329-4832-8dfd-43d979153a88')
        code = self.api.EnableTraceEx2(self.session, C.byref(provider), 1, 5, 0x30, 0, 0, None)
        if code:
            self.error = 'Network provider unavailable: Windows error %s' % code
            self.stop()
            return False
        self.log = LOGFILE()
        self.log.LoggerName = self.name
        self.log.ProcessTraceMode = 0x10000100
        self.log.EventRecordCallback = self.callback
        handle = self.api.OpenTraceW(C.byref(self.log))
        if handle == 0xffffffffffffffff:
            self.error = 'OpenTrace failed: Windows error %s' % C.get_last_error()
            self.stop()
            return False
        self.consumer = C.c_uint64(handle)
        self.running = True
        self.thread = threading.Thread(target=self._consume, name='ETW consumer', daemon=True)
        self.thread.start()
        return True

    def _consume(self):
        code = self.api.ProcessTrace(C.byref(self.consumer), 1, None, None)
        if code not in (0,1223) and not self._stop.is_set():
            self.error = 'Trace stopped: Windows error %s' % code
        self.running = False

    def _event(self, pointer):
        try:
            event = pointer.contents
            eid = event.EventHeader.EventDescriptor.Id
            if eid not in EVENTS:
                return
            result = decode(eid, C.string_at(event.UserData, event.UserDataLength))
            if result:
                timestamp = event.EventHeader.TimeStamp / 10_000_000 - 11644473600
                self.sink(timestamp, result)
                self.events += 1
        except Exception:
            self.decode_errors += 1

    def health(self):
        if self.session.value:
            if not self.api.ControlTraceW(self.session, self.name, self.props, 0):
                self.lost = self.props.contents.EventsLost + self.props.contents.RealTimeBuffersLost
        return dict(running=self.running, error=self.error, events=self.events,
                    lost=self.lost, decode_errors=self.decode_errors)

    def stop(self):
        self._stop.set()
        if self.session.value:
            self.api.ControlTraceW(self.session, self.name, self.props, 1)
            self.session.value = 0
        if self.consumer is not None:
            self.api.CloseTrace(self.consumer)
        if self.thread and self.thread is not threading.current_thread():
            self.thread.join(5)
        self.running = False

