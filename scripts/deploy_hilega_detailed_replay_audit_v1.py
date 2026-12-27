"""Frontend-only detailed historical audit rollout; no service, DB or strategy writes."""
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
PINS={'src/hilegaHistoricalReplay.tsx': '63c4d6c8956274e54a11b83bc0243436a3799038974dad81fd815f0b705c935c', 'src/hilegaV15Simulation.tsx': '4cc5ecfbd0cd0befe9032a7eb7a4e3f972835243fb2acd2b8408613cc59f7dbc', 'src/hilegaSimulatedEventAudit.tsx': None, 'src/hilegaSimulatedEventRows.ts': None}
CANDIDATE={'src/hilegaHistoricalReplay.tsx': 'b4367012ab140c63b6baf13ef712ce51d58cc6dd9ddf9bdb22038199dfb7909d', 'src/hilegaV15Simulation.tsx': '1ea50460d3f39bcdea909b826833c70040e7b3382b38a22b6eea43f24f6c44dc', 'src/hilegaSimulatedEventAudit.tsx': 'ffccdacc5846fd56fe7545be5ef326802b574be44d7419196ef85b99da340473', 'src/hilegaSimulatedEventRows.ts': '773dd381eb9eb730368c43efb57f7b29fb962b0cbe783c3a16c7015be1769532'}
PROTECTED={
    "frontend/src/hilegaRecordedReplayCard.tsx":"5f380605ee84ddcf532e9cff6aa0171053411de5b69adc9ab931458b1844a357",
    "frontend/src/hilegaRecordedReplaySummary.ts":"21edf879f1a2ce73905b760f22bb113f4ede46cee3c4ac678015ec88fa08c24e",
    "backend/market_lab/hilega_rsi_two_route_v1/e08_ohlc_replay.py":"8f9d67dc55d2824430ba33643bcc16648b138515c731c90e8da7bf220f0f76dc",
    "backend/market_lab/hilega_v15_e08_ohlc_api_v1.py":"7aa01064d54c86f1ab763afa5a9b8f83e386b1d4921d63ed179e10054001d963",
    "frontend/src/UnifiedTradeMonitor.tsx":"820262dc7bcaa521443bed1edab45d373e9fbd343c696b0a33833d685b8aedb4",
    "frontend/src/unifiedTradeMonitor.css":"45682205965d0140955ba297bb875963623b33d0ece4e7292c1bc743858ac2b2",
    "backend/market_lab/trade_monitor_v1.py":"ebaa186cc6ed838b336d98e9d8ff81570e27c06a5226024dcfd496d3e3414b64",
    "backend/market_lab/nifty_three_strike_oi_service_v1.py":"7477ebda2343cda61d333012599f45d7ae98b754cb32c2e69c7dfd856ac1e720",
    "backend/market_lab/nifty_oi_row_f_shadow_v1.py":"c173eeea7a3238811f5020fbcdb6950218dae915f1427d6b32a84c787ecbc8f1",
    "backend/market_lab/hilega_e08_historical_primary_v1.py":"abc4c36c7725e05f8fd5fde8404c9c33f335bad107b867cf4397dd62a07a4a31",
    "backend/market_lab/hilega_rsi_two_route_v1/__init__.py":"fc05e49f9d887de5e4bdb3ae135aa48b339e299c9aba20540409576aa3ad650d",
}
def need(ok,message):
    if not ok:raise RuntimeError(message)
def sha(p):
    need(p.is_file() and not p.is_symlink(),"NOT_REGULAR:"+str(p))
    return hashlib.sha256(p.read_bytes()).hexdigest()
def atomic(src,dst):
    dst.parent.mkdir(parents=True,exist_ok=True)
    fd,tmp=tempfile.mkstemp(prefix=".recorded-replay-",dir=dst.parent);os.close(fd)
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
            need(d["ActiveState"]=="active" and int(d["MainPID"])>0,"UNIT_NOT_ACTIVE:"+u)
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
        need(get("/assets/"+chunk.name)==chunk.read_bytes(),"REPLAY_CHUNK_MISMATCH")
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
    chunks=list((dist/"assets").glob("hilegaHistoricalReplay-*.js"))
    need(len(chunks)==1,"REPLAY_CHUNK_MISSING")
    try:
        for p in files:
            dst=live/"dist"/p.relative_to(dist)
            if not dst.exists():atomic(p,dst)
        for rel in PINS:atomic(pkg/BASE/rel,live/rel)
        atomic(dist/"index.html",live/"dist/index.html")
        smoke(live/"dist/index.html",chunks[0])
        pins(repo,pkg,True)
        need(services()==before,"PROTECTED_SERVICE_CHANGED")
        receipt=dict(status="DEPLOYMENT_PASS",backup=str(backup),frontend_only=True,service_restarts=False,simulated_and_recorded_separate=True,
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
    backup=Path(tempfile.mkdtemp(prefix="hilega-detailed-replay-audit-backup-"+datetime.now(ZoneInfo("Asia/Kolkata")).strftime("%Y%m%d-%H%M%S")+"-",dir=Path.home()))
    for rel,h in PINS.items():
        if h is not None:
            dst=backup/rel;dst.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(live/rel,dst)
    shutil.copytree(live/"dist",backup/"dist")
    print("BACKUP_DIRECTORY:",backup,flush=True)
    with tempfile.TemporaryDirectory(prefix="recorded-replay-stage-") as tmp:
        stage=Path(tmp)/"frontend"
        shutil.copytree(live,stage,ignore=shutil.ignore_patterns("node_modules","dist",".git","*.tsbuildinfo"))
        for rel in PINS:shutil.copy2(pkg/BASE/rel,stage/rel)
        tests=("tests/hilegaRecordedReplaySummary.test.mjs","tests/hilegaSimulatedEventRows.test.mjs")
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
