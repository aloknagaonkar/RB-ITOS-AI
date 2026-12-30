"""Install isolated CEC observation service and read-only UI; exact pins and rollback."""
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
BASE={'backend/market_lab/nifty_three_strike_oi_api_v1.py': 'b47e405949706f777493a0a53b07696d1da18ac74957a581002379c9488ed0b6', 'backend/market_lab/nifty_oi_cec_forward_ui_v1.py': None, 'frontend/src/NiftyThreeStrikeOi.tsx': '1c81cff61fe59b7d8436b4cacc22220ffc8ff7a2f7087b00931791f072ca8d34', 'frontend/src/UnifiedTradeMonitor.tsx': '28f314ca9e29e8abe94d6514cc1f1b07c310f5e3d4bf26c0517f630a33fda89c', 'frontend/src/niftyOiCecIntegration.ts': None, 'frontend/src/niftyOiCecShadow.tsx': None}
NEW={'backend/market_lab/nifty_three_strike_oi_api_v1.py': 'd1160d86ac2cff324c45f8d1332644673064f5355207df39475adc1c5512cd00', 'backend/market_lab/nifty_oi_cec_forward_ui_v1.py': '0c3e1097595d1f8b2bd6d0bce4c460e2578feaa317a8159087c058ca2144f259', 'frontend/src/NiftyThreeStrikeOi.tsx': '622a08971569cef41dec08273960269741576ed7c8efe00d307d45f21af7a2d7', 'frontend/src/UnifiedTradeMonitor.tsx': 'bac900919a21b0c153222a3ea1f7b75203f853dbb2a3be1c24bdca1db1607bc3', 'frontend/src/niftyOiCecIntegration.ts': 'ce9b63ca0381d947498b347c0d2f6203a0767b0b39c65939e1192f9a8f653c7f', 'frontend/src/niftyOiCecShadow.tsx': 'f063318f2430ceded2661cd9b00dffd7cda82b9a31056ef429739ff87fc259c6'}
WATCH={'scripts/nifty_oi_cec_forward_watch_v1.py': 'e11863dd56bc00c9a16c6e29eb7314406802d36d8ecc96c2619aa0fa436ff459', 'scripts/nifty_oi_fec_forward_watch_v1.py': 'fe70f9fe066f5835808ff400a73ee9286b5227a9439660e2003ac243341560d1', 'scripts/research_nifty_oi_prebreak_formation_v1.py': '160d8b1804e8af3ccc9a318fc95644804bf6bc3ad03d4b259fbddcac14a3f9dd', 'scripts/research_nifty_oi_cec_exits_v1.py': 'c6a6dc217339ff3894c08da20f32202ecaf4ee286beeb3bbb698ff60f5657b79', 'scripts/research_nifty_oi_fec_cec_independent_v1.py': '208be9c6b278726080807a097a15917bc2af00e0776d25f910130d1a2c1957ff', 'scripts/research_nifty_oi_wall_fingerprints_v1.py': 'ca43c7f76ae3973359a10fb15e381e7cb9063a4f878ac6e292b34bf1ae486975', 'scripts/replay_nifty_row_g8_research_v1.py': '9150f9328742ca1b8c1b17fdd24f4d8bf044d0fb8260e495cc642306e0ddc298', 'scripts/qualify_nifty_oi_confirmation_timing_v1.py': 'd064c75c0ae07c6c1e0fe1c60bc8ed6b3ee37e803020d714b222eeda002fa9e2', 'scripts/replay_nifty_row_g6_research_v1.py': '7e770c8ead32409f2b4d8982b40c111d6b99026222b671aec50bd04ed6481d3f', 'scripts/replay_nifty_row_g7_research_v1.py': 'cd6daad0434ed7c541acc637df7ca196f1775985e6761390c8193539838021b3'}
UI_TEST='frontend/tests/niftyOiCecIntegration.test.mjs'
FEC_TEST='frontend/tests/niftyOiFecIntegration.test.mjs'
FEC_TEST_SHA="6a2fe6bc044fd6e6298b6d5ce621227be4500f6bad99b9506b0902e27455daf5"
UI_TEST_SHA="f1980b9dfd64f115c2b4112d3dcd35aaf3c1146ffaedb278f5c99dbec006c209"
TESTS={'tests/test_nifty_oi_cec_forward_watch_v1.py': '468c3578fe31b9f115d807210a3c6e4482e0e5657393893f306600d84d8b16e1', 'tests/test_research_nifty_oi_cec_exits_v1.py': 'f7392f7320d9d170646356ea5d678bfa5db46f1b3b2fabf6fcd10448d26ac001'}
CEC="nifty-oi-cec-forward-v1.service"
IDENTITY="83e87febcad87cea0130dfd22e26598c39c5adc3ca579a4ad96389ec09b5d973"
PROTECTED={'backend/market_lab/nifty_oi_fec_forward_ui_v1.py': '16ddc126b86f06d6f5b0354127939a7db3f3df9d450c99e8dc5f527b53ce31a3', 'frontend/src/niftyOiFecIntegration.ts': '669cb59b46c25cd69936e06a97f8690390aa52afe457e1f5b8a08670819f94bc', 'frontend/src/niftyOiFecShadow.tsx': 'c59828a2574efcfc04d97064faa2ef6b18c6a37a7dbcf03cd3051c5e08c72341', 'frontend/src/niftyOiShadowStages.ts': 'e174a0d32d8044f15f9081234edae8aad51d158e891adc2c80626ac90acd90bf', 'backend/market_lab/nifty_three_strike_oi_service_v1.py': '7477ebda2343cda61d333012599f45d7ae98b754cb32c2e69c7dfd856ac1e720', 'backend/market_lab/nifty_oi_row_f_shadow_v1.py': '9e0e55b07ee954cee0e9fe3f41d406dfe582a8aa775c1a5b3dc60cf49934fc9a', 'backend/market_lab/nifty_oi_quadrant_v1.py': '7e322f1b3c14d8bac0d61aa5f3a0ff93937b061d45429daef6422e6ca875932a'}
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
    names.update(("nifty-oi-fec-forward-v1.service",API,"nifty-row-g8-forward-v1.service","nifty-three-strike-oi-worker.service","hilega-e08-lifecycle-v1.service","hilega-upstox-sandbox.service"))
    return {u:ctl("show",u,"-p","MainPID,ActiveState,NRestarts,InvocationID") for u in sorted(names) if u.startswith(("hilega-","nifty-")) and u not in (API,CEC)}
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
    fec=json.loads(get("/api/nifty-three-strike-oi/fec"))
    need(fec.get("available") is True and fec.get("broker_execution_enabled") is False and fec.get("variants")==["OIP-001"],"EXISTING_FEC_SOURCE")
    if new:
        s=json.loads(get("/api/nifty-three-strike-oi/cec"))
        need(s.get("observation_only") is True and s.get("broker_execution_enabled") is False and s.get("available") is True,"CONTINUATION_SOURCE_UNAVAILABLE")
        need(s.get("variants")==["CEC-T60","CEC-TR40"],"CONTINUATION_VARIANTS")
        if chunk:need(get("/assets/"+chunk.name)==chunk.read_bytes(),"CHUNK_MISMATCH")
        print("CEC_API_PASS",s["session"],s["status"],len(s["decisions"]),flush=True)
