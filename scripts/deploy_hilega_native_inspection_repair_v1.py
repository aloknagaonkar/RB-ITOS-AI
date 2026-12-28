"""Repair native V1.5 audit presentation, then deploy previously qualified UI.
No engine, ledger, worker, sandbox, E08 lifecycle or broker writes.
"""
import argparse
import fcntl
import hashlib
import json
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from datetime import datetime
from zoneinfo import ZoneInfo
from urllib.request import build_opener, ProxyHandler
from urllib.error import HTTPError, URLError

API="hilega-api.service"
REL="backend/market_lab/hilega_rsi_two_route_v1/native_inspection.py"
OLD="d51f4ff21c5d0f6d50c8a0b6ba74cad820e56c281a34f1ab7b6251c624f6aa1d"
NEW="57e0f2ef092b9f48e2441916a00af14ef17bd794c6445faa63a26dd63a1e280f"
PINS={
 "backend/market_lab/hilega_rsi_two_route_v1/previous_v1/native_inspection.py":"58dfa4d222dc348f34b2f5011ada5696127c79e7d34f3abc975962fa9de4390f",
 "backend/market_lab/hilega_rsi_two_route_v1/__init__.py":"fc05e49f9d887de5e4bdb3ae135aa48b339e299c9aba20540409576aa3ad650d",
 "backend/market_lab/hilega_rsi_two_route_v1/engine_core.py":"c9222707f75c5e8685e030d06b71f3ce59c72a161f0d324c8e51a7f6afa1cfaa",
 "backend/market_lab/nifty_oi_row_f_shadow_v1.py":"6dce677bc183dfc9b343f6e7e4250ac123bf085d0d4a218095217e278df3e4f8",
 "frontend/src/hilegaMilegaShadow.tsx":"79d48093d14f037ab23e42304964765c69020992ee82c5d1c2607e2684011c1a",
 "scripts/deploy_hilega_native_candle_audit_v1.py":"12f263523d982a5c1521b3e1ae71fc939cd06fda372de59e91b26a5c613697d3",
}
VERSION="rsi-two-route-1.5.0-3m-entry-window-symmetric-old"
def need(ok,msg):
    if not ok:raise RuntimeError(msg)
def sha(p):
    need(p.is_file() and not p.is_symlink(),"NOT_REGULAR:"+str(p))
    return hashlib.sha256(p.read_bytes()).hexdigest()
def ctl(*args):
    return subprocess.check_output(["systemctl","--user",*args],text=True,timeout=60)
def identity(u):
    return ctl("show",u,"-p","MainPID,ActiveState,NRestarts,InvocationID")
def protected():
    names={r.split()[0] for r in ctl("list-units","--type=service","--state=running","--no-legend","--plain").splitlines() if r.strip()}
    names.update(("hilega-e08-lifecycle-v1.service","hilega-e08-validation-monitor.service","nifty-three-strike-oi-worker.service"))
    return {u:identity(u) for u in sorted(names) if u!=API and u.startswith(("hilega-","nifty-"))}
def get(path,*,retry=False):
    end=time.monotonic()+(150 if retry else 1)
    while True:
        try:
            with build_opener(ProxyHandler({})).open("http://127.0.0.1:8123"+path,timeout=15) as r:
                return json.load(r)
        except HTTPError as e:
            if not retry or e.code not in (502,503,504) or time.monotonic()>end:raise
        except (URLError,TimeoutError):
            if not retry or time.monotonic()>end:raise
        time.sleep(2)
def safety(retry=False):
    need(get("/api/health",retry=retry)=={"status":"ok","execution":"not_enabled"},"EXECUTION_GUARD")
def pins(repo,pkg):
    need(sha(pkg/REL)==NEW,"PACKAGE_HASH_MISMATCH")
    for rel,h in PINS.items():
        p=(pkg if rel.startswith("scripts/") else repo)/rel
        need(p.is_file() and sha(p)==h,"SOURCE_HASH_MISMATCH:"+rel)
def atomic(src,dst):
    fd,tmp=tempfile.mkstemp(prefix=".native-inspection-",dir=dst.parent);os.close(fd)
    try:
        shutil.copy2(src,tmp);os.replace(tmp,dst)
    finally:Path(tmp).unlink(missing_ok=True)
