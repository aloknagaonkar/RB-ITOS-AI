"""Offline Phase 8 qualification. No runtime imports of the workspace API or broker.
The sandbox bridge uses real journal verification and temporary intent files.
Set HILEGA_PHASE8_BASELINE to the pinned original bridge file.
Optional HILEGA_PHASE8_FIXTURE points to a private journal copy.
"""
import ast
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import shutil
import resource
import sys
import tempfile
import time
from threading import Lock
import unittest
from unittest.mock import patch

from market_lab import hilega_sandbox_event_bridge_v1 as bridge
from market_lab.hilega_verified_audit_reader_v2_2 import VerifiedAuditReaderV22

old = None
if os.environ.get("HILEGA_PHASE8_BASELINE"):
    BASELINE = Path(os.environ["HILEGA_PHASE8_BASELINE"])
    spec = importlib.util.spec_from_file_location("market_lab._phase8_baseline", BASELINE)
    old = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = old
    spec.loader.exec_module(old)
NOW = "2026-12-23T10:00:00+05:30"


def measured(fn):
    start=time.perf_counter();cpu=time.process_time()
    result=fn()
    return result,dict(wall_seconds=round(time.perf_counter()-start,6),
                       cpu_seconds=round(time.process_time()-cpu,6),
                       process_peak_rss_mib=round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss/1024,2))


def append(path, seq, previous, stage="OTHER", **payload):
    row = dict(sequence=seq, previous_hash=previous, stage=stage,
               status="PROCESSED", payload=payload)
    row["record_hash"] = hashlib.sha256(json.dumps(
        row, sort_keys=True, separators=(",", ":"), ensure_ascii=False,
        default=str).encode()).hexdigest()
    with path.open("a") as f:
        f.write(json.dumps(row)+"\n")
    return row["record_hash"]


