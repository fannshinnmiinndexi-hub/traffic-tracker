"""Per-site accounting from Clash Verge's connection list."""
from pathlib import Path
import sys
import tempfile
import unittest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
from clash import SiteCounter, decode_http, route_of, site_of
from model import Store


def conn(cid, down, up, host='www.youtube.com', process='chrome.exe', chains=('IPRoyal-JP','HOME'), kind='Tun'):
    return dict(id=cid, download=down, upload=up, chains=list(chains),
                metadata=dict(host=host, process=process, type=kind, destinationIP='1.2.3.4'))


class SiteTests(unittest.TestCase):
    def test_site_names(self):
        self.assertEqual(site_of('rr3---sn-a.googlevideo.com'), 'googlevideo.com')
        self.assertEqual(site_of('www.bbc.co.uk'), 'bbc.co.uk')
        self.assertEqual(site_of('news.sina.com.cn'), 'sina.com.cn')
        self.assertEqual(site_of('localhost'), 'localhost')
        self.assertEqual(site_of('183.178.235.157'), '183.178.235.157')
        self.assertEqual(site_of('2001:db8::1'), '2001:db8::1')
        self.assertEqual(site_of(''), '(unknown)')

    def test_routes(self):
        self.assertEqual(route_of(['DIRECT']), 'Direct')
        self.assertEqual(route_of(['REJECT']), 'Blocked')
        self.assertEqual(route_of(['IPRoyal-JP','HOME']), 'Proxy · IPRoyal-JP')
        self.assertEqual(route_of([]), 'Proxy')

    def test_http_bodies(self):
        chunked = b'HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n5\r\nhello\r\n6\r\n world\r\n0\r\n\r\n'
        self.assertEqual(decode_http(chunked), b'hello world')
        fixed = b'HTTP/1.1 200 OK\r\nContent-Length: 2\r\n\r\n{}'
        self.assertEqual(decode_http(fixed), b'{}')
        with self.assertRaises(ValueError):
            decode_http(b'HTTP/1.1 401 Unauthorized\r\nContent-Length: 0\r\n\r\n')
        with self.assertRaises(ValueError):
            decode_http(b'HTTP/1.1 200 OK\r\nContent-Length: 9\r\n\r\n{}')

    def test_first_poll_is_baseline_then_differences(self):
        counter = SiteCounter()
        self.assertEqual(counter.update([conn('a', 1000, 100)]), [])
        rows = counter.update([conn('a', 1500, 130), conn('b', 40, 10, host='api.github.com', chains=['DIRECT'])])
        self.assertEqual(sorted(rows), sorted([
            ('youtube.com', 'www.youtube.com', 'chrome.exe', 'Proxy · IPRoyal-JP', 500, 30),
            ('github.com', 'api.github.com', 'chrome.exe', 'Direct', 40, 10)]))
        # A closed connection disappears; a counter never goes negative.
        self.assertEqual(counter.update([conn('b', 30, 10, host='api.github.com', chains=['DIRECT'])]), [])

    def test_inner_relay_hops_are_not_counted(self):
        counter = SiteCounter()
        counter.update([])
        rows = counter.update([conn('r', 9000, 900, host='', kind='Inner', process=''), conn('a', 10, 1)])
        self.assertEqual([r[0] for r in rows], ['youtube.com'])

    def test_missing_host_and_process(self):
        counter = SiteCounter()
        counter.update([])
        rows = counter.update([conn('a', 5, 0, host='', process='')])
        self.assertEqual(rows, [('1.2.3.4', '1.2.3.4', 'Unknown app', 'Proxy · IPRoyal-JP', 5, 0)])

    def test_closed_connection_tail_goes_to_the_closed_connection(self):
        counter = SiteCounter()
        counter.update([conn('a', 100, 10), conn('b', 50, 5, host='api.github.com')], (150, 15))
        counter.update([conn('a', 1100, 20), conn('b', 60, 5, host='api.github.com')], (1160, 25))
        # 'a' closes after moving 900 more bytes down and 3 up; 'b' moves 10 down.
        rows = counter.update([conn('b', 70, 5, host='api.github.com')], (2070, 28))
        totals = {}
        for r in rows:
            t = totals.setdefault(r[0], [0, 0])
            t[0] += r[4]
            t[1] += r[5]
        self.assertEqual(totals, {'youtube.com': [900, 3], 'github.com': [10, 0]})

    def test_short_connections_and_core_restart(self):
        counter = SiteCounter()
        counter.update([conn('a', 0, 0)], (0, 0))
        rows = counter.update([conn('a', 10, 0)], (510, 40))
        self.assertIn(SiteCounter.SHORT + (500, 40), rows)
        self.assertEqual(counter.update([conn('a', 20, 0)], (5, 0)), [rows[0][:4] + (10, 0)])

    def test_store_sites_add_up_and_group(self):
        with tempfile.TemporaryDirectory() as folder:
            store = Store(Path(folder)/'t.sqlite3')
            store.record([], [], [], sites=[(60, 'youtube.com', 'www.youtube.com', 'chrome.exe', 'Proxy · JP', 100, 10)])
            store.record([], [], [], sites=[(60, 'youtube.com', 'www.youtube.com', 'chrome.exe', 'Proxy · JP', 50, 5),
                                            (120, 'youtube.com', 'i.ytimg.com', 'msedge.exe', 'Direct', 7, 3),
                                            (120, 'github.com', 'api.github.com', 'claude.exe', 'Direct', 1, 1)])
            rows = store.query_sites(0, 1000)
            self.assertEqual([r['site'] for r in rows], ['youtube.com', 'github.com'])
            yt = rows[0]
            self.assertEqual((yt['rx'], yt['tx'], yt['hosts']), (157, 18, 2))
            self.assertEqual(yt['apps'], {'chrome.exe': 165, 'msedge.exe': 10})
            self.assertEqual(yt['routes'], {'Proxy · JP': 165, 'Direct': 10})
            parts = store.query_site_details('youtube.com', 0, 1000)
            self.assertEqual([p['name'] for p in parts['host']], ['www.youtube.com', 'i.ytimg.com'])
            trend, width = store.site_trend('youtube.com', 0, 6000)
            self.assertEqual(sum(r['rx'] for r in trend), 157)
            self.assertEqual(store.query_sites(130, 1000), [])
            store.close()


if __name__ == '__main__':
    unittest.main()
