"""Publish dedicated MRPE workspace on existing 8123 API; one controlled API restart only."""
import argparse
from datetime import datetime,time as dt_time
import fcntl
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import time
from urllib.request import build_opener,ProxyHandler
from zoneinfo import ZoneInfo

API="backend/market_lab/nifty_three_strike_oi_api_v1.py"
APP="frontend/src/App.tsx"
MODULE="backend/market_lab/nifty_oi_mrpe_ui_v1.py"
COMPONENT="frontend/src/NiftyOiMrpePanel.tsx"
LABEL="Market Regime & Pattern Recognition Engine"
ROUTE="/market-regime-pattern-recognition"
UNIT="nifty-oi-mrpe-v1.service"
API_UNIT="hilega-api.service"
BASE={API:"fbcdba4b2dbb1013521319d13fcbccbcc066a8a3",APP:"85f5c987336538785721215e975eabea2bb4e044"}
PINS={
"scripts/nifty_oi_mrpe_headless_v1.py":"212e574ffeb99f62ada2bda97b5fef1061b38145",
MODULE:"3f2f378defa16f2facd52f9eac789e516b842b48",
COMPONENT:"f831267e8641e5f88ef7f71138962e8e5a8435db",
"tests/test_nifty_oi_mrpe_sameport_v1.py":"3a6ab996333631cc8dbab07dfdabb8d4dcd54468",
"scripts/nifty_oi_mrpe_forward_v1.py":"ab6d99b112b7c7cc0d12dda2802bd393c10c1743",
"tests/test_nifty_oi_mrpe_forward_v1.py":"3a6d711d7782bdcf49eca179d8d98403b53e8fad",
"tests/test_nifty_oi_mp001_ack_qualified_v1.py":"1979ead3eed773954812bc150a665bfeba920a0c",
"tests/test_nifty_oi_mp001_ack_quality_v1.py":"1983b9c7d8a3e73b48cbd166346f3e44f8df89ca",
"tests/test_nifty_oi_mp001_fec_early_v1.py":"0f6357f952d774d2b88acbc5cb5c06ba45e8cc0e",
"scripts/nifty_oi_mp001_ack_qualified_core_v1.py":"ebf8400355e32757a40bf83d6986e4955907b006",
"scripts/nifty_oi_mp001_ack_quality_core_v1.py":"2828f8e0c9d71ba2cae675898c0db373995d1a4e",
"scripts/nifty_oi_mp001_ack_forensics_core_v1.py":"0f2a2967f511e1c0fb8e2adf7f9c67336f1807c7",
"scripts/nifty_oi_fcw_lifecycle_v1.py":"aa28c5569a81f2378b0a5676ff97eb3932f3c0f9",
"scripts/nifty_oi_mp001_fec_overlap_core_v1.py":"9f60ebe33484d224d62729a5bffeac20605ce75f",
"scripts/nifty_oi_mp001_fec_early_core_v1.py":"8bd8c64ebf5e2daddb1dd4d2bf64f8f6d51e65a7",
"scripts/research_nifty_oi_fec_cec_independent_v1.py":"c52b958134b04342c2c4a41e01b6592409c42f13",
"scripts/replay_nifty_row_g8_research_v1.py":"b87bfe9a45b824b0abc9302f703bb4e694404fe3",
"scripts/qualify_nifty_oi_confirmation_timing_v1.py":"5d49bd98736b82bc4ea5e607a2be2324e03cbe53",
}
def need(ok,msg):
    if not ok:raise RuntimeError(msg)
def blob(p):
    need(p.is_file() and not p.is_symlink(),"REGULAR_FILE_REQUIRED:"+str(p))
    raw=p.read_bytes();return hashlib.sha1(f"blob {len(raw)}\0".encode()+raw).hexdigest()
def pins(repo,pkg):
    for k,h in BASE.items():need(blob(repo/k)==h,"LIVE_SOURCE_PIN_MISMATCH:"+k)
    for k,h in PINS.items():need(blob(pkg/k)==h,"PACKAGE_SOURCE_PIN_MISMATCH:"+k)
    for k in (MODULE,COMPONENT):need(not (repo/k).exists() and not (repo/k).is_symlink(),"ALREADY_EXISTS:"+k)
def replace(s,old,new,n=1):
    need(s.count(old)==n,"APP_PATCH_ANCHOR_MISMATCH:"+old[:100]);return s.replace(old,new)
