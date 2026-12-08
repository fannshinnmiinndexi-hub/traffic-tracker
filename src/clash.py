"""Per-site traffic from Clash Verge's core (mihomo), read through its local controller pipe.

Clash knows every connection that passes through it: the site name, the app, the route and
cumulative bytes. Polling its connection list once a second and taking differences gives bytes
per site. Bytes a connection moves between the last poll and its close are not seen.
"""
import ipaddress
import json
import logging
import threading
import time

PIPES = ('\\\\.\\pipe\\verge-mihomo', '\\\\.\\pipe\\mihomo')

# Second-level labels under which a site is the third label (bbc.co.uk, sina.com.cn).
SECOND_LEVEL = {'co', 'com', 'net', 'org', 'gov', 'edu', 'ac', 'or', 'ne', 'go', 'gr', 'lg', 'ad', 'ed'}


def site_of(host):
    """The site a host belongs to: www.youtube.com -> youtube.com; IP addresses stay as they are."""
    host = (host or '').strip().rstrip('.').lower()
    if not host:
        return '(unknown)'
    try:
        ipaddress.ip_address(host.strip('[]'))
        return host
    except ValueError:
        pass
    labels = host.split('.')
    if len(labels) <= 2:
        return host
    if len(labels[-1]) == 2 and labels[-2] in SECOND_LEVEL:
        return '.'.join(labels[-3:])
    return '.'.join(labels[-2:])


def decode_http(data):
    """Body of a raw HTTP/1.1 response; handles Content-Length and chunked transfer."""
    head, sep, body = data.partition(b'\r\n\r\n')
    if not sep:
        raise ValueError('Incomplete HTTP response')
    lines = head.split(b'\r\n')
    status = lines[0].split(b' ')
    if len(status) < 2 or status[1] != b'200':
        raise ValueError('Clash answered ' + lines[0].decode('latin-1'))
    headers = {k.strip().lower(): v.strip() for k, _, v in (l.partition(b':') for l in lines[1:])}
    if headers.get(b'transfer-encoding', b'').lower() == b'chunked':
        out, rest = bytearray(), body
        while True:
            size_line, sep, rest = rest.partition(b'\r\n')
            if not sep:
                raise ValueError('Incomplete chunked body')
            size = int(size_line.split(b';')[0], 16)
            if size == 0:
                return bytes(out)
            if len(rest) < size:
                raise ValueError('Incomplete chunk')
            out += rest[:size]
            rest = rest[size + 2:]
    if b'content-length' in headers:
        size = int(headers[b'content-length'])
        if len(body) < size:
            raise ValueError('Incomplete body')
        return body[:size]
    return body


def request(path, pipe):
    """GET a controller path through the pipe; the core closes the pipe after answering."""
    with open(pipe, 'r+b', buffering=0) as stream:
        stream.write(('GET %s HTTP/1.1\r\nHost: localhost\r\nConnection: close\r\n\r\n' % path).encode())
        data = b''
        while True:
            try:
                chunk = stream.read(1 << 20)
            except OSError:  # pipe closed by the server
                break
            if not chunk:
                break
            data += chunk
            if data.endswith(b'\r\n0\r\n\r\n'):
                break
            head, sep, body = data.partition(b'\r\n\r\n')
            if sep and b'content-length:' in head.lower():
                try:
                    decode_http(data)
                    break
                except ValueError:
                    pass
    return json.loads(decode_http(data) or b'{}')


def route_of(chains):
    """'Direct', 'Blocked' or 'Proxy · <node>' from a connection's outbound chain."""
    first = chains[0] if chains else ''
    if first.upper() == 'DIRECT':
        return 'Direct'
    if first.upper().startswith('REJECT'):
        return 'Blocked'
    return 'Proxy · ' + first if first else 'Proxy'


