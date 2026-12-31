"""Install independent adaptive observation worker + existing OI page. No broker actions."""
import argparse,fcntl,hashlib,json,os,shutil,subprocess,tempfile,time
from datetime import datetime,time as dt_time
from pathlib import Path
from urllib.request import build_opener,ProxyHandler
from zoneinfo import ZoneInfo

API="backend/market_lab/nifty_three_strike_oi_api_v1.py"
PAGE="frontend/src/NiftyThreeStrikeOi.tsx"
MODULE="backend/market_lab/nifty_oi_d15_ui_v1.py"
COMPONENT="frontend/src/NiftyOiD15Panel.tsx"
WORKER="scripts/nifty_oi_d15_forward_v1.py"
TEST="tests/test_nifty_oi_d15_forward_v1.py"
UNIT="nifty-oi-d15-forward-v1.service"
API_UNIT="hilega-api.service"
BASE={API:"8b68539347cdef2b66fd7c7a70c9502764f061dd6cf52f89bc3625d988927afa",PAGE:"cf36ce986b0fffa52e6581c7cbb04b5d5c729fe9e06a8167a04c4b6f6ae60240"}
PINS={
    'scripts/nifty_oi_d15_forward_v1.py':'9e89222c8c062061d193fd1104126aebb3e930cfd92d5c97df1bce3ed1db9845',
    'backend/market_lab/nifty_oi_d15_ui_v1.py':'b7064745718c7080029a2eaa990a813271f475c65149bdaeb1ebb916fd3ac93e',
    'frontend/src/NiftyOiD15Panel.tsx':'9ad365442afe82ad8e3a13e43aba26e09ff8982e96d7c110d2debb454b985390',
    'tests/test_nifty_oi_d15_forward_v1.py':'0b501732a4e9fc403b9f2da7b7f83410de30725c366c984117234c1050fcabdd',
    'tests/test_nifty_oi_fcw_lifecycle_v1.py':'ab5510316b122be57339d05e368a5efb12bbbf2e8bf6e1c96fc0259d8df02c86',
    'scripts/nifty_oi_fcw_lifecycle_v1.py':'303bc14b4758986783dbec4d4a938df10a1d1b9f0d5907b311652209a7b553a4',
    'scripts/research_nifty_oi_fec_cec_independent_v1.py':'208be9c6b278726080807a097a15917bc2af00e0776d25f910130d1a2c1957ff',
    'scripts/replay_nifty_row_g8_research_v1.py':'9150f9328742ca1b8c1b17fdd24f4d8bf044d0fb8260e495cc642306e0ddc298',
    'scripts/qualify_nifty_oi_confirmation_timing_v1.py':'d064c75c0ae07c6c1e0fe1c60bc8ed6b3ee37e803020d714b222eeda002fa9e2',
}
def need(ok,msg):
    if not ok:raise RuntimeError(msg)
def sha(p):
    need(p.is_file() and not p.is_symlink(),"REGULAR_FILE_REQUIRED:"+str(p));return hashlib.sha256(p.read_bytes()).hexdigest()
def pins(repo,pkg):
    for k,h in BASE.items():need(sha(repo/k)==h,"LIVE_SOURCE_PIN_MISMATCH:"+k)
    for k,h in PINS.items():need(sha(pkg/k)==h,"PACKAGE_SOURCE_PIN_MISMATCH:"+k)
    for k in (MODULE,COMPONENT):need(not (repo/k).exists() and not (repo/k).is_symlink(),"ALREADY_EXISTS:"+k)
def patch_api(s):
    need('"/api/nifty-three-strike-oi/adaptive"' not in s,"ROUTE_EXISTS")
    return s+'''

@router.get("/api/nifty-three-strike-oi/adaptive")
def adaptive_shadow(session_date: str | None = None):
    from .nifty_oi_d15_ui_v1 import view
    from fastapi.responses import JSONResponse
    try:
        return JSONResponse(view(session_date),headers={"Cache-Control":"no-store"})
    except ValueError:
        raise HTTPException(422,"Invalid IST session date") from None
'''
def replace(s,old,new):
    need(s.count(old)==1,"PAGE_PATCH_ANCHOR:"+old[:80]);return s.replace(old,new)
def patch_page(s):
    s="import NiftyOiD15Panel from './NiftyOiD15Panel'\n"+s
    s=replace(s,'<label>Base strike (locked)', '<label>Legacy comparison · base strike (locked)')
    s=replace(s,'<div className="oi-strategy-grid"><Walls','<NiftyOiD15Panel sessionDate={replayDate}/>\n    <h3>Locked comparison · independent FEC / CEC</h3>\n    <div className="oi-strategy-grid"><Walls')
    return s
