"""Read-only offline historical Source dispatch/bridge parity, with paired RSS.

Run only against a pinned private snapshot and private baseline. Does not
execute E08, basket orders, broker transport or production preparation.
"""
import argparse
from collections import Counter
from contextlib import contextmanager
from datetime import datetime
import json
import os
from pathlib import Path
import sqlite3
import sys
import tempfile
import time
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'backend'),str(ROOT/'tests')]

def offline(event,args):
    if event in {'socket.connect','socket.getaddrinfo','subprocess.Popen','os.system'}:
        raise RuntimeError('OFFLINE_EXTERNAL_ACTIVITY_BLOCKED')

sys.addaudithook(offline)
from test_hilega_consumer_parity_v2_2 import fake_source,load_baseline
from market_lab.hilega_preparation_runtime_v1 import source,exit_dispatch
from market_lab import hilega_sandbox_event_bridge_v1 as bridge


def build_plan(path):
    inventory=Counter()
    dates={}
    clocks=[]
    expected=[]
    # Inventory only; both actual consumer runs independently verify all hashes.
    with path.open() as f:
        for line in f:
            if not line.strip():continue
            row=json.loads(line)
            p=row.get('payload') or {}
            at=p.get('decision_timestamp') or p.get('cutoff_timestamp')
            if not at:continue
            stamp=source.aware(at)
            date=source.day(stamp)
            policy=p.get('policy_id')
            version=p.get('strategy_version')
            names=p.get('accepted_events') or []
            if names:
                inventory[(date,str(policy),str(version))]+=1
            if policy==source.POLICY:
                dates.setdefault(date,set()).add(version)
                clocks.append((date,stamp))
    eligible={d for d,versions in dates.items() if versions=={source.VERSION}}
    excluded={d:sorted(map(str,versions)) for d,versions in dates.items() if d not in eligible}
    with path.open() as f:
        for line in f:
            if not line.strip():continue
            row=json.loads(line)
            p=row.get('payload') or {}
            at=p.get('decision_timestamp') or p.get('cutoff_timestamp')
            if p.get('policy_id')==source.POLICY and at and source.day(source.aware(at)) in eligible:
                events=source.accepted(row)
                if events:expected.append(events)
    sentinel=datetime.fromisoformat('1900-01-01T00:00:00+05:30')
    schedule=[stamp if date in eligible else sentinel for date,stamp in clocks]
    return schedule,expected,dict(eligible_dates=sorted(eligible),
        excluded_mixed_or_wrong_version_dates=excluded,
        journal_event_boundaries=[dict(date=d,policy=p,version=v,count=n)
            for (d,p,v),n in sorted(inventory.items())],
        expected_source_boundaries=len(expected),
        expected_source_events=sum(len(x) for x in expected))


class MemoryStore:
    """Same transaction scopes, no disk I/O; durability separately qualified."""
    def __init__(self,path):
        self.path=path
        self.conn=sqlite3.connect(':memory:')
        self.conn.executescript(
            'CREATE TABLE preparation_source(id INTEGER PRIMARY KEY,data TEXT NOT NULL);'
            'CREATE TABLE replay_events(id INTEGER PRIMARY KEY,data TEXT NOT NULL);')
    @contextmanager
    def db(self):
        with self.conn:yield self.conn
    @contextmanager
    def lock(self):
        yield
    def events(self):
        return self.conn.execute('SELECT data FROM replay_events ORDER BY id').fetchall()
    def cursor(self):
        row=self.conn.execute('SELECT data FROM preparation_source WHERE id=1').fetchone()
        return json.loads(row[0]) if row else None


def run_source(module,fixture,root,schedule,expected):
    store=MemoryStore(root/'unused-source.db')
    worker,record=fake_source(module.Source,store,None)
    clock=iter(schedule)
    worker.s.now=lambda:next(clock)
    with store.db() as db:
        worker._cursor(db,dict(path=str(fixture),sequence=0,hash=None))
    with patch.object(exit_dispatch,'dispatch_closed',
                      side_effect=lambda obj,events,cursor,**kw:record(events,cursor)):
        first=worker._run_source_once(fixture)
        assert next(clock,None) is None,'REPLAY_CLOCK_NOT_EXHAUSTED'
        events=[json.loads(r[0]) for r in store.events()]
        assert events==expected,'SOURCE_DISPATCH_EXPECTATION_MISMATCH'
        worker.s.now=lambda: (_ for _ in ()).throw(AssertionError('UNCHANGED_REPLAY_CALLED_CLOCK'))
        assert worker._run_source_once(fixture)==first
        assert [json.loads(r[0]) for r in store.events()]==events
    return dict(result=first,cursor=store.cursor(),events=events)