class SiteCounter:
    """Turns Clash's cumulative per-connection byte counters into per-poll differences.

    A connection leaves Clash's list when it closes, taking its last bytes with it. Clash's overall
    totals (which leave out relay hops) still include them, so the difference between the overall
    totals and the visible connections is given to the connections that just disappeared, in
    proportion to their last speed; with none, to a '(short connections)' row.
    """
    SHORT = ('(short connections)', '(short connections)', 'Unknown app', '—')

    def __init__(self):
        self.seen = None    # connection id -> (download, upload); None until the first poll
        self.info = {}      # connection id -> (site, host, app, route, last rx, last tx), user connections
        self.totals = None  # Clash's overall (download, upload) at the last poll

    def update(self, connections, totals=None):
        rows = []
        current, info = {}, {}
        first = self.seen is None
        for c in connections or []:
            cid = c.get('id')
            if not cid:
                continue
            down, up = int(c.get('download') or 0), int(c.get('upload') or 0)
            current[cid] = (down, up)
            meta = c.get('metadata') or {}
            # 'Inner' connections are Clash's own hops to a relay in a proxy chain; their bytes
            # repeat the bytes of the user connections routed through that chain.
            if meta.get('type') == 'Inner':
                continue
            # The first poll only sets the baseline: bytes from before TrafficTracker started are unknown.
            old = (down, up) if first else self.seen.get(cid, (0, 0))
            rx, tx = max(0, down - old[0]), max(0, up - old[1])
            host = meta.get('host') or meta.get('sniffHost') or meta.get('destinationIP') or ''
            key = (site_of(host), host.lower() or '(unknown)', meta.get('process') or 'Unknown app',
                   route_of(c.get('chains') or []))
            info[cid] = key + (rx, tx)
            if rx or tx:
                rows.append(key + (rx, tx))
        if not first and totals and self.totals:
            rows += self.closed_tails(totals, rows, [v for cid, v in self.info.items() if cid not in current])
        self.seen, self.info, self.totals = current, info, totals
        return rows

    def closed_tails(self, totals, rows, gone):
        down, up = totals[0] - self.totals[0], totals[1] - self.totals[1]
        if down < 0 or up < 0:  # the core restarted
            return []
        rest = [max(0, down - sum(r[4] for r in rows)), max(0, up - sum(r[5] for r in rows))]
        if not any(rest):
            return []
        if not gone:
            return [self.SHORT + tuple(rest)]
        out = {}
        for index in (0, 1):
            weights = [g[4 + index] for g in gone]
            if not sum(weights):
                weights = [1] * len(gone)
            share, given = rest[index], 0
            for n, g in enumerate(gone):
                part = share - given if n == len(gone) - 1 else share * weights[n] // sum(weights)
                given += part
                if part:
                    out.setdefault(g[:4], [0, 0])[index] += part
        return [key + tuple(v) for key, v in out.items()]


class ClashPoller(threading.Thread):
    """Polls Clash once a second and hands (ts, site, host, app, route, rx, tx) rows to a callback."""
    def __init__(self, accept):
        super().__init__(name='Clash poller', daemon=True)
        self.accept = accept
        self.stop_event = threading.Event()
        self.counter = SiteCounter()
        self.status = dict(connected=False, version='', error='Looking for Clash Verge…', pipe='')

    def run(self):
        logged = None
        while not self.stop_event.is_set():
            try:
                pipe = self.status['pipe'] or self.find_pipe()
                data = request('/connections', pipe)
                now = time.time()
                totals = (int(data.get('downloadTotal') or 0), int(data.get('uploadTotal') or 0))
                rows = self.counter.update(data.get('connections'), totals)
                for row in rows:
                    self.accept(now, row)
                self.status.update(connected=True, error='', pipe=pipe)
                logged = None
            except Exception as exc:
                self.counter = SiteCounter()  # a restarted core reuses no ids, but its counters start over
                message = 'Clash Verge not found. Site tracking resumes when it runs.' if isinstance(exc, FileNotFoundError) \
                    else 'Clash Verge did not answer: ' + str(exc)
                self.status.update(connected=False, error=message, pipe='')
                if message != logged:
                    logging.info('Site tracking: %s', message)
                    logged = message
                self.stop_event.wait(4)
            self.stop_event.wait(1)

    def find_pipe(self):
        last = None
        for pipe in PIPES:
            try:
                version = request('/version', pipe)
                self.status['version'] = version.get('version', '')
                return pipe
            except Exception as exc:
                last = exc
        raise last or FileNotFoundError('no pipe')

    def stop(self):
        self.stop_event.set()
        self.join(5)
