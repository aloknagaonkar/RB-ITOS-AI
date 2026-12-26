"""Deploy only the standalone quadrant layout; no service or DB operations."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
from datetime import datetime
from urllib.request import urlopen

PINS = {
    "src/NiftyThreeStrikeOi.tsx": ("4df71b2ab8dd870d673844a97aaaa07fc4daf90d627e89f56237105f6e5bae62", "69fe77f9e4a80b573dbc184f8b102c773871db50bd80f477b374980ba536b909"),
    "src/niftyThreeStrikeOi.css": ("6cd0f729532692a764d48211627ff10ed1b7c18d342abfee3ebc03d605114700", "37112f8931e20f85f294c6d78bcef5a150d4e9c626453240e0db89448829447a"),
}
def need(ok, message):
    if not ok:
        raise RuntimeError(message)

def sha(p):
    need(p.is_file() and not p.is_symlink(), "NOT_REGULAR: "+str(p))
    return hashlib.sha256(p.read_bytes()).hexdigest()

def atomic(source, target):
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(prefix=".quadrant-", dir=target.parent)
    os.close(fd)
    try:
        shutil.copy2(source, name)
        os.replace(name, target)
    finally:
        Path(name).unlink(missing_ok=True)

def services():
    output = subprocess.check_output(["systemctl","--user","list-units","--type=service","--state=running","--no-legend","--plain"], text=True)
    units = sorted(line.split()[0] for line in output.splitlines() if line.strip())
    return {u:subprocess.check_output(["systemctl","--user","show",u,"-p","MainPID,ActiveState,NRestarts","--value"],text=True) for u in units if u.startswith(("hilega-","nifty-"))}

def get(path):
    with urlopen("http://127.0.0.1:8123"+path, timeout=15) as r:
        need(r.status==200,"HTTP_NOT_OK: "+path)
        return r.read()

def verify_page(index):
    need(json.loads(get("/api/health")).get("execution")=="not_enabled","EXECUTION_NOT_DISABLED")
    page=get("/nifty-three-strike-oi")
    need(page==index.read_bytes(),"SERVED_INDEX_MISMATCH")
    for path in re.findall(rb'(?:src|href)="(/assets/[^"]+)"',page):
        get(path.decode())
    print("HTTP_HEALTH_AND_PAGE_PASS",flush=True)

def install(repo, package, apply):
    live, candidate = repo/"frontend", package/"frontend"
    for rel,(before,after) in PINS.items():
        need(sha(live/rel)==before,"BASELINE_MISMATCH: "+rel)
        need(sha(candidate/rel)==after,"CANDIDATE_MISMATCH: "+rel)
    print("EXACT_SOURCE_PINS_PASS",flush=True)
    verify_page(live/"dist/index.html")
    baseline=services()
    need("hilega-api.service" in baseline and "nifty-three-strike-oi-worker.service" in baseline,"REQUIRED_SERVICE_NOT_RUNNING")
    backup=Path(tempfile.mkdtemp(prefix="nifty-quadrant-layout-backup-"+datetime.now().strftime("%Y%m%d-%H%M%S")+"-",dir=Path.home()))
    for rel in PINS:
        (backup/rel).parent.mkdir(parents=True,exist_ok=True)
        shutil.copy2(live/rel,backup/rel)
    shutil.copytree(live/"dist",backup/"dist")
    print("BACKUP_DIRECTORY:",backup,flush=True)
    with tempfile.TemporaryDirectory(prefix="nifty-quadrant-layout-") as tmp:
        stage=Path(tmp)/"frontend"
        shutil.copytree(live,stage,ignore=shutil.ignore_patterns("node_modules","dist",".git","*.tsbuildinfo"))
        for rel in PINS:
            shutil.copy2(candidate/rel,stage/rel)
        subprocess.run(["npm","ci","--no-audit","--no-fund"],cwd=stage,check=True)
        subprocess.run(["npm","run","build"],cwd=stage,check=True)
        new_dist=stage/"dist"
        need((new_dist/"index.html").is_file(),"MISSING_BUILD_INDEX")
        print("STAGED_FRONTEND_BUILD_PASS",flush=True)
        if not apply:
            return
        for rel,(before,_) in PINS.items():
            need(sha(live/rel)==before,"LIVE_SOURCE_CHANGED: "+rel)
        need(sha(live/"dist/index.html")==sha(backup/"dist/index.html"),"LIVE_INDEX_CHANGED")
        need(services()==baseline,"SERVICE_STATE_CHANGED")
        files=[p for p in new_dist.rglob("*") if p.is_file() and p.name!="index.html"]
        for p in files:
            dst=live/"dist"/p.relative_to(new_dist)
            if dst.exists():
                need(sha(dst)==sha(p),"ASSET_COLLISION: "+str(dst))
        try:
            # Add hashed assets first; old tabs retain access to the previous bundles.
            for p in files:
                dst=live/"dist"/p.relative_to(new_dist)
                if not dst.exists():
                    atomic(p,dst)
            for rel in PINS:
                atomic(candidate/rel,live/rel)
            atomic(new_dist/"index.html",live/"dist/index.html")
            verify_page(live/"dist/index.html")
            need(services()==baseline,"SERVICE_STATE_CHANGED")
            for rel,(_,after) in PINS.items():
                need(sha(live/rel)==after,"POST_SOURCE_MISMATCH: "+rel)
        except BaseException:
            for rel in PINS:
                atomic(backup/rel,live/rel)
            atomic(backup/"dist/index.html",live/"dist/index.html")
            verify_page(live/"dist/index.html")
            print("ROLLBACK_PASS — old assets retained",flush=True)
            raise
    print("DEPLOYMENT_PASS",json.dumps({"backup":str(backup),"frontend_only":True,"service_restarts":False,"protected_services_unchanged":True,"old_assets_retained":True,"files":{rel:sha(live/rel) for rel in PINS}}),flush=True)

if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("--repo",type=Path,required=True)
    p.add_argument("--package",type=Path,required=True)
    p.add_argument("--apply",action="store_true")
    a=p.parse_args()
    install(a.repo.resolve(),a.package.resolve(),a.apply)