class PreviewTests(unittest.TestCase):
    def get_function(self, path=None):
        # Exercise the exact deployed function without constructing FastAPI
        # routes, production stores or import-time workspace dependencies.
        p = Path(path) if path else Path(bridge.__file__).with_name("hilega_production_workspace_v1.py")
        tree = ast.parse(p.read_text())
        node = next(n for n in tree.body if isinstance(n,ast.FunctionDef)
                    and n.name=="_manual_preview_chain_verified")
        env = dict(__package__="market_lab", _preview_verification_lock=Lock(),
                   _preview_verification=None, _preview_reader=None,
                   _preview_reader_path=None, monotonic=time.monotonic)
        exec(compile(ast.Module(body=[node],type_ignores=[]),str(p),"exec"),env)
        return env

    def test_verification_only_and_fail_closed(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/"journal"; h=append(p,1,None)
            env=self.get_function(); fn=env["_manual_preview_chain_verified"]
            self.assertTrue(fn(p))
            reader=env["_preview_reader"]; self.assertFalse(reader._collection_mode)
            self.assertEqual(reader.cursor.sequence,1)
            append(p,2,h)
            env["_preview_verification"]=None
            self.assertTrue(fn(p))
            self.assertEqual(reader.cursor.sequence,2)
            original=p.read_bytes()
            p.write_bytes(original.replace(b'"stage": "OTHER"',b'"stage": "ALTER"',1))
            env["_preview_verification"]=None
            self.assertFalse(fn(p))
            self.assertEqual(reader.cursor.sequence,2)
            p.write_bytes(original)
            env["_preview_verification"]=None
            self.assertTrue(fn(p))
            # Replacing the source at the same path must not silently re-anchor.
            replacement=p.with_suffix(".new")
            replacement.write_bytes(original)
            replacement.replace(p)
            env["_preview_verification"]=None
            self.assertFalse(fn(p))

    def test_preview_ttl_and_path_switch(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/"one"; q=Path(d)/"two"
            append(p,1,None); append(q,1,None)
            env=self.get_function(); fn=env["_manual_preview_chain_verified"]
            self.assertTrue(fn(p)); reader=env["_preview_reader"]
            with patch.object(reader,"scan",side_effect=AssertionError("TTL should cache")):
                self.assertTrue(fn(p))
            self.assertTrue(fn(q))
            self.assertIsNot(env["_preview_reader"],reader)

    @unittest.skipUnless(os.environ.get("HILEGA_PHASE8_FIXTURE") and
                         os.environ.get("HILEGA_PHASE8_BASELINE_WORKSPACE"),
                         "optional real-journal preview benchmark")
    def test_real_preview_parity(self):
        fixture=Path(os.environ["HILEGA_PHASE8_FIXTURE"])
        old_env=self.get_function(os.environ["HILEGA_PHASE8_BASELINE_WORKSPACE"])
        new_env=self.get_function()
        times={}
        for env,label in ((old_env,"baseline"),(new_env,"incremental")):
            fn=env["_manual_preview_chain_verified"]
            for interval in ("cold","warm"):
                env["_preview_verification"]=None
                result,metrics=measured(lambda:fn(fixture))
                self.assertTrue(result)
                times[label+"_"+interval]=metrics
        self.assertGreater(new_env["_preview_reader"].cursor.sequence,0)
        print("REAL_PHASE8_PREVIEW_PARITY",json.dumps(times,sort_keys=True))


@unittest.skipUnless(old is not None,"requires pinned baseline bridge")
class BridgeTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name)
        self.src=self.root/"journal";self.src.touch()
        self.p=self.root/"new.jsonl";self.q=self.root/"old.jsonl"
        self.reset=self.root/"reset";self.reset.mkdir()
        self.new_cfg=bridge.BridgeConfig(True,self.src,self.p)
        self.old_cfg=old.BridgeConfig(True,self.src,self.q)
        self.seq=0;self.tip=None
        for module in (bridge,old):
            self.addCleanup(setattr,module,"_REPLAY_STATE",None)
            module._REPLAY_STATE=None
            self.addCleanup(setattr,module,"MANUAL_EXIT_ROOT",module.MANUAL_EXIT_ROOT)
            module.MANUAL_EXIT_ROOT=self.reset
        self.be=sorted(bridge.BULLISH_ENTRY_EVENTS)[0]
        self.bx=sorted(bridge.BULLISH_EXIT_EVENTS)[0]
        self.pe=sorted(bridge.BEARISH_ENTRY_EVENTS)[0]
        self.px=sorted(bridge.BEARISH_EXIT_EVENTS)[0]
        self.strategy="HILEGA_RSI_TWO_ROUTE_CONFIRMED_MIDPOINT"

    def add(self,stage="OTHER",**p):
        self.seq+=1
        self.tip=append(self.src,self.seq,self.tip,stage,**p)

    def event(self,*names,strategy=None):
        self.add("DIRECTIONAL_DECISION",strategy_id=strategy or self.strategy,
                 strategy_version="v",policy_id="p",accepted_events=list(names),
                 decision_timestamp=NOW)

    def parity(self):
        a=old.HilegaSandboxEventBridgeV1(self.old_cfg).run_once()
        b=bridge.HilegaSandboxEventBridgeV1(self.new_cfg).run_once()
        a.pop("output");b.pop("output")
        self.assertEqual(a,b)
        self.assertEqual(old.IntentStore(self.q).rows(),bridge.IntentStore(self.p).rows())
        return b

    def test_incremental_reversal_blocked_noop_and_strategy_switch(self):
        self.event(self.be);self.event(self.be);self.add()
        self.parity()
        with patch.object(bridge.HilegaSandboxEventBridgeV1,"_replay_segment",
                          autospec=True,side_effect=bridge.HilegaSandboxEventBridgeV1._replay_segment) as replay:
            self.parity()
            self.assertEqual(len(replay.call_args.args[1]),0)
            self.event(self.bx,self.pe)
            self.parity()
            self.assertEqual(len(replay.call_args.args[1]),1)
        self.event(self.px);self.event(self.be,strategy="OTHER")
        self.parity()
        self.add(strategy_id=self.strategy)
        self.assertEqual(self.parity()["open_trade_ids"],{})
        bridge._REPLAY_STATE=None
        self.parity()

    def test_delayed_manual_reset_fallback(self):
        self.event(self.be);self.parity()
        trade=bridge.IntentStore(self.p).rows()[0]["trade_id"]
        self.add("DIRECTIONAL_MANUAL_EXIT_RESET",strategy_id=self.strategy,
                 request_id="r",trade_owner_after="NONE",completed_at=NOW)
        self.parity()
        self.assertTrue(bridge._REPLAY_STATE.checkpoint["unresolved_reset"])
        (self.reset/"manual-exit.json").write_text(json.dumps({"requests":[{
            "request_id":"r","status":"READY_FOR_FRESH_SIGNAL",
            "strategy_id":self.strategy,"completed_at":NOW,
            "session_date":"2026-12-23","trade_ids":[trade]}]}))
        (self.reset/"manual-reset-acks.json").write_text(json.dumps({"r":{
            "completed_at":NOW,"applied_at":NOW}}))
        self.parity()
        self.assertFalse(bridge._REPLAY_STATE.checkpoint["unresolved_reset"])
        self.event(self.be);self.parity()

    def test_failed_fsync_and_output_change_fallback(self):
        self.event(self.be);self.parity()
        self.event(self.bx)
        with patch.object(bridge,"_sync_output",side_effect=OSError("injected")):
            with self.assertRaises(OSError):
                bridge.HilegaSandboxEventBridgeV1(self.new_cfg).run_once()
        self.assertEqual(bridge._REPLAY_STATE.reader.cursor.sequence,1)
        # Original performs same partial durable write, then both recover.
        with patch.object(old,"_sync_output",side_effect=OSError("injected")):
            with self.assertRaises(OSError):
                old.HilegaSandboxEventBridgeV1(self.old_cfg).run_once()
        self.parity()
        for path in (self.p,self.q):
            path.write_text("")
        self.parity()

    def test_historical_tamper_does_not_consume(self):
        self.event(self.be);self.parity()
        before=self.p.read_bytes()
        self.src.write_bytes(self.src.read_bytes().replace(b'"stage": "DIRECTIONAL_DECISION"',b'"stage": "DIRECTIONAL_TAMPERED"'))
        with self.assertRaises(bridge.BridgeError):
            bridge.HilegaSandboxEventBridgeV1(self.new_cfg).run_once()
        self.assertEqual(self.p.read_bytes(),before)
        self.assertEqual(bridge._REPLAY_STATE.reader.cursor.sequence,1)

    @unittest.skipUnless(os.environ.get("HILEGA_PHASE8_FIXTURE"),"optional private real-journal fixture")
    def test_real_journal_parity(self):
        fixture=Path(os.environ["HILEGA_PHASE8_FIXTURE"])
        shutil.copyfile(fixture,self.src)
        reset_fixture=os.environ.get("HILEGA_PHASE8_RESET_DIR")
        if reset_fixture:
            for name in ("manual-exit.json","manual-reset-acks.json"):
                source=Path(reset_fixture)/name
                if source.is_file():
                    shutil.copyfile(source,self.reset/name)
        times={}
        for module,cfg,label in ((old,self.old_cfg,"baseline"),(bridge,self.new_cfg,"incremental")):
            result,metrics=measured(lambda:module.HilegaSandboxEventBridgeV1(cfg).run_once())
            times[label+"_cold"]=metrics
            result.pop("output")
            times[label+"_result"]=result
        self.assertEqual(times["baseline_result"],times["incremental_result"])
        self.assertEqual(self.p.read_bytes(),self.q.read_bytes())
        warm_results=[]
        for module,cfg,label in ((old,self.old_cfg,"baseline"),(bridge,self.new_cfg,"incremental")):
            result,metrics=measured(lambda:module.HilegaSandboxEventBridgeV1(cfg).run_once())
            times[label+"_warm"]=metrics
            self.assertEqual(result["written"],0)
            result.pop("output");warm_results.append(result)
        self.assertEqual(*warm_results)
        self.assertEqual(self.p.read_bytes(),self.q.read_bytes())
        cursor=bridge._REPLAY_STATE.reader.cursor
        append(self.src,cursor.sequence+1,cursor.record_hash,
               strategy_id=self.strategy)
        append_results=[]
        for module,cfg,label in ((old,self.old_cfg,"baseline"),(bridge,self.new_cfg,"incremental")):
            result,metrics=measured(lambda:module.HilegaSandboxEventBridgeV1(cfg).run_once())
            times[label+"_append"]=metrics
            result.pop("output");append_results.append(result)
        self.assertEqual(*append_results)
        self.assertEqual(self.p.read_bytes(),self.q.read_bytes())
        self.assertFalse(bridge._REPLAY_STATE.checkpoint is None)
        times["full_replay_fallback"]=bridge._REPLAY_STATE.checkpoint["unresolved_reset"]
        print("REAL_PHASE8_PARITY",json.dumps(times,sort_keys=True))


if __name__=="__main__":
    unittest.main()
