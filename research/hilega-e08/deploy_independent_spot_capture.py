#!/usr/bin/env python3
"""Stage/enable an observation-only, one-session spot capture. No E08C trades.

This launcher must run on the VM after market close or before 08:00 IST
with the existing E08
matched-entry deployment and parity receipt. Default: checks and staging only.
The downloadable version embeds reviewed source/tests and pinned safety helpers.
"""
import argparse
import ast
import base64
import fcntl
import hashlib
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
import time
from datetime import datetime, date, time as clock, timedelta, timezone
from urllib.request import urlopen
from zoneinfo import ZoneInfo

IST=ZoneInfo("Asia/Kolkata")
HTTP="http://127.0.0.1:8123"
SOURCE="hilega-production-source-worker.service"
PUB_UNIT="hilega-policy-observer.service"
STRATEGY="HILEGA_RSI_TWO_ROUTE_CONFIRMED_MIDPOINT"
BASE="56438e223590eb4a468b9c290a0af62d8978194a"
QUAL_TREE="01226c8d912f17295f26ca0f79679da90806cd26"
MATCHED_REPORT="e08-native-cutover.ax_bryuf"
PARITY_REPORT="e08-independent-combined-qualification.gpmxy6k6"
OLD_PUBLISHER_SHA="bf28a572ac89d1a9a1b93954019228c8923286b4a337476aadb2b057d4f2bfd3"
CAPTURE_MARKER="config/hilega-e08-independent-feed.enabled"
MATCHED_MARKER="config/hilega-e08-native-shadow.enabled"
CAPTURE_FLAG="E08_INDEPENDENT_SPOT_CAPTURE_ONLY_V1"
API_PATH="/api/live-shadow/hilega-rsi-two-route/e08/native-shadow/status"
CONTROLLER_WAIT_SECONDS=240
CONTROLLER_RETRY_SECONDS=4
CONTROLLER_MAX_SAMPLES=16
SAFE_CONTROLLER_STATUSES={"PAUSED_SAFE_WAITING_FOR_FRESH_SOURCE","PAUSED_SAFE_SOURCE_FRESH"}
REQUIRED_ACTIVITY_COUNTS={"intents","sim_orders","sim_fills","sim_allocation_reservations",
                         "preparation_plans","preparation_shadow_holds","preparation_outbox"}
# EMBEDDED_SAFETY_HELPERS
# EMBEDDED_PAYLOAD


