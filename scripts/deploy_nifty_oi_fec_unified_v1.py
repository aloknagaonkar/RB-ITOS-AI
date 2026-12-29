"""Frontend-only OIP-001 FEC recommendation and trade monitor integration."""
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
PINS={'src/NiftyThreeStrikeOi.tsx': 'bad555d33841f0f65e2caa8da9edac8fe385bd95adf36fb639f1f68b04c0d69a', 'src/UnifiedTradeMonitor.tsx': '2a07747d29bc16e0f6cbb06ba90b48dbf9f568cc508d8ff998b10dbff7d484c6', 'src/niftyOiFecShadow.tsx': 'e1e5b0dc1a7e619ade9a45ff997d698d62ee1d8df04e017a1090acee7c2e0b38', 'src/niftyOiFecIntegration.ts': None}
CANDIDATE={'src/NiftyThreeStrikeOi.tsx': '1c81cff61fe59b7d8436b4cacc22220ffc8ff7a2f7087b00931791f072ca8d34', 'src/UnifiedTradeMonitor.tsx': '28f314ca9e29e8abe94d6514cc1f1b07c310f5e3d4bf26c0517f630a33fda89c', 'src/niftyOiFecShadow.tsx': 'c59828a2574efcfc04d97064faa2ef6b18c6a37a7dbcf03cd3051c5e08c72341', 'src/niftyOiFecIntegration.ts': '669cb59b46c25cd69936e06a97f8690390aa52afe457e1f5b8a08670819f94bc'}
PROTECTED={'backend/market_lab/nifty_three_strike_oi_api_v1.py': 'b47e405949706f777493a0a53b07696d1da18ac74957a581002379c9488ed0b6', 'backend/market_lab/nifty_oi_fec_forward_ui_v1.py': '16ddc126b86f06d6f5b0354127939a7db3f3df9d450c99e8dc5f527b53ce31a3', 'backend/market_lab/nifty_three_strike_oi_service_v1.py': 'a58d48caf24a4cfea25b626f5e6bbeb7b71721c753c9ec07575d1fc1302c00d5', 'backend/market_lab/nifty_oi_row_f_shadow_v1.py': '05f11daa80efebd4c7c909b4578b472ecd03b18dab99856624b2cca011401209', 'backend/market_lab/nifty_oi_quadrant_v1.py': '4ff54a4df1d31b03c593216421c551aa4ba35e2736f14e971a2b5b524eab545d', 'backend/market_lab/nifty_row_g8_forward_ui_v1.py': 'b35324319b05438bd9588b9df469e7780cdf9bb745a57aae89080341a0cdcd07', 'frontend/src/niftyOiShadowStages.ts': 'e174a0d32d8044f15f9081234edae8aad51d158e891adc2c80626ac90acd90bf', 'frontend/src/niftyOiContinuation.tsx': 'f70aee8019f6ca060c4a5918c4f537c6861dab731f7ba9f80dce293bf9c6a42c', 'frontend/src/niftyOiContinuation.css': '788e1fbf181fd686b232ede29912ed37fde0bd847d06cc1d3dfb10bfd7cbade5'}
def need(ok,message):
    if not ok:raise RuntimeError(message)
def sha(p):
    need(p.is_file() and not p.is_symlink(),"NOT_REGULAR:"+str(p))
    return hashlib.sha256(p.read_bytes()).hexdigest()
def atomic(src,dst):
    dst.parent.mkdir(parents=True,exist_ok=True)
    fd,tmp=tempfile.mkstemp(prefix=".nifty-oi-fec-unified-",dir=dst.parent);os.close(fd)
    try:
        shutil.copy2(src,tmp)
        with open(tmp,"rb") as f:os.fsync(f.fileno())
        os.replace(tmp,dst)
    finally:Path(tmp).unlink(missing_ok=True)
def ctl(*a):
    return subprocess.check_output(["systemctl","--user",*a],text=True,timeout=45)
def services():
    names={l.split()[0] for l in ctl("list-units","--type=service","--state=running","--no-legend","--plain").splitlines() if l.strip()}
    names.update(("hilega-api.service","nifty-three-strike-oi-worker.service","hilega-e08-lifecycle-v1.service","hilega-e08-validation-monitor.service","nifty-oi-fec-forward-v1.service","nifty-row-g8-forward-v1.service"))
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
    for route,expected in (("fec",["OIP-001"]),("continuation",["G6_PURE_OI","G7_WALL_CONTROL","G7_DUAL","G7_TRIPLE","G8_DUAL","G8_TRIPLE"])):
        s=json.loads(get("/api/nifty-three-strike-oi/"+route))
        need(s.get("observation_only") is True and s.get("broker_execution_enabled") is False and s.get("available") is True and s.get("variants")==expected,"SOURCE_NOT_READY:"+route)
    print("FEC_AND_EXISTING_OI_API_PASS",flush=True)
    print("OI_DATA_AND_TRADE_MONITOR_PASS",flush=True)
    print("HTTP_HEALTH_AND_PAGE_PASS",flush=True)
def pins(repo,pkg,applied=False):
    for rel,h in PINS.items():
        p=repo/BASE/rel
        if h is None and not applied:need(not p.exists() and not p.is_symlink(),"NEW_FILE_EXISTS:"+rel)
        else:need(sha(p)==(CANDIDATE[rel] if applied else h),"SOURCE_HASH_MISMATCH:"+rel)
        need(sha(pkg/BASE/rel)==CANDIDATE[rel],"PACKAGE_HASH_MISMATCH:"+rel)
    for rel,h in PROTECTED.items():need(sha(repo/rel)==h,"PROTECTED_HASH_MISMATCH:"+rel)
    need(sha(pkg/BASE/"tests/niftyOiFecIntegration.test.mjs")=="6a2fe6bc044fd6e6298b6d5ce621227be4500f6bad99b9506b0902e27455daf5","PACKAGE_TEST_HASH_MISMATCH")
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
        receipt=dict(status="DEPLOYMENT_PASS",backup=str(backup),frontend_only=True,service_restarts=False,fec_recommendation_and_monitor=True,cec_enabled=False,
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
    backup=Path(tempfile.mkdtemp(prefix="nifty-oi-fec-unified-backup-"+datetime.now(ZoneInfo("Asia/Kolkata")).strftime("%Y%m%d-%H%M%S")+"-",dir=Path.home()))
    for rel,h in PINS.items():
        if h is not None:
            dst=backup/rel;dst.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(live/rel,dst)
    shutil.copytree(live/"dist",backup/"dist")
    print("BACKUP_DIRECTORY:",backup,flush=True)
    with tempfile.TemporaryDirectory(prefix="nifty-oi-fec-unified-stage-") as tmp:
        stage=Path(tmp)/"frontend"
        shutil.copytree(live,stage,ignore=shutil.ignore_patterns("node_modules","dist",".git","*.tsbuildinfo"))
        for rel in PINS:shutil.copy2(pkg/BASE/rel,stage/rel)
        tests=("tests/niftyOiFecIntegration.test.mjs",)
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
