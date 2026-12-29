"""Deploy only the OI confirmation timing correction with explicit intraday opt-in; flat state required."""
import argparse, fcntl, hashlib, json, os, shutil, signal, subprocess, tempfile, time
from datetime import datetime, time as walltime
from pathlib import Path
from urllib.request import build_opener, ProxyHandler
from zoneinfo import ZoneInfo

IST=ZoneInfo("Asia/Kolkata")
UNIT="nifty-three-strike-oi-worker.service"
OLD={'backend/market_lab/nifty_oi_row_f_shadow_v1.py': '6dce677bc183dfc9b343f6e7e4250ac123bf085d0d4a218095217e278df3e4f8', 'backend/market_lab/nifty_three_strike_oi_worker_v1.py': 'aa0719c7db903a1c2f1a085947db59a7f769f2355f8895c71c2d1023ac0b857a'}
NEW={'backend/market_lab/nifty_oi_row_f_shadow_v1.py': '9e0e55b07ee954cee0e9fe3f41d406dfe582a8aa775c1a5b3dc60cf49934fc9a', 'backend/market_lab/nifty_three_strike_oi_worker_v1.py': '92d0ef96ace66c7f70f07641401573667b3dda075fd2dcca18ee8b5e15ec505e'}
PINS={'backend/market_lab/nifty_oi_quadrant_v1.py': '7e322f1b3c14d8bac0d61aa5f3a0ff93937b061d45429daef6422e6ca875932a', 'backend/market_lab/nifty_three_strike_oi_service_v1.py': '7477ebda2343cda61d333012599f45d7ae98b754cb32c2e69c7dfd856ac1e720', 'backend/market_lab/hilega_rsi_two_route_v1/__init__.py': 'fc05e49f9d887de5e4bdb3ae135aa48b339e299c9aba20540409576aa3ad650d'}
LEDGER=Path("data/live-observation/nifty-three-strike-oi")
REFS=[LEDGER/"backtest_trade_ledger_v2.json",LEDGER/"row_f_qualified_v1.json"]
TESTS=["test_nifty_oi_candle_retry_v1.py","test_nifty_row_f_v1.py","test_nifty_row_f_be30_v1.py","test_nifty_three_strike_oi_v1.py","test_nifty_three_strike_oi_commentary_v1.py","test_nifty_oi_window_polling_v1.py"]

def need(ok,msg):
    if not ok: raise RuntimeError(msg)

def sha(path):
    need(path.is_file() and not path.is_symlink(),"NOT_REGULAR_FILE:"+str(path))
    return hashlib.sha256(path.read_bytes()).hexdigest()

def clock(): return datetime.now(IST)

def intraday(now):
    return now.weekday()<5 and walltime(9,0)<=now.time()<walltime(15,35)

def require_window(now,allow_intraday=False):
    need(allow_intraday or not intraday(now),"MARKET_HOURS_DEPLOYMENT_BLOCKED")

def require_flat(s,day):
    need(s.get("session")==day and s.get("model")=="NIFTY_ROW_F_FORWARD_SHADOW_V1"
         and s.get("observation_only") is True and s.get("broker_execution_enabled") is False,
         "SHADOW_STATE_SAFETY_NOT_PROVEN")
    positions=s.get("positions")
    need(isinstance(positions,dict) and set(positions)=={"E","F"},"BASELINE_STATE_INVALID")
    overlay=s.get("row_f_be30_shadow")
    need(isinstance(overlay,dict) and "position" in overlay and
         overlay.get("observation_only") is True and overlay.get("broker_execution_enabled") is False,
         "BE30_STATE_SAFETY_NOT_PROVEN")
    need(all(p is None for p in [positions["E"],positions["F"],overlay["position"]]),
         "ACTIVE_SHADOW_POSITION_ABORT")

def flat(repo,now):
    path=repo/LEDGER/f"row_f_shadow_{now.date().isoformat()}.json"
    if path.exists():
        sha(path);require_flat(json.loads(path.read_text()),now.date().isoformat())
        return path
    candidates=sorted((repo/LEDGER).glob("row_f_shadow_????-??-??.json"))
    need(bool(candidates) and not intraday(now),"SHADOW_STATE_MISSING")
    path=candidates[-1];sha(path)
    day=path.stem.removeprefix("row_f_shadow_")
    need(day<=now.date().isoformat(),"FUTURE_SHADOW_STATE")
    require_flat(json.loads(path.read_text()),day)
    return path

