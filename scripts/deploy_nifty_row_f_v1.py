"""Pinned, targeted shadow-only deployment. No market-hours restriction."""
import argparse, hashlib, json, os, shutil, subprocess, sys, tempfile, time, fcntl
from datetime import datetime
from pathlib import Path
from urllib.request import urlopen
from urllib.error import HTTPError, URLError

API="hilega-api.service"
OI="nifty-three-strike-oi-worker.service"
NEW=("backend/market_lab/nifty_oi_quadrant_v1.py","backend/market_lab/nifty_oi_row_f_shadow_v1.py")
ART="data/live-observation/nifty-three-strike-oi/row_f_qualified_v1.json"
ROUTES=("/api/health","/","/api/config-schema","/api/state?history_limit=1","/api/live-shadow/hilega-pcr/context?horizon=300",
        "/api/live-shadow/hilega-directional/status?fast=true","/api/live-shadow/hilega-rsi-two-route/e08/combined-live/status",
        "/api/nifty-three-strike-oi/data","/api/nifty-three-strike-oi/backtest-ledger","/nifty-three-strike-oi")
def need(v,msg):
    if not v:raise RuntimeError(msg)
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def cmd(*a,**kw):return subprocess.run(a,check=True,text=True,**kw)
def system(*a):return cmd("systemctl","--user",*a,capture_output=True,timeout=90).stdout
def pid(u):
    fields=dict(l.split("=",1) for l in system("show",u,"-p","MainPID","-p","ActiveState").splitlines())
    need(fields["ActiveState"]=="active" and int(fields["MainPID"])>0,"UNIT_NOT_ACTIVE:"+u)
    return int(fields["MainPID"])
def protected():
    return {u:pid(u) for l in system("list-units","--state=running","--type=service","--plain","--no-legend").splitlines()
        if l.split() for u in [l.split()[0]] if u not in (API,OI) and u.startswith(("hilega-","nifty-"))}
def get(route):
    for i in range(9):
        try:
            with urlopen("http://127.0.0.1:8123"+route,timeout=10) as r:
                b=r.read();need(r.status==200,"HTTP_NOT_200")
                return b
        except HTTPError as e:
            if e.code not in (429,502,503,504) or i==8:raise
        except (URLError,ConnectionError,TimeoutError):
            if i==8:raise
        print("ROUTE_RETRY",route,flush=True);time.sleep(min(2**(i+1),8))
def smoke(candidate=False):
    for route in ROUTES:
        b=get(route);print("ROUTE_HTTP_200",route,flush=True)
        if route=="/api/health":
            h=json.loads(b);need(h.get("status")=="ok" and h.get("execution")=="not_enabled","EXECUTION_SAFETY")
        if candidate and route.endswith("/backtest-ledger"):
            need(len(json.loads(b)["trades_by_variant"]["row_f_oi_decreasing"])==72,"ROW_F_LEDGER_MISMATCH")
def baseline(repo,pkg):
    pins=json.loads((pkg/"scripts/row_f_baseline_v1.json").read_text())
    for rel,h in pins.items():
        p=repo/rel
        need(p.is_file() and not p.is_symlink() and sha(p)==h,"LIVE_SOURCE_HASH_MISMATCH:"+rel)
    for rel in NEW+(ART,):
        need(not (repo/rel).exists() and not (repo/rel).is_symlink(),"UNREVIEWED_EXISTING_FILE:"+rel)
    return [x for x in pins if not x.startswith("scripts/")]+list(NEW)
def resource_sample(seconds):
    def snapshot(p):
        base=Path(f"/proc/{p}")
        st=(base/"stat").read_text().rsplit(")",1)[1].split()
        io=dict(x.split(": ",1) for x in (base/"io").read_text().splitlines())
        rss=next(int(l.split()[1])/1024 for l in (base/"status").read_text().splitlines() if l.startswith("VmRSS:"))
        return int(st[11])+int(st[12]),int(io["rchar"]),int(io["write_bytes"]),rss
    ids={u:pid(u) for u in (API,OI)}
    a={u:snapshot(p) for u,p in ids.items()};t=time.monotonic();time.sleep(seconds)
    elapsed=time.monotonic()-t
    need(all(pid(u)==p for u,p in ids.items()),"SAMPLE_PID_CHANGED")
    b={u:snapshot(p) for u,p in ids.items()}
    return {u:dict(pid=p,cpu_pct=round(100*(b[u][0]-a[u][0])/os.sysconf("SC_CLK_TCK")/elapsed,2),
        logical_read_mib=round((b[u][1]-a[u][1])/1048576,2),
        write_mib=round((b[u][2]-a[u][2])/1048576,2),rss_mib=round(b[u][3],2)) for u,p in ids.items()}

