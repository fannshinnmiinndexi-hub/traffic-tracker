import datetime as dt
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
sys.path.insert(0, str(ROOT / 'tools'))
from model import Store, data_directory
from report import make_report


class ReportTests(unittest.TestCase):
    def test_live_wal_report_uses_read_only_connection(self):
        with tempfile.TemporaryDirectory(dir=ROOT / 'build') as folder:
            database = Path(folder) / 'traffic.sqlite3'
            writer = Store(database)
            now = dt.datetime(2026, 10, 28, 12, 0).timestamp()
            minute = int(now) // 60 * 60
            writer.record([(minute, 'VPN', 200, 100, 1)],
                          [(minute, 'app', '1:1', 1, '8.8.8.8', 443, 'TCP', 20, 10)],
                          [('app', 'Browser', 'C:\\browser.exe')])
            with patch('report.default_adapter', return_value='VPN'):
                result = make_report(database, 14, now)
            self.assertEqual(result['periods']['today']['default_adapter']['total_bytes'], 300)
            self.assertEqual(result['periods']['last_14_days']['per_adapter']['VPN']['upload_bytes'], 100)
            self.assertEqual(result['top_apps']['today'][0]['total_bytes'], 30)
            self.assertEqual(writer.db.execute('PRAGMA quick_check').fetchone()[0], 'ok')
            writer.close()

    def test_portable_directory_comes_from_exe_not_working_directory(self):
        with tempfile.TemporaryDirectory(dir=ROOT / 'build') as folder:
            exe = Path(folder) / 'TrafficTracker.exe'
            (exe.parent / 'portable.flag').touch()
            with patch.dict(os.environ, {'TRAFFICTRACKER_EXE': str(exe)}):
                with patch('os.getcwd', return_value=str(ROOT)):
                    self.assertEqual(data_directory(), exe.parent / 'TrafficTracker-data')


if __name__ == '__main__':
    unittest.main()
