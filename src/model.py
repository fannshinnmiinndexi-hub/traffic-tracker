import datetime as dt
import ipaddress
import json
import os
from pathlib import Path
import sqlite3
import time

VERSION = '1.1.0'
PERIODS = ['Real-time', 'Last hour', 'Today', 'Yesterday', 'Last 7 days', 'Last 30 days']


def format_bytes(value, rate=False):
    value = max(0, value)
    units = ['B', 'KiB', 'MiB', 'GiB', 'TiB']
    for unit in units:
        if value < 1024 or unit == units[-1]:
            return '%s %s%s' % (('%0.1f' % value) if unit != 'B' else str(int(value)),
                                 unit, '/s' if rate else '')
        value /= 1024


def period_bounds(period, now=None):
    now = time.time() if now is None else now
    today = dt.datetime.fromtimestamp(now).replace(hour=0,minute=0,second=0,microsecond=0)
    if period == 'Real-time':
        return now - 60, now + 1
    if period == 'Last hour':
        return int((now - 3600) // 60) * 60, now + 1
    if period == 'Today':
        return today.timestamp(), now + 1
    if period == 'Yesterday':
        return (today - dt.timedelta(days=1)).timestamp(), today.timestamp()
    days = 7 if period == 'Last 7 days' else 30
    return (today - dt.timedelta(days=days - 1)).timestamp(), now + 1


def data_directory(override=None):
    if override:
        path = Path(override).resolve()
    else:
        exe = Path(os.environ.get('TRAFFICTRACKER_EXE', __file__)).resolve().parent
        path = exe / 'TrafficTracker-data' if (exe / 'portable.flag').exists() else Path(
            os.environ.get('LOCALAPPDATA', str(Path.home()))) / 'TrafficTracker'
    path.mkdir(parents=True, exist_ok=True)
    return path


DEFAULT_SETTINGS = {'interfaces': [], 'exclude_loopback': True, 'public_only': False,
                    'retention_days': 90, 'minimize_to_tray': True}


def load_settings(directory):
    settings = DEFAULT_SETTINGS.copy()
    try:
        loaded = json.loads((directory / 'settings.json').read_text(encoding='utf-8-sig'))
        if isinstance(loaded, dict):
            settings.update({k:v for k,v in loaded.items() if k in settings})
    except (OSError, ValueError):
        pass
    if not isinstance(settings['interfaces'], list):
        settings['interfaces'] = []
    settings['interfaces'] = [value for value in settings['interfaces']
                              if isinstance(value,str) and value.strip()][:256]
    for key in ('exclude_loopback','public_only','minimize_to_tray'):
        if not isinstance(settings[key],bool):
            settings[key] = DEFAULT_SETTINGS[key]
    try:
        settings['retention_days'] = max(7,min(365,int(settings['retention_days'])))
    except (ValueError, TypeError):
        settings['retention_days'] = 90
    return settings


def save_settings(directory, settings):
    temp = directory / 'settings.json.tmp'
    temp.write_text(json.dumps(settings, indent=2), encoding='utf-8')
    temp.replace(directory / 'settings.json')


def remote_allowed(address, exclude_loopback=True, public_only=False):
    try:
        ip = ipaddress.ip_address(address)
        if getattr(ip, 'ipv4_mapped', None):
            ip = ip.ipv4_mapped
        if exclude_loopback and ip.is_loopback:
            return False
        return ip.is_global if public_only else True
    except ValueError:
        return False


def counter_delta(previous, current):
    if previous is None or current < previous:
        return 0
    return current - previous


class Store:
    """Separate adapter and process measurements. UTC minute history; one connection per thread."""
    def __init__(self, path):
        self.path = str(path)
        self.db = sqlite3.connect(self.path, timeout=15)
        self.db.row_factory = sqlite3.Row
        self.db.execute('PRAGMA journal_mode=WAL')
        self.db.execute('PRAGMA synchronous=NORMAL')
        self.db.executescript('''
        CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
        INSERT OR IGNORE INTO meta VALUES ('schema', '1');
        CREATE TABLE IF NOT EXISTS apps (id TEXT PRIMARY KEY, name TEXT NOT NULL, path TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS interfaces (
          ts INTEGER NOT NULL, name TEXT NOT NULL, rx INTEGER NOT NULL,
          tx INTEGER NOT NULL, seconds REAL NOT NULL, PRIMARY KEY(ts,name));
        CREATE TABLE IF NOT EXISTS flows (
          ts INTEGER NOT NULL, app TEXT NOT NULL, process TEXT NOT NULL, pid INTEGER NOT NULL,
          remote TEXT NOT NULL, port INTEGER NOT NULL, protocol TEXT NOT NULL,
          rx INTEGER NOT NULL, tx INTEGER NOT NULL,
          PRIMARY KEY(ts,app,process,remote,port,protocol));
        CREATE INDEX IF NOT EXISTS flows_app_ts ON flows(app,ts);
        CREATE TABLE IF NOT EXISTS sites (
          ts INTEGER NOT NULL, site TEXT NOT NULL, host TEXT NOT NULL, app TEXT NOT NULL,
          route TEXT NOT NULL, rx INTEGER NOT NULL, tx INTEGER NOT NULL,
          PRIMARY KEY(ts,host,app,route));
        CREATE INDEX IF NOT EXISTS sites_site_ts ON sites(site,ts);
        CREATE TABLE IF NOT EXISTS sessions (
          id TEXT PRIMARY KEY, started REAL NOT NULL, heartbeat REAL NOT NULL,
          ended REAL, etw INTEGER NOT NULL DEFAULT 0, lost INTEGER NOT NULL DEFAULT 0);
        ''')
        self.db.commit()

    def record(self, interfaces, flows, identities, session=None, sites=()):
        with self.db:
            self.db.executemany('''INSERT INTO sites VALUES (?,?,?,?,?,?,?)
                ON CONFLICT(ts,host,app,route) DO UPDATE SET rx=rx+excluded.rx,tx=tx+excluded.tx''', sites)
            self.db.executemany('''INSERT INTO apps VALUES (?,?,?) ON CONFLICT(id)
                DO UPDATE SET name=excluded.name,path=excluded.path''', identities)
            self.db.executemany('''INSERT INTO interfaces VALUES (?,?,?,?,?)
                ON CONFLICT(ts,name) DO UPDATE SET rx=rx+excluded.rx,tx=tx+excluded.tx,
                seconds=seconds+excluded.seconds''', interfaces)
            self.db.executemany('''INSERT INTO flows VALUES (?,?,?,?,?,?,?,?,?)
                ON CONFLICT(ts,app,process,remote,port,protocol)
                DO UPDATE SET rx=rx+excluded.rx,tx=tx+excluded.tx''', flows)
            if session:
                self.db.execute('''INSERT INTO sessions(id,started,heartbeat,etw,lost) VALUES (?,?,?,?,?)
                    ON CONFLICT(id) DO UPDATE SET heartbeat=excluded.heartbeat,
                    etw=excluded.etw,lost=excluded.lost''', session)

    def finish_session(self, session_id):
        with self.db:
            self.db.execute('UPDATE sessions SET ended=?,heartbeat=? WHERE id=?',
                            (time.time(), time.time(), session_id))

    def prune(self, days):
        cutoff = int((time.time() - days * 86400) // 60) * 60
        with self.db:
            for table in ('flows','interfaces','sites'):
                self.db.execute('DELETE FROM %s WHERE ts < ?' % table, (cutoff,))
            self.db.execute('DELETE FROM sessions WHERE heartbeat < ?', (cutoff,))
            self.db.execute('DELETE FROM apps WHERE id NOT IN (SELECT DISTINCT app FROM flows)')
        self.db.execute('PRAGMA incremental_vacuum(200)')

    def query_apps(self, start, end, app=None):
        condition, args = 'f.ts>=? AND f.ts<?', [start,end]
        if app:
            condition += ' AND f.app=?'
            args.append(app)
        rows = self.db.execute('''SELECT a.id,a.name,a.path,SUM(f.rx) rx,SUM(f.tx) tx,
            COUNT(DISTINCT f.process) processes FROM flows f JOIN apps a ON a.id=f.app
            WHERE %s GROUP BY a.id ORDER BY SUM(f.rx+f.tx) DESC''' % condition, args)
        return [dict(row) for row in rows]

    def query_interfaces(self, start, end):
        return [dict(r) for r in self.db.execute('''SELECT name,SUM(rx) rx,SUM(tx) tx,
            SUM(seconds) seconds FROM interfaces WHERE ts>=? AND ts<? GROUP BY name
            ORDER BY SUM(rx+tx) DESC''', (start,end))]

    def query_details(self, app, start, end):
        processes = [dict(r) for r in self.db.execute('''SELECT pid,process,SUM(rx) rx,
            SUM(tx) tx FROM flows WHERE app=? AND ts>=? AND ts<? GROUP BY process
            ORDER BY SUM(rx+tx) DESC''', (app,start,end))]
        remotes = [dict(r) for r in self.db.execute('''SELECT remote,port,protocol,SUM(rx) rx,
            SUM(tx) tx FROM flows WHERE app=? AND ts>=? AND ts<? GROUP BY remote,port,protocol
            ORDER BY SUM(rx+tx) DESC LIMIT 500''', (app,start,end))]
        return processes, remotes

    def trend(self, start, end, names=(), app=None, buckets=80):
        width = max(60,int((end - start) / buckets / 60) * 60)
        args = [width,width,start,end]
        if app:
            sql = '''SELECT CAST(ts / ? AS INTEGER)*? ts,SUM(rx) rx,SUM(tx) tx
                FROM flows WHERE ts>=? AND ts<? AND app=?'''
            args.append(app)
        else:
            sql = '''SELECT CAST(ts / ? AS INTEGER)*? ts,SUM(rx) rx,SUM(tx) tx
                FROM interfaces WHERE ts>=? AND ts<?'''
            if names:
                sql += ' AND name IN (%s)' % ','.join('?' for _ in names)
                args.extend(names)
        sql += ' GROUP BY 1 ORDER BY 1'
        return [dict(r) for r in self.db.execute(sql,args)], width

    # ---- sites (from Clash Verge) ----
    def query_sites(self, start, end):
        rows = [dict(r) for r in self.db.execute('''SELECT site,SUM(rx) rx,SUM(tx) tx,
            COUNT(DISTINCT host) hosts FROM sites WHERE ts>=? AND ts<? GROUP BY site
            ORDER BY SUM(rx+tx) DESC''', (start,end))]
        extra = {}
        for r in self.db.execute('''SELECT site,app,route,SUM(rx+tx) bytes FROM sites
                WHERE ts>=? AND ts<? GROUP BY site,app,route''', (start,end)):
            e = extra.setdefault(r['site'], dict(apps={}, routes={}))
            e['apps'][r['app']] = e['apps'].get(r['app'],0)+r['bytes']
            e['routes'][r['route']] = e['routes'].get(r['route'],0)+r['bytes']
        for row in rows:
            e = extra.get(row['site'], dict(apps={}, routes={}))
            row['apps'], row['routes'] = e['apps'], e['routes']
        return rows

    def query_site_details(self, site, start, end):
        parts = {}
        for column in ('host','app','route'):
            parts[column] = [dict(r) for r in self.db.execute('''SELECT %s name,SUM(rx) rx,SUM(tx) tx
                FROM sites WHERE site=? AND ts>=? AND ts<? GROUP BY %s ORDER BY SUM(rx+tx) DESC
                LIMIT 500''' % (column,column), (site,start,end))]
        return parts

    def site_trend(self, site, start, end, buckets=80):
        width = max(60,int((end - start) / buckets / 60) * 60)
        return [dict(r) for r in self.db.execute('''SELECT CAST(ts / ? AS INTEGER)*? ts,SUM(rx) rx,
            SUM(tx) tx FROM sites WHERE site=? AND ts>=? AND ts<? GROUP BY 1 ORDER BY 1''',
            (width,width,site,start,end))], width

    def coverage(self):
        return dict(self.db.execute('SELECT MIN(started) first,MAX(heartbeat) last FROM sessions').fetchone())

    def close(self):
        self.db.close()