def install(repo,pkg,apply):
    files=baseline(repo,pkg)
    print("EXACT_BASELINE_PINS_PASS")
    if not apply:return
    old=protected(); smoke()
    reference=repo/"data/live-observation/nifty-three-strike-oi/backtest_trade_ledger_v2.json"
    reference_hash=sha(reference)
    before=resource_sample(10)
    print("BASELINE_RESOURCE",json.dumps(before),flush=True)
    py=str(repo/".venv/bin/python")
    backup=Path(tempfile.mkdtemp(prefix="nifty-row-f-backup-"+datetime.now().strftime("%Y%m%d-%H%M%S")+"-",dir=Path.home()))
    print("BACKUP_DIRECTORY:",backup,flush=True)
    for rel in files:
        if (repo/rel).exists():
            dst=backup/rel;dst.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(repo/rel,dst)
    shutil.copytree(repo/"frontend/dist",backup/"dist")
    history=repo/"data/nifty_three_strike_history.json"
    if history.is_file():shutil.copy2(history,backup/"history-before.json")
    with tempfile.TemporaryDirectory(prefix="row-f-stage.") as d:
        stage=Path(d)
        for name in ("backend","frontend"):
            shutil.copytree(repo/name,stage/name,ignore=shutil.ignore_patterns("__pycache__","node_modules","dist",".git","*.tsbuildinfo"))
        for rel in files:
            p=stage/rel;p.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(pkg/rel,p)
        (stage/"tests").mkdir()
        tests=("test_nifty_three_strike_oi_v1.py","test_nifty_three_strike_oi_commentary_v1.py","test_nifty_row_f_v1.py")
        for n in tests:
            source=pkg/"tests"/n
            need(source.is_file() and not source.is_symlink(),"PACKAGED_REGRESSION_MISSING:"+n)
            shutil.copy2(source,stage/"tests"/n)
        env=dict(os.environ,PYTHONPATH=str(stage/"backend"),PYTHONDONTWRITEBYTECODE="1",
            HOME=str(stage/"home"))
        (stage/"home").mkdir()
        for name in ("UPSTOX_ACCESS_TOKEN","DBUS_SESSION_BUS_ADDRESS","XDG_RUNTIME_DIR"):env.pop(name,None)
        cmd(py,"-B","-m","pytest","-q",*(str(stage/"tests"/n) for n in tests),cwd=stage,env=env)
        # Original ledger and database are read only. Artifact is private until parity passes.
        cmd(py,"-I","-B","-u",str(pkg/"scripts/qualify_nifty_row_f_v1.py"),"--repo",str(repo),"--package",str(stage),"--output",str(stage/"qualified.json"),cwd=stage,env=env)
        cmd("npm","ci","--no-audit","--no-fund",cwd=stage/"frontend",env=env)
        cmd("npm","run","build",cwd=stage/"frontend",env=env)
        need((stage/"frontend/dist/index.html").is_file(),"BUILD_MISSING")
        baseline(repo,pkg);need(protected()==old,"PROTECTED_PID_CHANGED")
        smoke()
        # Rollback manages only feature files and the two approved service units.
        def recovery():
            system("stop",OI);system("stop",API)
            for rel in files:
                if (backup/rel).is_file():shutil.copy2(backup/rel,repo/rel)
                else:(repo/rel).unlink(missing_ok=True)
            (repo/ART).unlink(missing_ok=True)
            shutil.rmtree(repo/"frontend/dist",ignore_errors=True)
            shutil.copytree(backup/"dist",repo/"frontend/dist")
            for u in (API,OI):
                system("reset-failed",u);system("start",u)
                if u==API:get("/api/health")
            smoke()
        try:
            system("stop",OI);system("stop",API)
            for rel in files:shutil.copy2(stage/rel,repo/rel)
            shutil.copy2(stage/"qualified.json",repo/ART)
            shutil.rmtree(repo/"frontend/dist")
            shutil.copytree(stage/"frontend/dist",repo/"frontend/dist")
            system("reset-failed",API);system("start",API);get("/api/health")
            system("reset-failed",OI);system("start",OI)
            smoke(True)
            need(protected()==old,"PROTECTED_PID_CHANGED")
            for rel in files:need(sha(repo/rel)==sha(stage/rel),"APPLIED_HASH_MISMATCH:"+rel)
            need(sha(reference)==reference_hash,"REFERENCE_LEDGER_CHANGED")
            after=resource_sample(30)
            print("POST_DEPLOY_RESOURCE",json.dumps(after),flush=True)
            need(protected()==old,"PROTECTED_PID_CHANGED")
            smoke(True)
            receipt=dict(before_resources=before,after_resources=after,status="DEPLOYMENT_PASS",backup=str(backup),profile="Row F shadow",api_pid=pid(API),oi_pid=pid(OI),
                protected_services_unchanged=True,files={rel:sha(repo/rel) for rel in files},reference_ledger_unchanged=True)
            for u in (API,OI):
                rss=next(l for l in Path(f"/proc/{pid(u)}/status").read_text().splitlines() if l.startswith("VmRSS:"))
                print(u,rss)
            (backup/"receipt.json").write_text(json.dumps(receipt,indent=2))
            print("DEPLOYMENT_PASS",json.dumps(receipt))
        except BaseException:
            recovery();print("ROLLBACK_PASS");raise
def main():
    a=argparse.ArgumentParser()
    a.add_argument("--repo",type=Path,required=True);a.add_argument("--package",type=Path,required=True)
    g=a.add_mutually_exclusive_group(required=True);g.add_argument("--check",action="store_true");g.add_argument("--apply",action="store_true")
    p=a.parse_args();os.umask(0o077)
    if p.apply:
        with (Path.home()/".nifty-row-f-deploy.lock").open("a") as lock:
            fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
            install(p.repo.resolve(),p.package.resolve(),True)
    else:install(p.repo.resolve(),p.package.resolve(),False)
if __name__=="__main__":main()