def ctl(*args):
    return subprocess.check_output(["systemctl","--user",*args],text=True,timeout=90).strip()

def identity(unit):
    d=dict(line.split("=",1) for line in ctl("show",unit,"-p","MainPID,ActiveState,InvocationID,NRestarts").splitlines())
    need(d.get("ActiveState")=="active" and int(d.get("MainPID","0"))>0,"UNIT_NOT_ACTIVE:"+unit)
    return d

def protected():
    names={l.split()[0] for l in ctl("list-units","--type=service","--state=running","--no-legend","--plain").splitlines() if l.split()}
    names|={"hilega-api.service","hilega-e08-lifecycle-v1.service","hilega-e08-validation-monitor.service"}
    return {u:identity(u) for u in sorted(names) if u!=UNIT and u.startswith(("hilega-","nifty-"))}

def get(route):
    with build_opener(ProxyHandler({})).open("http://127.0.0.1:8123"+route,timeout=15) as r:
        need(r.status==200,"HTTP_NOT_200:"+route)
        return json.load(r)

def safety(repo):
    h=get("/api/health")
    need(h.get("status")=="ok" and h.get("execution")=="not_enabled","API_EXECUTION_SAFETY")
    c=json.loads((repo/"data/live-observation/hilega-strike-observation-v1/collector-status.json").read_text())
    need(c.get("observation_only") is True and c.get("execution_enabled") is False,"COLLECTOR_EXECUTION_SAFETY")
    for route in ("/api/nifty-three-strike-oi/trades","/api/live-shadow/hilega-rsi-two-route/trades"):
        d=get(route)
        need(d.get("observation_only") is True and d.get("execution_enabled") is False
             and d.get("broker_execution_enabled") is not True,"MONITOR_EXECUTION_SAFETY")
    print("OBSERVATION_SAFETY_PASS",flush=True)

def pins(repo,pkg,expected):
    for rel,h in expected.items():
        need(sha(repo/rel)==h,"LIVE_SOURCE_MISMATCH:"+rel)
        need(sha(pkg/rel)==NEW[rel],"CANDIDATE_SOURCE_MISMATCH:"+rel)
    for p,h in PINS.items(): need(sha(repo/p)==h,"PROTECTED_SOURCE_MISMATCH:"+p)

def atomic_copy(src,dst):
    fd,tmp=tempfile.mkstemp(prefix="."+dst.name+".",dir=dst.parent);os.close(fd)
    try:
        shutil.copy2(src,tmp)
        with open(tmp,"rb") as f:os.fsync(f.fileno())
        os.replace(tmp,dst)
    finally:Path(tmp).unlink(missing_ok=True)

def tests(repo,pkg):
    with tempfile.TemporaryDirectory(prefix="oi-retry-test-home.") as home:
        env=dict(os.environ,HOME=home,PYTHONPATH="",PYTHONDONTWRITEBYTECODE="1")
        for name in list(env):
            if "UPSTOX" in name or name in ("DBUS_SESSION_BUS_ADDRESS","XDG_RUNTIME_DIR","DATABASE_URL"):
                env.pop(name,None)
        code="import sys,pytest;sys.path[:0]=sys.argv[1:3];raise SystemExit(pytest.main(sys.argv[3:]))"
        subprocess.run([str(repo/".venv/bin/python"),"-I","-B","-c",code,
            str(pkg/"backend"),str(pkg/"tests"),"-q","-p","no:cacheprovider",
            *(str(pkg/"tests"/n) for n in TESTS)],cwd=pkg,env=env,check=True)

