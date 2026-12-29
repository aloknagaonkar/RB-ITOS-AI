"""Controlled same-day observation-only E08 initialization. No protected service restart."""
import argparse
import fcntl
import hashlib
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import time
from datetime import timedelta
from urllib.parse import urlencode

WORKER_SHA = "4b555ed4d2c44920666ba15e67152673d5a4989e6e9dbd56ba1f39a865ad0a16"
TEST_SHA = "e973f51c5314e9d42de3c1d35df9650422615bffb1c50dcdfc5dd9f68319590c"
LIFECYCLE_SHA = "a02e65d2bcaea8511403de7672046817c9fef31c5d28407d9b4228b5cdf137ee"

def need(ok, reason):
    if not ok: raise RuntimeError(reason)

def digest(p): return hashlib.sha256(p.read_bytes()).hexdigest()

def wait_for(fn, seconds, reason):
    deadline=time.monotonic()+seconds
    while time.monotonic()<deadline:
        result=fn()
        if result: return result
        time.sleep(1)
    raise RuntimeError(reason)

def fresh_capture(s, now, day):
    from datetime import datetime
    c=s.get("continuity",{})
    faults=("stale_spots","sequence_gaps","epoch_changes","disconnected_frames","queue_drops",
            "send_failures","out_of_order","clock_errors","invalid_counter_rows","run_changes","source_skips")
    # The pinned continuity V2 model explicitly coalesces price changes sharing
    # the same exchange timestamp. Preserve the raw counters and never claim
    # strict full-session continuity. Only that exact raw duplicate class is
    # admissible here; all other continuity faults still fail closed.
    counts=[c.get(k) for k in ("conflicting_duplicates","duplicates","spots","unique_spots")]
    if not all(type(v) is int and v>=0 for v in counts):return False
    conflicts,duplicates,spots,unique=counts
    if not conflicts<=duplicates<=spots or unique+duplicates>spots:return False
    if not (s.get("session")==day and s.get("status")=="CAPTURING" and s.get("capture_only") is True
            and s.get("observation_only") is True and s.get("execution_enabled") is False
            and s.get("broker_orders_sent") is False and s.get("invalid_frames")==0
            and (s.get("sender") or {}).get("connected") is True and c.get("unique_spots",0)>=3
            and c.get("max_spot_gap_seconds",99)<=5 and not any(c.get(k,0) for k in faults)): return False
    try:
        return 0<=(now-datetime.fromisoformat(c["last_spot_at"])).total_seconds()<=5
    except (ValueError,TypeError,KeyError):return False