def stage(repo,pkg,day):
    # Fresh interpreter: only the staged inspection module overrides the installed
    # package. Replay display uses the real current journal and no synthetic fills.
    code=r"""
import sys,importlib.util,time,unittest
from pathlib import Path
from fastapi import HTTPException
repo,pkg,day=Path(sys.argv[1]),Path(sys.argv[2]),sys.argv[3]
sys.path.insert(0,str(repo/'backend'))
name='market_lab.hilega_rsi_two_route_v1.native_inspection'
spec=importlib.util.spec_from_file_location(name,pkg/'backend/market_lab/hilega_rsi_two_route_v1/native_inspection.py')
m=importlib.util.module_from_spec(spec);sys.modules[name]=m;spec.loader.exec_module(m)
suite=unittest.defaultTestLoader.discover(str(pkg/'tests'),pattern='test_hilega_native_inspection_v15.py')
assert unittest.TextTestRunner(verbosity=1).run(suite).wasSuccessful(),'STAGED_TESTS_FAILED'
from market_lab.hilega_directional_candle_ui_v1 import build_live_directional_candles
for i in range(75):
    try:
        feed=build_live_directional_candles(day,audit_only=True)
        break
    except HTTPException as e:
        if e.status_code!=503:raise
        if i%10==0:print('CACHE_WARMUP',e.detail,flush=True)
        time.sleep(2)
else:raise RuntimeError('STAGED_CACHE_TIMEOUT')
assert feed.get('display_strategy_version')==m.V15_VERSION,'WRONG_SESSION_VERSION'
rows=[r for r in feed['rows'] if r.get('strategy_version')==m.V15_VERSION and r.get('decision_interval_minutes')==3 and r.get('directional_evidence') is True and r.get('audit_status') in ('PROCESSED','RECOVERED') and not r.get('manual_exit')]
assert rows and all(isinstance(r.get('strategy_steps'),list) and r['strategy_steps'] for r in rows),'NO_VALID_NATIVE_AUDIT_ROWS'
print('STAGED_REAL_SESSION_CANDLE_AUDIT_PASS',len(rows),rows[-1]['decision_timestamp'],flush=True)
"""
    subprocess.run([str(repo/".venv/bin/python"),"-I","-B","-u","-c",code,str(repo),str(pkg),day],cwd=repo,check=True,timeout=210)
def smoke(day):
    safety(True)
    for path in ("/api/live-shadow/hilega-directional/status?fast=true",
                 "/api/live-shadow/hilega-rsi-two-route/e08/combined-live/status",
                 "/api/nifty-three-strike-oi/data",
                 "/api/nifty-three-strike-oi/trades"):
        get(path,retry=True);print("ROUTE_HTTP_200",path,flush=True)
    feed=get("/api/live-shadow/hilega-directional-candles/live?audit_only=true&session_date="+day,retry=True)
    need(feed.get("session_date")==day and feed.get("display_strategy_version")==VERSION,"NATIVE_VERSION_MISMATCH")
    rows=[r for r in feed["rows"] if r.get("strategy_version")==VERSION and r.get("directional_evidence") is True and r.get("decision_interval_minutes")==3 and r.get("audit_status") in ("PROCESSED","RECOVERED")]
    need(rows and all(r.get("strategy_steps") for r in rows),"NATIVE_AUDIT_EMPTY")
    print("NATIVE_CANDLE_API_PASS",len(rows),max(r["decision_timestamp"] for r in rows),flush=True)
def main():
    p=argparse.ArgumentParser();p.add_argument("--repo",type=Path,required=True);p.add_argument("--package",type=Path,required=True);p.add_argument("--apply",action="store_true",required=True)
    a=p.parse_args();repo=a.repo.resolve();pkg=a.package.resolve();os.umask(0o077)
    def interrupted(sig,frame):raise KeyboardInterrupt("signal "+str(sig))
    signal.signal(signal.SIGTERM,interrupted)
    day=datetime.now(ZoneInfo("Asia/Kolkata")).date().isoformat()
    backup=None
    with (Path.home()/".nifty-row-f-deploy.lock").open("a") as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        pins(repo,pkg);before=protected();safety();h=sha(repo/REL)
        need(h in (OLD,NEW),"NATIVE_INSPECTION_SOURCE_MISMATCH:"+h)
        print("EXACT_SOURCE_PINS_PASS",flush=True)
        stage(repo,pkg,day)
        need(protected()==before,"PROTECTED_SERVICES_CHANGED_DURING_STAGE");pins(repo,pkg);need(sha(repo/REL)==h,"INSPECTION_CHANGED_DURING_STAGE")
        if h==OLD:
            backup=Path(tempfile.mkdtemp(prefix="hilega-native-inspection-backup-",dir=Path.home()))
            shutil.copy2(repo/REL,backup/"native_inspection.py")
            print("BACKUP_DIRECTORY:",backup,flush=True)
            try:
                atomic(pkg/REL,repo/REL)
                ctl("restart",API);smoke(day)
                need(protected()==before,"PROTECTED_SERVICES_CHANGED")
                need(sha(repo/REL)==NEW,"LIVE_INSPECTION_HASH_MISMATCH")
            except BaseException:
                need(sha(backup/"native_inspection.py")==OLD,"BACKUP_CORRUPT")
                atomic(backup/"native_inspection.py",repo/REL);ctl("restart",API);safety(True)
                print("BACKEND_ROLLBACK_PASS",flush=True);raise
        else:smoke(day)
        print("BACKEND_DEPLOYMENT_PASS",json.dumps({"backup":str(backup),"restarted_only":API if h==OLD else None,"protected_services_unchanged":True,"inspection_only":True,"broker_execution_enabled":False}),flush=True)
    # UI has its own lock, exact source pins, backup and asset rollback. If its
    # build fails, the independently proved backend repair remains installed.
    subprocess.run([str(repo/".venv/bin/python"),"-I","-B","-u",str(pkg/"scripts/deploy_hilega_native_candle_audit_v1.py"),"--repo",str(repo),"--package",str(pkg),"--apply"],cwd=repo,check=True)
    print("NATIVE_CANDLE_AUDIT_FULL_DEPLOYMENT_PASS",flush=True)
if __name__=="__main__":main()