def install(repo,pkg,apply,allow_intraday=False):
    if apply:require_window(clock(),allow_intraday)
    pins(repo,pkg,OLD)
    need(Path(ctl("show",UNIT,"-p","WorkingDirectory","--value")).resolve()==repo,"WORKER_REPO_MISMATCH")
    before=identity(UNIT);guard=protected();safety(repo)
    if apply:flat(repo,clock())
    refs={str(p):sha(repo/p) for p in REFS}
    print("SOURCE_PINS_PASS",flush=True)
    # The deployed lifecycle version may differ from this historical package;
    # snapshot current protected files without replacing them.
    preserved_paths=["scripts/hilega_e08_lifecycle_v1.py","frontend/src/hilegaNativeCandleAudit.tsx",
                     "frontend/src/hilegaMilegaShadow.tsx","frontend/src/NiftyThreeStrikeOi.tsx"]
    preserved={r:sha(repo/r) for r in preserved_paths}
    tests(repo,pkg)
    pins(repo,pkg,OLD)
    need({r:sha(repo/r) for r in preserved_paths}==preserved,"PROTECTED_FILES_CHANGED")
    if not apply:
        print("READ_ONLY_QUALIFICATION_PASS",flush=True)
        return
    require_window(clock(),allow_intraday);flat(repo,clock())
    need(identity(UNIT)==before and protected()==guard,"SERVICE_CHANGED_DURING_QUALIFICATION")
    backup=Path(tempfile.mkdtemp(prefix="nifty-oi-confirmation-window-backup-"+clock().strftime("%Y%m%d-%H%M%S")+"-",dir=Path.home()))
    for rel,h in OLD.items():
        source=backup/Path(rel).name
        shutil.copy2(repo/rel,source);need(sha(source)==h,"BACKUP_HASH_MISMATCH:"+rel)
    print("BACKUP_DIRECTORY:",backup,flush=True)
    mutation=False;changed=False
    try:
        mutation=True;ctl("stop",UNIT)
        # Close the check/stop race. An entry between checks aborts before code changes.
        p=flat(repo,clock())
        if p is not None:
            shutil.copy2(p,backup/p.name)
            need(sha(backup/p.name)==sha(p),"SHADOW_BACKUP_MISMATCH")
        require_window(clock(),allow_intraday);pins(repo,pkg,OLD)
        need(protected()==guard,"PROTECTED_SERVICES_CHANGED")
        changed=True
        for rel in NEW:atomic_copy(pkg/rel,repo/rel)
        pins(repo,pkg,NEW)
        ctl("start",UNIT)
        after=identity(UNIT)
        need(after["InvocationID"]!=before["InvocationID"],"RESTART_NOT_CONFIRMED")
        time.sleep(12)
        need(identity(UNIT)==after,"WORKER_UNSTABLE")
        safety(repo);pins(repo,pkg,NEW)
        need(protected()==guard,"PROTECTED_SERVICES_CHANGED")
        need({str(p):sha(repo/p) for p in REFS}==refs,"REFERENCE_LEDGER_CHANGED")
        need({r:sha(repo/r) for r in preserved_paths}==preserved,"PROTECTED_FILES_CHANGED")
        receipt=dict(status="DEPLOYMENT_PASS",backup=str(backup),restarted_only=UNIT,
            before=before,after=after,protected_services_unchanged=True,
            reference_ledgers_unchanged=True,broker_execution_enabled=False,
            intraday_override=allow_intraday,historical_replay_rerun=False,next_boundary_validation_pending=True,
            confirmation_window_seconds=60,pending_poll_seconds=2,normal_poll_seconds=10,
            decision_timing_telemetry=True,file_sha256=NEW)
        (backup/"receipt.json").write_text(json.dumps(receipt,indent=2))
        print("DEPLOYMENT_PASS",json.dumps(receipt),flush=True)
    except BaseException:
        if mutation:
            if changed:
                ctl("stop",UNIT)
                for rel,h in OLD.items():
                    source=backup/Path(rel).name
                    need(sha(source)==h,"BACKUP_CORRUPTED:"+rel)
                    atomic_copy(source,repo/rel)
            ctl("start",UNIT);identity(UNIT)
            need(all(sha(repo/r)==h for r,h in OLD.items()),"ROLLBACK_CODE_MISMATCH")
            print("ROLLBACK_PASS",str(backup),"NO_TRADE_HISTORY_REWIND",flush=True)
        raise

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--repo",required=True,type=Path);p.add_argument("--package",required=True,type=Path)
    g=p.add_mutually_exclusive_group(required=True)
    g.add_argument("--apply",action="store_true");g.add_argument("--check",action="store_true")
    p.add_argument("--allow-intraday",action="store_true",help="Explicitly authorize an intraday restart of the observation-only OI worker")
    a=p.parse_args();os.umask(0o077)
    if a.allow_intraday and not a.apply:p.error("--allow-intraday requires --apply")
    def interrupt(*_):raise KeyboardInterrupt("interrupted")
    signal.signal(signal.SIGTERM,interrupt)
    with (Path.home()/".nifty-row-f-deploy.lock").open("a") as f:
        fcntl.flock(f,fcntl.LOCK_EX|fcntl.LOCK_NB)
        install(a.repo.resolve(),a.package.resolve(),a.apply,a.allow_intraday)
if __name__=="__main__":main()
