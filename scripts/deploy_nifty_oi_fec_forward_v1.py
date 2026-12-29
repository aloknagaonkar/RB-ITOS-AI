"""Install isolated FEC observation service and read-only UI; exact pins and rollback."""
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
BASE={'backend/market_lab/nifty_three_strike_oi_api_v1.py': '6a52c42b659e700e3d3223d4aeab6c5cc4312535943199914262d23488064e59', 'backend/market_lab/nifty_oi_fec_forward_ui_v1.py': None, 'frontend/src/NiftyThreeStrikeOi.tsx': '5609a5642d5d594913fa25170ebce8ccff4c808a952efc05941a9c141c7b6c5e', 'frontend/src/niftyOiFecShadow.tsx': None}
NEW={'backend/market_lab/nifty_three_strike_oi_api_v1.py': 'b47e405949706f777493a0a53b07696d1da18ac74957a581002379c9488ed0b6', 'backend/market_lab/nifty_oi_fec_forward_ui_v1.py': '16ddc126b86f06d6f5b0354127939a7db3f3df9d450c99e8dc5f527b53ce31a3', 'frontend/src/NiftyThreeStrikeOi.tsx': 'bad555d33841f0f65e2caa8da9edac8fe385bd95adf36fb639f1f68b04c0d69a', 'frontend/src/niftyOiFecShadow.tsx': 'e1e5b0dc1a7e619ade9a45ff997d698d62ee1d8df04e017a1090acee7c2e0b38'}
WATCH={'scripts/nifty_oi_fec_forward_watch_v1.py': 'fe70f9fe066f5835808ff400a73ee9286b5227a9439660e2003ac243341560d1', 'scripts/replay_nifty_row_g8_research_v1.py': '9150f9328742ca1b8c1b17fdd24f4d8bf044d0fb8260e495cc642306e0ddc298', 'scripts/qualify_nifty_oi_confirmation_timing_v1.py': 'd064c75c0ae07c6c1e0fe1c60bc8ed6b3ee37e803020d714b222eeda002fa9e2', 'scripts/replay_nifty_row_g6_research_v1.py': '7e770c8ead32409f2b4d8982b40c111d6b99026222b671aec50bd04ed6481d3f', 'scripts/replay_nifty_row_g7_research_v1.py': 'cd6daad0434ed7c541acc637df7ca196f1775985e6761390c8193539838021b3'}
TESTS={'tests/test_nifty_oi_fec_forward_watch_v1.py': 'b721eeb2fde7477807028229478242046b573ec68650b02a783a7488de882f5d', 'tests/test_nifty_oi_fec_forward_ui_v1.py': '0262d056a5f915428ab24b71da6f7fffd102488040c4ac5cc81d27db01e25365'}
FEC="nifty-oi-fec-forward-v1.service"
IDENTITY="f12e868933dabe480c5eb2d9a5380f2e8b9377c3d4225b43f35ff61b33596d1f"
PROTECTED={
 'backend/market_lab/nifty_row_g8_forward_ui_v1.py':'b35324319b05438bd9588b9df469e7780cdf9bb745a57aae89080341a0cdcd07',
 'frontend/src/niftyOiContinuation.tsx':'f70aee8019f6ca060c4a5918c4f537c6861dab731f7ba9f80dce293bf9c6a42c',
 'frontend/src/niftyOiContinuation.css':'788e1fbf181fd686b232ede29912ed37fde0bd847d06cc1d3dfb10bfd7cbade5',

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
    return {u:ctl("show",u,"-p","MainPID,ActiveState,NRestarts,InvocationID") for u in sorted(names) if u.startswith(("hilega-","nifty-")) and u not in (API,FEC)}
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
    g8=json.loads(get("/api/nifty-three-strike-oi/continuation"))
    need(g8.get("available") is True and len(g8.get("variants",[]))==6 and g8.get("broker_execution_enabled") is False,"EXISTING_CONTINUATION_SOURCE")
    if new:
        s=json.loads(get("/api/nifty-three-strike-oi/fec"))
        need(s.get("observation_only") is True and s.get("broker_execution_enabled") is False and s.get("available") is True,"CONTINUATION_SOURCE_UNAVAILABLE")
        need(s.get("variants")==["OIP-001"],"CONTINUATION_VARIANTS")
        if chunk:need(get("/assets/"+chunk.name)==chunk.read_bytes(),"CHUNK_MISMATCH")
        print("FEC_API_PASS",s["session"],s["status"],len(s["decisions"]),flush=True)
def wait_smoke(repo,new=False,chunk=None):
    for i in range(20):
        try:smoke(repo,new,chunk);return
        except Exception as e:
            if i==19:raise
            time.sleep(2)
def install(repo,pkg,apply):
    pins(repo,pkg)
    for k,h in {**WATCH,**TESTS}.items():need(sha(pkg/k)==h,"PACKAGE_PIN_MISMATCH:"+k)
    home=Path.home()
    unit=home/".config/systemd/user"/FEC
    dest=home/".local/share/nifty-oi-fec-forward-v1"/IDENTITY
    need(not unit.exists() and not unit.is_symlink() and not dest.exists(),"FEC_INSTALL_ALREADY_EXISTS")
    need(not (repo/"data/live-observation/nifty-oi-fec-forward-v1").exists(),"FEC_STATE_ALREADY_EXISTS_REVIEW_REQUIRED")
    api_path="backend/market_lab/nifty_three_strike_oi_api_v1.py"
    current=(repo/api_path).read_bytes(); candidate=(pkg/api_path).read_bytes()
    need(candidate.startswith(current+b"\n\n@router.get(\"/api/nifty-three-strike-oi/fec\")"),"API_NOT_APPEND_ONLY")
    print("EXISTING_E08_AND_G8_ROUTES_PRESERVED",flush=True)
    before=services();smoke(repo)
    need("ActiveState=active" in before["nifty-row-g8-forward-v1.service"],"WATCHER_NOT_RUNNING")
    print("SOURCE_PINS_AND_EXISTING_HEALTH_PASS",flush=True)
    py=str(repo/".venv/bin/python")
    for k in TESTS:
        subprocess.run([py,"-B",str(pkg/k)],env={**os.environ,"PYTHONPATH":str(repo/"backend")},check=True)
    subprocess.run([py,"-I","-B","-u",str(pkg/"scripts/nifty_oi_fec_forward_watch_v1.py"),"--repo",str(repo),"--check"],check=True)
    # Compile the actual candidate source without importing live app modules.
    for k in NEW:
        if k.endswith(".py"):compile((pkg/k).read_text(),k,"exec")
    old_index=sha(repo/"frontend/dist/index.html")
    with tempfile.TemporaryDirectory(prefix="nifty-oi-fec-stage-") as tmp:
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
        backup=Path(tempfile.mkdtemp(prefix="nifty-fec-forward-backup-",dir=Path.home()))
        for k,h in BASE.items():
            if h is not None:atomic(repo/k,backup/k)
        atomic(repo/"frontend/dist/index.html",backup/"frontend/dist/index.html")
        print("BACKUP_DIRECTORY",backup,flush=True)
        api_changed=False
        fec_created=False
        try:
            dest.mkdir(parents=True)
            fec_created=True
            for k in WATCH:atomic(pkg/k,dest/Path(k).name)
            unit.parent.mkdir(parents=True,exist_ok=True)
            unit_text=(
                "[Unit]\nDescription=Independent OIP-001 FEC observation-only worker\nAfter=default.target\n"
                "[Service]\nType=simple\nWorkingDirectory="+str(repo)+"\n"
                "ExecStart="+py+" -I -B -u "+str(dest/"nifty_oi_fec_forward_watch_v1.py")+" --repo "+str(repo)+"\n"
                "Restart=on-failure\nRestartSec=5\nUMask=0077\nNoNewPrivileges=yes\n"
                "[Install]\nWantedBy=default.target\n")
            # No default.target ordering cycle: WantedBy already schedules startup.
            unit_text=unit_text.replace("After=default.target\n","")
            with unit.open("x") as f:f.write(unit_text)
            ctl("daemon-reload")
            ctl("enable","--now",FEC)
            need("ActiveState=active" in ctl("show",FEC,"-p","ActiveState"),"FEC_NOT_ACTIVE")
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
            need("ActiveState=active" in ctl("show",FEC,"-p","ActiveState"),"FEC_NOT_ACTIVE")
            receipt=dict(status="DEPLOYMENT_PASS",backup=str(backup),restarted_only=API,new_service=FEC,
                         watcher_unchanged=True,protected_services_unchanged=True,broker_execution_enabled=False)
            (backup/"receipt.json").write_text(json.dumps(receipt,indent=2))
            print("DEPLOYMENT_PASS",json.dumps(receipt),flush=True)
        except BaseException:
            if fec_created:
                try:
                    if unit.exists():ctl("disable","--now",FEC)
                except Exception as e:print("FEC_STOP_REVIEW_REQUIRED",type(e).__name__,flush=True)
                unit.unlink(missing_ok=True)
                try:ctl("daemon-reload")
                except Exception as e:print("DAEMON_RELOAD_REVIEW_REQUIRED",type(e).__name__,flush=True)
                    # Preserve any observation state and installed package for review.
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
