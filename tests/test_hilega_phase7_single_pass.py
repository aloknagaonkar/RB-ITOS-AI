"""Actual release regression. All writes confined to disposable stage."""
import argparse, hashlib, importlib.util, json, os, shutil, sqlite3, subprocess, sys, tempfile
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

def require(ok,reason):
    if not ok:raise AssertionError(reason)

def main():
    p=argparse.ArgumentParser()
    for name in ('release','prior','repo','fixture'):p.add_argument('--'+name,type=Path,required=True)
    a=p.parse_args()
    sys.path[:0]=[str(a.release/'backend'),str(a.release/'runtime')]
    os.environ.update(HILEGA_PRODUCTION_WORKSPACE_MODE='SIMULATION_ONLY',
                      HILEGA_PRODUCTION_SIM_BRIDGE_ENABLED='1',
                      HILEGA_PRODUCTION_EXECUTION_ROUTE='PREPARATION_ONLY',
                      HILEGA_PREPARATION_CAPTURE_ON_SIGNAL='0')
    def offline(event,args):
        if event in {'socket.connect','socket.getaddrinfo','os.system'}:raise RuntimeError('OFFLINE_NETWORK_BLOCKED')
    sys.addaudithook(offline)
    from market_lab.hilega_preparation_runtime_v1 import source,exit_dispatch
    from market_lab.hilega_verified_audit_reader_v2_2 import VerifiedAuditReaderV22
    from market_lab import hilega_production_simulator_bridge_v1 as legacy
    import worker_binding as new
    spec=importlib.util.spec_from_file_location('_prior_binding',a.prior/'runtime/worker_binding.py')
    old=importlib.util.module_from_spec(spec);spec.loader.exec_module(old)
    with tempfile.TemporaryDirectory(prefix='phase7-regress-',dir=Path.cwd()) as tmp:
        root=Path(tmp);fixture=root/'real.jsonl'
        def signature(p):
            s=p.stat();return s.st_dev,s.st_ino,s.st_size,s.st_mtime_ns,s.st_ctime_ns
        for _ in range(3):
            before=signature(a.fixture);shutil.copyfile(a.fixture,fixture)
            if signature(a.fixture)==before and fixture.stat().st_size==before[2]:break
        else:raise RuntimeError('LIVE_JOURNAL_CHANGED_DURING_PRIVATE_COPY')
        # Snapshot is private; the real market journal is never locked or written.
        reader=VerifiedAuditReaderV22();batch=reader.scan(fixture)
        from market_lab.hilega_event_contract_registry_v1 import source_timestamp
        stamp=source_timestamp(batch.records)
        require(stamp is not None,'REAL_JOURNAL_TIMESTAMP_MISSING')
        clock=datetime.fromisoformat(stamp)
        reader.discard(batch);del batch,reader
        class Store:
            def __init__(self,path):
                self.path=path;path.touch()
                self.conn=sqlite3.connect(':memory:')
                self.conn.execute('CREATE TABLE preparation_source(id INTEGER PRIMARY KEY,data TEXT NOT NULL)')
            @contextmanager
            def db(self):
                with self.conn:yield self.conn
            @contextmanager
            def lock(self):yield
            def cursor(self):
                row=self.conn.execute('SELECT data FROM preparation_source WHERE id=1').fetchone()
                return json.loads(row[0]) if row else None
        def setup(binding,name,at):
            store=Store(root/(name+'.sqlite'));events=[];blocked=[]
            work=source.Source.__new__(source.Source)
            work.s=SimpleNamespace(store=store,now=lambda:at,_block=lambda reason:blocked.append(reason))
            work._audit_reader=VerifiedAuditReaderV22();work._verified_source_at=None
            work.checkpoint=lambda _:None
            def record(es,cursor):
                events.append(es)
                with store.db() as db:work._cursor(db,cursor)
            work._entry=lambda event,cursor:record([event],cursor)
            worker=binding.RegisteredAuthorityWorker(a.release/'runtime/FACTORY-REGISTRATION.json',
                        hashlib.sha256((a.release/'runtime/FACTORY-REGISTRATION.json').read_bytes()).hexdigest())
            binding._DEFAULT=worker
            return store,work,worker,events,blocked,record
        def replay(binding,name,fast):
            store,work,worker,events,blocked,record=setup(binding,name,clock)
            with store.db() as db:work._cursor(db,dict(path=str(fixture),sequence=0,hash=None))
            with patch.object(exit_dispatch,'dispatch_closed',side_effect=lambda obj,es,cursor,**kw:record(es,cursor)):
                if fast:
                    with patch.object(legacy,'verified_records',side_effect=AssertionError('LEGACY_SCAN_EXECUTED')),patch.object(legacy,'verified_poll_scope',side_effect=AssertionError('LEGACY_SCOPE_EXECUTED')):
                        first=binding.poll_with_journal_health(worker,work,fixture)
                        initial=list(events)
                        again=binding.poll_with_journal_health(worker,work,fixture)
                else:
                    first=binding.poll_with_journal_health(worker,work,fixture)
                    initial=list(events)
                    again=binding.poll_with_journal_health(worker,work,fixture)
            require(first==again and events==initial and not blocked,'UNCHANGED_SOURCE_REPLAY_DIVERGED')
            return first,store.cursor(),events
        before=replay(old,'old',False);after=replay(new,'new',True)
        require(before==after and after[0]['source_at']==stamp,'REAL_SOURCE_HEARTBEAT_OR_CHECKPOINT_PARITY_FAILED')
        print('PHASE7_REAL_HEARTBEAT_CURSOR_EVENT_PARITY_PASS',after[1]['sequence'],len(after[2]),flush=True)
        # Empty, append and tamper tests using actual Source and actual binding.
        small=root/'small.jsonl';small.touch()
        store,work,worker,events,blocked,record=setup(new,'small',clock)
        require(new.poll_with_journal_health(worker,work,small)['source_at'] is None,'EMPTY_TIMESTAMP_NOT_NONE')
        row=dict(sequence=1,previous_hash=None,stage='OTHER',status='PROCESSED',payload={})
        row['record_hash']=hashlib.sha256(json.dumps(row,sort_keys=True,separators=(',',':'),ensure_ascii=False,default=str).encode()).hexdigest()
        small.write_text(json.dumps(row)+'\n')
        require(new.poll_with_journal_health(worker,work,small)['source_at'] is None,'APPEND_TIMESTAMP_CHANGED')
        require(store.cursor()['sequence']==1,'APPEND_CURSOR_MISSING')
        snap=store.cursor()
        small.write_text(small.read_text().replace('OTHER','ALTER'))
        try:new.poll_with_journal_health(worker,work,small)
        except Exception:pass
        else:raise AssertionError('TAMPER_ACCEPTED')
        require(store.cursor()==snap,'TAMPER_ADVANCED_CURSOR')
        print('PHASE7_EMPTY_APPEND_TAMPER_FAIL_CLOSED_PASS',flush=True)
        # Durable ownership must retain old pre-verification fallback.
        store,work,worker,events,blocked,record=setup(new,'owner',clock)
        with store.db() as db:
            db.execute('CREATE TABLE preparation_candidate_exclusive_source_owner_v1(id INTEGER PRIMARY KEY,data TEXT)')
            db.execute("INSERT INTO preparation_candidate_exclusive_source_owner_v1 VALUES(1,'{}')")
        empty=root/'empty.jsonl';empty.touch()
        with patch.object(legacy,'verified_records',wraps=legacy.verified_records) as called:
            value=new.poll_with_journal_health(worker,work,empty)
            require(called.call_count==1 and value['status']=='COORDINATOR_OWNS_SOURCE_ROUTE_CLOSED','OWNER_FALLBACK_FAILED')
        print('PHASE7_EXCLUSIVE_OWNER_LEGACY_FALLBACK_PASS',flush=True)
        # Sandbox is unchanged; independently exercise the installed consumer
        # twice in a private synthetic fixture. No broker transport.
        code=r"""import sys,json,hashlib
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0,str(Path(sys.argv[1])/'backend'))
def offline(event,args):
    if event in {'socket.connect','socket.getaddrinfo','subprocess.Popen','os.system'}:raise RuntimeError('OFFLINE_ACTIVITY_BLOCKED')
sys.addaudithook(offline)
from market_lab import hilega_sandbox_event_bridge_v1 as bridge
root=Path(sys.argv[2]);journal=root/'sandbox.jsonl';reset=root/'reset';reset.mkdir()
row=dict(sequence=1,previous_hash=None,stage='DIRECTIONAL_DECISION',status='PROCESSED',payload=dict(accepted_events=[sorted(bridge.BULLISH_ENTRY_EVENTS)[0]],decision_timestamp='2026-12-22T10:00:00+05:30'))
row['record_hash']=hashlib.sha256(json.dumps(row,sort_keys=True,separators=(',',':'),ensure_ascii=False,default=str).encode()).hexdigest()
journal.write_text(json.dumps(row)+'\n')
config=bridge.BridgeConfig(True,journal,root/'intents.jsonl')
with patch.object(bridge,'MANUAL_EXIT_ROOT',reset):
    one=bridge.HilegaSandboxEventBridgeV1(config).run_once()
    rows=bridge.IntentStore(config.output).rows()
    two=bridge.HilegaSandboxEventBridgeV1(config).run_once()
assert len(rows)==1 and two['written']==0 and bridge.IntentStore(config.output).rows()==rows
assert not one['broker_called'] and not two['broker_called']
print('PHASE7_SANDBOX_ZERO_DUPLICATE_INTENT_PASS')
"""
        r=subprocess.run([sys.executable,'-I','-B','-c',code,str(a.repo),str(root)],check=True,capture_output=True,text=True,timeout=30)
        print(r.stdout,flush=True)
    print('PHASE7_ALL_REGRESSION_GATES_PASS',flush=True)
if __name__=='__main__':main()
