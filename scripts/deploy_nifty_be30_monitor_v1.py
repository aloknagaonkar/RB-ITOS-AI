"""Guarded display-only rollout: one API restart, no strategy or ledger changes."""
import argparse
import fcntl
import hashlib
import json
import os
from pathlib import Path
import shutil
import signal
import subprocess
import tempfile
import time
from datetime import datetime, time as walltime
from zoneinfo import ZoneInfo
from urllib.request import build_opener, ProxyHandler
from urllib.error import HTTPError, URLError

API="hilega-api.service"
PINS={
    "backend/market_lab/trade_monitor_v1.py":"21318e97410549d9c756970fc7571b590c13184132369e7d3bfc19a0cedd8802",
    "frontend/src/UnifiedTradeMonitor.tsx":"97483dc7c52f7bbd5b6646093870d0376d24828946ef104beda0a2a1cc7896f1",
    "frontend/src/unifiedTradeMonitor.css":"ddcd94b5272ce6e09e4e2db2e4432c5e95f95d246a492b0a9c9347b934bf8f95",
}
CANDIDATE={
    "backend/market_lab/trade_monitor_v1.py":"ebaa186cc6ed838b336d98e9d8ff81570e27c06a5226024dcfd496d3e3414b64",
    "frontend/src/UnifiedTradeMonitor.tsx":"820262dc7bcaa521443bed1edab45d373e9fbd343c696b0a33833d685b8aedb4",
    "frontend/src/unifiedTradeMonitor.css":"45682205965d0140955ba297bb875963623b33d0ece4e7292c1bc743858ac2b2",
}
PROTECTED_PINS={
    "backend/market_lab/nifty_three_strike_oi_service_v1.py":"7477ebda2343cda61d333012599f45d7ae98b754cb32c2e69c7dfd856ac1e720",
    "backend/market_lab/nifty_oi_row_f_shadow_v1.py":"c173eeea7a3238811f5020fbcdb6950218dae915f1427d6b32a84c787ecbc8f1",
    "backend/market_lab/nifty_three_strike_oi_api_v1.py":"e8c02e9f126aac0d4588f4f7ecd3490b75dd3412d7efccaa98ded437ababaaec",
    "backend/market_lab/nifty_oi_quadrant_v1.py":"7e322f1b3c14d8bac0d61aa5f3a0ff93937b061d45429daef6422e6ca875932a",
    "backend/market_lab/nifty_three_strike_oi_worker_v1.py":"aa0719c7db903a1c2f1a085947db59a7f769f2355f8895c71c2d1023ac0b857a",
    "backend/market_lab/hilega_rsi_two_route_v1/__init__.py":"fc05e49f9d887de5e4bdb3ae135aa48b339e299c9aba20540409576aa3ad650d",
    "frontend/src/NiftyThreeStrikeOi.tsx":"daceff5374d00f6b38802fd9ab8d21bd60c4fe00e76da84f4280c80a4e88a8c1",
    "frontend/src/hilegaMilegaShadow.tsx":"79d48093d14f037ab23e42304964765c69020992ee82c5d1c2607e2684011c1a",
}
ROUTES=("/api/health","/","/api/config-schema","/api/state?history_limit=1",
    "/api/live-shadow/hilega-pcr/context?horizon=300",
    "/api/live-shadow/hilega-directional/status?fast=true",
    "/api/live-shadow/hilega-rsi-two-route/e08/combined-live/status",
    "/api/nifty-three-strike-oi/data","/api/nifty-three-strike-oi/backtest-ledger","/nifty-three-strike-oi")
MONITORS=("/api/nifty-three-strike-oi/trades","/api/live-shadow/hilega-rsi-two-route/trades")
IST=ZoneInfo("Asia/Kolkata")
TESTS=("test_trade_monitor_v1.py","test_be30_trade_monitor_v1.py","test_be30_monitor_deploy_v1.py")
def need(v,msg):
    if not v:raise RuntimeError(msg)
def sha(p):
    need(p.is_file() and not p.is_symlink(),"NOT_REGULAR:"+str(p))
    return hashlib.sha256(p.read_bytes()).hexdigest()
def ctl(*args):
    return subprocess.check_output(["systemctl","--user",*args],text=True,timeout=90).strip()
def identity(u):
    result=dict(l.split("=",1) for l in ctl("show",u,"-p","ActiveState,MainPID,InvocationID,NRestarts").splitlines())
    need(result["ActiveState"]=="active" and int(result["MainPID"])>0,"UNIT_NOT_ACTIVE:"+u)
    return result
def protected():
    names={l.split()[0] for l in ctl("list-units","--type=service","--state=running","--no-legend","--plain").splitlines() if l.strip()}
    names.update(("hilega-e08-lifecycle-v1.service","hilega-e08-validation-monitor.service","nifty-three-strike-oi-worker.service"))
    return {u:identity(u) for u in sorted(names) if u!=API and u.startswith(("hilega-","nifty-"))}
