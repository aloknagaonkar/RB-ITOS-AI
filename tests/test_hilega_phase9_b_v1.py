"""Display-only subscription parity; no broker, services, or live data writes."""
import argparse
from datetime import datetime, timedelta
import importlib.util
import json
import os
from pathlib import Path
import resource
import sys
import tempfile
import unittest
from zoneinfo import ZoneInfo

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'backend'))
from market_lab.hilega_display_subscription_reader_v1 import CompactDisplayReader
from market_lab.hilega_directional_trade_dashboard_v1 import project_directional_shadow_dashboard
from market_lab.hilega_three_minute_v1.lifecycle_view import current_view
spec=importlib.util.spec_from_file_location('display_worker',ROOT/'tools/hilega_display_subscriptions_v1/subscription_worker.py')
worker=importlib.util.module_from_spec(spec);spec.loader.exec_module(worker)
IST=ZoneInfo('Asia/Kolkata')
NOW=datetime(2026,12,23,10,tzinfo=IST)
VERSION='v-test'

def event(kind='START', status='ACTIVE', side='BULLISH', date='2026-12-23', version=VERSION):
    return {'stage':f'{side}_OPTION_SHADOW_{kind}','status':'PROCESSED','payload':{
        'status':status,'strategy_version':version,'signal_bar':date+'T09:30:00+05:30',
        'signal_boundary':date+'T09:30:00+05:30','expiry':'2026-12-31',
        'legs':[{'instrument_key':f'NSE_FO|{side}{i}','relation_to_atm':i,'entry_open':10,
                 'exit_open':12 if status=='CLOSED' else None,'realized_points':2 if status=='CLOSED' else None}
                for i in range(-2,3)],'unused':'x'*4096}}

def expected(rows,now=NOW,version=VERSION):
    return worker.active_keys(current_view(project_directional_shadow_dashboard(rows),now.date().isoformat(),version),now)

class ReaderTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)
        self.path=self.root/'data/live-observation/hilega-directional-v1/step-audit.jsonl'
        self.path.parent.mkdir(parents=True);self.path.touch()
        self.reader=CompactDisplayReader(VERSION);self.rows=[]
    def add(self,*rows):
        with self.path.open('a') as f:
            for row in rows:f.write(json.dumps(row)+'\n')
        self.rows.extend(rows)
    def parity(self,now=NOW):
        keys=worker.active_keys(self.reader.read_dashboard(self.path,now),now)
        self.assertEqual(keys,expected(self.rows,now))
        return keys
    def test_active_append_and_closed(self):
        self.add(event(date='2026-12-22'),event(),event(version='old'))
        self.assertEqual(len(self.parity()),5)
        self.assertLess(self.reader.bytes_retained,4096)
        self.assertEqual(len(self.parity()),5)
        self.add(event('UPDATE'),event(side='BEARISH'))
        self.assertEqual(len(self.parity()),10)
        self.add(event('EXIT','CLOSED'))
        self.assertEqual(len(self.parity()),5)
        self.add(event('EXIT_RETRY','PENDING_EXACT_EXIT',side='BEARISH'))
        self.assertEqual(self.parity(),[])
    def test_manual_release_and_rollover(self):
        self.add(event(),{'stage':'BULLISH_OPTION_MANUAL_RELEASE','payload':{
            'prior_snapshot':{'signal_bar':'2026-12-23T09:30:00+05:30'}}})
        self.assertEqual(self.parity(),[])
        self.add(event(date='2026-12-24',side='BEARISH'))
        self.assertEqual(len(self.parity(NOW+timedelta(days=1))),5)
    def test_bootstrap_update_and_reversal(self):
        self.add(event('UPDATE'),event('EXIT','CLOSED'),event(side='BEARISH'))
        self.assertEqual(len(self.parity()),5)
    def test_partial_and_malformed_fail_closed(self):
        self.add(event());self.parity()
        with self.path.open('a') as f:f.write('{')
        with self.assertRaises(ValueError):self.reader.read_dashboard(self.path,NOW)
        report=worker.tick(self.root,lambda p:self.reader.read_dashboard(p,NOW),NOW)
        self.assertEqual(report['status'],'TRADE_READ_MODEL_UNAVAILABLE')
        out=self.root/'data/live-observation/hilega-strike-observation-v1/active-mark-requests.json'
        self.assertEqual(json.loads(out.read_text())['instrument_keys'],[])
        with self.path.open('a') as f:f.write('bad}\n')
        with self.assertRaises(ValueError):self.reader.read_dashboard(self.path,NOW)
    def test_truncate_replace_and_same_size_rewrite(self):
        self.add(event());self.parity()
        self.path.write_text('');self.rows=[]
        with self.assertRaises(ValueError):self.reader.read_dashboard(self.path,NOW)
        self.assertEqual(self.parity(),[])
        self.add(event());self.parity()
        raw=self.path.read_bytes();self.path.write_bytes(raw.replace(b'BULLISH',b'BEARISH'))
        with self.assertRaises(ValueError):self.reader.read_dashboard(self.path,NOW)
        self.reader.read_dashboard(self.path,NOW)
        replacement=self.path.with_suffix('.new');replacement.write_bytes(raw);replacement.replace(self.path)
        with self.assertRaises(ValueError):self.reader.read_dashboard(self.path,NOW)
    def test_symlink_rejected(self):
        src=self.path.with_suffix('.old');self.path.rename(src);self.path.symlink_to(src)
        with self.assertRaises(OSError):self.reader.read_dashboard(self.path,NOW)
    def test_request_dedup_and_heartbeat(self):
        self.add(event())
        model=lambda p:self.reader.read_dashboard(p,NOW)
        worker.tick(self.root,model,NOW)
        out=self.root/'data/live-observation/hilega-strike-observation-v1'
        req=out/'active-mark-requests.json';status=out/'display-subscription-status.json'
        raw=req.read_bytes();inode=req.stat().st_ino
        worker.tick(self.root,model,NOW+timedelta(seconds=2))
        self.assertEqual(req.read_bytes(),raw);self.assertEqual(req.stat().st_ino,inode)
        self.assertEqual(json.loads(status.read_text())['generated_at'],(NOW+timedelta(seconds=2)).isoformat())
        worker.tick(self.root,model,NOW+timedelta(seconds=8))
        self.assertNotEqual(req.read_bytes(),raw)
        self.add(event('EXIT','CLOSED'));worker.tick(self.root,model,NOW+timedelta(seconds=9))
        self.assertEqual(json.loads(req.read_text())['instrument_keys'],[])
        req.write_text('invalid');worker.tick(self.root,model,NOW+timedelta(seconds=10))
        self.assertEqual(json.loads(req.read_text())['instrument_keys'],[])
    def test_invalid_expiry_clears(self):
        bad=event();bad['payload']['expiry']='bad';self.add(bad)
        self.assertEqual(worker.tick(self.root,lambda p:self.reader.read_dashboard(p,NOW),NOW)['status'],'TRADE_READ_MODEL_UNAVAILABLE')

def real(path,mode):
    from market_lab.hilega_combined_policy_v1 import VERSION as actual
    current=datetime.now(IST)
    if mode=='baseline':
        with path.open('rb') as f:rows=[json.loads(line) for line in f if line.strip()]
        dashboard=project_directional_shadow_dashboard(rows)
        result={}
        # Include today's and latest recorded lifecycle session.
        dates=sorted({str(t.get('signal_bar') or '')[:10] for t in dashboard['trades'] if t.get('signal_bar')})
        for day in sorted(set([current.date().isoformat()]+dates[-1:])):
            at=datetime.fromisoformat(day+'T12:00:00+05:30')
            result[day]=worker.active_keys(current_view(dashboard,day,actual),at)
    else:
        saved=json.loads(os.environ['PHASE9B_EXPECTED'])
        reader=CompactDisplayReader(actual);result={}
        for day in saved['keys']:
            at=datetime.fromisoformat(day+'T12:00:00+05:30')
            result[day]=worker.active_keys(reader.read_dashboard(path,at),at)
            assert result[day]==worker.active_keys(reader.read_dashboard(path,at),at)
        assert result==saved['keys'],'REAL_SUBSCRIPTION_PARITY_FAILED'
    print(json.dumps({'keys':result,'peak_rss_mib':round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss/1024,2)}))

if __name__=='__main__':
    if len(sys.argv)>1 and sys.argv[1]=='--real':
        real(Path(sys.argv[2]),sys.argv[3])
    else:unittest.main()