def verify_publisher_delta(old,new):
    def members(raw):
        tree=ast.parse(raw)
        p=next(n for n in tree.body if isinstance(n,ast.ClassDef) and n.name=="Publisher")
        cls={n.name:ast.dump(n,include_attributes=False) for n in p.body if isinstance(n,ast.FunctionDef)}
        rest=[ast.dump(n,include_attributes=False) for n in tree.body if n is not p]
        return cls,rest
    a,ar=members(old);b,br=members(new)
    need(ar==br,"UNEXPECTED_PUBLISHER_MODULE_CHANGE")
    allowed={"__init__","report","start_stream","stream_open","stream_closed","drain","run","independent_tap_call"}
    changed={k for k in a.keys()|b.keys() if a.get(k)!=b.get(k)}
    need(changed==allowed,"UNEXPECTED_PUBLISHER_METHOD_CHANGE")
    need(a["subscribe"]==b["subscribe"] and a["on_row"]==b["on_row"] and
         a["read_audit"]==b["read_audit"] and a["prepare_entries"]==b["prepare_entries"],
         "ORIGINAL_ROUTING_OR_SUBSCRIPTION_CHANGED")


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--session",default="2026-12-18")
    p.add_argument("--apply",action="store_true")
    args=p.parse_args()
    os.umask(0o077)
    home=Path.home()
    repo=home/"RB-ITOS-AI"
    qual=home/"RB-ITOS-AI-e08-qualification-cb276e6"
    python=repo/".venv/bin/python"
    need(home.name=="aloknagaonkar46" and os.getuid()!=0,"EXPECTED_VM_USER_REQUIRED")
    os.chdir(repo)
    os.environ["XDG_RUNTIME_DIR"]=f"/run/user/{os.getuid()}"
    os.environ["DBUS_SESSION_BUS_ADDRESS"]="unix:path="+os.environ["XDG_RUNTIME_DIR"]+"/bus"
    os.environ["PYTHONDONTWRITEBYTECODE"]="1"
    day=date.fromisoformat(args.session);n=datetime.now(IST);today=n.date()
    need(day==date(2026,12,18),"REVIEWED_CAPTURE_SESSION_REQUIRED")
    premarket=day==today and n.time()<clock(8,0)
    prior_close=day==today+timedelta(days=1) and n.time()>=clock(15,40)
    need(day.weekday()<5 and (premarket or prior_close),"CAPTURE_MAINTENANCE_WINDOW_REQUIRED")
    report=Path(tempfile.mkdtemp(prefix="e08-independent-feed-cutover.",dir=home))
    print("REPORT_DIRECTORY:",report,flush=True)
    staged=report/"candidate";staged.mkdir(mode=0o700)
    payload=globals().get("PAYLOAD")
    need(payload is not None,"USE_STANDALONE_REVIEWED_LAUNCHER")
    for name,record in payload.items():
        raw=base64.b64decode(record["bytes"],validate=True)
        need(sha(raw)==record["sha256"],"EMBEDDED_PAYLOAD_CORRUPT")
        atomic(staged/name,raw)
    publisher=repo/"hilega_policy_live/publisher.py"
    module=repo/"hilega_policy_live/e08_independent_feed_tap.py"
    marker=repo/CAPTURE_MARKER
    old=snapshot(publisher)
    need(old is not None and sha(old[0])==OLD_PUBLISHER_SHA,"INSTALLED_PUBLISHER_NOT_QUALIFIED_E08_BASE")
    candidate=read(staged/"publisher.py")
    verify_publisher_delta(old[0],candidate)
    need(snapshot(module) is None and snapshot(marker) is None,"CAPTURE_ALREADY_STAGED_OR_ENABLED")
    need(git(repo,"rev-parse","HEAD").decode().strip()==BASE and
         git(qual,"rev-parse","HEAD^{tree}").decode().strip()==QUAL_TREE,"REPOSITORY_OR_QUALIFIED_TREE_CHANGED")
    need(read(repo/MATCHED_MARKER)==b"E08_NATIVE_MATCHED_SHADOW_ONLY_V1\n","MATCHED_E08_MARKER_MISSING")
    tx=json.loads(read(home/MATCHED_REPORT/"TRANSACTION.json"))
    need(tx["phase"]=="E08_LIVE_SHADOW_DEPLOYMENT_PASS" and tx["e08_enabled"] is True
         and tx["broker_execution_enabled"] is False and tx["protected_services_unchanged"] is True,
         "MATCHED_E08_DEPLOYMENT_NOT_VERIFIED")
    q=json.loads(read(home/PARITY_REPORT/"RESULT.json"))
    need(q["status"]=="CANDLE_AND_NATIVE_DECISION_PARITY_PASS" and q["session"]=="2026-12-17"
         and q["native_comparison"]["exact_native_decision_parity"] is True
         and q["native_comparison"]["compared_boundaries"]==125
         and q["review_ledger_hash"]=="0bb463f2de46ebe298a6b2fee925e259cd91645b3ee9da76f99895bed2a58cb8"
         and q["market_evidence"]["sha256"]=="bdaacb006e429d2f93e640877e5154a958a59715d2d5f6d6d77cd4b7013dcc69"
         and q["broker_execution_enabled"] is False,"VM_CANDLE_PARITY_RECEIPT_MISMATCH")
    # Check that the read-only reference package does not pin the publisher.
    successor=Path(tx["reference_successor"])
    manifest=json.loads(read(successor.parent/"package/manifest.json"))
    manifest_text=json.dumps(manifest,sort_keys=True)
    need("hilega_policy_live/publisher.py" not in manifest_text and
         "e08_independent_feed_tap.py" not in manifest_text,"REFERENCE_PACKAGE_PIN_MIGRATION_REQUIRED")
    print("===== VM REAL UNIX SOCKET AND ISOLATION TESTS =====",flush=True)
    test_env=dict(os.environ,E08_TAP_PUBLISHER_TEST_FILE=str(staged/"publisher.py"))
    run_tests=("import sys,unittest;sys.path.insert(0,sys.argv[1]);"
               "s=unittest.defaultTestLoader.discover(sys.argv[1],pattern='test_independent_spot_capture.py');"
               "r=unittest.TextTestRunner(verbosity=2).run(s);raise SystemExit(0 if r.wasSuccessful() and r.testsRun==14 else 1)")
    command([python,"-I","-B","-c",run_tests,staged],cwd=repo,env=test_env,timeout=90,stream=True)
    for path in (staged/"publisher.py",staged/"e08_independent_feed_tap.py"):
        compile(read(path),str(path),"exec")
    # Verify real candidate import using the VM's installed read-only observer
    # dependencies. Import only; never instantiate Publisher or open a feed.
    probe=("import sys;sys.path[:0]=sys.argv[1:];import publisher;"
           "assert hasattr(publisher.Publisher,'independent_tap_call');"
           "print('CANDIDATE_IMPORT_PASS')")
    command([python,"-I","-B","-c",probe,staged,repo/"hilega_policy_live",repo/"backend",repo],
            cwd=repo,env=test_env,timeout=20,stream=True)
    print("VM_SOCKET_REHEARSAL_PASS",flush=True)

    def window():
        n=datetime.now(IST)
        need(n.date()==today and ((premarket and n.time()<clock(8,0)) or
             (prior_close and n.time()>=clock(15,40))),"CAPTURE_MAINTENANCE_WINDOW_REQUIRED")

    observer_command=[python,repo/"scripts/hilega_policy_observer_service.py"]
    pyenv=dict(os.environ,PYTHONPATH=str(repo/"backend")+":"+str(repo))
    pyenv.pop("PYTHONOPTIMIZE",None)

    def observer():
        raw=command(observer_command+["status"],cwd=repo,timeout=20).decode()
        return json.loads(raw.split("\n",1)[1])

    def healthy():
        s=observer();sup=s.get("supervisor")
        need(isinstance(sup,dict) and s.get("pid")==sup.get("child_pid") and int(s["pid"])>0
             and s.get("status")=="RUNNING" and s.get("observation_only") is True
             and s.get("execution_enabled") is False and s.get("e08_native_shadow_attached") is True
             and s.get("e08_native_shadow_error") is None and s.get("e08_shadow_error") is None
             and not s.get("config_missing") and s.get("stream_connected") is True,
             "EXISTING_OBSERVER_NOT_HEALTHY")
        age=(datetime.now(timezone.utc)-datetime.fromisoformat(s["timestamp"])).total_seconds()
        need(0<=age<=20,"OBSERVER_STATUS_STALE")
        return s

    def positions():
        need(get("/api/health").get("execution")=="not_enabled","API_EXECUTION_ENABLED")
        live=get("/api/live-shadow/hilega-directional/status?fast=true")
        need(live["observation_only"] is True and live["execution_enabled"] is False and
             live["paper_order_enabled"] is False and live["active_strategy_id"]==STRATEGY and
             live["current_session_date"]==today.isoformat() and
             live["current"]["trade_owner"]=="NONE","NATIVE_NOT_FLAT_OR_NOT_READY")
        op=live["operational"]
        # Fast native status exposes previous-session operational evidence
        # before the next session has bootstrapped. No assumption of flatness
        # based merely on an empty current-session state.
        need(op["session_date"]=="2026-12-17" and
             op["cutoff"]["record"] is not None and
             op["cutoff"]["record"]["payload"]["session_date"]=="2026-12-17" and
             op["cutoff"]["processed"] is True and op["directional"]["trade_owner"]=="NONE" and
             op["option_lifecycle"]["active_count"]==0 and op["option_lifecycle"]["pending_exit_count"]==0,
             "NATIVE_CUTOFF_OR_OPTION_POSITION_UNRESOLVED")
        sandbox=get("/api/live-shadow/hilega-upstox-sandbox/dashboard")
        need(sandbox["safety"]["sandbox_only"] is True and sandbox["safety"]["live_execution_enabled"] is False
             and not sandbox.get("active_trade") and not sandbox.get("active_trades") and not sandbox.get("pending_trades"),
             "SANDBOX_NOT_FLAT")
        shadow=get(API_PATH)
        need(shadow["model"]=="E08_NATIVE_MATCHED_SHADOW_ONLY_V1" and shadow["enabled"] is True and
             shadow["observation_only"] is True and shadow["execution_enabled"] is False and
             shadow["independent_entry_recomputation"] is False and shadow["collector_error"] is None and
             shadow["status"]=="RUNNING_MATCHED_NATIVE_SHADOW" and
             not any(x.get("baseline_open") or x.get("phase") in ("OPEN","WAITING_REFERENCE") for x in shadow["positions"]),
             "MATCHED_E08_NOT_FLAT_OR_NOT_READY")

    lock=os.open(repo/".hilega-closed-rollout.lock",os.O_CREAT|os.O_RDWR|os.O_NOFOLLOW,0o600)
    try:
        s=os.fstat(lock)
        need(stat.S_ISREG(s.st_mode) and s.st_uid==os.getuid() and s.st_mode&0o077==0,"PRIVATE_LOCK_REQUIRED")
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        window();positions();prior=healthy()
        need(prior.get("e08_independent_feed_capture") is None,"CAPTURE_ALREADY_RUNNING")
        need(service(PUB_UNIT)["ActiveState"]=="inactive","POLICY_OBSERVER_MANAGEMENT_CHANGED")
        names={line.split()[0] for line in ctl("list-units","--type=service","--all","--no-legend","--plain",
                   "hilega-*.service").splitlines() if line.split() and line.split()[0].endswith(".service")}
        protected={u:service(u) for u in sorted(names)}
        need({SOURCE,"hilega-api.service","hilega-observation-analytics.service","hilega-worker.service",
              "hilega-lifecycle-reference.service","hilega-upstox-sandbox.service"}<=set(protected),
             "PROTECTED_UNIT_INVENTORY_INCOMPLETE")
        source=protected[SOURCE];need(source["ActiveState"]=="active" and int(source["MainPID"])>0,"SOURCE_NOT_RUNNING")
        def protect():
            need({u:service(u) for u in protected}==protected,"PROTECTED_SERVICES_CHANGED")
        def controller(label):
            def sample(i,timeout):
                window();protect()
                r=subprocess.run([str(python),"-B",str(repo/"check-preparation-paused.py")],
                    cwd=repo,env=pyenv,capture_output=True,timeout=timeout)
                e=json.loads(r.stdout);save(report/f"{label}.{i:02}.json",e);protect()
                return controller_sample(e,r.returncode,int(source["MainPID"])),e
            def notice(i,reason,e):
                print(label,"WAIT",reason,"tail",e["journal_tail_remaining_records"],flush=True)
            e=await_controller(sample,notice);save(report/(label+".json"),e)
            print(label,e["status"],"tail 0",flush=True)
        controller("controller-before")
        audit=repo/"data/live-observation/hilega-directional-v1/step-audit.jsonl"
        native_prefix=prefix(audit);need(native_prefix is not None,"NATIVE_AUDIT_MISSING")
        paths=[repo/r for r in ("data/live-observation/hilega-upstox-sandbox-v1/live-control.json",
                   "data/live-observation/hilega-upstox-sandbox-v1/live-dispatch.jsonl",
                   "data/live-observation/hilega-upstox-sandbox-v2/control.json",
                   "data/live-observation/hilega-upstox-sandbox-v2/basket-events.jsonl")]
        baseline={str(p):prefix(p) for p in paths}
        def journals():
            need(prefix(audit,native_prefix["bytes"])==native_prefix,"NATIVE_JOURNAL_PREFIX_CHANGED")
            need({str(p):prefix(p) for p in paths}==baseline,"SANDBOX_CONTROL_OR_ORDERS_CHANGED")
        flag=(CAPTURE_FLAG+"\n"+day.isoformat()+"\n").encode()
        atomic(report/"publisher.original.py",old[0])
        unit="hilega-e08-independent-feed-capture-"+day.strftime("%Y%m%d")+".service"
        def unit_load_state():
            r=subprocess.run(["systemctl","--user","show",unit,"-p","LoadState"],capture_output=True,
                             text=True,timeout=15)
            output=r.stdout.strip()
            need((r.returncode==0 and output.startswith("LoadState=")) or
                 (r.returncode==1 and output=="LoadState=not-found"),"CAPTURE_UNIT_QUERY_FAILED")
            return output.split("=",1)[1]
        need(unit_load_state()=="not-found","CAPTURE_SERVICE_ALREADY_EXISTS")
        sock=Path(os.environ["XDG_RUNTIME_DIR"])/"hilega-e08c/tap.sock"
        need(not sock.exists() and not sock.is_symlink(),"CAPTURE_SOCKET_ALREADY_EXISTS")
        out=report/"capture";out.mkdir(mode=0o700)
        save(report/"PLAN.json",dict(source_pid=int(source["MainPID"]),observer_pid=prior["pid"],
             publisher_before=sha(old[0]),publisher_after=sha(candidate),source_report=PARITY_REPORT,
             protected_services=protected,capture_unit=unit,session=day.isoformat(),capture_only=True))
        if not args.apply:
            print("CAPTURE_PREFLIGHT_PASS; NO INSTALLED FILES OR SERVICES CHANGED",flush=True);return 0
        window();positions();protect();journals()
        need(healthy()["pid"]==prior["pid"],"OBSERVER_IDENTITY_CHANGED_BEFORE_CUTOVER")
        need(snapshot(publisher)==old and snapshot(module) is None and snapshot(marker) is None,"LIVE_FILES_CHANGED")
        start_attempted=False;observer_stopped=False;changed=[]
        try:
            print("===== START SEPARATE CAPTURE RECEIVER =====",flush=True)
            # Transient unit owns only the isolated tape; future broker and
            # native services are never required/bound/part-of this unit.
            start_attempted=True
            command(["systemd-run","--user","--unit",unit,"--property=Nice=10",
                     "--property=MemoryMax=128M","--property=NoNewPrivileges=yes",
                     "--property=TasksMax=8","--property=RuntimeMaxSec=86400",
                     python,"-I","-B","-u",staged/"e08_independent_feed_tap.py","--capture",
                     "--session",day.isoformat(),"--repo",repo,"--output",out],stream=True)
            deadline=time.monotonic()+30
            while time.monotonic()<deadline:
                if sock.exists() and (out/"capture-status.json").is_file() and service(unit)["ActiveState"]=="active":
                    initial=json.loads(read(out/"capture-status.json"))
                    if initial.get("status") in ("WAITING_FOR_PUBLISHER","WAITING_FOR_SESSION"):break
                time.sleep(.5)
            else:raise RuntimeError("CAPTURE_RECEIVER_STARTUP_TIMEOUT")
            protect();window();positions()
            print("===== RESTART POLICY OBSERVER ONLY =====",flush=True)
            observer_stopped=True
            command(observer_command+["stop"],cwd=repo,timeout=30,stream=True)
            need(observer().get("supervisor") is None,"OBSERVER_NOT_STOPPED")
            protect()
            for path,new,mode in ((module,read(staged/"e08_independent_feed_tap.py"),0o644),
                                  (publisher,candidate,old[1]),(marker,flag,0o600)):
                changed.append((path,new))
                atomic(path,new,mode)
                need(read(path)==new,"INSTALLED_CAPTURE_BYTES_MISMATCH")
            command(observer_command+["start"],cwd=repo,timeout=30,stream=True)
            deadline=time.monotonic()+120
            last=None;verified=0
            while time.monotonic()<deadline:
                protect()
                try:
                    s=healthy()
                    need(s["pid"]!=prior["pid"] and s["e08_independent_feed_error"] is None,"CAPTURE_OBSERVER_NOT_READY")
                    tap=s["e08_independent_feed_capture"]
                    status=json.loads(read(out/"capture-status.json"));sender=status["sender"]
                    need(service(unit)["ActiveState"]=="active" and status["capture_only"] is True
                         and status["execution_enabled"] is False and status["independent_strategy_enabled"] is False
                         and sender is not None and sender["pid"]==s["pid"] and sender["run_id"]==tap["run_id"]
                         and sender["connected"] is True and sender["send_failures"]==0 and status["invalid_frames"]==0,
                         "CAPTURE_HANDSHAKE_NOT_READY")
                    age=(datetime.now(timezone.utc)-datetime.fromisoformat(sender["received_at"])).total_seconds()
                    need(0<=age<=8,"CAPTURE_HANDSHAKE_STALE")
                    if sender["sequence"]!=last:
                        verified+=1;last=sender["sequence"]
                    if verified>=3:break
                except (RuntimeError,OSError,KeyError,TypeError,ValueError):
                    verified=0;last=None
                time.sleep(2)
            else:raise RuntimeError("CAPTURE_HANDSHAKE_TIMEOUT")
            print("CAPTURE_HANDSHAKE_PASS",flush=True)
            positions();controller("controller-after");journals();protect()
            s=healthy();status=json.loads(read(out/"capture-status.json"))
            need(s["e08_independent_feed_error"] is None and service(unit)["ActiveState"]=="active" and
                 status["sender"]["pid"]==s["pid"] and status["sender"]["connected"] is True and
                 status["sender"]["send_failures"]==0 and status["invalid_frames"]==0 and
                 0<=(datetime.now(timezone.utc)-datetime.fromisoformat(status["sender"]["received_at"])).total_seconds()<=8,
                 "FINAL_CAPTURE_HANDSHAKE_CHANGED")
            result=dict(phase="INDEPENDENT_E08_SPOT_CAPTURE_DEPLOYMENT_PASS",session=day.isoformat(),
                capture_unit=unit,capture_output=str(out),observer_pid=s["pid"],
                source_pid=int(source["MainPID"]),protected_services_unchanged=True,
                native_audit_prefix_preserved=True,sandbox_control_and_orders_unchanged=True,
                matched_e08_running=True,independent_strategy_enabled=False,live_spot_tape_verified=False,
                broker_execution_enabled=False,controller_mode="PAUSED")
            save(report/"TRANSACTION.json",result);print(json.dumps(result,indent=2),flush=True)
            return 0
        except BaseException as exc:
            print("CAPTURE_CUTOVER_FAILED:",str(exc),flush=True)
            try:
                if observer_stopped:
                    command(observer_command+["stop"],cwd=repo,timeout=30,stream=True)
                    need(observer().get("supervisor") is None,"OBSERVER_NOT_STOPPED_FOR_ROLLBACK")
                    for path,new in reversed(changed):
                        current=snapshot(path)
                        if path==publisher:
                            if current==old:continue
                            need(current is not None and current[0]==new,"PUBLISHER_ROLLBACK_TARGET_CHANGED")
                            atomic(path,old[0],old[1])
                        else:
                            if current is None:continue
                            need(current[0]==new,"CAPTURE_ROLLBACK_TARGET_CHANGED")
                            path.unlink()
                    command(observer_command+["start"],cwd=repo,timeout=30,stream=True)
                if start_attempted:
                    if unit_load_state()!="not-found":ctl("stop",unit)
                need(snapshot(publisher)==old and snapshot(marker) is None and snapshot(module) is None,
                     "CAPTURE_ROLLBACK_FILES_NOT_RESTORED")
                if observer_stopped:
                    deadline=time.monotonic()+120
                    while time.monotonic()<deadline:
                        try:
                            restored=healthy()
                            need(restored.get("e08_independent_feed_capture") is None,
                                 "ROLLBACK_CAPTURE_STILL_ACTIVE")
                            break
                        except (RuntimeError,OSError,KeyError,ValueError):
                            time.sleep(2)
                    else:raise RuntimeError("RESTORED_OBSERVER_HEALTH_TIMEOUT")
                protect();journals()
                save(report/"TRANSACTION.json",dict(phase="CAPTURE_PREVIOUS_BINDINGS_RESTORED",failure=str(exc),
                    observer_start_requested=observer_stopped,capture_only=True,broker_execution_enabled=False))
                print("CAPTURE_PREVIOUS_BINDINGS_RESTORED",flush=True)
            except BaseException as rollback:
                save(report/"TRANSACTION.json",dict(phase="CAPTURE_ROLLBACK_REQUIRES_REVIEW",failure=str(exc),
                    rollback_failure=str(rollback),broker_execution_enabled=False))
                print("CAPTURE_ROLLBACK_REQUIRES_REVIEW:",str(rollback),flush=True)
            return 1
    finally:
        os.close(lock);print("REPORT_DIRECTORY:",report,flush=True)


if __name__=="__main__":
    try:raise SystemExit(main())
    except (RuntimeError,OSError,KeyError,ValueError,subprocess.SubprocessError) as exc:
        print("CAPTURE_PREFLIGHT_BLOCKED:",str(exc),flush=True);raise SystemExit(1)