def get(path):
    opener=build_opener(ProxyHandler({}))
    for delay in (0,2,4,8,8,8,8,8,8):
        if delay:time.sleep(delay)
        try:
            with opener.open("http://127.0.0.1:8123"+path,timeout=15) as r:
                need(r.status==200,"HTTP_NOT_200:"+path)
                print("ROUTE_HTTP_200",path,flush=True)
                return r.read()
        except HTTPError as e:
            if e.code not in (502,503,504):raise
        except (URLError,TimeoutError,ConnectionError):pass
        print("ROUTE_RETRY",path,flush=True)
    raise RuntimeError("API_ROUTE_NOT_READY:"+path)
def smoke(repo,new=False):
    for path in ROUTES:
        raw=get(path)
        if path=="/api/health":need(json.loads(raw)=={"status":"ok","execution":"not_enabled"},"EXECUTION_GUARD")
        if path=="/nifty-three-strike-oi":need(raw==(repo/"frontend/dist/index.html").read_bytes(),"SERVED_INDEX_MISMATCH")
        if path.endswith("/backtest-ledger"):
            trades=json.loads(raw)["trades_by_variant"]
            for v,n,p in (("finalized_row_e",80,27407.25),("row_f_oi_decreasing",72,31596.5)):
                need(len(trades[v])==n and abs(sum(t["itm_pnl"] for t in trades[v])-p)<.01,"REFERENCE_PARITY:"+v)
    for path in MONITORS:
        d=json.loads(get(path))
        need(d.get("observation_only") is True and d.get("execution_enabled") is False,"MONITOR_SAFETY")
        if new:
            need("Row F BE30" in d["daily_summary"]["by_strategy"] and "row_f_be30" in d["sources"],"BE30_MONITOR_NOT_MOUNTED")
            need(d["sources"]["row_f_be30"]!="SOURCE_UNAVAILABLE","BE30_SOURCE_INVALID")
def atomic(src,dst):
    dst.parent.mkdir(parents=True,exist_ok=True)
    fd,tmp=tempfile.mkstemp(prefix="."+dst.name+".",dir=dst.parent);os.close(fd)
    try:
        shutil.copy2(src,tmp)
        with open(tmp,"rb") as f:os.fsync(f.fileno())
        os.replace(tmp,dst)
    finally:Path(tmp).unlink(missing_ok=True)
def pins(repo,pkg,applied=False):
    for rel,before in PINS.items():
        need(sha(repo/rel)==(CANDIDATE[rel] if applied else before),"LIVE_SOURCE_HASH_MISMATCH:"+rel)
        need(sha(pkg/rel)==CANDIDATE[rel],"CANDIDATE_HASH_MISMATCH:"+rel)
    for rel,h in PROTECTED_PINS.items():
        need(sha(repo/rel)==h,"PROTECTED_HASH_MISMATCH:"+rel)
def closed_hours():
    now=datetime.now(IST)
    need(now.weekday()>=5 or now.time()<walltime(9,0) or now.time()>=walltime(15,35),"DEPLOY_OUTSIDE_09_00_TO_15_35_IST_WEEKDAYS")
def preserved(repo):
    base=repo/"data/live-observation/nifty-three-strike-oi"
    ps=list(base.glob("row_f_shadow_*.json"))+[base/"row_f_qualified_v1.json",base/"backtest_trade_ledger_v2.json"]
    ps+=list((repo/"backend/market_lab/hilega_rsi_two_route_v1").rglob("*.py"))
    ps+=list((repo/"backend/market_lab").glob("hilega_e08*.py"))
    ps+=list((repo/"frontend/src").rglob("*"))
    return {str(p.relative_to(repo)):sha(p) for p in sorted(ps) if p.is_file() and str(p.relative_to(repo)) not in PINS}
def stage_build(repo,pkg,stage):
    front=stage/"frontend"
    shutil.copytree(repo/"frontend",front,ignore=shutil.ignore_patterns("node_modules","dist",".git","*.tsbuildinfo"))
    for rel in PINS:
        dst=stage/rel;dst.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(pkg/rel,dst)
    rel="backend/market_lab/nifty_three_strike_oi_api_v1.py"
    shutil.copy2(repo/rel,stage/rel)
    for n in TESTS:
        dst=stage/"tests"/n;dst.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(pkg/"tests"/n,dst)
    (stage/"scripts").mkdir()
    shutil.copy2(pkg/"scripts/deploy_nifty_be30_monitor_v1.py",stage/"scripts")
    subprocess.run([str(repo/".venv/bin/python"),"-I","-B","-m","pytest","-q","-p","no:cacheprovider",*[str(stage/"tests"/n) for n in TESTS]],cwd=stage,check=True)
    subprocess.run(["npm","ci","--no-audit","--no-fund"],cwd=front,check=True)
    subprocess.run(["npm","run","build"],cwd=front,check=True)
    need((front/"dist/index.html").is_file(),"BUILD_INDEX_MISSING")
    print("STAGED_FRONTEND_BUILD_AND_TESTS_PASS",flush=True)
    return front/"dist"
