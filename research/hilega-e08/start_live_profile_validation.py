#!/usr/bin/env python3
"""Start isolated legacy vs E08 40/20 vs E08 20/20 live model validation.
Never installs runtime source, restarts existing services or enables execution.
"""
import argparse
import base64
import hashlib
import importlib
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from datetime import date, datetime, timezone
from zoneinfo import ZoneInfo

# EMBEDDED_PAYLOAD
TARGET="cb276e62194e846a0c0245abda439b89c4c9094f"
TREE="01226c8d912f17295f26ca0f79679da90806cd26"
IST=ZoneInfo("Asia/Kolkata")
DAY="2026-12-18"
MODULES=[
    "market_lab.hilega_e08_spot_trailing_v1",
    "market_lab.hilega_e08_native_exit_candidate_v1",
    "market_lab.hilega_three_minute_v1.hilega_combined_policy_v1",
    "market_lab.hilega_e08_native_observation_v1",
    "market_lab.hilega_e08_native_shadow_ledger_v1",
    "market_lab.hilega_e08_independent_combined_v1",
    "market_lab.hilega_e08_shadow_api_v1",
]
def need(ok,reason):
    if not ok:raise RuntimeError(reason)
def read(p):return json.loads(p.read_text())
def command(*args):return subprocess.check_output([str(a) for a in args],text=True,timeout=30).strip()
def sha(raw):return hashlib.sha256(raw).hexdigest()
def qualified(qual):
    need(command("git","-C",qual,"rev-parse","HEAD")==TARGET and command("git","-C",qual,"rev-parse","HEAD^{tree}")==TREE,"QUALIFIED_TREE_INVALID")
    need(not command("git","-C",qual,"diff","HEAD","--name-only","--","backend","hilega_policy_live","research/hilega-e08"),"QUALIFIED_SOURCE_DIRTY")
def stage(report):
    need("PAYLOAD" in globals(),"STANDALONE_EMBEDDED_PAYLOAD_REQUIRED")
    for name,encoded in PAYLOAD.items():
        raw=base64.b64decode(encoded,validate=True)
        need(sha(raw)==HASHES[name],"PAYLOAD_HASH_MISMATCH")
        (report/name).write_bytes(raw)
def load(report,qual):
    sys.path[:0]=[str(qual/"backend"),str(qual),str(report)]
    for name,digest in HASHES.items():
        need(sha((report/name).read_bytes())==digest,"STAGED_PAYLOAD_CHANGED")
    for name in MODULES:
        parent,leaf=name.rsplit(".",1)
        module=importlib.util.module_from_spec(spec:=importlib.util.spec_from_file_location(name,report/(leaf+".py")))
        sys.modules[name]=module;spec.loader.exec_module(module)
        setattr(importlib.import_module(parent),leaf,module)
def window(day):
    at=datetime.now(IST)
    need(at.date()==date.fromisoformat(day) and at.time()<datetime.fromisoformat(day+"T09:14:30").time(),"START_BEFORE_091430_IST_REQUIRED")
def health(repo,capture,day):
    s=read(capture/"capture-status.json")
    need(s["session"]==day and s["capture_only"] is True and s["execution_enabled"] is False and
         s["status"]=="WAITING_FOR_SESSION" and s["records"]==0 and s["invalid_frames"]==0 and
         s["sender"]["connected"] is True,"CAPTURE_NOT_READY")
    need(0<=(datetime.now(timezone.utc)-datetime.fromisoformat(s["sender"]["received_at"])).total_seconds()<=8,"CAPTURE_STALE")
    need((repo/"config/hilega-e08-independent-feed.enabled").read_bytes()==("E08_INDEPENDENT_SPOT_CAPTURE_ONLY_V1\n"+day+"\n").encode(),"CAPTURE_MARKER_INVALID")
    need((repo/"config/hilega-e08-native-shadow.enabled").read_bytes()==b"E08_NATIVE_MATCHED_SHADOW_ONLY_V1\n","NATIVE_SHADOW_MARKER_INVALID")
    return s