def run_bridge(module,fixture,root,reset):
    config=module.BridgeConfig(True,fixture,root/'intents.jsonl')
    with patch.object(module,'MANUAL_EXIT_ROOT',reset):
        first=module.HilegaSandboxEventBridgeV1(config).run_once()
        again=module.HilegaSandboxEventBridgeV1(config).run_once()
    first.pop('output');again.pop('output')
    return dict(first=first,again=again,rows=module.IntentStore(config.output).rows())


def rss(pid):
    try:
        for line in Path(f'/proc/{pid}/status').read_text().splitlines():
            if line.startswith('VmRSS:'):return int(line.split()[1])
    except (OSError,ValueError):pass
    return 0


def pair(label,sm,bm,fixture,root,reset,schedule,expected):
    dest=root/label;dest.mkdir()
    children={}
    start_r,start_w=os.pipe()
    for role,fn in [('source',lambda:run_source(sm,fixture,dest,schedule,expected)),
                    ('bridge',lambda:run_bridge(bm,fixture,dest,reset))]:
        pid=os.fork()
        if pid==0:
            os.close(start_w)
            try:
                os.read(start_r,1);os.close(start_r)
                result=fn()
                (dest/(role+'.json')).write_text(json.dumps(result,sort_keys=True))
                os._exit(0)
            except BaseException:
                import traceback
                traceback.print_exc()
                os._exit(1)
        children[pid]=role
    os.close(start_r);os.write(start_w,b'xx');os.close(start_w)
    pending=set(children);peak=0;peaks=dict(source=0,bridge=0);failures=[]
    start=time.monotonic()
    try:
        while pending:
            values={pid:rss(pid) for pid in pending}
            peak=max(peak,sum(values.values()))
            for pid,kib in values.items():peaks[children[pid]]=max(peaks[children[pid]],kib)
            for pid in list(pending):
                got,status=os.waitpid(pid,os.WNOHANG)
                if got:
                    pending.remove(pid)
                    if status!=0:failures.append(children[pid])
            if time.monotonic()-start>600:raise TimeoutError('PAIRED_REPLAY_TIMEOUT')
            if pending:time.sleep(.025)
    finally:
        for pid in pending:
            try:os.kill(pid,15)
            except ProcessLookupError:pass
        for pid in pending:os.waitpid(pid,0)
    if failures:raise RuntimeError('CONSUMER_FAILURES:'+','.join(failures))
    print(json.dumps(dict(version=label,peak_combined_rss_mib=round(peak/1024,2),
         sampled_worker_peaks_mib={k:round(v/1024,2) for k,v in peaks.items()},
         wall_seconds=round(time.monotonic()-start,3)),sort_keys=True),flush=True)
    return tuple(json.loads((dest/(role+'.json')).read_text()) for role in ('source','bridge'))


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--fixture',type=Path,required=True)
    parser.add_argument('--baseline',type=Path,required=True)
    parser.add_argument('--manual-reset',type=Path,required=True)
    args=parser.parse_args()
    stage=Path(os.environ['TMPDIR']).resolve()
    fixture,baseline,reset=[p.resolve(strict=True) for p in
                            (args.fixture,args.baseline,args.manual_reset)]
    for p in (fixture,baseline,reset,ROOT):
        assert p.is_relative_to(stage),'PRIVATE_STAGE_REQUIRED'
    schedule,expected,report=build_plan(fixture)
    print(json.dumps(report,sort_keys=True,indent=2),flush=True)
    old_source=load_baseline(source,baseline/'backend/market_lab/hilega_preparation_runtime_v1/source.py')
    old_bridge=load_baseline(bridge,baseline/'backend/market_lab/hilega_sandbox_event_bridge_v1.py')
    with tempfile.TemporaryDirectory(prefix='paired-',dir=stage) as tmp:
        v1=pair('v1',old_source,old_bridge,fixture,Path(tmp),reset,schedule,expected)
        v22=pair('v22',source,bridge,fixture,Path(tmp),reset,schedule,expected)
        assert v1==v22,'CONSUMER_OUTPUT_MISMATCH'
        print('SANDBOX_INTENTS_PARITY:',len(v22[1]['rows']),flush=True)
        print('SOURCE_BOUNDARY_PARITY:',len(v22[0]['events']),flush=True)
    print('E08_EXECUTION_PARITY: NOT_TESTED')
    print('FIVE_LEG_EXECUTION_PARITY: NOT_TESTED')
    print('LIVE_DEPLOYMENT_CLEARED: false')
    if not expected:
        print('NONZERO_SOURCE_GATE: BLOCKED_NO_COMPATIBLE_EVENTS')
        raise SystemExit(3)
    print('NONZERO_SOURCE_GATE: PASS')


if __name__=='__main__':
    main()
