"""Qualify/install MRPE scoped visuals only, on the existing port 8123."""
import argparse
import fcntl
import hashlib
import json
import os
from pathlib import Path
import runpy
import shutil
import subprocess
import tempfile

COMPONENT="frontend/src/NiftyOiMrpePanel.tsx"
CSS="frontend/src/NiftyOiMrpePanel.css"
INDEX="frontend/dist/index.html"
APP="frontend/src/App.tsx"
HELPER="scripts/deploy_nifty_oi_mrpe_sameport_v1.py"
BASE="f831267e8641e5f88ef7f71138962e8e5a8435db"
APP_SHA="8edbcbb5e79ce21f0a32b78c200c68049426ca330e65fa81fd6d76ead00447e7"
PINS={COMPONENT:"6d3e85bf20a4d3e02126072627fc011c427562a5",CSS:"2e0e2a0d1850b2adbb00e67a07c30280edd07e5e"}
HELPER_SHA="8e0607143375b9d01b4335c59a31652da57aed341b36e68b5cc9e0c52718398a"

def need(ok,msg):
    if not ok:raise RuntimeError(msg)
def raw(p):
    need(p.is_file() and not p.is_symlink() and not any(q.is_symlink() for q in p.parents),"REGULAR_FILE_REQUIRED:"+str(p))
    return p.read_bytes()
def sha(p):return hashlib.sha256(raw(p)).hexdigest()
def blob(p):
    b=raw(p);return hashlib.sha1(f"blob {len(b)}\0".encode()+b).hexdigest()
def pins(repo,pkg):
    need(blob(repo/COMPONENT)==BASE,"LIVE_COMPONENT_PIN_MISMATCH")
    need(sha(repo/APP)==APP_SHA,"LIVE_APP_PIN_MISMATCH")
    need(not (repo/CSS).exists() and not (repo/CSS).is_symlink(),"CSS_ALREADY_EXISTS")
    for k,h in PINS.items():need(blob(pkg/k)==h,"PACKAGE_PIN_MISMATCH:"+k)
    need(sha(pkg/HELPER)==HELPER_SHA,"SMOKE_HELPER_PIN_MISMATCH")
def install(repo,pkg,apply):
    pins(repo,pkg)
    h=runpy.run_path(str(pkg/HELPER))
    def services():
        return {**h["services"](),**{u:h["ctl"]("show",u,"-p","MainPID,ActiveState,NRestarts,InvocationID") for u in ("hilega-api.service","nifty-oi-mrpe-v1.service")}}
    before=services()
    for u in ("hilega-api.service","nifty-oi-mrpe-v1.service"):
        need("ActiveState=active" in before[u],"REQUIRED_SERVICE_NOT_ACTIVE:"+u)
    h["smoke"](repo,True)
    old_index=blob(repo/INDEX)
    print("MRPE_VISUAL_EXACT_SOURCE_PINS_AND_HEALTH_PASS",flush=True)
    with tempfile.TemporaryDirectory(prefix="mrpe-visual-stage-") as tmp:
        stage=Path(tmp)/"frontend"
        shutil.copytree(repo/"frontend",stage,ignore=shutil.ignore_patterns("node_modules","dist",".git","*.tsbuildinfo"))
        for k in PINS:shutil.copy2(pkg/k,stage/Path(k).relative_to("frontend"))
        subprocess.run(["npm","ci","--no-audit","--no-fund"],cwd=stage,check=True)
        subprocess.run(["npm","run","build"],cwd=stage,check=True)
        dist=stage/"dist"
        chunks=[]
        for ext in ("js","css"):
            files=list((dist/"assets").glob("NiftyOiMrpePanel-*."+ext))
            need(len(files)==1,"MRPE_CHUNK_MISSING:"+ext);chunks.extend(files)
        need(b"mrpe-regime-bearish" in chunks[1].read_bytes(),"SCOPED_STYLE_MISSING")
        need(blob(repo/INDEX)==old_index and services()==before,"LIVE_STATE_CHANGED_DURING_BUILD")
        print("MRPE_VISUAL_STAGED_FRONTEND_BUILD_PASS",flush=True)
        if not apply:
            print("MRPE_VISUAL_READ_ONLY_QUALIFICATION_PASS",flush=True);return
        pins(repo,pkg)
        # Do not overwrite any existing hashed assets; retain old bundles for open browsers.
        assets=[p for p in dist.rglob("*") if p.is_file() and p!=dist/"index.html"]
        for p in assets:
            target=repo/"frontend/dist"/p.relative_to(dist)
            if target.exists() or target.is_symlink():need(blob(target)==blob(p),"ASSET_COLLISION:"+str(target))
        backup=Path(tempfile.mkdtemp(prefix="nifty-mrpe-visual-backup-",dir=Path.home()))
        for k in (COMPONENT,INDEX):h["atomic"](repo/k,backup/k)
        print("BACKUP_DIRECTORY",backup,flush=True)
        try:
            need(blob(repo/INDEX)==old_index and services()==before,"LIVE_STATE_CHANGED_BEFORE_SWITCH")
            for p in assets:
                target=repo/"frontend/dist"/p.relative_to(dist)
                if not target.exists():h["atomic"](p,target)
            for k in PINS:h["atomic"](pkg/k,repo/k)
            h["atomic"](dist/"index.html",repo/INDEX)
            h["smoke"](repo,True)
            for p in chunks:need(h["get"]("/assets/"+p.name)==p.read_bytes(),"MRPE_ASSET_NOT_SERVED:"+p.name)
            need(services()==before,"SERVICE_CHANGED")
            result=dict(status="MRPE_VISUAL_DEPLOYMENT_PASS",backup=str(backup),frontend_only=True,service_restarts=False,protected_services_unchanged=True,old_assets_retained=True,broker_execution_enabled=False,files=PINS)
            (backup/"receipt.json").write_text(json.dumps(result,indent=2))
            print(json.dumps(result),flush=True)
        except BaseException:
            for k in (COMPONENT,INDEX):h["atomic"](backup/k,repo/k)
            (repo/CSS).unlink(missing_ok=True)
            h["smoke"](repo,True)
            print("MRPE_VISUAL_ROLLBACK_PASS; hashed assets retained",flush=True)
            raise
def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument("--repo",type=Path,required=True);p.add_argument("--package",type=Path,required=True)
    m=p.add_mutually_exclusive_group(required=True);m.add_argument("--check",action="store_true");m.add_argument("--apply",action="store_true");a=p.parse_args()
    with (Path.home()/".nifty-oi-mrpe-sameport-deploy.lock").open("a") as f:
        fcntl.flock(f,fcntl.LOCK_EX|fcntl.LOCK_NB);install(a.repo.resolve(),a.package.resolve(),a.apply)
if __name__=="__main__":main()
