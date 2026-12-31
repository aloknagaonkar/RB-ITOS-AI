"""Pinned frontend-only D15 adaptive ledger integration. Never restarts services."""
import argparse
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
from urllib.request import build_opener, ProxyHandler

BASE = {
 "frontend/src/UnifiedTradeMonitor.tsx": "8b914d9888457f90d05216e4f4f60412eed6eb83cec99e99af61ce86c4102518",
}
ADAPTER="frontend/src/niftyOiD15Integration.ts"
NEW = {
 "frontend/src/UnifiedTradeMonitor.tsx": "aa600bd40649eb9632a12173d1d1666374e7e8c69afa936f8e92fcddbef67501",
 ADAPTER: "8b7ef1e8aa5ff7b4fc46a38a0376ece85d200278d72a26adf7714427a776cc25",
}
TESTS = {
 "frontend/tests/niftyOiD15Integration.test.mjs": "96a2a7acd9a7827260f8ec85f3ab75843582fef7d8da076d4f8594496226f333",
 "frontend/tests/niftyOiFecIntegration.test.mjs": "b62f13ae3cd3645d05952ac1372bf040df6e8a8d7dbf5f9b8bf20ceebf8edd41",
 "frontend/tests/niftyOiCecIntegration.test.mjs": "ae91e78c3dd7006b376f4cc27e41da84a04c90e234ea98763566d3708fd063bc",
 "frontend/tests/niftyOiTradeAttribution.test.mjs": "d5b72afe349dea1e13700d8b001d8b43b5d38be543969a72639c2a3ecfc77277",
}
PROTECTED = {
 "frontend/src/niftyOiFecIntegration.ts": "5fde4ae4fb0378576c460ed848c461f3c147e3ab34da06c28e4ea105391495d4",
 "frontend/src/niftyOiCecIntegration.ts": "6197c3e0b9085cc95101b54cba1b5b470818836eaa32bfd1f43fb454c80c5048",
 "frontend/src/niftyOiTradeAttribution.ts": "6aec5f3a6e1efd0557a6e012b051abe66bc890e2ccc8d74f0280b33cc6b593c6",
 "frontend/src/NiftyThreeStrikeOi.tsx": "5147f81570f071957c2bb0f6ef2ff3bc5262c6b2dbcbf787833f0a7b8d1b7c9a",
 "frontend/src/NiftyOiD15Panel.tsx": "9ad365442afe82ad8e3a13e43aba26e09ff8982e96d7c110d2debb454b985390",
 "backend/market_lab/nifty_three_strike_oi_api_v1.py": "c604fc5852018d94f5154fc443ba8361e6ca741ffd9b5823c8cb3105a458fcd0",
 "backend/market_lab/nifty_oi_d15_ui_v1.py": "b7064745718c7080029a2eaa990a813271f475c65149bdaeb1ebb916fd3ac93e",
 "backend/market_lab/nifty_oi_fec_forward_ui_v1.py": "16ddc126b86f06d6f5b0354127939a7db3f3df9d450c99e8dc5f527b53ce31a3",
 "backend/market_lab/nifty_oi_cec_forward_ui_v1.py": "0c3e1097595d1f8b2bd6d0bce4c460e2578feaa317a8159087c058ca2144f259",
}
def need(ok, reason):
    if not ok: raise RuntimeError(reason)

def sha(p):
    need(p.is_file() and not p.is_symlink(), "NOT_REGULAR:"+str(p))
    return hashlib.sha256(p.read_bytes()).hexdigest()

def pins(repo,pkg,applied=False):
    if not applied:need(not (repo/ADAPTER).exists() and not (repo/ADAPTER).is_symlink(),"ADAPTER_ALREADY_EXISTS")
    for path,h in (NEW if applied else BASE).items():
        need(sha(repo/path)==h,"LIVE_PIN_MISMATCH:"+path)
    for path,h in {**NEW,**TESTS}.items():
        need(sha(pkg/path)==h,"PACKAGE_PIN_MISMATCH:"+path)
    for path,h in PROTECTED.items():
        need(sha(repo/path)==h,"PROTECTED_PIN_MISMATCH:"+path)

