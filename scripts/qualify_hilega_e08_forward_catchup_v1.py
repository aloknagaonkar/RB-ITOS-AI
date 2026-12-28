#!/usr/bin/env python3
"""Prove today's recovered candle prefix cannot create E08 trades.

Read-only on VM: temporary process-local engine, SQLite references in memory.
Does not authorize a late lifecycle start, capture, pointer or order change.
"""
import argparse
import json
import os
from datetime import datetime, timedelta
from pathlib import Path
import shutil
import sqlite3
import stat
import sys
import tempfile

def need(ok, msg):
    if not ok:
        raise RuntimeError(msg)

def catchup(model, event):
    need(event["kind"] == "BOUNDARY", "NOT_CANDLE_BOUNDARY")
    result = model.apply(dict(event, recovered=True, feed_ready=False))
    s = model.status()
    need(s["owner"] == "NONE" and s["active_trade"] is None and not s["trades"]
         and not s["unpriced_exits"] and s["trailing_state"] is None
         and s["entry_block_reason"] == "RECOVERY_WITHOUT_AUDITED_ENTRY",
         "RECOVERY_CREATED_OWNER_OR_TRADE")
    return result

def activation_gate(native, day, complete, units):
    if native.get("execution_enabled") is not False:
        return "EXECUTION_SAFETY_UNPROVEN"
    s = native.get("current", {})
    if (native.get("current_session_ready") is not True
        or native.get("current_session_date") != day or s.get("session_date") != day
        or native.get("strategy_version") != "rsi-two-route-1.5.0-3m-entry-window-symmetric-old"
        or s.get("state_available") is not True):
        return "NATIVE_CURRENT_SESSION_NOT_READY"
    if units: return "E08_UNITS_REQUIRE_REVIEW"
    if s.get("trade_owner") != "NONE": return "NATIVE_POSITION_NOT_FLAT"
    if not complete: return "CANDLE_PREFIX_NOT_CURRENT"
    return "FLAT_PREFIX_READY_INDEPENDENT_FRESH_SPOT_QUALIFICATION_PENDING"

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--repo",required=True,type=Path)
    a=p.parse_args();repo=a.repo.resolve();home=Path.home()
    os.chdir(repo);sys.path[:0]=[str(repo/"scripts"),str(repo/"backend")]
    import hilega_e08_lifecycle_v1 as life
    system=life.System(repo);at=datetime.now(life.IST);day=at.date().isoformat()
    manager=life.Lifecycle(repo,home,system,now=lambda:at)
    pointer=life.read(manager.pointer)
    health=system.api("/api/health")
    collector=life.read(repo/"data/live-observation/hilega-strike-observation-v1/collector-status.json")
    lifecycle=life.read(manager.root/"STATUS.json")
    need(health=={"status":"ok","execution":"not_enabled"} and collector.get("observation_only") is True
         and collector.get("execution_enabled") is False and lifecycle.get("observation_only") is True
         and lifecycle.get("broker_execution_enabled") is False, "OBSERVATION_SAFETY")
    need(manager.trading_day(at.date()) and at.time()>=life.START and at.time()<life.CLOSE,
         "REGULAR_CURRENT_SESSION_REQUIRED")
    need(pointer.get("model")=="HILEGA_E08_COMBINED_LIVE_VIEW_V1" and pointer.get("profile")=="20/20"
         and pointer.get("strategy_mode")==life.MODE and pointer.get("session","")<day,"PREVIOUS_POINTER_REQUIRED")
    report=Path(pointer["report_directory"])
    need(report.parent==home and report.name.startswith("e08-20-20-live-validation.")
         and not any(x.is_symlink() for x in (report,*report.parents)),"ARCHIVE_PATH")
    meta=report.stat()
    need(stat.S_ISDIR(meta.st_mode) and meta.st_uid==os.getuid() and not meta.st_mode&0o077,"ARCHIVE_NOT_PRIVATE")
    pins=life.read(report/"PLAN.json")["stage_hashes"]
    required={"primary_stage_loader.py","run_primary_live_shadow.py","live_profile_validation.py",
              "e08_independent_feed_tap.py","hilega_e08_independent_combined_v1.py","hilega_combined_policy_v1.py"}
    need(required<=set(pins),"ARCHIVE_PIN_SET")
    need(pins["live_profile_validation.py"] in (life.CONTINUITY_V1_SHA,life.CONTINUITY_V2_SHA)
         and pins["hilega_combined_policy_v1.py"] in (life.V14_POLICY_SHA,life.V15_POLICY_SHA),"ARCHIVE_PROFILE_UNKNOWN")
    need(life.sha(life.regular(repo/life.V15_ENGINE_INIT))==life.V15_ENGINE_INIT_SHA,"ENGINE_PIN")
    seed,coverage=manager.seed(at.date())
    need(len(seed)==2500,"WARMUP_NOT_COMPLETE")
    print("WARMUP_PASS",len(seed),coverage["expected_last_session"],flush=True)
    with tempfile.TemporaryDirectory(prefix="e08-forward-catchup-proof-") as tmp:
        stage=Path(tmp)
        for name,h in pins.items():
            need(Path(name).name==name and life.sha(life.regular(report/name))==h,"ARCHIVE_PIN:"+name)
            shutil.copyfile(report/name,stage/name)
            need(life.sha(life.regular(stage/name))==h,"STAGE_PIN:"+name)
        for name,rel,h in (("live_profile_validation.py",life.CONTINUITY_V2_PATH,life.CONTINUITY_V2_SHA),
                           ("hilega_combined_policy_v1.py",life.V15_POLICY_PATH,life.V15_POLICY_SHA)):
            need(life.sha(life.regular(repo/rel))==h,"CANDIDATE_PIN:"+name)
            shutil.copyfile(repo/rel,stage/name);pins[name]=h
            need(life.sha(life.regular(stage/name))==h,"STAGE_PIN:"+name)
        sys.path.insert(0,str(stage))
        from primary_stage_loader import load_primary_modules
        load_primary_modules(stage,pins)
        from live_profile_validation import Tail,Candles,MARKET
        from market_lab.hilega_e08_independent_combined_v1 import CombinedModel
        from market_lab.hilega_e08_native_exit_candidate_v1 import BOUNDARY_DEFER_V2
        model=CombinedModel(day,seed,profile="20/20",boundary_policy=BOUNDARY_DEFER_V2)
        db=sqlite3.connect(":memory:",isolation_level=None)
        candles=Candles(day,db)
        market=Tail(repo/"data/live-observation/hilega-directional-market-evidence-v1"/(day+".jsonl"),MARKET,"acquired_utc",1024**3)
        count=0;last=None
        # Freeze admission cutoff. No historical event is relabeled fresh.
        cutoff=datetime.now(life.IST)
        try:
            done=False
            while not done:
                now=datetime.now(life.IST)
                rows=market.read(now)
                if not rows:break
                for acquired,row in rows:
                    if acquired>cutoff:
                        done=True;break
                    for e in candles.ingest(row,now,False):
                        catchup(model,e);count+=1;last=e["boundary"]
                if count and count%25==0:print("CATCHUP_BOUNDARIES",count,flush=True)
            need(count>0,"NO_VERIFIED_CURRENT_CANDLES")
            status=model.status()
            print("NO_RETROSPECTIVE_ENTRY_PASS",json.dumps({"boundaries":count,"last_boundary":last,"owner":status["owner"],"trades":len(status["trades"]),"full_session_verified":False}),flush=True)
            native=system.api("/api/live-shadow/hilega-directional/status?fast=true")
            # Use the native candle START plus three minutes as its close.
            native_start=native.get("current",{}).get("last_completed_bar")
            complete=bool(native_start and datetime.fromisoformat(last)>=datetime.fromisoformat(native_start)+timedelta(minutes=3))
            print("FORWARD_ACTIVATION_GATE",activation_gate(native,day,complete,system.current_units()),flush=True)
        finally:
            market.close();model.close();db.close()
    print("E08_FORWARD_CATCHUP_READ_ONLY_PASS")
    print("NO_SERVICE_POINTER_CAPTURE_OR_BROKER_CHANGES")
if __name__=="__main__":main()
