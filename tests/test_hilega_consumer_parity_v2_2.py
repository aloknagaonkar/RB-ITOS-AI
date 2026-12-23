"""Offline source/bridge boundary replay; no broker or real order handlers.

Requires pinned V1 consumer files under HILEGA_CONSUMER_BASELINE for real
journal comparison. HILEGA_AUDIT_FIXTURE must be a private offline copy.
This qualifies dispatch input and intent decisions, NOT E08/5-leg execution.
"""
from contextlib import contextmanager
from datetime import datetime
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import sqlite3
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from market_lab.hilega_preparation_runtime_v1 import source
from market_lab.hilega_preparation_runtime_v1 import exit_dispatch
from market_lab import hilega_sandbox_event_bridge_v1 as bridge
from market_lab.hilega_verified_audit_reader_v2_2 import VerifiedAuditReaderV22
from market_lab.hilega_verified_audit_snapshot_v1 import verified_snapshot


def append(path, stage, payload):
    old=verified_snapshot(path)
    row=dict(sequence=len(old)+1, previous_hash=old[-1]['record_hash'] if old else None,
             stage=stage,status='PROCESSED',payload=payload)
    row['record_hash']=hashlib.sha256(json.dumps(row,sort_keys=True,separators=(',',':'),
                                               ensure_ascii=False,default=str).encode()).hexdigest()
    with path.open('a') as f:
        f.write(json.dumps(row)+'\n')
    return row


class Store:
    def __init__(self,path):
        self.path=path
        with self.db() as db:
            db.execute('PRAGMA journal_mode=WAL')
            db.execute('CREATE TABLE IF NOT EXISTS preparation_source(id INTEGER PRIMARY KEY,data TEXT NOT NULL)')
            db.execute('CREATE TABLE IF NOT EXISTS replay_events(id INTEGER PRIMARY KEY,data TEXT NOT NULL)')

    @contextmanager
    def db(self):
        con=sqlite3.connect(self.path)
        try:
            with con:
                yield con
        finally:
            con.close()

    @contextmanager
    def lock(self):
        yield

    def events(self):
        with self.db() as db:
            return db.execute('SELECT data FROM replay_events ORDER BY id').fetchall()

    def cursor(self):
        with self.db() as db:
            row=db.execute('SELECT data FROM preparation_source WHERE id=1').fetchone()
        return json.loads(row[0]) if row else None


def fake_source(cls,store,at):
    obj=cls.__new__(cls)
    obj.s=SimpleNamespace(store=store,now=lambda: at)
    obj._audit_reader=VerifiedAuditReaderV22()
    obj._verified_source_at=None
    obj.checkpoint=lambda _:None
    def record(events,cursor):
        with store.db() as db:
            db.execute('INSERT INTO replay_events(data) VALUES(?)',(json.dumps(events,sort_keys=True),))
            obj._cursor(db,cursor)
    obj._entry=lambda event,cursor:record([event],cursor)
    return obj,record


def load_baseline(current,path):
    name=current.__package__+'._offline_v1_'+current.__name__.rsplit('.',1)[-1]
    spec=importlib.util.spec_from_file_location(name,path)
    module=importlib.util.module_from_spec(spec)
    import sys
    sys.modules[name]=module
    spec.loader.exec_module(module)
    return module


