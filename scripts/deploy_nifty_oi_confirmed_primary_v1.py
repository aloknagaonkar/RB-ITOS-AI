"""Frontend-only priority of recorded OI shadow positions; no service or strategy writes."""
import argparse
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import signal
import subprocess
import tempfile
from datetime import datetime
from zoneinfo import ZoneInfo
from urllib.request import build_opener, ProxyHandler

BASE="frontend/"
PINS={'src/NiftyThreeStrikeOi.tsx': 'fceb08c679b6528d27ababb284745696ce6a0ab00e9bb9dce2105a227e30451a', 'src/niftyOiShadowStages.ts': '98ff4d7ac0df0bf6fa1c446892ecac63610723031ecfb3296e2ceca3a1ca0c09'}
CANDIDATE={'src/NiftyThreeStrikeOi.tsx': '6e925a0cd87ad8a7cc87fa5dfa2db17043545511237595631562d5652eb69902', 'src/niftyOiShadowStages.ts': 'e174a0d32d8044f15f9081234edae8aad51d158e891adc2c80626ac90acd90bf'}
PROTECTED={'frontend/src/hilegaHistoricalReplay.tsx': 'b4367012ab140c63b6baf13ef712ce51d58cc6dd9ddf9bdb22038199dfb7909d', 'backend/market_lab/nifty_oi_row_f_shadow_v1.py': '6dce677bc183dfc9b343f6e7e4250ac123bf085d0d4a218095217e278df3e4f8', 'backend/market_lab/hilega_rsi_two_route_v1/__init__.py': 'fc05e49f9d887de5e4bdb3ae135aa48b339e299c9aba20540409576aa3ad650d', 'backend/market_lab/trade_monitor_v1.py': 'ebaa186cc6ed838b336d98e9d8ff81570e27c06a5226024dcfd496d3e3414b64', 'backend/market_lab/nifty_three_strike_oi_service_v1.py': '7477ebda2343cda61d333012599f45d7ae98b754cb32c2e69c7dfd856ac1e720', 'backend/market_lab/nifty_oi_quadrant_v1.py': '7e322f1b3c14d8bac0d61aa5f3a0ff93937b061d45429daef6422e6ca875932a', 'frontend/src/hilegaMilegaShadow.tsx': '2502bf109c9466a18a5731411e71756cec2bb7e2800352a01d57ca6e59aaf2ed', 'frontend/src/UnifiedTradeMonitor.tsx': '2a07747d29bc16e0f6cbb06ba90b48dbf9f568cc508d8ff998b10dbff7d484c6', 'frontend/src/hilegaNativeCandleRows.ts': '1d7f0e5e6737b7bc7c9055e18013f3b0085b59d905814a685e8c9903e1cdf1c3', 'frontend/src/hilegaNativeCandleAudit.tsx': '4651c72d8be42efbed0ea30e549d8de771c494b3aea082977db8fbf40f61a65f'}
def need(ok,message):
    if not ok:raise RuntimeError(message)
def sha(p):
    need(p.is_file() and not p.is_symlink(),"NOT_REGULAR:"+str(p))
    return hashlib.sha256(p.read_bytes()).hexdigest()
def atomic(src,dst):
    dst.parent.mkdir(parents=True,exist_ok=True)
    fd,tmp=tempfile.mkstemp(prefix=".nifty-oi-confirmed-primary-",dir=dst.parent);os.close(fd)
    try:
        shutil.copy2(src,tmp)
        with open(tmp,"rb") as f:os.fsync(f.fileno())
        os.replace(tmp,dst)
    finally:Path(tmp).unlink(missing_ok=True)
def ctl(*a):
    return subprocess.check_output(["systemctl","--user",*a],text=True,timeout=45)
def services():
    names={l.split()[0] for l in ctl("list-units","--type=service","--state=running","--no-legend","--plain").splitlines() if l.strip()}
    names.update(("hilega-api.service","nifty-three-strike-oi-worker.service","hilega-e08-lifecycle-v1.service","hilega-e08-validation-monitor.service"))
    out={}
    for u in sorted(names):
        if u.startswith(("hilega-","nifty-")):
            d=dict(x.split("=",1) for x in ctl("show",u,"-p","MainPID,ActiveState,NRestarts,InvocationID").splitlines())
            out[u]=d
    return out
def get(route):
    with build_opener(ProxyHandler({})).open("http://127.0.0.1:8123"+route,timeout=25) as r:
        need(r.status==200,"HTTP_NOT_OK:"+route)
        return r.read()
def smoke(index,chunk=None):
    need(json.loads(get("/api/health"))=={"status":"ok","execution":"not_enabled"},"EXECUTION_GUARD")
    page=get("/nifty-three-strike-oi")
    need(page==index.read_bytes(),"SERVED_INDEX_MISMATCH")
    for path in re.findall(rb'(?:src|href)="(/assets/[^"]+)"',page):get(path.decode())
    if chunk:
        need(get("/assets/"+chunk.name)==chunk.read_bytes(),"OI_CHUNK_MISMATCH")
    feed=json.loads(get("/api/nifty-three-strike-oi/data"))
    need(isinstance(feed.get("rows"),list),"OI_FEED_SCHEMA")
    trades=json.loads(get("/api/nifty-three-strike-oi/trades"))
    need(trades.get("observation_only") is True and trades.get("execution_enabled") is False and isinstance(trades.get("active_trades"),list),"TRADE_MONITOR_SAFETY")
    e08=json.loads(get("/api/live-shadow/hilega-rsi-two-route/e08/combined-live/status"))
    need(isinstance(e08,dict) and "status" in e08,"E08_STATUS_SCHEMA")
    print("OI_DATA_AND_TRADE_MONITOR_PASS",flush=True)
    print("HTTP_HEALTH_AND_PAGE_PASS",flush=True)
