"""Deploy additive read-only continuation UI, with exact source pins and rollback."""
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
from urllib.request import build_opener, ProxyHandler

API="hilega-api.service"
BASE={
 "backend/market_lab/nifty_three_strike_oi_api_v1.py":"e8c02e9f126aac0d4588f4f7ecd3490b75dd3412d7efccaa98ded437ababaaec",
 "backend/market_lab/nifty_row_g8_forward_ui_v1.py":None,
 "frontend/src/NiftyThreeStrikeOi.tsx":"6e925a0cd87ad8a7cc87fa5dfa2db17043545511237595631562d5652eb69902",
 "frontend/src/niftyOiContinuation.tsx":None,
 "frontend/src/niftyOiContinuation.css":None,
}
NEW={
 "backend/market_lab/nifty_three_strike_oi_api_v1.py":"6a52c42b659e700e3d3223d4aeab6c5cc4312535943199914262d23488064e59",
 "backend/market_lab/nifty_row_g8_forward_ui_v1.py":"b35324319b05438bd9588b9df469e7780cdf9bb745a57aae89080341a0cdcd07",
 "frontend/src/NiftyThreeStrikeOi.tsx":"5609a5642d5d594913fa25170ebce8ccff4c808a952efc05941a9c141c7b6c5e",
 "frontend/src/niftyOiContinuation.tsx":"f70aee8019f6ca060c4a5918c4f537c6861dab731f7ba9f80dce293bf9c6a42c",
 "frontend/src/niftyOiContinuation.css":"788e1fbf181fd686b232ede29912ed37fde0bd847d06cc1d3dfb10bfd7cbade5",
}
PROTECTED={
 "backend/market_lab/nifty_three_strike_oi_service_v1.py":"7477ebda2343cda61d333012599f45d7ae98b754cb32c2e69c7dfd856ac1e720",
 "backend/market_lab/nifty_oi_row_f_shadow_v1.py":"9e0e55b07ee954cee0e9fe3f41d406dfe582a8aa775c1a5b3dc60cf49934fc9a",
 "backend/market_lab/nifty_oi_quadrant_v1.py":"7e322f1b3c14d8bac0d61aa5f3a0ff93937b061d45429daef6422e6ca875932a",
 "frontend/src/niftyOiShadowStages.ts":"e174a0d32d8044f15f9081234edae8aad51d158e891adc2c80626ac90acd90bf",
}
def need(ok,msg):
    if not ok:raise RuntimeError(msg)
def sha(p):
    need(p.is_file() and not p.is_symlink(),"NOT_REGULAR:"+str(p))
    return hashlib.sha256(p.read_bytes()).hexdigest()
def pins(repo,pkg,installed=False):
    for k,h in BASE.items():
        p=repo/k
        if h is None and not installed:need(not p.exists() and not p.is_symlink(),"ALREADY_EXISTS:"+k)
        else:need(sha(p)==(NEW[k] if installed else h),"LIVE_PIN_MISMATCH:"+k)
        need(sha(pkg/k)==NEW[k],"PACKAGE_PIN_MISMATCH:"+k)
    for k,h in PROTECTED.items():need(sha(repo/k)==h,"PROTECTED_PIN_MISMATCH:"+k)
def atomic(src,dst):
    dst.parent.mkdir(parents=True,exist_ok=True)
    fd,tmp=tempfile.mkstemp(prefix=".oi-cont-",dir=dst.parent);os.close(fd)
    try:
        shutil.copy2(src,tmp)
        with open(tmp,"rb") as f:os.fsync(f.fileno())
        os.replace(tmp,dst)
    finally:Path(tmp).unlink(missing_ok=True)
def ctl(*args):
    return subprocess.check_output(["systemctl","--user",*args],text=True,timeout=60)
def services():
    names={l.split()[0] for l in ctl("list-units","--type=service","--state=running","--plain","--no-legend").splitlines() if l.strip()}
    names.update((API,"nifty-row-g8-forward-v1.service","nifty-three-strike-oi-worker.service","hilega-e08-lifecycle-v1.service","hilega-upstox-sandbox.service"))
    return {u:ctl("show",u,"-p","MainPID,ActiveState,NRestarts,InvocationID") for u in sorted(names) if u.startswith(("hilega-","nifty-")) and u!=API}
def get(route):
    with build_opener(ProxyHandler({})).open("http://127.0.0.1:8123"+route,timeout=15) as r:
        return r.read()
def smoke(repo,new=False,chunk=None):
    need(json.loads(get("/api/health"))=={"status":"ok","execution":"not_enabled"},"API_SAFETY")
    need(get("/nifty-three-strike-oi")== (repo/"frontend/dist/index.html").read_bytes(),"INDEX_MISMATCH")
    need(isinstance(json.loads(get("/api/nifty-three-strike-oi/data")).get("rows"),list),"OI_DATA")
    t=json.loads(get("/api/nifty-three-strike-oi/trades"))
    need(t.get("observation_only") is True and t.get("execution_enabled") is False,"TRADE_SAFETY")
    need("status" in json.loads(get("/api/live-shadow/hilega-rsi-two-route/e08/combined-live/status")),"E08_STATUS")
    if new:
        s=json.loads(get("/api/nifty-three-strike-oi/continuation"))
        need(s.get("observation_only") is True and s.get("broker_execution_enabled") is False and s.get("available") is True,"CONTINUATION_SOURCE_UNAVAILABLE")
        need(len(s.get("variants",[]))==6,"CONTINUATION_VARIANTS")
        if chunk:need(get("/assets/"+chunk.name)==chunk.read_bytes(),"CHUNK_MISMATCH")
        print("CONTINUATION_API_PASS",s["session"],s["status"],len(s["decisions"]),flush=True)