def ctl(*args):return subprocess.check_output(["systemctl","--user",*args],text=True,timeout=60)
def services():
    names={l.split()[0] for l in ctl("list-units","--type=service","--state=running","--plain","--no-legend").splitlines() if l.strip()}
    names.update(("nifty-oi-cec-forward-v1.service","nifty-oi-fec-forward-v1.service","nifty-three-strike-oi-worker.service","nifty-row-g8-forward-v1.service","nifty-oi-mrpe-v1.service","hilega-e08-lifecycle-v1.service","hilega-upstox-sandbox.service"))
    return {u:ctl("show",u,"-p","MainPID,ActiveState,NRestarts,InvocationID") for u in sorted(names) if u.startswith(("hilega-","nifty-")) and u not in (API_UNIT,UNIT)}
def get(route):
    with build_opener(ProxyHandler({})).open("http://127.0.0.1:8123"+route,timeout=20) as r:return r.read()
def smoke(repo,new=False):
    need(json.loads(get("/api/health"))=={"status":"ok","execution":"not_enabled"},"API_SAFETY")
    need(get("/nifty-three-strike-oi")== (repo/"frontend/dist/index.html").read_bytes(),"OI_PAGE")
    t=json.loads(get("/api/nifty-three-strike-oi/trades"));need(t.get("observation_only") is True and t.get("execution_enabled") is False,"TRADE_SAFETY")
    for r in ("continuation","fec","cec","mrpe","entry-attribution"):
        v=json.loads(get("/api/nifty-three-strike-oi/"+r));need(v.get("broker_execution_enabled") is False,"EXISTING_OI_SAFETY:"+r)
    need("status" in json.loads(get("/api/live-shadow/hilega-rsi-two-route/e08/combined-live/status")),"E08_STATUS")
    if new:
        s=json.loads(get("/api/nifty-three-strike-oi/adaptive"))
        need(s.get("model")=="NIFTY_OI_D15_FORWARD_V1" and s.get("available") is True and s.get("observation_only") is True and s.get("broker_execution_enabled") is False,"ADAPTIVE_API_SAFETY")
        print("D15_8123_API_PASS",s["session"],s["status"],flush=True)
def wait_smoke(repo,new=False):
    for i in range(20):
        try:smoke(repo,new);return
        except Exception:
            if i==19:raise
            time.sleep(2)
def atomic(src,dst):
    dst.parent.mkdir(parents=True,exist_ok=True)
    fd,tmp=tempfile.mkstemp(prefix=".d15-",dir=dst.parent);os.close(fd)
    try:shutil.copy2(src,tmp);os.replace(tmp,dst)
    finally:Path(tmp).unlink(missing_ok=True)
def launch(py,folder,repo,state):
    subprocess.run([str(py),"-I","-B","-u","-c","import sys,runpy; from pathlib import Path; p=Path(sys.argv[1]); sys.path.insert(0,str(p.parent)); sys.argv=sys.argv[1:]; runpy.run_path(str(p),run_name='__main__')",str(folder/"nifty_oi_d15_forward_v1.py"),"--repo",str(repo),"--state-dir",str(state),"--check"],check=True,timeout=60)
def outside():
    n=datetime.now(ZoneInfo("Asia/Kolkata"));need(n.weekday()>=5 or not dt_time(9,5)<=n.time()<=dt_time(15,35),"OUTSIDE_MARKET_INSTALL_REQUIRED")