def wait_smoke(repo,new=False,chunk=None):
    for i in range(20):
        try:smoke(repo,new,chunk);return
        except Exception as e:
            if i==19:raise
            time.sleep(2)
# The Git archive contains older backend modules; the runtime is deliberately
# pinned separately. Test the actual runtime, plus the unpublished candidate UI.
TEST_RUNNER = r"""
import importlib
import importlib.util
from pathlib import Path
import runpy
import sys
repo,pkg,test=map(Path,sys.argv[1:])
sys.path[:0]=[str(repo/"backend"),str(pkg/"scripts")]
for name in ("nifty_three_strike_oi_service_v1","nifty_oi_row_f_shadow_v1","nifty_oi_quadrant_v1"):
    module=importlib.import_module("market_lab."+name)
    expected=repo/"backend/market_lab"/(name+".py")
    if Path(module.__file__).resolve()!=expected.resolve():
        raise RuntimeError("TEST_RUNTIME_IMPORT_MISMATCH:"+name)
    print("TEST_RUNTIME_MODULE",name,flush=True)
svc=sys.modules["market_lab.nifty_three_strike_oi_service_v1"]
for name in ("row_e_pcr_reason","row_e_entry_window"):
    if not callable(getattr(svc,name,None)):
        raise RuntimeError("PINNED_RUNTIME_CONTRACT_MISSING:"+name)
# Load only the candidate API, not the archived market_lab package.
name="market_lab.nifty_oi_cec_forward_ui_v1"
path=pkg/"backend/market_lab/nifty_oi_cec_forward_ui_v1.py"
spec=importlib.util.spec_from_file_location(name,path)
module=importlib.util.module_from_spec(spec)
sys.modules[name]=module
spec.loader.exec_module(module)
print("CANDIDATE_CEC_API_IMPORT_PASS",flush=True)
sys.argv=[str(test)]
runpy.run_path(str(test),run_name="__main__")
"""
def run_python_tests(py,repo,pkg):
    for k in TESTS:
        subprocess.run([py,"-I","-B","-u","-c",TEST_RUNNER,str(repo),str(pkg),str(pkg/k)],check=True)
    print("PINNED_RUNTIME_PYTHON_TESTS_PASS",flush=True)
