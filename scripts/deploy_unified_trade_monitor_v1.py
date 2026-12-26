"""Pinned, rollback-capable monitor-only deploy. Restart API only."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import time
from datetime import datetime
from urllib.request import build_opener, ProxyHandler
from urllib.error import HTTPError, URLError

API="hilega-api.service"
ROUTES=("/api/health","/api/config-schema","/api/state?history_limit=1",
        "/api/live-shadow/hilega-pcr/context?horizon=300",
        "/api/live-shadow/hilega-directional/status?fast=true",
        "/api/live-shadow/hilega-rsi-two-route/e08/combined-live/status",
        "/api/nifty-three-strike-oi/data","/api/nifty-three-strike-oi/backtest-ledger")
NEW_ROUTES=("/api/nifty-three-strike-oi/trades","/api/live-shadow/hilega-rsi-two-route/trades")
PINS = {
    "backend/market_lab/nifty_three_strike_oi_api_v1.py": "3768b6a579460f88688cde0a9cc126e03d072fcd79b8897095174b82ec523ca5",
    "frontend/src/NiftyThreeStrikeOi.tsx": "69fe77f9e4a80b573dbc184f8b102c773871db50bd80f477b374980ba536b909",
    "frontend/src/hilegaMilegaShadow.tsx": "332320012a75e00620d699cec1d48f330562308846b76148f2f85e8bda3c473e",
    "backend/market_lab/trade_monitor_v1.py": None,
    "frontend/src/UnifiedTradeMonitor.tsx": None,
    "frontend/src/unifiedTradeMonitor.css": None
}
CANDIDATE = {
    "backend/market_lab/nifty_three_strike_oi_api_v1.py": "e29f61ea7c4aa16ce1b4ac9660a22f5c5e33eb53471d02dcc5b136852d10ebdc",
    "frontend/src/NiftyThreeStrikeOi.tsx": "daceff5374d00f6b38802fd9ab8d21bd60c4fe00e76da84f4280c80a4e88a8c1",
    "frontend/src/hilegaMilegaShadow.tsx": "79d48093d14f037ab23e42304964765c69020992ee82c5d1c2607e2684011c1a",
    "backend/market_lab/trade_monitor_v1.py": "21318e97410549d9c756970fc7571b590c13184132369e7d3bfc19a0cedd8802",
    "frontend/src/UnifiedTradeMonitor.tsx": "97483dc7c52f7bbd5b6646093870d0376d24828946ef104beda0a2a1cc7896f1",
    "frontend/src/unifiedTradeMonitor.css": "ddcd94b5272ce6e09e4e2db2e4432c5e95f95d246a492b0a9c9347b934bf8f95"
}

def need(v,msg):
    if not v:raise RuntimeError(msg)

def sha(p):
    need(p.is_file() and not p.is_symlink(),"NOT_REGULAR:"+str(p))
    return hashlib.sha256(p.read_bytes()).hexdigest()

def ctl(*args):
    return subprocess.check_output(["systemctl","--user",*args],text=True,timeout=60).strip()

def identity(u):
    return ctl("show",u,"-p","ActiveState,MainPID,InvocationID,NRestarts","--value")

def protected():
    units=ctl("list-units","--type=service","--state=running","--no-legend","--plain").splitlines()
    names={line.split()[0] for line in units if line.strip() and line.split()[0]!=API}
    names.update(("hilega-e08-lifecycle-v1.service","hilega-e08-validation-monitor.service","nifty-three-strike-oi-worker.service"))
    return {u:identity(u) for u in sorted(names) if u.startswith(("hilega-","nifty-"))}

def get(path):
    opener=build_opener(ProxyHandler({}))
    for delay in (0,2,4,8,8,8,8,8):
        if delay:time.sleep(delay)
        try:
            with opener.open("http://127.0.0.1:8123"+path,timeout=15) as r:
                data=r.read()
                print("ROUTE_HTTP_200",path,flush=True)
                return data
        except HTTPError as e:
            if e.code not in (429,502,503,504):raise
        except (URLError,TimeoutError):pass
        print("ROUTE_RETRY",path,flush=True)
    raise RuntimeError("API_ROUTE_NOT_READY:"+path)

def smoke(repo,new=False):
    for path in ROUTES:
        raw=get(path)
        if path=="/api/health":need(json.loads(raw)=={"status":"ok","execution":"not_enabled"},"EXECUTION_GUARD")
    page=get("/nifty-three-strike-oi")
    need(page==(repo/"frontend/dist/index.html").read_bytes(),"SERVED_INDEX_MISMATCH")
    if new:
        for path in NEW_ROUTES:
            result=json.loads(get(path))
            need(result.get("observation_only") is True and result.get("execution_enabled") is False
                 and isinstance(result.get("active_trades"),list) and isinstance(result.get("completed_trades"),list)
                 and "daily_summary" in result,"MONITOR_SCHEMA_INVALID")
            print("MONITOR_SOURCE_STATUS", json.dumps(result["sources"]),flush=True)

def atomic(src,dst):
    dst.parent.mkdir(parents=True,exist_ok=True)
    fd,tmp=tempfile.mkstemp(prefix="."+dst.name+".",dir=dst.parent);os.close(fd)
    try:shutil.copy2(src,tmp);os.replace(tmp,dst)
    finally:Path(tmp).unlink(missing_ok=True)

def pins(repo,package):
    need(sha(repo/"backend/market_lab/hilega_rsi_two_route_v1/api.py")=="137487ced88d00bc2eafcfef8a120dbade6137db334e28969cf55838eab42826","HILEGA_API_BASELINE_CHANGED")
    for rel,before in PINS.items():
        p=repo/rel
        if before is None:need(not p.exists() and not p.is_symlink(),"NEW_FILE_EXISTS:"+rel)
        else:need(sha(p)==before,"LIVE_SOURCE_HASH_MISMATCH:"+rel)
        need(sha(package/rel)==CANDIDATE[rel],"CANDIDATE_HASH_MISMATCH:"+rel)

def main():
    p=argparse.ArgumentParser();p.add_argument("--repo",type=Path,required=True);p.add_argument("--package",type=Path,required=True);p.add_argument("--apply",action="store_true")
    a=p.parse_args();repo=a.repo.resolve();package=a.package.resolve();os.umask(0o077)
    pins(repo,package);print("EXACT_SOURCE_PINS_PASS",flush=True)
    smoke(repo)
    before=protected();api_before=identity(API)
    backup=Path(tempfile.mkdtemp(prefix="trade-monitor-backup-"+datetime.now().strftime("%Y%m%d-%H%M%S")+"-",dir=Path.home()))
    for rel,h in PINS.items():
        if h is not None:
            (backup/rel).parent.mkdir(parents=True,exist_ok=True);shutil.copy2(repo/rel,backup/rel)
    shutil.copytree(repo/"frontend/dist",backup/"frontend/dist")
    (backup/"manifest.json").write_text(json.dumps({"baseline":PINS,"protected":before,"api":api_before}))
    print("BACKUP_DIRECTORY:",backup,flush=True)
    with tempfile.TemporaryDirectory(prefix="trade-monitor-stage-") as temp:
        stage=Path(temp);front=stage/"frontend"
        shutil.copytree(repo/"frontend",front,ignore=shutil.ignore_patterns("node_modules","dist",".git","*.tsbuildinfo"))
        for rel in PINS:
            dst=stage/rel;dst.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(package/rel,dst)
        tests=stage/"tests";tests.mkdir()
        shutil.copy2(package/"tests/test_trade_monitor_v1.py",tests)
        subprocess.run([str(repo/".venv/bin/python"),"-I","-B","-m","pytest","-q","-p","no:cacheprovider",str(tests/"test_trade_monitor_v1.py")],cwd=stage,check=True)
        subprocess.run(["npm","ci","--no-audit","--no-fund"],cwd=front,check=True)
        subprocess.run(["npm","run","build"],cwd=front,check=True)
        dist=front/"dist";need((dist/"index.html").is_file(),"BUILD_INDEX_MISSING")
        print("STAGED_FRONTEND_BUILD_AND_TESTS_PASS",flush=True)
        if not a.apply:return
        pins(repo,package);need(protected()==before and identity(API)==api_before,"SERVICE_CHANGED_DURING_QUALIFICATION")
        live_dist=repo/"frontend/dist"
        need(sha(live_dist/"index.html")==sha(backup/"frontend/dist/index.html"),"LIVE_INDEX_CHANGED")
        assets=[x for x in dist.rglob("*") if x.is_file() and x!=dist/"index.html"]
        for x in assets:
            dst=live_dist/x.relative_to(dist)
            if dst.exists():need(sha(dst)==sha(x),"ASSET_COLLISION:"+str(dst))
        restarted=False
        try:
            for x in assets:
                dst=live_dist/x.relative_to(dist)
                if not dst.exists():atomic(x,dst)
            for rel in PINS:atomic(package/rel,repo/rel)
            # Keep old index available until new API routes are serving.
            restarted=True
            ctl("restart",API)
            for path in NEW_ROUTES:
                data=json.loads(get(path));need(data.get("observation_only") is True,"MONITOR_SAFETY")
            atomic(dist/"index.html",live_dist/"index.html")
            smoke(repo,True)
            need(protected()==before,"PROTECTED_SERVICE_CHANGED")
            need(sha(repo/"backend/market_lab/hilega_rsi_two_route_v1/api.py")=="137487ced88d00bc2eafcfef8a120dbade6137db334e28969cf55838eab42826","HILEGA_API_CHANGED")
            for rel,h in CANDIDATE.items():need(sha(repo/rel)==h,"POST_HASH_MISMATCH:"+rel)
        except BaseException:
            for rel,h in PINS.items():
                if h is None:(repo/rel).unlink(missing_ok=True)
                else:atomic(backup/rel,repo/rel)
            atomic(backup/"frontend/dist/index.html",live_dist/"index.html")
            if restarted:
                ctl("reset-failed",API);ctl("restart",API)
            smoke(repo)
            print("ROLLBACK_PASS",flush=True);raise
    print("DEPLOYMENT_PASS",json.dumps(dict(backup=str(backup),restarted_only=API,protected_services_unchanged=True,
        existing_assets_retained=True,observation_only=True,files=CANDIDATE)),flush=True)

if __name__=="__main__":main()