def wait_smoke(repo,new=False,chunk=None):
    for i in range(20):
        try:smoke(repo,new,chunk);return
        except Exception as e:
            if i==19:raise
            time.sleep(2)
def install(repo,pkg,apply):
    pins(repo,pkg)
    need(sha(pkg/'tests/test_nifty_row_g8_forward_ui_v1.py')=='ed953a3d99716b8c1d8f20a09edeca048f9f6f0a8343dd181ab1d768154a7254','TEST_PIN_MISMATCH')
    api_path="backend/market_lab/nifty_three_strike_oi_api_v1.py"
    current=(repo/api_path).read_bytes(); candidate=(pkg/api_path).read_bytes()
    need(candidate.startswith(current+b"\n\n@router.get(\"/api/nifty-three-strike-oi/continuation\")"),"API_NOT_APPEND_ONLY")
    print("EXISTING_E08_OHLC_ROUTE_PRESERVED",flush=True)
    before=services();smoke(repo)
    need("ActiveState=active" in before["nifty-row-g8-forward-v1.service"],"WATCHER_NOT_RUNNING")
    print("SOURCE_PINS_AND_EXISTING_HEALTH_PASS",flush=True)
    subprocess.run([str(repo/".venv/bin/python"),"-I","-B",str(pkg/"tests/test_nifty_row_g8_forward_ui_v1.py")],check=True)
    # Compile the actual candidate source without importing live app modules.
    for k in NEW:
        if k.endswith(".py"):compile((pkg/k).read_text(),k,"exec")
    old_index=sha(repo/"frontend/dist/index.html")
    with tempfile.TemporaryDirectory(prefix="nifty-oi-continuation-stage-") as tmp:
        stage=Path(tmp)/"frontend"
        shutil.copytree(repo/"frontend",stage,ignore=shutil.ignore_patterns("node_modules","dist",".git","*.tsbuildinfo"))
        for k in NEW:
            if k.startswith("frontend/"):shutil.copy2(pkg/k,stage/Path(k).relative_to("frontend"))
        subprocess.run(["npm","ci","--no-audit","--no-fund"],cwd=stage,check=True)
        subprocess.run(["npm","run","build"],cwd=stage,check=True)
        print("STAGED_FRONTEND_BUILD_PASS",flush=True)
        if not apply:return
        pins(repo,pkg);need(before==services(),"PROTECTED_SERVICE_CHANGED")
        need(sha(repo/"frontend/dist/index.html")==old_index,"INDEX_CHANGED")
        dist=stage/"dist"
        chunks=list((dist/"assets").glob("NiftyThreeStrikeOi-*.js"))
        need(len(chunks)==1,"OI_CHUNK_NOT_FOUND")
        for p in dist.rglob("*"):
            if p.is_file() and p!=dist/"index.html":
                dst=repo/"frontend/dist"/p.relative_to(dist)
                if dst.exists():need(sha(dst)==sha(p),"ASSET_COLLISION:"+str(dst))
        backup=Path(tempfile.mkdtemp(prefix="nifty-continuation-ui-backup-",dir=Path.home()))
        for k,h in BASE.items():
            if h is not None:atomic(repo/k,backup/k)
        atomic(repo/"frontend/dist/index.html",backup/"frontend/dist/index.html")
        print("BACKUP_DIRECTORY",backup,flush=True)
        api_changed=False
        try:
            for p in dist.rglob("*"):
                if p.is_file() and p!=dist/"index.html":
                    dst=repo/"frontend/dist"/p.relative_to(dist)
                    if not dst.exists():atomic(p,dst)
            for k in NEW:atomic(pkg/k,repo/k)
            api_changed=True
            ctl("restart",API)
            wait_smoke(repo,True)
            atomic(dist/"index.html",repo/"frontend/dist/index.html")
            smoke(repo,True,chunks[0])
            pins(repo,pkg,True)
            need(before==services(),"PROTECTED_SERVICE_CHANGED")
            receipt=dict(status="DEPLOYMENT_PASS",backup=str(backup),restarted_only=API,
                         watcher_unchanged=True,protected_services_unchanged=True,broker_execution_enabled=False)
            (backup/"receipt.json").write_text(json.dumps(receipt,indent=2))
            print("DEPLOYMENT_PASS",json.dumps(receipt),flush=True)
        except BaseException:
            for k,h in BASE.items():
                if h is None:(repo/k).unlink(missing_ok=True)
                else:atomic(backup/k,repo/k)
            atomic(backup/"frontend/dist/index.html",repo/"frontend/dist/index.html")
            if api_changed:ctl("restart",API)
            wait_smoke(repo)
            print("ROLLBACK_PASS",flush=True)
            raise
def main():
    p=argparse.ArgumentParser()
    p.add_argument("--repo",type=Path,required=True);p.add_argument("--package",type=Path,required=True)
    g=p.add_mutually_exclusive_group(required=True);g.add_argument("--check",action="store_true");g.add_argument("--apply",action="store_true")
    a=p.parse_args();os.umask(0o077)
    def interrupted(signum,frame):raise KeyboardInterrupt("signal "+str(signum))
    signal.signal(signal.SIGTERM,interrupted)
    with (Path.home()/".nifty-row-f-deploy.lock").open("a") as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        install(a.repo.resolve(),a.package.resolve(),a.apply)
if __name__=="__main__":main()
