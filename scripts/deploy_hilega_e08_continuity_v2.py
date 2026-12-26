"""Install qualified E08 continuity V2 for future sessions only.
No change to active or historical report files, no broker calls.
"""
import argparse
import ast
import hashlib
import json
import os
from pathlib import Path
import stat
import subprocess
import tempfile
import time
from datetime import datetime
from urllib.request import urlopen
from zoneinfo import ZoneInfo

IST=ZoneInfo("Asia/Kolkata")
MANAGER="hilega-e08-lifecycle-v1.service"
LIFE="scripts/hilega_e08_lifecycle_v1.py"
CAND="research/hilega-e08/continuity_v2/live_profile_validation.py"
UNIT="deploy/systemd/user/hilega-e08-lifecycle-v1.service"
BASE="286271b942da2227fb629d51a15ecc41f680554a2fa49e403db69f994b966593"
PINS={
    LIFE:"f8ecd2cbcea5f09682853e9b6b824a9b0d0408ec3de70b6e1c856eb281bc0f53",
    CAND:"5bdef6f2dd104a18502cd3ab57db0da0c63bc0f2452b7722c1a77729600c3d44",
    UNIT:"d854060bed0b8eb73fbd54ac66fd5486c6d1e30106ac1a1217251676afd3a620",
}
OLD_VALIDATOR="3dfc7558e8bdc276d641acdfb3811feee7dc4d29cef8b41d3a85dcad2a1dfa72"
QUALIFIED_TAPE="bbbe983a57e0c58fdc87b1c873a6d4638d25d07645315e3bde3654a487a4b55c"
QUALIFIED_LEDGER="85565b561007c2ecaaeecccba036c2e6998b3920e2fc111a1d3537cb7d6af2c2"
PROTECTED=("hilega-api.service","hilega-worker.service","hilega-policy-observer.service",
    "hilega-production-source-worker.service","hilega-upstox-sandbox.service",
    "hilega-e08-validation-monitor.service","hilega-vwap-collector.service",
    "nifty-three-strike-oi-worker.service")
def need(ok,why):
    if not ok:raise RuntimeError(why)
def regular(p):
    need(p.is_file() and not any(x.is_symlink() for x in (p,*p.parents)),"UNSAFE_FILE:"+str(p))
    return p
def sha(p):
    with regular(p).open("rb") as f:return hashlib.file_digest(f,"sha256").hexdigest()
def read(p):return json.loads(regular(p).read_bytes())
def ctl(*args):
    return subprocess.check_output(["systemctl","--user",*args],text=True,timeout=35).strip()
def pid(unit):return int(ctl("show",unit,"-p","MainPID","--value") or "0")
def protected():
    return {u:pid(u) for u in PROTECTED}
def atomic(p,raw,mode):
    need(not any(x.is_symlink() for x in (p,*p.parents)),"UNSAFE_TARGET:"+str(p))
    p.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=p.parent,delete=False) as f:
        tmp=Path(f.name)
        try:
            os.fchmod(f.fileno(),mode);f.write(raw);f.flush();os.fsync(f.fileno())
            os.replace(tmp,p)
        finally:tmp.unlink(missing_ok=True)
    fd=os.open(p.parent,os.O_RDONLY|os.O_DIRECTORY)
    try:os.fsync(fd)
    finally:os.close(fd)
def api(path):
    for i in range(6):
        try:
            with urlopen("http://127.0.0.1:8123"+path,timeout=5) as r:return json.load(r)
        except OSError:
            if i==5:raise
            time.sleep(2)
def await_manager(repo,before,started):
    path=repo/"data/runtime/hilega-e08-lifecycle-v1/STATUS.json"
    end=time.monotonic()+65
    while time.monotonic()<end:
        p=pid(MANAGER)
        if p and p!=before and ctl("is-active",MANAGER)=="active":
            try:
                s=read(path)
                at=datetime.fromisoformat(s["checked_at"])
                if (at>=started and s["session"]==started.date().isoformat()
                    and s["observation_only"] is True and s["broker_execution_enabled"] is False
                    and s["status"] in ("SESSION_CLOSED","NON_TRADING_DAY","WAITING_FOR_PREOPEN")):
                    return p,s
            except (OSError,ValueError,KeyError,TypeError):pass
        time.sleep(2)
    raise RuntimeError("LIFECYCLE_HEARTBEAT_NOT_VERIFIED")
