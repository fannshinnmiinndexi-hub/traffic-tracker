"""Correctness checks for accounting, ETW decoding, identity and persistence."""
import datetime as dt
from pathlib import Path
import os
import socket
import struct
import sys
import tempfile
import time
import unittest
from unittest.mock import patch, MagicMock
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
from model import Store, counter_delta, format_bytes, period_bounds, remote_allowed, load_settings, save_settings
from etw import decode, EVENTS, HEADER, RECORD, PROPERTIES, LOGFILE
from collector import Collector, process_identity
TEST_TEMP = Path(__file__).resolve().parents[1]/'build'/'test-temp'
TEST_TEMP.mkdir(parents=True,exist_ok=True)
tempfile.tempdir = str(TEST_TEMP)
import ctypes


def payload(v6=False,received=False):
    family=socket.AF_INET6 if v6 else socket.AF_INET
    remote,local=('2001:4860:4860::8888','2001:db8::1') if v6 else ('8.8.8.8','192.168.1.20')
    dest,source=(local,remote) if received else (remote,local)
    ports=(54321,443) if received else (443,54321)
    return struct.pack('<II',1234,8192)+socket.inet_pton(family,dest)+socket.inet_pton(family,source)+struct.pack('!HH',*ports)


class DecodeTests(unittest.TestCase):
    def test_every_supported_transport_and_family(self):
        for eid,(proto,received,v6) in EVENTS.items():
            with self.subTest(event=eid):
                pid,size,remote,port,protocol,rx,local=decode(eid,payload(v6,received))
                self.assertEqual((pid,size,port,protocol,rx),(1234,8192,443,proto,received))
                self.assertEqual(remote,'2001:4860:4860::8888' if v6 else '8.8.8.8')
                self.assertEqual(local,'2001:db8::1' if v6 else '192.168.1.20')

    def test_retransmit_and_connection_not_counted(self):
        for eid in (12,13,14,15,18,28,30,34,44):
            self.assertIsNone(decode(eid,payload()))

    def test_truncated_payload(self):
        with self.assertRaises(ValueError):
            decode(10,b'\x00'*10)

    def test_native_x64_layout(self):
        self.assertEqual(ctypes.sizeof(HEADER),80)
        self.assertEqual(ctypes.sizeof(RECORD),112)
        self.assertEqual(ctypes.sizeof(PROPERTIES),120)
        self.assertEqual(ctypes.sizeof(LOGFILE),448)
        self.assertEqual(RECORD.UserData.offset,96)
        self.assertEqual(LOGFILE.EventRecordCallback.offset,424)