class ConsumerParity(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name)
        self.journal=self.root/'journal'
        self.journal.touch()
        bridge._REPLAY_STATE=None
        self.addCleanup(setattr,bridge,'_REPLAY_STATE',None)
        self.at=datetime.fromisoformat('2026-12-22T10:00:00+05:30')
        self.reset=self.root/'manual-reset'
        self.reset.mkdir()

    def test_source_partial_durable_failure_and_restart(self):
        store=Store(self.root/'source.db')
        worker,_=fake_source(source.Source,store,self.at)
        worker._run_source_once(self.journal)
        old=worker._audit_reader.cursor
        first=append(self.journal,'OTHER',{})
        second=append(self.journal,'OTHER',{})
        original=worker._cursor
        def fail(db,cursor):
            if cursor['sequence']==2:
                raise RuntimeError('injected transaction failure')
            original(db,cursor)
        with patch.object(worker,'_cursor',side_effect=fail):
            with self.assertRaisesRegex(RuntimeError,'injected'):
                worker._run_source_once(self.journal)
        self.assertEqual(worker._audit_reader.cursor,old)
        self.assertEqual(store.cursor()['hash'],first['record_hash'])
        worker._run_source_once(self.journal)
        self.assertEqual(store.cursor()['hash'],second['record_hash'])
        fresh,_=fake_source(source.Source,store,self.at)
        fresh._run_source_once(self.journal)
        self.assertEqual(fresh._audit_reader.cursor.sequence,2)
        self.assertFalse(store.events())

    def test_bridge_failed_fsync_and_new_instance_retry(self):
        name=sorted(bridge.BULLISH_ENTRY_EVENTS)[0]
        append(self.journal,'DIRECTIONAL_DECISION',dict(accepted_events=[name],
                     decision_timestamp=self.at.isoformat()))
        config=bridge.BridgeConfig(True,self.journal,self.root/'intents.jsonl')
        with patch.object(bridge,'MANUAL_EXIT_ROOT',self.reset):
            with patch.object(bridge,'_sync_output',side_effect=OSError('injected fsync')):
                with self.assertRaises(OSError):
                    bridge.HilegaSandboxEventBridgeV1(config).run_once()
            self.assertIsNone(bridge._REPLAY_STATE.reader.cursor)
            expected=bridge.IntentStore(config.output).rows()
            self.assertEqual(len(expected),1)
            result=bridge.HilegaSandboxEventBridgeV1(config).run_once()
            self.assertEqual(result['written'],0)
            self.assertEqual(bridge.IntentStore(config.output).rows(),expected)
            self.assertEqual(bridge._REPLAY_STATE.reader.cursor.sequence,1)
            # A new instance must reuse the reader but still replay legacy
            # intent state and identical diagnostics, without duplicate writes.
            result=bridge.HilegaSandboxEventBridgeV1(config).run_once()
            self.assertEqual(result['idempotent_ignored'],1)
            self.assertEqual(bridge._REPLAY_STATE.reader.last_scan_metrics.retries,0)
            self.assertEqual(bridge.IntentStore(config.output).rows(),expected)

    def test_bridge_reconsiders_late_manual_reset_evidence(self):
        name=sorted(bridge.BULLISH_ENTRY_EVENTS)[0]
        strategy="HILEGA_DIRECTIONAL_SHADOW_V1"
        append(self.journal,'DIRECTIONAL_DECISION',dict(accepted_events=[name],
                     decision_timestamp=self.at.isoformat(),strategy_id=strategy))
        stamp='2026-12-22T10:01:00+05:30'
        append(self.journal,'DIRECTIONAL_MANUAL_EXIT_RESET',dict(
            request_id='reset-1',strategy_id=strategy,trade_owner_after='NONE',
            completed_at=stamp))
        config=bridge.BridgeConfig(True,self.journal,self.root/'late-reset.jsonl')
        with patch.object(bridge,'MANUAL_EXIT_ROOT',self.reset):
            first=bridge.HilegaSandboxEventBridgeV1(config).run_once()
            trade_id=first['open_trade_ids']['BULLISH']
            (self.reset/'manual-exit.json').write_text(json.dumps(dict(requests=[
                dict(request_id='reset-1',strategy_id=strategy,
                     status='READY_FOR_FRESH_SIGNAL',completed_at=stamp,
                     session_date='2026-12-22',trade_ids=[trade_id])])))
            (self.reset/'manual-reset-acks.json').write_text(json.dumps({
                'reset-1':dict(completed_at=stamp,applied_at=stamp)}))
            next_run=bridge.HilegaSandboxEventBridgeV1(config).run_once()
        self.assertEqual(next_run['open_trade_ids'],{})
        self.assertEqual(next_run['written'],1)
        self.assertEqual(len(bridge.IntentStore(config.output).rows()),2)
        self.assertEqual(bridge._REPLAY_STATE.reader.last_scan_metrics.retries,0)

    @unittest.skipUnless(os.getenv('HILEGA_AUDIT_FIXTURE') and os.getenv('HILEGA_CONSUMER_BASELINE'),
                         'requires private journal and pinned V1 consumer baseline')
    def test_real_journal_consumer_boundary_parity(self):
        fixture=Path(os.environ['HILEGA_AUDIT_FIXTURE']).resolve()
        baseline=Path(os.environ['HILEGA_CONSUMER_BASELINE']).resolve()
        self.assertTrue(fixture.is_file())
        old_source=load_baseline(source,baseline/'backend/market_lab/hilega_preparation_runtime_v1/source.py')
        old_bridge=load_baseline(bridge,baseline/'backend/market_lab/hilega_sandbox_event_bridge_v1.py')
        # Isolated fake dispatch sinks deliberately prevent evidence capture,
        # account access, order submission, and E08 execution.
        source_results=[]
        bridge_results=[]
        for sm,bm,suffix in ((old_source,old_bridge,'v1'),(source,bridge,'v22')):
            store=Store(self.root/(suffix+'.db'))
            worker,record=fake_source(sm.Source,store,self.at)
            with store.db() as db:
                worker._cursor(db,dict(path=str(fixture),sequence=0,hash=None))
            with patch.object(exit_dispatch,'dispatch_closed',
                              side_effect=lambda obj,events,cursor,**kw:record(events,cursor)):
                result=worker._run_source_once(fixture)
                source_results.append((result,store.cursor(),store.events()))
                self.assertEqual(worker._run_source_once(fixture),result)
            config=bm.BridgeConfig(True,fixture,self.root/(suffix+'.jsonl'))
            with patch.object(bm,'MANUAL_EXIT_ROOT',self.reset):
                obj=bm.HilegaSandboxEventBridgeV1(config)
                first=obj.run_once()
                second=bm.HilegaSandboxEventBridgeV1(config).run_once()
            first.pop('output');second.pop('output')
            bridge_results.append((first,second,bm.IntentStore(config.output).rows()))
        self.assertEqual(source_results[0],source_results[1])
        self.assertEqual(bridge_results[0],bridge_results[1])
        self.assertEqual(source_results[0][1]['sequence'],47841)
        print('REAL_CONSUMER_BOUNDARY_PARITY_PASS',
              'source_events=',len(source_results[0][2]),
              'bridge_intents=',len(bridge_results[0][2]))


if __name__=='__main__':
    unittest.main()