def safety(repo):
    expected={"intents","sim_orders","sim_fills","sim_allocation_reservations","preparation_plans","preparation_shadow_holds","preparation_outbox"}
    for i in range(4):
        r=subprocess.run([sys.executable,str(repo/"check-preparation-paused.py")],cwd=repo,env=dict(os.environ,PYTHONPATH=str(repo/"backend")+":"+str(repo)),capture_output=True,timeout=120)
        s=json.loads(r.stdout);h=s["bridge_health"];counts=s["activity_counts"]
        pid=int(command("systemctl","--user","show","hilega-production-source-worker.service","-p","MainPID","--value"))
        need(s["controller_mode"]=="PAUSED" and s["execution_route"]=="PREPARATION_ONLY" and
             s["process_identities_match"] is True and set(counts)==expected and
             all(type(v) is int and v==0 for v in counts.values()) and s["local_cash_reservation_count"]==0 and
             h["production_execution_enabled"] is False and h["pid"]==pid and pid>0 and h["phase"]=="RUNNING" and
             h["heartbeat_limit_seconds"]==15 and 0<=h["heartbeat_age_seconds"]<=15 and
             s["broker_reads_performed_by_this_check"] is False and s["within_configured_entry_clock_window"] is False,
             "CONTROLLER_SAFETY_BLOCK")
        need(s["journal_prefix_matches"] is True,"SOURCE_PREFIX_NOT_VERIFIED")
        if s["status"] in ("PAUSED_SAFE_WAITING_FOR_FRESH_SOURCE","PAUSED_SAFE_SOURCE_FRESH") and r.returncode==0 and s["journal_tail_remaining_records"]==0:return s
        need(s["journal_tail_remaining_records"]>0 and s["status"] in ("PAUSED_SAFE_WAITING_FOR_FRESH_SOURCE","PAUSED_SAFE_SOURCE_FRESH"),"CONTROLLER_STATUS_BLOCK")
        print("WAIT_VERIFIED_JOURNAL_BACKLOG",s["journal_tail_remaining_records"],flush=True);time.sleep(5)
    raise RuntimeError("CONTROLLER_CURSOR_NOT_CAUGHT_UP")
def warmup(day,report):
    from market_lab.hilega_three_minute_v1.warmup import load_warmup,warmup_bars
    from market_lab.hilega_three_minute_v1.hilega_v2_alignment_replay_v1 import cache_index
    index=cache_index()
    try:
        warm,coverage=load_warmup(index,date.fromisoformat(day),source=None)
    except ValueError as e:
        if str(e)!="RECENT_WARMUP_MISSING_OR_INVALID:2026-12-17" or day!="2026-12-18":
            raise
        from warmup_evidence_recovery import recover
        index["2026-12-17"]=recover(report,Path.home()/"e08-independent-combined-qualification.gpmxy6k6")
        warm,coverage=load_warmup(index,date.fromisoformat(day),source=None)
    (report/"WARMUP_COVERAGE.json").write_text(json.dumps(coverage,indent=2)+"\n")
    seed=[dict(start=b.ts.isoformat(),open=float(b.open),high=float(b.high),low=float(b.low),close=float(b.close))
          for d,rows in warm for b in warmup_bars(rows,date.fromisoformat(d))]
    need(len(warm)==20 and len(seed)==2500,"WARMUP_COVERAGE_INCOMPLETE")
    return seed