def main():
    p=argparse.ArgumentParser(description=__doc__)
    m=p.add_mutually_exclusive_group(required=True)
    m.add_argument("--qualify",action="store_true");m.add_argument("--apply",action="store_true")
    args=p.parse_args()
    os.umask(0o077)
    home=Path.home();repo=Path.cwd().resolve();package=Path(__file__).resolve().parents[1]
    need(repo==home/"RB-ITOS-AI" and package!=repo and os.getuid()!=0,"WRONG_WORKSPACE")
    os.environ.update(XDG_RUNTIME_DIR=f"/run/user/{os.getuid()}",DBUS_SESSION_BUS_ADDRESS=f"unix:path=/run/user/{os.getuid()}/bus")
    for rel,h in PINS.items():need(sha(package/rel)==h,"PACKAGE_PIN_MISMATCH:"+rel)
    need(sha(repo/LIFE)==BASE,"LIVE_LIFECYCLE_BASELINE_MISMATCH")
    need(not (repo/CAND).exists() and not (repo/CAND).is_symlink(),"CANDIDATE_ALREADY_EXISTS")
    unit=Path(ctl("show",MANAGER,"-p","FragmentPath","--value"))
    need(unit==home/".config/systemd/user"/MANAGER and sha(unit)==PINS[UNIT],"ACTIVE_UNIT_PIN_MISMATCH")
    need(not ctl("show",MANAGER,"-p","DropInPaths","--value"),"ACTIVE_UNIT_DROPIN_REQUIRES_REVIEW")
    need(ctl("is-enabled",MANAGER)=="enabled" and ctl("is-active",MANAGER)=="active","MANAGER_NOT_BOOT_PERSISTENT")
    need(subprocess.check_output(["loginctl","show-user",str(os.getuid()),"-p","Linger","--value"],text=True).strip()=="yes","LINGER_NOT_ENABLED")
    initial_pid=pid(MANAGER);need(initial_pid>0,"MANAGER_PID_MISSING")
    before=protected();need(before["hilega-api.service"]>0,"API_SERVICE_NOT_RUNNING")
    health=api("/api/health");need(health["status"]=="ok" and health["execution"]=="not_enabled","API_NOT_OBSERVATION_ONLY")
    pointer=repo/"config/hilega-e08-combined-live-view.json";cfg=read(pointer)
    report=Path(cfg["report_directory"])
    need(cfg["session"]>="2026-12-23" and report.parent==home
         and report.name.startswith("e08-20-20-live-validation.")
         and cfg["profile"]=="20/20" and cfg["strategy_mode"]=="HILEGA_LIVE_SHADOW_ROUTE_EXITS_PLUS_E08_20_20","CURRENT_REPORT_NOT_REVIEWED")
    # Allow installation on later dates, but only outside a running or
    # preparing session. The actual manager state, not a fixed 15:40 gate,
    # governs eligibility.
    def idle():
        units=ctl("list-units","--type=service","--state=active,activating","--no-legend","--plain",
                  "hilega-e08-independent-feed-capture-*","hilega-e08-primary-live-shadow-*")
        need(not units,"E08_SESSION_WORKERS_STILL_ACTIVE")
        state=read(repo/"data/runtime/hilega-e08-lifecycle-v1/STATUS.json")
        now=datetime.now(IST)
        need(state["session"]==now.date().isoformat()
             and 0<=(now-datetime.fromisoformat(state["checked_at"])).total_seconds()<=45
             and state["observation_only"] is True and state["broker_execution_enabled"] is False
             and state["status"] in ("SESSION_CLOSED","NON_TRADING_DAY","WAITING_FOR_PREOPEN"),
             "LIFECYCLE_NOT_IDLE")
        # Do not cross the scheduler's premarket startup boundary mid-transaction.
        if state["status"]=="WAITING_FOR_PREOPEN":
            need(now.hour*60+now.minute<9*60,"PREOPEN_TRANSACTION_TOO_CLOSE")
    idle()
    def finalized(r,day):
        need(r.parent==home and r.name.startswith("e08-20-20-live-validation."),"UNSAFE_REPORT_PATH")
        status=read(r/"STATUS.json")
        need(status["session"]==day and status["status"]=="SESSION_REVIEW_COMPLETE"
             and status["observation_only"] is True and status["broker_execution_enabled"] is False
             and status["native_owner_mutation"] is False,"SESSION_NOT_FINALIZED")
        model=status["models"]["combined-20-20"]
        need(model["owner"]=="NONE","FINALIZED_MODEL_OWNER_NOT_FLAT")
        plan=read(r/"PLAN.json")
        need(plan["stage_hashes"]["live_profile_validation.py"]==OLD_VALIDATOR,"OLD_VALIDATOR_PIN_MISMATCH")
        for name,h in plan["stage_hashes"].items():
            need(Path(name).name==name and sha(r/name)==h,"OLD_STAGE_PIN_MISMATCH:"+name)
        return model
    qualified=home/"e08-20-20-live-validation.58g3qnkp"
    q=finalized(qualified,"2026-12-23")
    need(q["ledger_hash"]==QUALIFIED_LEDGER and q["ledger_sequence"]==12857
         and q["e08_exits"]==2 and q["closed_trades"]==5 and len(q["decision_candles"])==125,
         "QUALIFIED_MODEL_MISMATCH")
    need(sha(qualified/"capture/spot-tape.jsonl")==QUALIFIED_TAPE,"QUALIFIED_TAPE_MISMATCH")
    current=finalized(report,cfg["session"])
    current_tip=current["ledger_hash"]
    preserved=[pointer,unit]
    for r in {qualified,report}:
        preserved.extend(r/name for name in ("PLAN.json","STATUS.json","live_profile_validation.py",
                         "capture/spot-tape.jsonl","combined-20-20/e08-independent-review.sqlite3"))
        db=r/"combined-20-20/e08-independent-review.sqlite3"
        for suffix in ("-wal","-journal"):
            side=Path(str(db)+suffix)
            if side.exists():preserved.append(side)
    evidence={str(f):sha(f) for f in preserved}
    def unchanged():
        need(all(sha(Path(f))==h for f,h in evidence.items()),"PRESERVED_EVIDENCE_CHANGED")
        need(protected()==before,"PROTECTED_SERVICE_PID_CHANGED")
    def check_api():
        v=api("/api/live-shadow/hilega-rsi-two-route/e08/combined-live/status")
        need(v["session"]==cfg["session"] and v["status"]=="SESSION_REVIEW_COMPLETE"
             and v["observation_only"] is True and v["execution_enabled"] is False
             and v["selected"]["ledger_hash"]==current_tip,"ARCHIVED_API_PARITY_FAILED")
    check_api();unchanged()
    print("EXACT_RUNTIME_AND_FINALIZED_REPORT_PINS_PASS",flush=True)
    for rel in (LIFE,CAND):ast.parse((package/rel).read_text())
    print("QUALIFICATION_PASS — FUTURE_SESSION_STAGE_ONLY",flush=True)
    if args.qualify:return
    backup=Path(tempfile.mkdtemp(prefix="e08-continuity-v2-backup-"+datetime.now(IST).strftime("%Y%m%d-%H%M%S")+"-",dir=home))
    old=regular(repo/LIFE).read_bytes();oldmode=stat.S_IMODE((repo/LIFE).stat().st_mode)
    atomic(backup/"lifecycle-before.py",old,0o600)
    atomic(backup/"unit-before.service",regular(unit).read_bytes(),0o600)
    atomic(backup/"manifest.json",json.dumps(dict(old_sha=BASE,new_sha=PINS[LIFE],old_mode=oldmode,
                       evidence=evidence,protected=before,manager_pid=initial_pid),indent=2).encode(),0o600)
    print("BACKUP_DIRECTORY:",backup,flush=True)
    installed=False;changed=False;restart_attempted=False
    try:
        idle();unchanged();need(sha(repo/LIFE)==BASE and not (repo/CAND).exists(),"LIVE_FILES_CHANGED")
        installed=True;atomic(repo/CAND,(package/CAND).read_bytes(),0o600)
        changed=True;atomic(repo/LIFE,(package/LIFE).read_bytes(),oldmode)
        need(sha(repo/LIFE)==PINS[LIFE] and sha(repo/CAND)==PINS[CAND],"INSTALL_PIN_MISMATCH")
        started=datetime.now(IST);restart_attempted=True
        ctl("restart",MANAGER)
        newpid,s=await_manager(repo,initial_pid,started)
        unchanged();check_api()
        print("LIFECYCLE_HEARTBEAT_PASS",json.dumps(s),flush=True)
        print("PROTECTED_SERVICES_AND_ARCHIVED_SESSION_UNCHANGED",flush=True)
        print("DEPLOYMENT_PASS",json.dumps(dict(manager_pid_before=initial_pid,manager_pid_after=newpid,
                   next_session_validator_sha256=PINS[CAND],backup=str(backup),next_session_rollover_pending=True)),flush=True)
    except BaseException:
        print("ROLLBACK_ATTEMPT",flush=True)
        if changed:atomic(repo/LIFE,old,oldmode)
        if installed and (repo/CAND).exists():
            need(sha(repo/CAND)==PINS[CAND],"ROLLBACK_CANDIDATE_CHANGED")
            (repo/CAND).unlink()
        if restart_attempted:
            oldpid=pid(MANAGER);started=datetime.now(IST)
            ctl("reset-failed",MANAGER);ctl("restart",MANAGER)
            await_manager(repo,oldpid,started)
        need(sha(repo/LIFE)==BASE,"ROLLBACK_BASELINE_MISMATCH")
        unchanged();check_api()
        print("ROLLBACK_PASS",flush=True)
        raise
if __name__=="__main__":main()
