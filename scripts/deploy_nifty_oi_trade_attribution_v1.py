"""Read-only trade attribution API and UI; no strategy worker changes."""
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
BASE={'backend/market_lab/nifty_three_strike_oi_api_v1.py': 'd1160d86ac2cff324c45f8d1332644673064f5355207df39475adc1c5512cd00', 'frontend/src/NiftyThreeStrikeOi.tsx': '622a08971569cef41dec08273960269741576ed7c8efe00d307d45f21af7a2d7', 'frontend/src/UnifiedTradeMonitor.tsx': 'bac900919a21b0c153222a3ea1f7b75203f853dbb2a3be1c24bdca1db1607bc3', 'backend/market_lab/nifty_oi_trade_attribution_v1.py': None, 'frontend/src/niftyOiTradeAttribution.ts': None, 'frontend/src/niftyOiEntryAudit.tsx': None}
NEW={'backend/market_lab/nifty_three_strike_oi_api_v1.py': 'bb653eb30910fad7e801e49c96f9ddc3e0eab11d5c490a639abf68b52e5fa1db', 'frontend/src/NiftyThreeStrikeOi.tsx': 'cf36ce986b0fffa52e6581c7cbb04b5d5c729fe9e06a8167a04c4b6f6ae60240', 'frontend/src/UnifiedTradeMonitor.tsx': '96b5f18fef855a9dc664c9da9746e8cddf40da324db26876058e47a80b690a64', 'backend/market_lab/nifty_oi_trade_attribution_v1.py': '18a67d7769258b3e9bb8604db3ec90f80d341783c404b4402f37a38555d6f81a', 'frontend/src/niftyOiTradeAttribution.ts': '6aec5f3a6e1efd0557a6e012b051abe66bc890e2ccc8d74f0280b33cc6b593c6', 'frontend/src/niftyOiEntryAudit.tsx': '56fce74086df473281806d009fb49387855669e21d201e1b3302e4ae4137aea0'}
PROTECTED={'backend/market_lab/nifty_oi_fec_forward_ui_v1.py': '16ddc126b86f06d6f5b0354127939a7db3f3df9d450c99e8dc5f527b53ce31a3', 'frontend/src/niftyOiFecIntegration.ts': '669cb59b46c25cd69936e06a97f8690390aa52afe457e1f5b8a08670819f94bc', 'frontend/src/niftyOiFecShadow.tsx': 'c59828a2574efcfc04d97064faa2ef6b18c6a37a7dbcf03cd3051c5e08c72341', 'frontend/src/niftyOiShadowStages.ts': 'e174a0d32d8044f15f9081234edae8aad51d158e891adc2c80626ac90acd90bf', 'backend/market_lab/nifty_three_strike_oi_service_v1.py': '7477ebda2343cda61d333012599f45d7ae98b754cb32c2e69c7dfd856ac1e720', 'backend/market_lab/nifty_oi_row_f_shadow_v1.py': '9e0e55b07ee954cee0e9fe3f41d406dfe582a8aa775c1a5b3dc60cf49934fc9a', 'backend/market_lab/nifty_oi_quadrant_v1.py': '7e322f1b3c14d8bac0d61aa5f3a0ff93937b061d45429daef6422e6ca875932a', 'backend/market_lab/nifty_oi_cec_forward_ui_v1.py': '0c3e1097595d1f8b2bd6d0bce4c460e2578feaa317a8159087c058ca2144f259', 'frontend/src/niftyOiCecIntegration.ts': 'ce9b63ca0381d947498b347c0d2f6203a0767b0b39c65939e1192f9a8f653c7f', 'frontend/src/niftyOiCecShadow.tsx': 'f063318f2430ceded2661cd9b00dffd7cda82b9a31056ef429739ff87fc259c6'}
TESTS={'tests/test_nifty_oi_trade_attribution_v1.py': '425d7a88de41afc4da7e0b6549e0f198e61335c47d6582f5651202eea7160873', 'frontend/tests/niftyOiTradeAttribution.test.mjs': 'd5b72afe349dea1e13700d8b001d8b43b5d38be543969a72639c2a3ecfc77277', 'frontend/tests/niftyOiFecIntegration.test.mjs': '6a2fe6bc044fd6e6298b6d5ce621227be4500f6bad99b9506b0902e27455daf5', 'frontend/tests/niftyOiCecIntegration.test.mjs': 'f1980b9dfd64f115c2b4112d3dcd35aaf3c1146ffaedb278f5c99dbec006c209'}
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
    names.update(("nifty-oi-cec-forward-v1.service","nifty-oi-fec-forward-v1.service",API,"nifty-row-g8-forward-v1.service","nifty-three-strike-oi-worker.service","hilega-e08-lifecycle-v1.service","hilega-upstox-sandbox.service"))
    return {u:ctl("show",u,"-p","MainPID,ActiveState,NRestarts,InvocationID") for u in sorted(names) if u.startswith(("hilega-","nifty-")) and u != API}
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
    if True:
        s=json.loads(get("/api/nifty-three-strike-oi/cec"))
        need(s.get("observation_only") is True and s.get("broker_execution_enabled") is False and s.get("available") is True,"CONTINUATION_SOURCE_UNAVAILABLE")
        need(s.get("variants")==["CEC-T60","CEC-TR40"],"CONTINUATION_VARIANTS")
        if chunk:need(get("/assets/"+chunk.name)==chunk.read_bytes(),"CHUNK_MISMATCH")
        if new:
            a=json.loads(get("/api/nifty-three-strike-oi/entry-attribution?session_date="+t["session_date"]))
            validate(a,t["session_date"])
            print("ENTRY_ATTRIBUTION_API_PASS",a["session"],len(a["entries"]),flush=True)
            for e in a["entries"].values():print("ATTRIBUTION",e["trade_id"],e["pattern"],e["wall_level"],e["source"],flush=True)