def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--repo",type=Path,default=Path.home()/"RB-ITOS-AI")
    p.add_argument("--qualified",type=Path,default=Path.home()/"RB-ITOS-AI-e08-qualification-cb276e6")
    p.add_argument("--capture",type=Path,default=Path.home()/"e08-independent-feed-cutover.w5ptfwkh/capture")
    p.add_argument("--session",default=DAY);p.add_argument("--apply",action="store_true")
    p.add_argument("--worker",type=Path);a=p.parse_args()
    os.umask(0o077);repo=a.repo.resolve();qual=a.qualified.resolve();capture=a.capture.resolve();os.chdir(repo)
    need(a.session==DAY,"CAPTURE_SESSION_PIN_MISMATCH")
    unit="hilega-e08-profile-validation-"+a.session.replace("-","")+".service"
    os.environ.update(XDG_RUNTIME_DIR=f"/run/user/{os.getuid()}",DBUS_SESSION_BUS_ADDRESS=f"unix:path=/run/user/{os.getuid()}/bus")
    if a.worker:
        report=a.worker.resolve()
        plan=read(report/"PLAN.json")
        need(plan["session"]==a.session and plan["capture"]==str(capture) and plan["repo"]==str(repo) and plan["qualified"]==str(qual),"WORKER_PLAN_MISMATCH")
        window(a.session);qualified(qual);health(repo,capture,a.session);load(report,qual)
        seed=read(report/"warmup.json");need(sha((report/"warmup.json").read_bytes())==plan["seed_hash"],"WARMUP_CHANGED")
        from live_profile_validation import live
        live(repo,report,a.session,capture,seed)
        return 0
    report=Path(tempfile.mkdtemp(prefix="e08-20-20-live-validation.",dir=Path.home()))
    print("REPORT_DIRECTORY:",report,flush=True)
    try:
        window(a.session);qualified(qual)
        previous=read(capture.parent/"TRANSACTION.json")
        need(previous["phase"]=="INDEPENDENT_E08_SPOT_CAPTURE_DEPLOYMENT_PASS" and previous["session"]==a.session and previous["capture_output"]==str(capture)
             and previous["broker_execution_enabled"] is False,"CAPTURE_DEPLOYMENT_NOT_VERIFIED")
        health(repo,capture,a.session)
        stage(report);load(report,qual)
        suite=unittest.defaultTestLoader.discover(str(report),pattern="test_*.py")
        need(unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful(),"PROFILE_OR_SOURCE_TESTS_FAILED")
        seed=warmup(a.session,report);(report/"warmup.json").write_text(json.dumps(seed))
        print("WARMUP_VERIFIED: 20 sessions 2500 bars",flush=True)
        s=safety(repo);health(repo,capture,a.session);window(a.session)
        print("PAUSED_CONTROLLER_AND_CAPTURE_PREFLIGHT_PASS",flush=True)
        if not a.apply:
            print("PREFLIGHT_ONLY; NO VALIDATION SERVICE STARTED",flush=True);return 0
        unit_query=subprocess.run(["systemctl","--user","show",unit,"-p","LoadState"],capture_output=True,text=True,timeout=15)
        need(unit_query.returncode in (0,1) and unit_query.stdout.strip()=="LoadState=not-found","VALIDATION_UNIT_ALREADY_EXISTS_OR_QUERY_FAILED")
        plan=dict(session=a.session,capture=str(capture),repo=str(repo),qualified=str(qual),seed_hash=sha((report/"warmup.json").read_bytes()))
        (report/"PLAN.json").write_text(json.dumps(plan,indent=2))
        launcher=report/"launcher.py";launcher.write_bytes(Path(__file__).read_bytes())
        subprocess.run(["systemd-run","--user","--unit",unit,"--property=Nice=10","--property=MemoryMax=384M",
                        "--property=NoNewPrivileges=yes","--property=RuntimeMaxSec=16h","--property=Restart=no",
                        "--working-directory",str(repo),sys.executable,"-I","-B","-u",str(launcher),
                        "--session",a.session,"--repo",str(repo),"--qualified",str(qual),"--capture",str(capture),"--worker",str(report)],check=True)
        try:
            for i in range(30):
                time.sleep(1)
                if (report/"STATUS.json").is_file():
                    x=read(report/"STATUS.json")
                    need(x["status"]=="WAITING_FOR_SESSION" and x["broker_execution_enabled"] is False,"VALIDATION_START_FAILED")
                    need(x["models"]["combined-20-20"]["e08_configuration"]["activation_points"]==20,"PROFILE_MISMATCH")
                    print(json.dumps(dict(phase="ACTIVE_E08_20_20_VALIDATION_STARTED",report_directory=str(report),unit=unit,
                         combined_20_20=True,legacy_and_40_20_comparators=True,existing_native_strategy_modified=False,
                         existing_matched_shadow_modified=False,capture_service_unchanged=True,broker_execution_enabled=False,
                         controller_mode=s["controller_mode"],first_live_exit_verified=False),indent=2),flush=True)
                    return 0
            raise RuntimeError("MISSING_VALIDATION_START_STATUS")
        except BaseException:
            subprocess.run(["systemctl","--user","stop",unit],check=False)
            raise
    except Exception as exc:
        print("VALIDATION_PREFLIGHT_OR_START_BLOCKED:",str(exc),flush=True)
        print("REPORT_DIRECTORY:",report,flush=True)
        return 1
if __name__=="__main__":raise SystemExit(main())