def install(repo,pkg,apply,allow_intraday=False):
    pins(repo,pkg)
    for k,h in {**WATCH,**TESTS,UI_TEST:UI_TEST_SHA,FEC_TEST:FEC_TEST_SHA}.items():need(sha(pkg/k)==h,"PACKAGE_PIN_MISMATCH:"+k)
    home=Path.home()
    unit=home/".config/systemd/user"/CEC
    dest=home/".local/share/nifty-oi-cec-forward-v1"/IDENTITY
    need(not unit.exists() and not unit.is_symlink() and not dest.exists(),"CEC_INSTALL_ALREADY_EXISTS")
    need(not (repo/"data/live-observation/nifty-oi-cec-forward-v1").exists(),"CEC_STATE_ALREADY_EXISTS_REVIEW_REQUIRED")
    api_path="backend/market_lab/nifty_three_strike_oi_api_v1.py"
    current=(repo/api_path).read_bytes(); candidate=(pkg/api_path).read_bytes()
    need(candidate.startswith(current+b"\n\n@router.get(\"/api/nifty-three-strike-oi/cec\")"),"API_NOT_APPEND_ONLY")
    print("EXISTING_E08_G8_FEC_ROUTES_PRESERVED",flush=True)
    before=services();smoke(repo)
    need(all("ActiveState=active" in before[u] for u in ("nifty-row-g8-forward-v1.service","nifty-oi-fec-forward-v1.service")),"WATCHER_NOT_RUNNING")
    print("SOURCE_PINS_AND_EXISTING_HEALTH_PASS",flush=True)
    py=str(repo/".venv/bin/python")
    run_python_tests(py,repo,pkg)
    subprocess.run([py,"-I","-B","-u",str(pkg/"scripts/nifty_oi_cec_forward_watch_v1.py"),"--repo",str(repo),"--check"],check=True)
    # Compile the actual candidate source without importing live app modules.
    for k in NEW:
        if k.endswith(".py"):compile((pkg/k).read_text(),k,"exec")
    old_index=sha(repo/"frontend/dist/index.html")
    with tempfile.TemporaryDirectory(prefix="nifty-oi-cec-stage-") as tmp:
        stage=Path(tmp)/"frontend"
        shutil.copytree(repo/"frontend",stage,ignore=shutil.ignore_patterns("node_modules","dist",".git","*.tsbuildinfo"))
        for k in NEW:
            if k.startswith("frontend/"):shutil.copy2(pkg/k,stage/Path(k).relative_to("frontend"))
        subprocess.run(["npm","ci","--no-audit","--no-fund"],cwd=stage,check=True)
        (stage/"tests").mkdir(exist_ok=True)
        shutil.copy2(pkg/UI_TEST,stage/"tests"/Path(UI_TEST).name)
        shutil.copy2(pkg/FEC_TEST,stage/"tests"/Path(FEC_TEST).name)
        subprocess.run(["node","--test",str(stage/"tests"/Path(UI_TEST).name),str(stage/"tests/niftyOiFecIntegration.test.mjs")],cwd=stage,check=True)
        subprocess.run(["npm","run","build"],cwd=stage,check=True)
        print("STAGED_FRONTEND_BUILD_PASS",flush=True)
        if not apply:
            print("READ_ONLY_QUALIFICATION_PASS",flush=True);return
        from datetime import datetime,time as dt_time
        from zoneinfo import ZoneInfo
        now=datetime.now(ZoneInfo("Asia/Kolkata"))
        need(allow_intraday or now.weekday()>=5 or not dt_time(9,15)<=now.time()<=dt_time(15,30),"INTRADAY_OVERRIDE_REQUIRED")
        pins(repo,pkg);need(before==services(),"PROTECTED_SERVICE_CHANGED")
        need(sha(repo/"frontend/dist/index.html")==old_index,"INDEX_CHANGED")
        dist=stage/"dist"
        chunks=list((dist/"assets").glob("NiftyThreeStrikeOi-*.js"))
        need(len(chunks)==1,"OI_CHUNK_NOT_FOUND")
        for p in dist.rglob("*"):
            if p.is_file() and p!=dist/"index.html":
                dst=repo/"frontend/dist"/p.relative_to(dist)
                if dst.exists():need(sha(dst)==sha(p),"ASSET_COLLISION:"+str(dst))
        backup=Path(tempfile.mkdtemp(prefix="nifty-cec-forward-backup-",dir=Path.home()))
        for k,h in BASE.items():
            if h is not None:atomic(repo/k,backup/k)
        atomic(repo/"frontend/dist/index.html",backup/"frontend/dist/index.html")
        print("BACKUP_DIRECTORY",backup,flush=True)
        api_changed=False
        cec_created=False
        try:
            dest.mkdir(parents=True)
            cec_created=True
            for k in WATCH:atomic(pkg/k,dest/Path(k).name)
            unit.parent.mkdir(parents=True,exist_ok=True)
            unit_text=(
                "[Unit]\nDescription=Independent OIP-002A CEC observation-only worker\nAfter=default.target\n"
                "[Service]\nType=simple\nWorkingDirectory="+str(repo)+"\n"
                "ExecStart="+py+" -I -B -u "+str(dest/"nifty_oi_cec_forward_watch_v1.py")+" --repo "+str(repo)+"\n"
                "Restart=on-failure\nRestartSec=5\nUMask=0077\nNoNewPrivileges=yes\n"
                "[Install]\nWantedBy=default.target\n")
            # No default.target ordering cycle: WantedBy already schedules startup.
            unit_text=unit_text.replace("After=default.target\n","")
            with unit.open("x") as f:f.write(unit_text)
            ctl("daemon-reload")
            ctl("enable","--now",CEC)
            need("ActiveState=active" in ctl("show",CEC,"-p","ActiveState"),"CEC_NOT_ACTIVE")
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
            need("ActiveState=active" in ctl("show",CEC,"-p","ActiveState"),"CEC_NOT_ACTIVE")
            receipt=dict(status="DEPLOYMENT_PASS",backup=str(backup),restarted_only=API,new_service=CEC,
                         watcher_unchanged=True,protected_services_unchanged=True,broker_execution_enabled=False)
            (backup/"receipt.json").write_text(json.dumps(receipt,indent=2))
            print("DEPLOYMENT_PASS",json.dumps(receipt),flush=True)
        except BaseException:
            if cec_created:
                try:
                    if unit.exists():ctl("disable","--now",CEC)
                except Exception as e:print("CEC_STOP_REVIEW_REQUIRED",type(e).__name__,flush=True)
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
    p.add_argument("--allow-intraday",action="store_true");a=p.parse_args();os.umask(0o077)
    def interrupted(signum,frame):raise KeyboardInterrupt("signal "+str(signum))
    signal.signal(signal.SIGTERM,interrupted)
    with (Path.home()/".nifty-row-f-deploy.lock").open("a") as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        install(a.repo.resolve(),a.package.resolve(),a.apply,a.allow_intraday)
if __name__=="__main__":main()