def atomic(src,dst):
    dst.parent.mkdir(parents=True,exist_ok=True)
    fd,tmp=tempfile.mkstemp(prefix=".oi-telemetry-",dir=dst.parent);os.close(fd)
    try:
        shutil.copy2(src,tmp)
        with open(tmp,"rb") as f:os.fsync(f.fileno())
        os.replace(tmp,dst)
    finally:Path(tmp).unlink(missing_ok=True)

def ctl(*args):
    return subprocess.check_output(["systemctl","--user",*args],text=True,timeout=30)

def services():
    names={l.split()[0] for l in ctl("list-units","--type=service","--state=running","--plain","--no-legend").splitlines() if l.strip()}
    names.update(("hilega-api.service","hilega-e08-lifecycle-v1.service","nifty-three-strike-oi-worker.service","nifty-oi-fec-forward-v1.service","nifty-oi-cec-forward-v1.service","nifty-row-g8-forward-v1.service","nifty-oi-d15-forward-v1.service","nifty-oi-mrpe-v1.service"))
    return {n:ctl("show",n,"-p","MainPID,ActiveState,NRestarts,InvocationID") for n in sorted(names) if n.startswith(("hilega-","nifty-"))}

def get(route):
    with build_opener(ProxyHandler({})).open("http://127.0.0.1:8123"+route,timeout=30) as r:
        return r.read()

def smoke(repo,chunk=None):
    need(json.loads(get("/api/health"))=={"status":"ok","execution":"not_enabled"},"API_SAFETY")
    page=get("/nifty-three-strike-oi")
    need(page==(repo/"frontend/dist/index.html").read_bytes(),"SERVED_INDEX_MISMATCH")
    for path in re.findall(rb'(?:src|href)="(/assets/[^"]+)"',page):get(path.decode())
    if chunk:need(get("/assets/"+chunk.name)==chunk.read_bytes(),"MONITOR_CHUNK_MISMATCH")
    t=json.loads(get("/api/nifty-three-strike-oi/trades"))
    need(t.get("observation_only") is True and t.get("execution_enabled") is False,"TRADE_MONITOR_SAFETY")
    need(type(t.get("lot_size")) is int and t["lot_size"]>0,"MONITOR_LOT_UNAVAILABLE")
    for route,variants in (("fec",["OIP-001"]),("cec",["CEC-T60","CEC-TR40"])):
        s=json.loads(get("/api/nifty-three-strike-oi/"+route+"?session_date="+t["session_date"]))
        need(s.get("observation_only") is True and s.get("broker_execution_enabled") is False and s.get("available") is True and s.get("variants")==variants,"SOURCE_UNAVAILABLE:"+route)
        print(route.upper(),s.get("status"),"active",sum(p is not None for p in s.get("positions",{}).values()),flush=True)
    a=json.loads(get("/api/nifty-three-strike-oi/entry-attribution?session_date="+t["session_date"]))
    need(a.get("observation_only") is True and a.get("broker_execution_enabled") is False,"ATTRIBUTION_SAFETY")
    need("status" in json.loads(get("/api/live-shadow/hilega-rsi-two-route/e08/combined-live/status")),"E08_STATUS")
    d=json.loads(get("/api/nifty-three-strike-oi/adaptive"))
    need(d.get("model")=="NIFTY_OI_D15_FORWARD_V1" and d.get("policy")=="FCW_D15_2|LADDER|NONE" and d.get("available") is True and d.get("observation_only") is True and d.get("broker_execution_enabled") is False,"D15_API_SAFETY")
    need(set(d.get("positions",{}))=={"E","F","BE30"} and isinstance(d.get("trades"),list),"D15_LEDGER_SCHEMA")
    r=json.loads(get("/api/nifty-three-strike-oi/adaptive?session_date="+d["session"]))
    need(r.get("available") is True and r.get("session")==d["session"] and r.get("fresh") is False and r.get("status")=="HISTORICAL_RECORDED","D15_REPLAY_SAFETY")
    print("D15_MONITOR_API_PASS",d["session"],d["status"],flush=True)
    print("READ_ONLY_API_HEALTH_PASS","MODELED_LOT",t["lot_size"],flush=True)

