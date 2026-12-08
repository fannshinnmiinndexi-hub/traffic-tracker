"""Read-only JSON summary of TrafficTracker's SQLite history (Python 3.12)."""
import argparse
import ctypes
from ctypes import wintypes
import datetime as dt
import json
from pathlib import Path
import socket
import sqlite3
import sys


ROOT = Path(__file__).resolve().parents[1]


def default_adapter():
    """Name of the current IPv4 default-route interface, if Windows has one."""
    if sys.platform != 'win32':
        return None
    class Adapter(ctypes.Structure):
        pass
    Adapter._fields_ = [
        ('Length', wintypes.ULONG), ('IfIndex', wintypes.DWORD),
        ('Next', ctypes.POINTER(Adapter)), ('AdapterName', ctypes.c_char_p),
        ('FirstUnicast', ctypes.c_void_p), ('FirstAnycast', ctypes.c_void_p),
        ('FirstMulticast', ctypes.c_void_p), ('FirstDns', ctypes.c_void_p),
        ('DnsSuffix', wintypes.LPWSTR), ('Description', wintypes.LPWSTR),
        ('FriendlyName', wintypes.LPWSTR)]
    api = ctypes.WinDLL('iphlpapi')
    api.GetBestInterface.argtypes = [wintypes.DWORD, ctypes.POINTER(wintypes.DWORD)]
    index = wintypes.DWORD()
    destination = int.from_bytes(socket.inet_aton('1.1.1.1'), 'little')
    if api.GetBestInterface(destination, ctypes.byref(index)):
        return None
    api.GetAdaptersAddresses.argtypes = [wintypes.ULONG, wintypes.ULONG,
                                         ctypes.c_void_p, ctypes.c_void_p,
                                         ctypes.POINTER(wintypes.ULONG)]
    size = wintypes.ULONG(32768)
    buffer = ctypes.create_string_buffer(size.value)
    result = api.GetAdaptersAddresses(0, 0, None, buffer, ctypes.byref(size))
    if result == 111:
        buffer = ctypes.create_string_buffer(size.value)
        result = api.GetAdaptersAddresses(0, 0, None, buffer, ctypes.byref(size))
    if result:
        return None
    adapter = ctypes.cast(buffer, ctypes.POINTER(Adapter))
    while adapter:
        if adapter.contents.IfIndex == index.value:
            return adapter.contents.FriendlyName
        adapter = adapter.contents.Next
    return None


def totals(row):
    download = int(row['download'] or 0) if row else 0
    upload = int(row['upload'] or 0) if row else 0
    return {'upload_bytes': upload, 'download_bytes': download,
            'total_bytes': upload + download}


def iso(timestamp):
    return dt.datetime.fromtimestamp(timestamp, dt.timezone.utc).isoformat() if timestamp is not None else None


def period_bounds(now, days):
    today = dt.datetime.fromtimestamp(now).replace(hour=0, minute=0, second=0, microsecond=0)
    return {'today': (today.timestamp(), now + 1),
            'yesterday': ((today - dt.timedelta(days=1)).timestamp(), today.timestamp()),
            'last_7_days': ((today - dt.timedelta(days=6)).timestamp(), now + 1),
            'last_30_days': ((today - dt.timedelta(days=29)).timestamp(), now + 1),
            f'last_{days}_days': ((today - dt.timedelta(days=days - 1)).timestamp(), now + 1)}


def make_report(database, days, now=None):
    if not database.is_file():
        raise FileNotFoundError(database)
    now = dt.datetime.now().timestamp() if now is None else now
    # mode=ro observes the live WAL; immutable=1 would miss its uncheckpointed rows.
    connection = sqlite3.connect(database.resolve().as_uri() + '?mode=ro', uri=True,
                                 timeout=1, isolation_level=None)
    connection.row_factory = sqlite3.Row
    try:
        periods = {}
        current_default = default_adapter()
        for name, (start, end) in period_bounds(now, days).items():
            rows = connection.execute('''SELECT name, SUM(tx) upload, SUM(rx) download
                FROM interfaces WHERE ts >= ? AND ts < ? GROUP BY name ORDER BY name''',
                (start, end)).fetchall()
            adapters = {row['name']: totals(row) for row in rows}
            periods[name] = {'per_adapter': adapters,
                             'default_adapter': {'name': current_default,
                                 **adapters.get(current_default, totals(None))}}
        top_apps = {}
        for name in ('today', 'last_7_days'):
            start, end = period_bounds(now, days)[name]
            rows = connection.execute('''SELECT f.app id, COALESCE(a.name, f.app) name,
                COALESCE(a.path, '') path, SUM(f.tx) upload, SUM(f.rx) download
                FROM flows f LEFT JOIN apps a ON a.id = f.app
                WHERE f.ts >= ? AND f.ts < ? GROUP BY f.app
                ORDER BY SUM(f.tx + f.rx) DESC LIMIT 15''', (start, end)).fetchall()
            top_apps[name] = [dict(id=row['id'], name=row['name'], path=row['path'],
                                   **totals(row)) for row in rows]
        bounds = connection.execute('''SELECT MIN(ts) first, MAX(ts) last FROM
            (SELECT ts FROM interfaces UNION ALL SELECT ts FROM flows)''').fetchone()
        return {'generated_at_utc': iso(now), 'data_span_utc':
                {'first': iso(bounds['first']), 'last': iso(bounds['last'] + 60)
                 if bounds['last'] is not None else None},
                'default_adapter_name': current_default, 'periods': periods,
                'top_apps': top_apps}
    finally:
        connection.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--data-dir', type=Path, default=ROOT / 'dist' / 'TrafficTracker-data')
    parser.add_argument('--days', type=int, default=7, help='Additional calendar-day period (default: 7)')
    args = parser.parse_args()
    if args.days < 1 or args.days > 365:
        parser.error('--days must be between 1 and 365')
    try:
        print(json.dumps(make_report(args.data_dir / 'traffic.sqlite3', args.days), indent=2))
    except (OSError, sqlite3.Error) as exc:
        parser.exit(1, f'TrafficTracker report: {exc}\n')


if __name__ == '__main__':
    main()