def patch_app(s):
    s=replace(s,"const NiftyThreeStrikeOi = lazy(() => import('./NiftyThreeStrikeOi'))","const NiftyThreeStrikeOi = lazy(() => import('./NiftyThreeStrikeOi'))\nconst MarketRegimePatternMonitor = lazy(() => import('./NiftyOiMrpePanel'))")
    s=replace(s,"return window.location.pathname === '/nifty-three-strike-oi' ?",f"return window.location.pathname === '{ROUTE}' ? '{LABEL}' : window.location.pathname === '/nifty-three-strike-oi' ?")
    s=replace(s,"else if (window.location.pathname === '/nifty-three-strike-oi') window.history.replaceState(null, '', '/')",f"else if (value === '{LABEL}') window.history.replaceState(null, '', '{ROUTE}')\n    else if (window.location.pathname === '/nifty-three-strike-oi' || window.location.pathname === '{ROUTE}') window.history.replaceState(null, '', '/')")
    s=replace(s,"'PCR workspace','Nifty 3-Strike OI','Live shadow'",f"'PCR workspace','Nifty 3-Strike OI','{LABEL}','Live shadow'",2)
    s=replace(s,"tab==='Nifty 3-Strike OI'?<NiftyThreeStrikeOi/>:",f"tab==='Nifty 3-Strike OI'?<NiftyThreeStrikeOi/>:tab==='{LABEL}'?<MarketRegimePatternMonitor/>:")
    s=replace(s,"{tab==='Nifty 3-Strike OI' && <NiftyThreeStrikeOi/>}",f"{{tab==='Nifty 3-Strike OI' && <NiftyThreeStrikeOi/>}}\n        {{tab==='{LABEL}' && <MarketRegimePatternMonitor/>}}")
    s=replace(s,"tab==='Nifty 3-Strike OI'?'Three-strike intraday OI analysis.':",f"tab==='{LABEL}'?'Independent market pattern timelines and shadow comparison.':tab==='Nifty 3-Strike OI'?'Three-strike intraday OI analysis.':")
    # Hide generic collector controls and PCR-specific freshness notices for this observation-only page.
    count=s.count("tab!=='Nifty 3-Strike OI'")
    need(count==5,"APP_CONTROL_GUARD_COUNT")
    s=s.replace("tab!=='Nifty 3-Strike OI'",f"tab!=='{LABEL}' && tab!=='Nifty 3-Strike OI'")
    return s
def patch_api(s):
    need('"/api/nifty-three-strike-oi/mrpe"' not in s and ROUTE not in s,"ROUTE_EXISTS")
    return s+'''

@router.get("/api/nifty-three-strike-oi/mrpe")
def mrpe(session_date: str | None = None):
    from .nifty_oi_mrpe_ui_v1 import view
    from fastapi.responses import JSONResponse
    try:
        return JSONResponse(view(session_date),headers={"Cache-Control":"no-store"})
    except ValueError:
        raise HTTPException(422,"Invalid IST session date") from None


@router.get("/market-regime-pattern-recognition", include_in_schema=False)
def market_regime_pattern_page():
    return page()
'''
def ctl(*args):
    return subprocess.check_output(["systemctl","--user",*args],text=True,timeout=60)
def services():
    names={l.split()[0] for l in ctl("list-units","--type=service","--state=running","--plain","--no-legend").splitlines() if l.strip()}
    names.update(("nifty-oi-cec-forward-v1.service","nifty-oi-fec-forward-v1.service","nifty-three-strike-oi-worker.service","nifty-row-g8-forward-v1.service","hilega-e08-lifecycle-v1.service","hilega-upstox-sandbox.service"))
    return {u:ctl("show",u,"-p","MainPID,ActiveState,NRestarts,InvocationID") for u in sorted(names) if u.startswith(("hilega-","nifty-")) and u not in (API_UNIT,UNIT)}
def get(route):
    with build_opener(ProxyHandler({})).open("http://127.0.0.1:8123"+route,timeout=15) as r:return r.read()
def smoke(repo,new=False):
    need(json.loads(get("/api/health"))=={"status":"ok","execution":"not_enabled"},"API_SAFETY")
    need(get("/nifty-three-strike-oi")== (repo/"frontend/dist/index.html").read_bytes(),"OI_PAGE")
    t=json.loads(get("/api/nifty-three-strike-oi/trades"))
    need(t.get("observation_only") is True and t.get("execution_enabled") is False,"TRADE_SAFETY")
    for route in ("continuation","fec","cec"):
        v=json.loads(get("/api/nifty-three-strike-oi/"+route))
        need(v.get("broker_execution_enabled") is False,"EXISTING_OI_SAFETY:"+route)
    need("status" in json.loads(get("/api/live-shadow/hilega-rsi-two-route/e08/combined-live/status")),"E08_STATUS")
    if new:
        need(get(ROUTE)==(repo/"frontend/dist/index.html").read_bytes(),"MRPE_PAGE")
        s=json.loads(get("/api/nifty-three-strike-oi/mrpe"))
        need(s.get("model")=="NIFTY_MRPE_FORWARD_V1" and s.get("available") is True and s.get("observation_only") is True and s.get("broker_execution_enabled") is False,"MRPE_API_SAFETY")
        print("MRPE_8123_API_PASS",s["session"],s["status"],flush=True)