class AccountingTests(unittest.TestCase):
    def test_counter_baselines_and_reset(self):
        self.assertEqual(counter_delta(None,999999),0)
        self.assertEqual(counter_delta(1000,1500),500)
        self.assertEqual(counter_delta(999999,12),0)

    def test_binary_units(self):
        self.assertEqual(format_bytes(1024),'1.0 KiB')
        self.assertEqual(format_bytes(2048,True),'2.0 KiB/s')
        self.assertEqual(format_bytes(-1),'0 B')

    def test_ip_filters_and_mapped_loopback(self):
        self.assertFalse(remote_allowed('127.0.0.1'))
        self.assertFalse(remote_allowed('::1'))
        self.assertFalse(remote_allowed('::ffff:127.0.0.1'))
        self.assertTrue(remote_allowed('192.168.1.1'))
        self.assertFalse(remote_allowed('192.168.1.1',True,True))
        self.assertTrue(remote_allowed('8.8.8.8',True,True))
        self.assertFalse(remote_allowed('invalid'))

    def test_local_calendar_period_boundaries(self):
        now=dt.datetime(2026,10,28,15,30,12).timestamp()
        today=dt.datetime(2026,10,28).timestamp()
        yesterday=dt.datetime(2026,10,27).timestamp()
        self.assertEqual(period_bounds('Today',now),(today,now+1))
        self.assertEqual(period_bounds('Yesterday',now),(yesterday,today))
        self.assertEqual(period_bounds('Last hour',now)[0],int((now-3600)//60)*60)
        self.assertEqual(period_bounds('Last 7 days',now)[0],dt.datetime(2026,10,22).timestamp())
        self.assertEqual(period_bounds('Last 30 days',now)[0],dt.datetime(2026,9,29).timestamp())

    def test_pid_reuse_rejected(self):
        process=MagicMock()
        process.create_time.return_value=200
        with patch('collector.psutil.Process',return_value=process):
            identity=process_identity(123,100,'test')
        self.assertEqual(identity[0],'unknown:test')
        self.assertIn('unknown',identity[3])

    def test_group_by_executable_and_process_creation(self):
        p=MagicMock()
        p.create_time.return_value=50
        p.name.return_value='browser.exe'
        p.exe.return_value='C:\\Apps\\browser.exe'
        with patch('collector.psutil.Process',return_value=p):
            a=process_identity(1,100,'test')
            b=process_identity(2,100,'test')
        self.assertEqual(a[0],b[0])
        self.assertNotEqual(a[3],b[3])

    def test_collector_filters_and_accumulates(self):
        with tempfile.TemporaryDirectory() as d:
            c=Collector(Path(d),dict(exclude_loopback=True,public_only=False))
            c.accept_event(time.time(),(123,100,'8.8.8.8',443,'TCP',True,'192.168.1.1'))
            c.accept_event(time.time(),(123,250,'8.8.8.8',443,'TCP',False,'192.168.1.1'))
            c.accept_event(time.time(),(123,9999,'127.0.0.1',443,'TCP',True,'127.0.0.1'))
            with patch('collector.process_identity',return_value=('app','browser.exe','C:\\browser.exe','123:100')):
                flows,identities=c._drain()
            self.assertEqual(sum(row[-2] for row in flows),100)
            self.assertEqual(sum(row[-1] for row in flows),250)
            self.assertEqual(len(identities),1)
            c.paused=True
            c.accept_event(time.time(),(123,999,'8.8.8.8',443,'TCP',True,'192.168.1.1'))
            self.assertEqual(c._drain()[0],[])


    def test_delayed_events_during_pause_remain_excluded(self):
        c=Collector(TEST_TEMP,dict(exclude_loopback=True,public_only=False))
        with patch('collector.time.time',side_effect=[100,200]):
            c.paused=True
            c.paused=False
        c.accept_event(150,(1,999,'8.8.8.8',443,'TCP',True,'192.168.1.1'))
        c.accept_event(201,(1,100,'8.8.8.8',443,'TCP',True,'192.168.1.1'))
        self.assertEqual(sum(v[0] for v in c.pending.values()),100)
        self.assertEqual(c.pause_generation,2)

    def test_destination_overflow_preserves_total_bytes(self):
        c=Collector(TEST_TEMP,dict(exclude_loopback=True,public_only=False))
        now=time.time()
        for port in range(30002):
            c.accept_event(now,(1,10,'8.8.8.8',port,'TCP',True,'192.168.1.1'))
        self.assertEqual(sum(v[0] for v in c.pending.values()),300020)
        self.assertLessEqual(len(c.pending),30001)
        self.assertEqual(c.overflow,2)
        with patch('collector.process_identity',return_value=('app','Browser','','1:1')):
            flows,identities=c._drain()
        overflow=[row for row in identities if row[0].startswith('overflow:')]
        self.assertEqual(overflow[0][1],'Unattributed destination overflow')
        self.assertEqual(sum(row[-2] for row in flows),300020)


    def test_failed_history_write_is_retried_without_losing_bytes(self):
        c=Collector(TEST_TEMP,dict(exclude_loopback=True,public_only=False))
        c.store=MagicMock()
        attempted=[]
        def record(*args):
            attempted.append(sum(row[-2] for row in args[1]))
            if len(attempted)==1:
                raise OSError('busy')
        c.store.record.side_effect=record
        first=[(60,'app','1:1',1,'8.8.8.8',443,'TCP',100,10)]
        second=[(60,'app','1:1',1,'8.8.8.8',443,'TCP',200,20)]
        with self.assertLogs(level='ERROR'):
            self.assertFalse(c._persist([],first,[('app','Browser','')]))
        self.assertEqual(len(c.backlog_flows),1)
        self.assertTrue(c._persist([],second,[]))
        self.assertEqual(attempted,[100,300])
        self.assertEqual(c.backlog_flows,[])
        self.assertEqual(c.write_failures,1)
        self.assertEqual(c.storage_error,'')


class StoreTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.path=Path(self.temp.name)/'traffic.sqlite3'
        self.store=Store(self.path)
        self.t=int(time.time())//60*60

    def tearDown(self):
        self.store.close()
        self.temp.cleanup()

    def sample(self):
        t=self.t
        self.store.record([(t,'Wi-Fi',1000,100,1),(t,'VPN',900,90,1)],
            [(t,'browser','100:1',100,'8.8.8.8',443,'TCP',800,80),
             (t,'browser','101:2',101,'1.1.1.1',443,'UDP',100,10)],
            [('browser','Browser','C:\\Browser.exe')],('session',t,t+1,1,0))

    def test_additive_upsert_no_replacement(self):
        self.sample()
        self.store.record([(self.t,'Wi-Fi',500,50,1)],
            [(self.t,'browser','100:1',100,'8.8.8.8',443,'TCP',20,2)],[])
        app=self.store.query_apps(self.t,self.t+60)[0]
        self.assertEqual((app['rx'],app['tx'],app['processes']),(920,92,2))
        wifi=next(r for r in self.store.query_interfaces(self.t,self.t+60) if r['name']=='Wi-Fi')
        self.assertEqual(wifi['rx'],1500)

    def test_interfaces_never_added_into_app_total(self):
        self.sample()
        app=self.store.query_apps(self.t,self.t+60)[0]
        self.assertEqual(app['rx'],900)
        trend,width=self.store.trend(self.t,self.t+60,['Wi-Fi'])
        self.assertEqual(trend[0]['rx'],1000)
        trend,width=self.store.trend(self.t,self.t+60,['VPN'])
        self.assertEqual(trend[0]['rx'],900)

    def test_end_exclusive_and_process_destination_details(self):
        self.sample()
        self.assertEqual(self.store.query_apps(self.t-60,self.t),[])
        processes,remotes=self.store.query_details('browser',self.t,self.t+60)
        self.assertEqual(len(processes),2)
        self.assertEqual({r['protocol'] for r in remotes},{'TCP','UDP'})

    def test_reopen_history_and_integrity(self):
        self.sample()
        self.store.close()
        self.store=Store(self.path)
        self.assertEqual(self.store.query_apps(self.t,self.t+60)[0]['rx'],900)
        self.assertEqual(self.store.db.execute('PRAGMA integrity_check').fetchone()[0],'ok')

    def test_retention(self):
        old=self.t-100*86400
        self.store.record([(old,'old',999,0,1)],[],[])
        self.sample()
        self.store.prune(90)
        self.assertEqual(self.store.query_interfaces(old,old+60),[])
        self.assertEqual(len(self.store.query_apps(self.t,self.t+60)),1)

    def test_settings_atomic_roundtrip_and_corruption(self):
        directory=Path(self.temp.name)
        settings=load_settings(directory)
        settings['interfaces']=['Wi-Fi']
        save_settings(directory,settings)
        self.assertEqual(load_settings(directory)['interfaces'],['Wi-Fi'])
        (directory/'settings.json').write_text('{bad')
        self.assertEqual(load_settings(directory)['retention_days'],90)


    def test_settings_invalid_types(self):
        directory=Path(self.temp.name)
        (directory/'settings.json').write_text('{"interfaces":[{},"Wi-Fi",null],"public_only":"false","retention_days":-5}')
        settings=load_settings(directory)
        self.assertEqual(settings['interfaces'],['Wi-Fi'])
        self.assertFalse(settings['public_only'])
        self.assertEqual(settings['retention_days'],7)

    def test_csv_uses_exact_bytes_and_escapes_formulas(self):
        from types import SimpleNamespace
        from ui import Application
        import csv
        result=dict(period='Today',start=self.t,end=self.t+60,apps=[
            dict(name='=malicious',path='C:/App.exe',rx=1234567,tx=42)],adapters=[])
        path=Path(self.temp.name)/'export.csv'
        Application.write_export(SimpleNamespace(result=result),path)
        with path.open(encoding='utf-8-sig',newline='') as stream:
            row=list(csv.DictReader(stream))[0]
        self.assertEqual(row['name'],"'=malicious")
        self.assertEqual(row['download_bytes'],'1234567')

if __name__=='__main__':
    unittest.main(verbosity=2)