def apply_files(repo,pkg,dist,backup,before,api_before,unchanged):
    live_dist=repo/"frontend/dist"
    assets=[x for x in dist.rglob("*") if x.is_file() and x!=dist/"index.html"]
    for x in assets:
        dst=live_dist/x.relative_to(dist)
        if dst.exists():need(sha(dst)==sha(x),"ASSET_COLLISION:"+str(dst))
    mutated=False
    try:
        for x in assets:
            dst=live_dist/x.relative_to(dist)
            if not dst.exists():atomic(x,dst)
        mutated=True
        for rel in PINS:atomic(pkg/rel,repo/rel)
        ctl("restart",API)
        # Gate the new browser bundle on the updated API.
        for path in MONITORS:
            d=json.loads(get(path))
            need(d.get("observation_only") is True and d.get("execution_enabled") is False and "Row F BE30" in d["daily_summary"]["by_strategy"],"MONITOR_SAFETY")
        atomic(dist/"index.html",live_dist/"index.html")
        smoke(repo,True)
        after=identity(API)
        need(after["InvocationID"]!=api_before["InvocationID"],"API_RESTART_NOT_CONFIRMED")
        time.sleep(10)
        need(identity(API)==after,"API_UNSTABLE")
        need(protected()==before and preserved(repo)==unchanged,"PROTECTED_STATE_CHANGED")
        pins(repo,pkg,True)
        receipt=dict(status="DEPLOYMENT_PASS",backup=str(backup),restarted_only=API,protected_services_unchanged=True,
            existing_assets_retained=True,reference_ledgers_and_strategy_unchanged=True,observation_only=True,
            broker_execution_enabled=False,next_session_validation_pending=True,files=CANDIDATE)
        (backup/"receipt.json").write_text(json.dumps(receipt,indent=2))
        print("DEPLOYMENT_PASS",json.dumps(receipt),flush=True)
    except BaseException:
        if mutated:
            try:
                for rel in PINS:
                    need(sha(backup/rel)==PINS[rel],"BACKUP_CORRUPT:"+rel)
                    atomic(backup/rel,repo/rel)
                atomic(backup/"frontend/dist/index.html",live_dist/"index.html")
                ctl("reset-failed",API);ctl("restart",API)
                smoke(repo)
                pins(repo,pkg)
                need(protected()==before,"PROTECTED_SERVICE_CHANGED")
                print("ROLLBACK_PASS",flush=True)
            except BaseException as exc:
                print("ROLLBACK_FAILED",str(backup),repr(exc),flush=True)
                raise
        raise
def install(repo,pkg,apply):
    closed_hours();pins(repo,pkg)
    print("EXACT_SOURCE_PINS_PASS",flush=True)
    before=protected();api_before=identity(API);unchanged=preserved(repo)
    smoke(repo)
    backup=Path(tempfile.mkdtemp(prefix="nifty-be30-monitor-backup-"+datetime.now(IST).strftime("%Y%m%d-%H%M%S")+"-",dir=Path.home()))
    for rel in PINS:
        dst=backup/rel;dst.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(repo/rel,dst)
        need(sha(dst)==PINS[rel],"BACKUP_MISMATCH:"+rel)
    shutil.copytree(repo/"frontend/dist",backup/"frontend/dist")
    (backup/"manifest.json").write_text(json.dumps(dict(baseline=PINS,protected=before,api=api_before,preserved=unchanged),indent=2))
    shutil.copy2(pkg/"scripts/validate_nifty_be30_live_v1.py",backup/"validate_nifty_be30_live_v1.py")
    print("BACKUP_DIRECTORY:",backup,flush=True)
    with tempfile.TemporaryDirectory(prefix="be30-monitor-stage-") as tmp:
        dist=stage_build(repo,pkg,Path(tmp))
        if not apply:return
        closed_hours();pins(repo,pkg)
        need(protected()==before and identity(API)==api_before and preserved(repo)==unchanged,"STATE_CHANGED_DURING_STAGING")
        need(sha(repo/"frontend/dist/index.html")==sha(backup/"frontend/dist/index.html"),"INDEX_CHANGED")
        apply_files(repo,pkg,dist,backup,before,api_before,unchanged)
def main():
    p=argparse.ArgumentParser()
    p.add_argument("--repo",required=True,type=Path);p.add_argument("--package",required=True,type=Path)
    g=p.add_mutually_exclusive_group(required=True);g.add_argument("--check",action="store_true");g.add_argument("--apply",action="store_true")
    a=p.parse_args();os.umask(0o077)
    def interrupted(s,f):raise KeyboardInterrupt("signal "+str(s))
    signal.signal(signal.SIGTERM,interrupted)
    with (Path.home()/".nifty-row-f-deploy.lock").open("a") as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        install(a.repo.resolve(),a.package.resolve(),a.apply)
if __name__=="__main__":main()