def install(repo,pkg,apply):
    pins(repo,pkg);before=services();smoke(repo)
    for name in ("hilega-api.service","nifty-oi-fec-forward-v1.service","nifty-oi-cec-forward-v1.service","nifty-three-strike-oi-worker.service","nifty-oi-d15-forward-v1.service"):
        need("ActiveState=active" in before[name],"SERVICE_NOT_ACTIVE:"+name)
    print("D15_MONITOR_EXACT_SOURCE_PINS_PASS",flush=True)
    index=repo/"frontend/dist/index.html";old_index=sha(index)
    with tempfile.TemporaryDirectory(prefix="d15-monitor-stage-") as tmp:
        stage=Path(tmp)/"frontend"
        shutil.copytree(repo/"frontend",stage,ignore=shutil.ignore_patterns("node_modules","dist",".git","*.tsbuildinfo"))
        for rel in {**NEW,**TESTS}:
            dst=stage/Path(rel).relative_to("frontend")
            dst.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(pkg/rel,dst)
        subprocess.run(["npm","ci","--no-audit","--no-fund"],cwd=stage,check=True)
        subprocess.run(["node","--test",*[str(stage/Path(k).relative_to("frontend")) for k in TESTS]],cwd=stage,check=True)
        subprocess.run(["npm","run","build"],cwd=stage,check=True)
        print("D15_MONITOR_STAGED_FRONTEND_BUILD_AND_TESTS_PASS",flush=True)
        if not apply:
            print("D15_MONITOR_READ_ONLY_QUALIFICATION_PASS",flush=True);return
        pins(repo,pkg);need(sha(index)==old_index,"INDEX_CHANGED");need(before==services(),"SERVICE_CHANGED")
        dist=stage/"dist";chunks=list((dist/"assets").glob("UnifiedTradeMonitor-*.js"))
        need(len(chunks)==1,"MONITOR_CHUNK_NOT_FOUND")
        for p in dist.rglob("*"):
            if p.is_file() and p!=dist/"index.html":
                dst=repo/"frontend/dist"/p.relative_to(dist)
                if dst.exists():need(sha(dst)==sha(p),"ASSET_COLLISION:"+str(dst))
        backup=Path(tempfile.mkdtemp(prefix="nifty-d15-monitor-backup-",dir=Path.home()))
        for rel in BASE:atomic(repo/rel,backup/rel)
        atomic(index,backup/"frontend/dist/index.html")
        print("BACKUP_DIRECTORY",backup,flush=True)
        try:
            for p in dist.rglob("*"):
                if p.is_file() and p!=dist/"index.html":
                    dst=repo/"frontend/dist"/p.relative_to(dist)
                    if not dst.exists():atomic(p,dst)
            for rel in NEW:atomic(pkg/rel,repo/rel)
            atomic(dist/"index.html",index)
            smoke(repo,chunks[0]);pins(repo,pkg,True)
            need(before==services(),"SERVICE_CHANGED")
            receipt=dict(status="D15_MONITOR_DEPLOYMENT_PASS",backup=str(backup),frontend_only=True,service_restarts=False,protected_services_unchanged=True,broker_execution_enabled=False,old_assets_retained=True)
            (backup/"receipt.json").write_text(json.dumps(receipt,indent=2))
            print("D15_MONITOR_DEPLOYMENT_PASS",json.dumps(receipt),flush=True)
        except BaseException:
            for rel in BASE:atomic(backup/rel,repo/rel)
            (repo/ADAPTER).unlink(missing_ok=True)
            atomic(backup/"frontend/dist/index.html",index)
            smoke(repo)
            print("ROLLBACK_PASS",flush=True)
            raise

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--repo",type=Path,required=True);p.add_argument("--package",type=Path,required=True)
    m=p.add_mutually_exclusive_group(required=True);m.add_argument("--check",action="store_true");m.add_argument("--apply",action="store_true")
    a=p.parse_args()
    with (Path.home()/".nifty-oi-telemetry-deploy.lock").open("a") as f:
        fcntl.flock(f,fcntl.LOCK_EX|fcntl.LOCK_NB)
        install(a.repo.resolve(),a.package.resolve(),a.apply)

if __name__=="__main__":main()
