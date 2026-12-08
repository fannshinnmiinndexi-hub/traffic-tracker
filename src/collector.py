"""Sampling, process identity, minute persistence, and bounded live snapshots."""
from collections import defaultdict, deque
import ctypes as C
from ctypes import wintypes as W
import logging
import os
import queue
import socket
import threading
import time
import uuid
import psutil
from etw import NetworkTrace
from clash import ClashPoller
from model import Store, counter_delta, period_bounds, remote_allowed


class ADAPTER(C.Structure):
    pass
ADAPTER._fields_ = [('Length',W.ULONG),('IfIndex',W.DWORD),('Next',C.POINTER(ADAPTER)),
    ('AdapterName',C.c_char_p),('FirstUnicast',C.c_void_p),('FirstAnycast',C.c_void_p),
    ('FirstMulticast',C.c_void_p),('FirstDns',C.c_void_p),('DnsSuffix',W.LPWSTR),
    ('Description',W.LPWSTR),('FriendlyName',W.LPWSTR)]


def default_interface():
    """Resolve Windows' IPv4 default route without opening a network socket."""
    try:
        api = C.WinDLL('iphlpapi')
        index = W.DWORD()
        api.GetBestInterface.argtypes = [W.DWORD,C.POINTER(W.DWORD)]
        destination = int.from_bytes(socket.inet_aton('1.1.1.1'),'little')
        if api.GetBestInterface(destination,C.byref(index)):
            return None
        size = W.ULONG(32768)
        buffer = C.create_string_buffer(size.value)
        result = api.GetAdaptersAddresses(0,0,None,buffer,C.byref(size))
        if result == 111:
            buffer = C.create_string_buffer(size.value)
            result = api.GetAdaptersAddresses(0,0,None,buffer,C.byref(size))
        if result:
            return None
        adapter = C.cast(buffer,C.POINTER(ADAPTER))
        while adapter:
            if adapter.contents.IfIndex == index.value:
                return adapter.contents.FriendlyName
            adapter = adapter.contents.Next
    except Exception:
        logging.exception('Default route lookup failed')
    return None


def process_identity(pid, timestamp, session):
    if pid == 0:
        return ('unassigned:'+session,'System / unassigned traffic','','0:unknown:'+session)
    try:
        p = psutil.Process(pid)
        with p.oneshot():
            created = p.create_time()
            # Refuse to attribute a delayed event to a reused PID.
            if created > timestamp + .05:
                raise psutil.NoSuchProcess(pid)
            name = p.name()
            try:
                path = p.exe()
            except (psutil.AccessDenied,psutil.NoSuchProcess):
                path = ''
        app = os.path.normcase(path) if path else 'protected:' + name.casefold()
        return app, name, path, '%s:%.6f' % (pid,created)
    except (psutil.NoSuchProcess,psutil.AccessDenied,psutil.ZombieProcess):
        return ('unknown:'+session, 'Unresolved processes', '', '%s:unknown:%s' % (pid,session))