def recover(repo, package):
    os.chdir(repo)
    sys.path[:0]=[str(repo/"scripts"),str(repo/"backend")]
    import hilega_e08_lifecycle_v1 as life
    from datetime import datetime
    need(digest(repo/"scripts/hilega_e08_lifecycle_v1.py")==LIFECYCLE_SHA,"LIFECYCLE_SOURCE_PIN")
    worker=package/"scripts/hilega_e08_forward_worker_v1.py"
    test=package/"tests/test_hilega_e08_forward_worker_v1.py"
    need(digest(worker)==WORKER_SHA and digest(test)==TEST_SHA,"FORWARD_PACKAGE_PINS")
    subprocess.run([str(repo/".venv/bin/python"),"-I","-B",str(test)],check=True)
    system=life.System(repo)
    manager=life.Lifecycle(repo,Path.home(),system)
    at=life.local_now();day=at.date().isoformat()
    need(manager.trading_day(at.date()) and life.OPEN<=at.time()<life.CLOSE
         and at<datetime.combine(at.date(),life.CLOSE,life.IST)-timedelta(minutes=5),"CURRENT_MARKET_SESSION_REQUIRED")
    manager.safety()
    need(not system.current_units(),"E08_UNITS_ALREADY_PRESENT")
    need(not system.capture_socket().exists() and not system.capture_socket().is_symlink(),"CAPTURE_SOCKET_PRESENT")
    previous=life.read(manager.pointer)
    need(previous["session"]<day,"CURRENT_SESSION_POINTER_ALREADY_PRESENT")
    attempt_path=manager.attempt_path(day)
    need(not attempt_path.exists(),"CURRENT_SESSION_ATTEMPT_REQUIRES_REVIEW")
    marker=manager.marker
    old=life.regular(marker) if marker.exists() else None
    new=(life.MARKER+day+"\n").encode()
    need(old is None or (old.startswith(life.MARKER.encode()) and old.decode().splitlines()[-1]<day),"CURRENT_OR_UNKNOWN_MARKER_PRESENT")
    source=manager.source_report(previous)
    plan=life.read(source/"PLAN.json")
    pins=plan["stage_hashes"]
    required={"primary_stage_loader.py","run_primary_live_shadow.py","live_profile_validation.py",
              "e08_independent_feed_tap.py","hilega_e08_independent_combined_v1.py","hilega_combined_policy_v1.py"}
    need(required<=set(pins) and "warmup.json" not in pins,"ARCHIVE_PINS_REQUIRED")
    need(pins["live_profile_validation.py"] in (life.CONTINUITY_V1_SHA,life.CONTINUITY_V2_SHA)
         and pins["hilega_combined_policy_v1.py"] in (life.V14_POLICY_SHA,life.V15_POLICY_SHA),"ARCHIVE_PROFILE_UNKNOWN")
    for name,h in pins.items():
        need(Path(name).name==name and life.sha(life.regular(source/name))==h,"ARCHIVE_PIN:"+name)
    continuity=life.regular(repo/life.CONTINUITY_V2_PATH)
    policy=life.regular(repo/life.V15_POLICY_PATH)
    need(life.sha(continuity)==life.CONTINUITY_V2_SHA and life.sha(policy)==life.V15_POLICY_SHA
         and life.sha(life.regular(repo/life.V15_ENGINE_INIT))==life.V15_ENGINE_INIT_SHA,"CURRENT_ENGINE_PINS")
    seed,coverage=manager.seed(at.date())
    need(len(seed)==2500,"WARMUP_COVERAGE")
    system.token_ready()
    print("SAFETY_WARMUP_AUTHORIZATION_PASS",flush=True)
    report=Path(tempfile.mkdtemp(prefix="e08-20-20-live-validation.",dir=Path.home()))
    token=report.name.rsplit(".",1)[-1]
    capture=report/"capture";life.private_dir(capture)
    for name in pins:(report/name).write_bytes(life.regular(source/name))
    (report/"live_profile_validation.py").write_bytes(continuity)
    (report/"hilega_combined_policy_v1.py").write_bytes(policy)
    (report/worker.name).write_bytes(worker.read_bytes())
    raw=json.dumps(seed,allow_nan=False).encode();(report/"warmup.json").write_bytes(raw)
    plan.update(session=day,repo=str(repo),capture=str(capture),seed_hash=life.sha(raw),
        allow_previous_after_close=False,forward_only=True,
        stage_hashes={**pins,"live_profile_validation.py":life.CONTINUITY_V2_SHA,
                      "hilega_combined_policy_v1.py":life.V15_POLICY_SHA,worker.name:WORKER_SHA})
    life.atomic(report/"PLAN.json",plan)
    life.atomic(report/"WARMUP_COVERAGE.json",coverage)
    life.atomic(report/"PREVIOUS_POINTER.json",previous)
    if old is not None:life.atomic(report/"PREVIOUS_CAPTURE_MARKER",old)
    attempt=dict(session=day,report=str(report),
                 capture_unit=life.CAP_PREFIX+day.replace("-","")+"-"+token+".service",
                 validator_unit=life.VAL_PREFIX+day.replace("-","")+"-"+token+".service",
                 phase="FORWARD_STAGED",source_pointer=previous)
    cap,val=attempt["capture_unit"],attempt["validator_unit"]
    cap_started=val_started=published=False
    try:
        print("RECOVERY_REPORT",report,flush=True)
        system.start(cap,report/"e08_independent_feed_tap.py","--capture","--session",day,"--repo",repo,"--output",capture)
        cap_started=True
        wait_for(lambda:system.capture_socket().exists(),15,"CAPTURE_SOCKET_TIMEOUT")
        life.atomic(marker,new)
        def capture_ready():
            path=capture/"capture-status.json"
            return path.exists() and fresh_capture(life.read(path),life.local_now(),day)
        wait_for(capture_ready,45,"FRESH_CAPTURE_QUALIFICATION_TIMEOUT")
        print("FRESH_INDEPENDENT_CAPTURE_PASS",flush=True)
        system.start(val,report/worker.name,"--plan",report/"PLAN.json")
        val_started=True
        def prepared():
            path=report/"STATUS.json"
            if not path.exists():return False
            s=life.read(path)
            if s.get("status")=="VALIDATION_STOPPED_FAIL_CLOSED":raise RuntimeError("FORWARD_VALIDATOR_STOPPED")
            if s.get("session")!=day or s.get("status")!="VALIDATING_ACTIVE_MODEL_EXITS":return False
            m=s.get("models",{}).get("combined-20-20",{})
            candles=m.get("decision_candles") or []
            if not candles or not s.get("spot_ready"):return False
            now=life.local_now()
            expected=now-timedelta(seconds=90)
            expected=expected.replace(minute=expected.minute//3*3,second=0,microsecond=0)
            last=datetime.fromisoformat(candles[-1]["checkpoint"])
            gate=m.get("forward_recovery",{})
            need(m.get("owner")=="NONE" and m.get("active_trade") is None and m.get("trades")==[]
                 and m.get("unpriced_exits")==[] and gate.get("entries_enabled_after") is None,
                 "PREFIX_CREATED_TRADE")
            need(gate.get("recovery_boundaries",0)>=len(candles),"PREFIX_RECOVERY_COUNT")
            return s if last>=expected else False
        status=wait_for(prepared,150,"CURRENT_PREFIX_CATCHUP_TIMEOUT")
        selected=status["models"]["combined-20-20"]
        print("RECOVERED_PREFIX_PASS",len(selected["decision_candles"]),selected["decision_candles"][-1]["checkpoint"],flush=True)
        # Publish only once the separate validator is caught up, flat and active.
        manager.safety()
        need(system.current_units()=={cap,val},"UNEXPECTED_E08_UNIT_SET")
        manager.publish(attempt,previous)
        published=True
        query=urlencode(dict(session=day,checkpoint=selected["decision_candles"][-1]["checkpoint"]))
        def audit_ready():
            try:
                a=system.api(life.ROOT_API+"/combined-live/candle-audit?"+query)
            except Exception:return False
            return a if a.get("status")=="CANDLE_AUDIT_AVAILABLE" and a.get("chain_verified") is True and a.get("boundary_inputs",{}).get("recovered") is True else False
        wait_for(audit_ready,30,"RECOVERED_DETAILED_AUDIT_UNVERIFIED")
        print("COMBINED_DETAILED_CANDLE_AUDIT_PASS",flush=True)
        # No historical entry is possible before this publication marker.
        life.atomic(report/"FORWARD_APPROVAL.json",dict(session=day,observation_only=True,published_at=life.local_now().isoformat()))
        print("FORWARD_RECOVERY_DEPLOYMENT_PASS",json.dumps(dict(report=str(report),capture=cap,validator=val,
             full_session_verified=False,entry_admission="FUTURE_FRESH_BOUNDARY_AFTER_NATIVE_FLAT",
             broker_execution_enabled=False,protected_services_restarted=False)),flush=True)
    except BaseException:
        # Roll back only our pointer/marker and stop only units launched here.
        if published:
            current=life.read(manager.pointer)
            if current.get("report_directory")==str(report):life.atomic(manager.pointer,previous)
        for unit,started in ((val,val_started),(cap,cap_started)):
            if started:
                try:system.systemctl("stop",unit)
                except Exception:print("STOP_REQUIRES_REVIEW",unit,flush=True)
        if marker.exists() and marker.read_bytes()==new:
            if old is None:marker.unlink()
            else:life.atomic(marker,old)
        if attempt_path.exists() and life.read(attempt_path).get("report")==str(report):
            life.atomic(report/"FAILED_ATTEMPT.json",life.read(attempt_path))
            attempt_path.unlink()
        print("FORWARD_RECOVERY_FAILED_REPORT_RETAINED",report,flush=True)
        raise

def main():
    p=argparse.ArgumentParser()
    p.add_argument("--repo",type=Path,required=True);p.add_argument("--package",type=Path,required=True)
    p.add_argument("--apply",action="store_true",required=True)
    a=p.parse_args();os.umask(0o077)
    signal.signal(signal.SIGTERM,lambda *_: (_ for _ in ()).throw(KeyboardInterrupt()))
    with (Path.home()/".nifty-row-f-deploy.lock").open("a") as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        recover(a.repo.resolve(),a.package.resolve())

if __name__=="__main__":main()