def install(repo,pkg,apply):
    home=Path.home();dest=home/".local/share/nifty-oi-d15-forward-v1";state=home/".local/state/nifty-oi-d15-forward-v1";unit=home/".config/systemd/user"/UNIT;py=repo/".venv/bin/python"
    need(all(not p.exists() and not p.is_symlink() for p in (dest,state,unit)),"EXISTING_INSTALL_REFUSE_OVERWRITE")
    need(all(not any(c.isspace() or c in ("%",chr(39),chr(92),chr(34)) for c in str(p)) for p in (repo,dest,state,py)),"INVALID_SERVICE_PATH")
    pins(repo,pkg);before=services();smoke(repo)
    print("D15_SOURCE_PINS_AND_HEALTH_PASS",flush=True)
    for name in ("test_nifty_oi_d15_forward_v1","test_nifty_oi_fcw_lifecycle_v1"):
        subprocess.run([str(py),"-B","-m","unittest","discover","-s",str(pkg/"tests"),"-p",name+".py"],check=True)
    launch(py,pkg/"scripts",repo,state)
    old_index=sha(repo/"frontend/dist/index.html")
    with tempfile.TemporaryDirectory(prefix="nifty-d15-stage-") as d:
        d=Path(d);stage=d/"frontend"
        shutil.copytree(repo/"frontend",stage,ignore=shutil.ignore_patterns("node_modules","dist",".git","*.tsbuildinfo"))
        (stage/"src/NiftyThreeStrikeOi.tsx").write_text(patch_page((repo/PAGE).read_text()))
        shutil.copy2(pkg/COMPONENT,stage/"src/NiftyOiD15Panel.tsx")
        new_api=d/"api.py";new_api.write_text(patch_api((repo/API).read_text()));compile(new_api.read_text(),API,"exec")
        subprocess.run(["npm","ci","--no-audit","--no-fund"],cwd=stage,check=True)
        subprocess.run(["npm","run","build"],cwd=stage,check=True)
        dist=stage/"dist";need(len(list((dist/"assets").glob("NiftyThreeStrikeOi-*.js")))==1,"OI_CHUNK_MISSING")
        print("D15_STAGED_FRONTEND_BUILD_PASS",flush=True)
        if not apply:print("D15_READ_ONLY_QUALIFICATION_PASS",flush=True);return
        outside();pins(repo,pkg);need(before==services(),"PROTECTED_SERVICE_CHANGED");need(sha(repo/"frontend/dist/index.html")==old_index,"INDEX_CHANGED")
        for p in dist.rglob("*"):
            if p.is_file() and p!=dist/"index.html":
                target=repo/"frontend/dist"/p.relative_to(dist)
                if target.exists():need(sha(target)==sha(p),"ASSET_COLLISION:"+str(target))
        backup=Path(tempfile.mkdtemp(prefix="nifty-d15-backup-",dir=home))
        for k in (*BASE,"frontend/dist/index.html"):atomic(repo/k,backup/k)
        print("BACKUP_DIRECTORY",backup,flush=True)
        unit_written=False;api_changed=False;dest_created=False
        try:
            dest.mkdir(parents=True,mode=0o700);dest_created=True;state.mkdir(parents=True,mode=0o700)
            for k in PINS:
                if k.startswith("scripts/"):atomic(pkg/k,dest/k)
            unit.parent.mkdir(parents=True,exist_ok=True)
            unit_text=f"""[Unit]
Description=NIFTY independent D15 adaptive shadow
[Service]
Type=simple
WorkingDirectory={dest}
ExecStart={py} -I -B -u -c "import sys,runpy; sys.path.insert(0,'{dest}/scripts'); runpy.run_path('{dest}/scripts/nifty_oi_d15_forward_v1.py',run_name='__main__')" --repo {repo} --state-dir {state}
UMask=0077
Nice=15
CPUQuota=25%
MemoryMax=512M
NoNewPrivileges=yes
Restart=on-failure
RestartSec=10
[Install]
WantedBy=default.target
"""
            with unit.open("x") as f:unit_written=True;f.write(unit_text)
            ctl("daemon-reload");ctl("enable","--now",UNIT)
            for _ in range(20):
                today=datetime.now(ZoneInfo("Asia/Kolkata")).date().isoformat()
                try:
                    s=json.loads((state/f"session_{today}.json").read_text())
                    if s.get("model")=="NIFTY_OI_D15_FORWARD_V1" and s.get("broker_execution_enabled") is False and s.get("observation_only") is True:break
                except (OSError,ValueError):pass
                time.sleep(1)
            else:raise RuntimeError("D15_HEADLESS_NOT_READY")
            for p in dist.rglob("*"):
                if p.is_file() and p!=dist/"index.html":
                    target=repo/"frontend/dist"/p.relative_to(dist)
                    if not target.exists():atomic(p,target)
            atomic(new_api,repo/API);api_changed=True
            atomic(pkg/MODULE,repo/MODULE);atomic(stage/"src/NiftyThreeStrikeOi.tsx",repo/PAGE);atomic(pkg/COMPONENT,repo/COMPONENT)
            ctl("restart",API_UNIT);wait_smoke(repo,True)
            atomic(dist/"index.html",repo/"frontend/dist/index.html");smoke(repo,True)
            chunk=next((dist/"assets").glob("NiftyThreeStrikeOi-*.js"))
            need(get("/assets/"+chunk.name)==chunk.read_bytes(),"OI_ASSET_NOT_SERVED")
            need(before==services(),"PROTECTED_SERVICE_CHANGED")
            need("ActiveState=active" in ctl("show",UNIT,"-p","ActiveState"),"D15_NOT_ACTIVE")
            result=dict(status="D15_SHADOW_DEPLOYMENT_PASS",backup=str(backup),restarted_only=API_UNIT,new_service=UNIT,protected_services_unchanged=True,legacy_baseline_retained=True,broker_execution_enabled=False)
            (backup/"receipt.json").write_text(json.dumps(result,indent=2));print(json.dumps(result),flush=True)
        except BaseException:
            if api_changed:
                for k in (*BASE,"frontend/dist/index.html"):atomic(backup/k,repo/k)
                for k in (MODULE,COMPONENT):(repo/k).unlink(missing_ok=True)
                ctl("restart",API_UNIT);wait_smoke(repo)
            if unit_written:ctl("disable","--now",UNIT);unit.unlink(missing_ok=True);ctl("daemon-reload")
            if dest_created:shutil.rmtree(dest)
            print("D15_ROLLBACK_PASS; new state retained for audit",flush=True);raise
def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument("--repo",type=Path,required=True);p.add_argument("--package",type=Path,required=True)
    m=p.add_mutually_exclusive_group(required=True);m.add_argument("--check",action="store_true");m.add_argument("--apply",action="store_true");a=p.parse_args()
    with (Path.home()/".nifty-oi-d15-deploy.lock").open("a") as f:
        fcntl.flock(f,fcntl.LOCK_EX|fcntl.LOCK_NB);install(a.repo.resolve(),a.package.resolve(),a.apply)
if __name__=="__main__":main()