def wait_smoke(repo,new=False):
    for i in range(20):
        try:smoke(repo,new);return
        except Exception:
            if i==19:raise
            time.sleep(2)
def atomic(src,dst):
    dst.parent.mkdir(parents=True,exist_ok=True)
    fd,tmp=tempfile.mkstemp(prefix=".mrpe-",dir=dst.parent);os.close(fd)
    try:shutil.copy2(src,tmp);os.replace(tmp,dst)
    finally:Path(tmp).unlink(missing_ok=True)
def launch(py,folder,repo,state,check=True):
    command=[str(py),"-I","-B","-u","-c","import sys,runpy; from pathlib import Path; p=Path(sys.argv[1]); sys.path.insert(0,str(p.parent)); sys.argv=sys.argv[1:]; runpy.run_path(str(p),run_name='__main__')",str(folder/"nifty_oi_mrpe_headless_v1.py"),"--repo",str(repo),"--state-dir",str(state)]
    if check:command.append("--check")
    subprocess.run(command,check=True,timeout=60)
def outside():
    n=datetime.now(ZoneInfo("Asia/Kolkata"))
    need(n.weekday()>=5 or not dt_time(9,5)<=n.time()<=dt_time(15,35),"OUTSIDE_MARKET_INSTALL_REQUIRED")
