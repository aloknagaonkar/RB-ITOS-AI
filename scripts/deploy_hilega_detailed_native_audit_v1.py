"""Frontend-only recorded native decision detail enhancement. No service or strategy writes."""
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
PINS={'src/hilegaNativeCandleRows.ts': '93dfdd2cb8161718c12849cf09c199105bc6b41cd443872b115b2da80b4d0ed2', 'src/hilegaNativeCandleAudit.tsx': '3a2acf02f058f05b13f5daa9b34881158b851040a55e5183ae2a2f9075a18efb'}
CANDIDATE={'src/hilegaNativeCandleRows.ts': '1d7f0e5e6737b7bc7c9055e18013f3b0085b59d905814a685e8c9903e1cdf1c3', 'src/hilegaNativeCandleAudit.tsx': '4651c72d8be42efbed0ea30e549d8de771c494b3aea082977db8fbf40f61a65f'}
PROTECTED={'frontend/src/hilegaHistoricalReplay.tsx': 'b4367012ab140c63b6baf13ef712ce51d58cc6dd9ddf9bdb22038199dfb7909d', 'backend/market_lab/nifty_oi_row_f_shadow_v1.py': '6dce677bc183dfc9b343f6e7e4250ac123bf085d0d4a218095217e278df3e4f8', 'backend/market_lab/hilega_rsi_two_route_v1/__init__.py': 'fc05e49f9d887de5e4bdb3ae135aa48b339e299c9aba20540409576aa3ad650d', 'backend/market_lab/trade_monitor_v1.py': 'ebaa186cc6ed838b336d98e9d8ff81570e27c06a5226024dcfd496d3e3414b64'}
def need(ok,message):
    if not ok:raise RuntimeError(message)
def sha(p):
    need(p.is_file() and not p.is_symlink(),"NOT_REGULAR:"+str(p))
    return hashlib.sha256(p.read_bytes()).hexdigest()
def atomic(src,dst):
    dst.parent.mkdir(parents=True,exist_ok=True)
    fd,tmp=tempfile.mkstemp(prefix=".native-candle-audit-",dir=dst.parent);os.close(fd)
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
        need(get("/assets/"+chunk.name)==chunk.read_bytes(),"NATIVE_CHUNK_MISMATCH")
    day=datetime.now(ZoneInfo("Asia/Kolkata")).date().isoformat()
    feed=json.loads(get("/api/live-shadow/hilega-directional-candles/live?audit_only=true&session_date="+day))
    need(feed.get("session_date")==day and feed.get("mode")=="LIVE" and isinstance(feed.get("rows"),list),"NATIVE_FEED_SCHEMA")
    rows=[r for r in feed["rows"] if r.get("strategy_version")=="rsi-two-route-1.5.0-3m-entry-window-symmetric-old" and r.get("decision_interval_minutes")==3 and r.get("directional_evidence") is True and r.get("audit_status") in ("PROCESSED","RECOVERED") and not r.get("manual_exit")]
    print("RECORDED_AUDIT_STEPS",sum(len(r.get("strategy_steps") or []) for r in rows),flush=True)
    print("NATIVE_CANDLE_SOURCE",len(rows),max((r.get("decision_timestamp") or "" for r in rows),default="NONE"),flush=True)
    print("HTTP_HEALTH_AND_PAGE_PASS",flush=True)
def pins(repo,pkg,applied=False):
    for rel,h in PINS.items():
        p=repo/BASE/rel
        if h is None and not applied:need(not p.exists() and not p.is_symlink(),"NEW_FILE_EXISTS:"+rel)
        else:need(sha(p)==(CANDIDATE[rel] if applied else h),"SOURCE_HASH_MISMATCH:"+rel)
        need(sha(pkg/BASE/rel)==CANDIDATE[rel],"PACKAGE_HASH_MISMATCH:"+rel)
    for rel,h in PROTECTED.items():need(sha(repo/rel)==h,"PROTECTED_HASH_MISMATCH:"+rel)
def apply_files(repo,pkg,dist,backup,before):
    live=repo/BASE
    files=[p for p in dist.rglob("*") if p.is_file() and p!=dist/"index.html"]
    for p in files:
        dst=live/"dist"/p.relative_to(dist)
        if dst.exists():need(sha(dst)==sha(p),"ASSET_COLLISION:"+str(dst))
    chunks=list((dist/"assets").glob("hilegaMilegaShadow-*.js"))
    need(len(chunks)==1,"NATIVE_CHUNK_MISSING")
    try:
        for p in files:
            dst=live/"dist"/p.relative_to(dist)
            if not dst.exists():atomic(p,dst)
        for rel in PINS:atomic(pkg/BASE/rel,live/rel)
        atomic(dist/"index.html",live/"dist/index.html")
        smoke(live/"dist/index.html",chunks[0])
        pins(repo,pkg,True)
        need(services()==before,"PROTECTED_SERVICE_CHANGED")
        receipt=dict(status="DEPLOYMENT_PASS",backup=str(backup),frontend_only=True,service_restarts=False,native_and_e08_separate=True,stale_e08_hidden=True,native_candle_fallback=True,detailed_recorded_native_audit=True,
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
    pins(repo,pkg);need(sha(pkg/"frontend/tests/hilegaNativeCandleRows.test.mjs")=="1e2fad7ff81efd2ebbffcfb3f957f392bfc080d77f9420bc243e613d2e9e1f0d","TEST_SOURCE_PIN_MISMATCH");print("EXACT_SOURCE_PINS_PASS",flush=True)
    live=repo/BASE
    before=services();smoke(live/"dist/index.html")
    backup=Path(tempfile.mkdtemp(prefix="hilega-detailed-native-audit-backup-"+datetime.now(ZoneInfo("Asia/Kolkata")).strftime("%Y%m%d-%H%M%S")+"-",dir=Path.home()))
    for rel,h in PINS.items():
        if h is not None:
            dst=backup/rel;dst.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(live/rel,dst)
    shutil.copytree(live/"dist",backup/"dist")
    print("BACKUP_DIRECTORY:",backup,flush=True)
    with tempfile.TemporaryDirectory(prefix="native-candle-audit-stage-") as tmp:
        stage=Path(tmp)/"frontend"
        shutil.copytree(live,stage,ignore=shutil.ignore_patterns("node_modules","dist",".git","*.tsbuildinfo"))
        for rel in PINS:shutil.copy2(pkg/BASE/rel,stage/rel)
        tests=("tests/hilegaNativeCandleRows.test.mjs",)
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