def pins(repo,pkg,applied=False):
    for rel,h in PINS.items():
        p=repo/BASE/rel
        if h is None and not applied:need(not p.exists() and not p.is_symlink(),"NEW_FILE_EXISTS:"+rel)
        else:need(sha(p)==(CANDIDATE[rel] if applied else h),"SOURCE_HASH_MISMATCH:"+rel)
        need(sha(pkg/BASE/rel)==CANDIDATE[rel],"PACKAGE_HASH_MISMATCH:"+rel)
    for rel,h in PROTECTED.items():need(sha(repo/rel)==h,"PROTECTED_HASH_MISMATCH:"+rel)
    need(sha(pkg/BASE/"tests/niftyOiShadowStages.test.mjs")=="886475404424b277fd4fdfc41aee2a1685dd1cc462a7a01aabbf32ef0192bbe1","PACKAGE_TEST_HASH_MISMATCH")
def apply_files(repo,pkg,dist,backup,before):
    live=repo/BASE
    files=[p for p in dist.rglob("*") if p.is_file() and p!=dist/"index.html"]
    for p in files:
        dst=live/"dist"/p.relative_to(dist)
        if dst.exists():need(sha(dst)==sha(p),"ASSET_COLLISION:"+str(dst))
    chunks=list((dist/"assets").glob("NiftyThreeStrikeOi-*.js"))
    need(len(chunks)==1,"OI_CHUNK_MISSING")
    try:
        for p in files:
            dst=live/"dist"/p.relative_to(dist)
            if not dst.exists():atomic(p,dst)
        for rel in PINS:atomic(pkg/BASE/rel,live/rel)
        atomic(dist/"index.html",live/"dist/index.html")
        smoke(live/"dist/index.html",chunks[0])
        pins(repo,pkg,True)
        need(services()==before,"PROTECTED_SERVICE_CHANGED")
        receipt=dict(status="DEPLOYMENT_PASS",backup=str(backup),frontend_only=True,service_restarts=False,shadow_stage_display_only=True,confirmed_positions_primary=True,snapshot_confidence_explained=True,
            protected_services_unchanged=True,old_assets_retained=True,broker_execution_enabled=False,files=CANDIDATE)
        (backup/"receipt.json").write_text(json.dumps(receipt,indent=2))
        print("DEPLOYMENT_PASS",json.dumps(receipt),flush=True)
    except BaseException:
        try:
            for rel,h in PINS.items():
                if h is None:(live/rel).unlink(missing_ok=True)
                else:
                    need(sha(backup/rel)==h,"BACKUP_CORRUPT:"+rel)
                    atomic(backup/rel,live/rel)
            atomic(backup/"dist/index.html",live/"dist/index.html")
            smoke(live/"dist/index.html")
            pins(repo,pkg)
            print("ROLLBACK_PASS",flush=True)
        except BaseException as e:
            print("ROLLBACK_FAILED",str(backup),repr(e),flush=True)
            raise
        raise
def install(repo,pkg,apply):
    pins(repo,pkg);print("EXACT_SOURCE_PINS_PASS",flush=True)
    live=repo/BASE
    before=services();smoke(live/"dist/index.html")
    backup=Path(tempfile.mkdtemp(prefix="nifty-oi-confirmed-primary-backup-"+datetime.now(ZoneInfo("Asia/Kolkata")).strftime("%Y%m%d-%H%M%S")+"-",dir=Path.home()))
    for rel,h in PINS.items():
        if h is not None:
            dst=backup/rel;dst.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(live/rel,dst)
    shutil.copytree(live/"dist",backup/"dist")
    print("BACKUP_DIRECTORY:",backup,flush=True)
    with tempfile.TemporaryDirectory(prefix="nifty-oi-confirmed-primary-stage-") as tmp:
        stage=Path(tmp)/"frontend"
        shutil.copytree(live,stage,ignore=shutil.ignore_patterns("node_modules","dist",".git","*.tsbuildinfo"))
        for rel in PINS:shutil.copy2(pkg/BASE/rel,stage/rel)
        tests=("tests/niftyOiShadowStages.test.mjs",)
        for rel in tests:
            (stage/rel).parent.mkdir(parents=True,exist_ok=True);shutil.copy2(pkg/BASE/rel,stage/rel)
        subprocess.run(["npm","ci","--no-audit","--no-fund"],cwd=stage,check=True)
        subprocess.run(["node","--test",*tests],cwd=stage,check=True)
        subprocess.run(["npm","run","build"],cwd=stage,check=True)
        print("STAGED_FRONTEND_BUILD_AND_TESTS_PASS",flush=True)
        if not apply:return
        pins(repo,pkg);need(services()==before,"SERVICE_STATE_CHANGED_DURING_BUILD")
        need(sha(live/"dist/index.html")==sha(backup/"dist/index.html"),"LIVE_INDEX_CHANGED")
        apply_files(repo,pkg,stage/"dist",backup,before)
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