class Collector(threading.Thread):
    def __init__(self, directory, settings):
        super().__init__(name='Traffic sampler',daemon=True)
        self.directory, self.settings = directory, settings
        self.stop_event = threading.Event()
        self.lock = threading.Lock()
        self.pending = {}
        self.live = deque()
        self.rates = deque(maxlen=120)
        self.identities = {}
        self.query_queue = queue.Queue(maxsize=1)
        self.results = queue.Queue(maxsize=2)
        self.latest = {}
        self.trace = NetworkTrace(self.accept_event)
        # Per-site bytes from Clash Verge: (ts second, site, host, app, route) -> [rx, tx]
        self.pending_sites = {}
        self.live_sites = deque()
        self.backlog_sites = []
        self.clash = ClashPoller(self.accept_site)
        self.session = uuid.uuid4().hex
        self.started = time.time()
        self.storage_error = ''
        self.write_failures = 0
        self.dropped_records = 0
        self.backlog_interfaces = []
        self.backlog_flows = []
        self.backlog_identities = {}
        self.overflow = 0
        self.gaps = 0
        self.sequence = 0
        self._paused = False
        self.pause_generation = 0
        self.pause_spans = deque(maxlen=256)
        self.health = dict(running=False,error='Starting capture',events=0,lost=0,decode_errors=0)
        self.store = None

    @property
    def paused(self):
        return self._paused

    @paused.setter
    def paused(self, value):
        value = bool(value)
        if value == self._paused:
            return
        now = time.time()
        self.pause_generation += 1
        if value:
            self.pause_spans.append([now,None])
        elif self.pause_spans and self.pause_spans[-1][1] is None:
            self.pause_spans[-1][1] = now
        self._paused = value

    def accept_event(self, ts, event):
        pid,size,remote,port,proto,received,local = event
        if not size or not remote_allowed(remote,self.settings['exclude_loopback'],self.settings['public_only']):
            return
        if self.paused or any(start <= ts and (end is None or ts < end)
                              for start,end in list(self.pause_spans)):
            return
        key = (int(ts),pid,remote,port,proto)
        with self.lock:
            if len(self.pending) >= 30000 and key not in self.pending:
                key = (int(ts),0,'[destination overflow]',0,proto)
                self.overflow += 1
            value = self.pending.setdefault(key,[0,0,ts])
            value[0 if received else 1] += size
            value[2] = min(value[2],ts)

    def accept_site(self, ts, row):
        site,host,app,route,rx,tx = row
        if self.paused:
            return
        key = (int(ts),site,host,app,route)
        with self.lock:
            if len(self.pending_sites) >= 30000 and key not in self.pending_sites:
                return
            value = self.pending_sites.setdefault(key,[0,0])
            value[0] += rx
            value[1] += tx

    def _drain_sites(self):
        with self.lock:
            pending, self.pending_sites = self.pending_sites, {}
        rows = []
        for (ts,site,host,app,route),(rx,tx) in pending.items():
            rows.append((ts//60*60,site,host,app,route,rx,tx))
            self.live_sites.append((ts,site,host,app,route,rx,tx))
        cutoff = time.time()-60
        self.live_sites = deque(row for row in self.live_sites if row[0] >= cutoff)
        return rows

    def live_site_rows(self, start):
        grouped = {}
        for ts,site,host,app,route,rx,tx in list(self.live_sites):
            if ts < start:
                continue
            row = grouped.setdefault(site,dict(site=site,rx=0,tx=0,hosts=set(),apps={},routes={}))
            row['rx'] += rx
            row['tx'] += tx
            row['hosts'].add(host)
            row['apps'][app] = row['apps'].get(app,0)+rx+tx
            row['routes'][route] = row['routes'].get(route,0)+rx+tx
        for row in grouped.values():
            row['hosts'] = len(row['hosts'])
        return sorted(grouped.values(),key=lambda r:r['rx']+r['tx'],reverse=True)

    def request(self, period, selected):
        request = (period,tuple(selected))
        try:
            self.query_queue.put_nowait(request)
        except queue.Full:
            try:
                self.query_queue.get_nowait()
            except queue.Empty:
                pass
            try:
                self.query_queue.put_nowait(request)
            except queue.Full:
                pass

    def _drain(self):
        with self.lock:
            pending, self.pending = self.pending, {}
        flows, identities, cache = [], {}, {}
        for (ts,pid,remote,port,proto),(rx,tx,event_time) in pending.items():
            # Re-evaluate identity each drain, not a long-lived PID->name cache.
            # A cache is safe only for events in the same second.
            identity = cache.setdefault((pid,ts), None)
            if remote == '[destination overflow]':
                identity = ('overflow:'+self.session,'Unattributed destination overflow','',
                            '0:overflow:'+self.session)
            elif identity is None:
                identity = process_identity(pid,event_time,self.session)
                cache[(pid,ts)] = identity
            app,name,path,process = identity
            identities[app] = (app,name,path)
            flows.append((ts//60*60,app,process,pid,remote,port,proto,rx,tx))
            self.live.append((ts,app,process,pid,remote,port,proto,rx,tx))
        cutoff = time.time()-60
        # ETW can deliver late buffers, so do not assume insertion order == time order.
        self.live = deque(row for row in self.live if row[0] >= cutoff)
        self.identities.update(identities)
        active_apps = {row[1] for row in self.live}
        self.identities = {app: value for app,value in self.identities.items() if app in active_apps}
        return flows,list(identities.values())

    def _persist(self, interfaces, flows, identities, session=None, sites=()):
        self.backlog_sites.extend(sites)
        self.backlog_interfaces.extend(interfaces)
        self.backlog_flows.extend(flows)
        self.backlog_identities.update((row[0],row) for row in identities)
        # Bounded recovery buffer; any overflow is explicitly reported, never estimated.
        for rows in (self.backlog_interfaces,self.backlog_flows,self.backlog_sites):
            if len(rows)>100000:
                remove=len(rows)-100000
                del rows[:remove]
                self.dropped_records+=remove
        try:
            self.store.record(self.backlog_interfaces,self.backlog_flows,
                              list(self.backlog_identities.values()),session,self.backlog_sites)
        except Exception as exc:
            self.write_failures+=1
            self.storage_error='History write failed; retrying buffered data: '+str(exc)
            logging.exception('Database write failed; retained bounded retry buffer')
            return False
        self.backlog_interfaces.clear()
        self.backlog_flows.clear()
        self.backlog_identities.clear()
        self.backlog_sites.clear()
        self.storage_error=''
        return True

    def _answer(self, period, selected):
        start,end = period_bounds(period)
        if period == 'Real-time':
            grouped = {}
            processes = defaultdict(set)
            for ts,app,process,pid,remote,port,proto,rx,tx in self.live:
                if ts < start:
                    continue
                identity = self.identities[app]
                row = grouped.setdefault(app,dict(id=app,name=identity[1],path=identity[2],rx=0,tx=0))
                row['rx'] += rx
                row['tx'] += tx
                processes[app].add(process)
            apps = sorted(grouped.values(),key=lambda r:r['rx']+r['tx'],reverse=True)
            for row in apps:
                row['processes'] = len(processes[row['id']])
            totals = defaultdict(lambda: [0,0,0])
            for ts,interfaces,elapsed in self.rates:
                if ts >= start:
                    for name,(rx,tx) in interfaces.items():
                        totals[name][0] += rx*elapsed
                        totals[name][1] += tx*elapsed
                        totals[name][2] += elapsed
            adapters = [dict(name=k,rx=int(v[0]),tx=int(v[1]),seconds=v[2]) for k,v in totals.items()]
            trend, width = [],1
            sites = self.live_site_rows(start)
        else:
            sites = self.store.query_sites(start,end)
            apps = self.store.query_apps(start,end)
            adapters = self.store.query_interfaces(start,end)
            trend,width = self.store.trend(start,end,selected)
        self.sequence += 1
        result = dict(period=period,selected=selected,apps=apps,adapters=adapters,sites=sites,
                      trend=trend,width=width,start=start,end=end,coverage=self.store.coverage(),
                      sequence=self.sequence)
        try:
            self.results.put_nowait(result)
        except queue.Full:
            self.results.get_nowait()
            self.results.put_nowait(result)

    def run(self):
        try:
            self.store = Store(self.directory / 'traffic.sqlite3')
            self.store.prune(self.settings['retention_days'])
            self.trace.start()
            self.clash.start()
            self.health = self.trace.health()
            previous = psutil.net_io_counters(pernic=True,nowrap=False)
            last_mono, last_wall = time.monotonic(),time.time()
            tick, route = 0,default_interface()
            pause_generation = self.pause_generation
            while not self.stop_event.wait(1):
                now,mono = time.time(),time.monotonic()
                elapsed = mono-last_mono
                stats = psutil.net_if_stats()
                counters = psutil.net_io_counters(pernic=True,nowrap=False)
                active = {}
                iface_rows = []
                pause_changed = pause_generation != self.pause_generation
                pause_generation = self.pause_generation
                gap = elapsed > 10 or abs((now-last_wall)-elapsed) > 5
                if gap:
                    self.gaps += 1
                for name,current in counters.items():
                    old = previous.get(name)
                    rx = counter_delta(old.bytes_recv if old else None,current.bytes_recv)
                    tx = counter_delta(old.bytes_sent if old else None,current.bytes_sent)
                    isup = stats.get(name).isup if name in stats else False
                    if gap or self.paused or pause_changed:
                        rx = tx = 0
                    active[name] = dict(rx=rx/elapsed,tx=tx/elapsed,up=isup,
                        speed=stats[name].speed if name in stats else 0)
                    if not self.paused and not gap and not pause_changed and old:
                        iface_rows.append((int(now)//60*60,name,rx,tx,elapsed))
                previous,last_mono,last_wall = counters,mono,now
                flows,identities = self._drain()
                sites = self._drain_sites()
                tick += 1
                if tick % 5 == 0:
                    self.health = self.trace.health()
                    route = default_interface()
                self._persist(iface_rows,flows,identities,
                    (self.session,self.started,now,int(self.health['running'] and not self.paused),self.health['lost']),sites)
                self.rates.append((now,{k:(v['rx'],v['tx']) for k,v in active.items()},elapsed))
                self.latest = dict(timestamp=now,interfaces=active,default_interface=route,
                    health=dict(self.health),storage_error=self.storage_error,overflow=self.overflow,
                    gaps=self.gaps,paused=self.paused,history=list(self.rates),
                    write_failures=self.write_failures,dropped_records=self.dropped_records,
                    clash=dict(self.clash.status))
                try:
                    period,selected = self.query_queue.get_nowait()
                    self._answer(period,selected)
                except queue.Empty:
                    pass
                if tick % 3600 == 0:
                    self.store.prune(self.settings['retention_days'])
        except Exception as exc:
            self.storage_error = str(exc)
            self.latest = dict(fatal=str(exc))
            logging.exception('Sampler failed')
        finally:
            self.trace.stop()
            self.clash.stop_event.set()
            if self.store:
                try:
                    flows,identities = self._drain()
                    self._persist([],flows,identities,sites=self._drain_sites())
                    self.store.finish_session(self.session)
                except Exception:
                    logging.exception('Final flush failed')
                self.store.close()

    def stop(self):
        self.stop_event.set()
        self.join(25)