def wait_smoke(repo,new=False,chunk=None):
    for i in range(20):
        try:smoke(repo,new,chunk);return
        except Exception as e:
            if i==19:raise
            time.sleep(2)

def validate(a,day):
    need(a.get("model")=="NIFTY_OI_TRADE_ATTRIBUTION_V1" and a.get("session")==day and a.get("observation_only") is True and a.get("broker_execution_enabled") is False and isinstance(a.get("entries"),dict),"ATTRIBUTION_SAFETY")
    need(all(k==e.get("trade_id") and e.get("session")==day and e.get("admission")=="ENTRY_MODELED" for k,e in a["entries"].items()),"ATTRIBUTION_IDENTITY")
def install(repo,pkg,apply,allow_intraday):
    pins(repo,pkg)
    for k,h in TESTS.items():need(sha(pkg/k)==h,"TEST_PIN_MISMATCH:"+k)
    api="backend/market_lab/nifty_three_strike_oi_api_v1.py"
    need((pkg/api).read_bytes().startswith((repo/api).read_bytes()+b'\n\n@router.get("/api/nifty-three-strike-oi/entry-attribution")'),"API_NOT_APPEND_ONLY")
    before=services();smoke(repo)
    for k in ("nifty-oi-cec-forward-v1.service","nifty-oi-fec-forward-v1.service","nifty-three-strike-oi-worker.service","nifty-row-g8-forward-v1.service"):
        need("ActiveState=active" in before[k],"PROTECTED_WORKER_NOT_ACTIVE:"+k)
    print("SOURCE_PINS_AND_EXISTING_HEALTH_PASS",flush=True)
    py=str(repo/".venv/bin/python")
    subprocess.run([py,"-I","-B","-u",str(pkg/"tests/test_nifty_oi_trade_attribution_v1.py")],check=True)
    # Use the deployed runtime and proposed attribution module, not the archived runtime.
    code="""import importlib.util,sys,json
from pathlib import Path
repo,pkg=map(Path,sys.argv[1:]);sys.path.insert(0,str(repo/'backend'))
from market_lab import nifty_three_strike_oi_service_v1
name='market_lab.nifty_oi_trade_attribution_v1'
spec=importlib.util.spec_from_file_location(name,pkg/'backend/market_lab/nifty_oi_trade_attribution_v1.py')
m=importlib.util.module_from_spec(spec);sys.modules[name]=m;spec.loader.exec_module(m)
from datetime import datetime
from zoneinfo import ZoneInfo
day=datetime.now(ZoneInfo('Asia/Kolkata')).date().isoformat()
result=m.view(repo,day)
print(json.dumps(result))
"""
    a=json.loads(subprocess.check_output([py,"-I","-B","-c",code,str(repo),str(pkg)],text=True,timeout=45))
    validate(a,a["session"])
    print("LIVE_READ_ONLY_ATTRIBUTION_PASS",a["session"],len(a["entries"]),flush=True)
    for e in a["entries"].values():print("ATTRIBUTION",e["trade_id"],e["pattern"],e["wall_level"],e["source"],flush=True)
    for k in NEW:
        if k.endswith(".py"):compile((pkg/k).read_text(),k,"exec")
    old_index=sha(repo/"frontend/dist/index.html")
    with tempfile.TemporaryDirectory(prefix="nifty-trade-attribution-stage-") as tmp:
        stage=Path(tmp)/"frontend"
        shutil.copytree(repo/"frontend",stage,ignore=shutil.ignore_patterns("node_modules","dist",".git","*.tsbuildinfo"))
        for k in NEW:
            if k.startswith("frontend/"):shutil.copy2(pkg/k,stage/Path(k).relative_to("frontend"))
        subprocess.run(["npm","ci","--no-audit","--no-fund"],cwd=stage,check=True)
        (stage/"tests").mkdir(exist_ok=True)
        test_paths=[]
        for k in TESTS:
            if k.startswith("frontend/"):
                dst=stage/"tests"/Path(k).name;shutil.copy2(pkg/k,dst);test_paths.append(str(dst))
        subprocess.run(["node","--test",*test_paths],cwd=stage,check=True)
        subprocess.run(["npm","run","build"],cwd=stage,check=True)
        print("STAGED_FRONTEND_BUILD_AND_TESTS_PASS",flush=True)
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
        backup=Path(tempfile.mkdtemp(prefix="nifty-trade-attribution-backup-",dir=Path.home()))
        for k,h in BASE.items():
            if h is not None:atomic(repo/k,backup/k)
        atomic(repo/"frontend/dist/index.html",backup/"frontend/dist/index.html")
        print("BACKUP_DIRECTORY",backup,flush=True)
        changed=False
        try:
            for p in dist.rglob("*"):
                if p.is_file() and p!=dist/"index.html":
                    dst=repo/"frontend/dist"/p.relative_to(dist)
                    if not dst.exists():atomic(p,dst)
            for k in NEW:atomic(pkg/k,repo/k)
            changed=True
            ctl("restart",API)
            wait_smoke(repo,True)
            atomic(dist/"index.html",repo/"frontend/dist/index.html")
            smoke(repo,True,chunks[0])
            pins(repo,pkg,True)
            need(before==services(),"PROTECTED_SERVICE_CHANGED")
            receipt=dict(status="DEPLOYMENT_PASS",backup=str(backup),restarted_only=API,protected_services_unchanged=True,entry_attribution_only=True,broker_execution_enabled=False,old_assets_retained=True)
            (backup/"receipt.json").write_text(json.dumps(receipt,indent=2))
            print("DEPLOYMENT_PASS",json.dumps(receipt),flush=True)
        except BaseException:
            for k,h in BASE.items():
                if h is None:(repo/k).unlink(missing_ok=True)
                else:atomic(backup/k,repo/k)
            atomic(backup/"frontend/dist/index.html",repo/"frontend/dist/index.html")
            if changed:ctl("restart",API)
            wait_smoke(repo)
            print("ROLLBACK_PASS",flush=True)
            raise
def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--repo",required=True,type=Path);p.add_argument("--package",required=True,type=Path)
    m=p.add_mutually_exclusive_group(required=True);m.add_argument("--check",action="store_true");m.add_argument("--apply",action="store_true")
    p.add_argument("--allow-intraday",action="store_true")
    a=p.parse_args()
    # Serialize this installer; no existing strategy state is opened for writing.
    with (Path.home()/".nifty-oi-entry-attribution-deploy.lock").open("a") as f:
        fcntl.flock(f,fcntl.LOCK_EX|fcntl.LOCK_NB)
        install(a.repo.resolve(),a.package.resolve(),a.apply,a.allow_intraday)
if __name__=="__main__":main()