def install(repo,pkg,apply):
    home=Path.home();dest=home/".local/share/nifty-oi-mrpe-v1";state=home/".local/state/nifty-oi-mrpe-v1";unit=home/".config/systemd/user"/UNIT;py=repo/".venv/bin/python"
    need(all(not p.exists() and not p.is_symlink() for p in (dest,state,unit)),"EXISTING_MRPE_INSTALL_REFUSE_OVERWRITE")
    need(all(not any(c.isspace() or c in "%'\\" for c in str(p)) for p in (repo,dest,state,py)),"INVALID_SERVICE_PATH")
    pins(repo,pkg);before=services();smoke(repo)
    print("MRPE_SAMEPORT_SOURCE_PINS_AND_HEALTH_PASS",flush=True)
    for name in ("test_nifty_oi_mrpe_sameport_v1","test_nifty_oi_mrpe_forward_v1","test_nifty_oi_mp001_ack_qualified_v1","test_nifty_oi_mp001_ack_quality_v1","test_nifty_oi_mp001_fec_early_v1"):
        subprocess.run([str(py),"-B","-m","unittest","discover","-s",str(pkg/"tests"),"-p",name+".py"],check=True)
    launch(py,pkg/"scripts",repo,state)
    old_index=blob(repo/"frontend/dist/index.html")
    with tempfile.TemporaryDirectory(prefix="nifty-mrpe-sameport-") as d:
        d=Path(d);stage=d/"frontend";shutil.copytree(repo/"frontend",stage,ignore=shutil.ignore_patterns("node_modules","dist",".git","*.tsbuildinfo"))
        patched_app=patch_app((repo/APP).read_text())
        need(hashlib.sha256(patched_app.encode()).hexdigest()=="8edbcbb5e79ce21f0a32b78c200c68049426ca330e65fa81fd6d76ead00447e7","PATCHED_APP_OUTPUT_MISMATCH")
        print("E08_POLLING_PRESERVATION_PASS",flush=True)
        (stage/"src/App.tsx").write_text(patched_app)
        shutil.copy2(pkg/COMPONENT,stage/"src/NiftyOiMrpePanel.tsx")
        new_api=d/"api.py";new_api.write_text(patch_api((repo/API).read_text()));compile(new_api.read_text(),API,"exec")
        subprocess.run(["npm","ci","--no-audit","--no-fund"],cwd=stage,check=True)
        subprocess.run(["npm","run","build"],cwd=stage,check=True)
        dist=stage/"dist";need(len(list((dist/"assets").glob("NiftyOiMrpePanel-*.js")))==1,"MRPE_CHUNK_MISSING")
        print("MRPE_STAGED_FRONTEND_BUILD_PASS",flush=True)
        if not apply:print("MRPE_SAMEPORT_READ_ONLY_QUALIFICATION_PASS",flush=True);return
        outside();pins(repo,pkg);need(before==services(),"PROTECTED_SERVICE_CHANGED");need(blob(repo/"frontend/dist/index.html")==old_index,"INDEX_CHANGED")
        for p in dist.rglob("*"):
            if p.is_file() and p!=dist/"index.html":
                target=repo/"frontend/dist"/p.relative_to(dist)
                if target.exists():need(blob(target)==blob(p),"ASSET_COLLISION:"+str(target))
        backup=Path(tempfile.mkdtemp(prefix="nifty-mrpe-sameport-backup-",dir=home))
        for k in (*BASE,"frontend/dist/index.html"):atomic(repo/k,backup/k)
        print("BACKUP_DIRECTORY",backup,flush=True)
        unit_written=False;api_changed=False;dest_created=False
        try:
            dest.mkdir(parents=True,mode=0o700);dest_created=True;state.mkdir(parents=True,mode=0o700)
            for k in PINS:
                if k.startswith("scripts/"):atomic(pkg/k,dest/k)
            unit.parent.mkdir(parents=True,exist_ok=True)
            unit_text=f"""[Unit]
Description=NIFTY headless market regime pattern recognition and independent FEC shadow
[Service]
Type=simple
WorkingDirectory={dest}
ExecStart={py} -I -B -u -c "import sys,runpy; sys.path.insert(0,'{dest}/scripts'); runpy.run_path('{dest}/scripts/nifty_oi_mrpe_headless_v1.py',run_name='__main__')" --repo {repo} --state-dir {state}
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
                    s=json.loads((state/f"status_{today}.json").read_text())
                    if s.get("model")=="NIFTY_MRPE_FORWARD_V1" and s.get("broker_execution_enabled") is False and s.get("observation_only") is True:break
                except (OSError,ValueError):pass
                time.sleep(1)
            else:raise RuntimeError("MRPE_HEADLESS_NOT_READY")
            for p in dist.rglob("*"):
                if p.is_file() and p!=dist/"index.html":
                    target=repo/"frontend/dist"/p.relative_to(dist)
                    if not target.exists():atomic(p,target)
            atomic(new_api,repo/API);api_changed=True
            atomic(pkg/MODULE,repo/MODULE);atomic(stage/"src/App.tsx",repo/APP);atomic(pkg/COMPONENT,repo/COMPONENT)
            ctl("restart",API_UNIT)
            # API route works against retained old index before frontend index switch.
            wait_smoke(repo,True)
            atomic(dist/"index.html",repo/"frontend/dist/index.html");smoke(repo,True)
            chunk=next((dist/"assets").glob("NiftyOiMrpePanel-*.js"))
            need(get("/assets/"+chunk.name)==chunk.read_bytes(),"MRPE_ASSET_NOT_SERVED")
            need(before==services(),"PROTECTED_SERVICE_CHANGED")
            need("ActiveState=active" in ctl("show",UNIT,"-p","ActiveState"),"MRPE_NOT_ACTIVE")
            result=dict(status="MRPE_8123_DEPLOYMENT_PASS",backup=str(backup),restarted_only=API_UNIT,new_service=UNIT,protected_services_unchanged=True,headless=True,additional_http_port=False,broker_execution_enabled=False)
            (backup/"receipt.json").write_text(json.dumps(result,indent=2));print(json.dumps(result),flush=True)
        except BaseException:
            if api_changed:
                for k in (*BASE,"frontend/dist/index.html"):atomic(backup/k,repo/k)
                for k in (MODULE,COMPONENT):(repo/k).unlink(missing_ok=True)
                ctl("restart",API_UNIT);wait_smoke(repo)
            if unit_written:
                ctl("disable","--now",UNIT);unit.unlink(missing_ok=True);ctl("daemon-reload")
            if dest_created:shutil.rmtree(dest)
            print("MRPE_ROLLBACK_PASS; new state retained for audit",flush=True);raise
def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument("--repo",type=Path,required=True);p.add_argument("--package",type=Path,required=True)
    m=p.add_mutually_exclusive_group(required=True);m.add_argument("--check",action="store_true");m.add_argument("--apply",action="store_true");a=p.parse_args()
    with (Path.home()/".nifty-oi-mrpe-sameport-deploy.lock").open("a") as f:
        fcntl.flock(f,fcntl.LOCK_EX|fcntl.LOCK_NB);install(a.repo.resolve(),a.package.resolve(),a.apply)
if __name__=="__main__":main()
