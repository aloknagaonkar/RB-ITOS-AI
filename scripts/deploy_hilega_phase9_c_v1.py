"""Install qualified Phase 9C API display sources; only restart hilega-api."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import statistics
import subprocess as sp
import sys
import tempfile
import time
from datetime import datetime
from urllib.error import HTTPError, URLError
from urllib.request import urlopen
from zoneinfo import ZoneInfo

API="hilega-api.service"
FILES={
 "hilega_ui_journal_cache_v1.py":("5e78f41c2cf3e597b631e0071313c4bb50bec9da","cfba2971a1e155695ea636824ed07973083771dc"),
 "hilega_directional_candle_ui_v1.py":("4686e3c3ff33e0a759173c6110f0e5775016098d","ed046850413d4f736e4ce9435bfae25cccce61b7"),
 "hilega_directional_live_shadow_ui_v1.py":("5283cebee51ffc158e0304de6394ee5c93540a45","80643750e5318a66130d2152873125f1ec8df3c7"),
 "hilega_milega_live_shadow_ui_v1.py":("2ce8355249fe8810f16c90e6adfa02b0eb789417","79b80d81b2d1e1daf1378acbe67d43d71b168f67")}
QUAL_SHA="c1e6b97a1f74db0d978695b41d5eee3ff8f58da8878a4d31f90e1643ca63b1f1"
CRITICAL=("hilega-e08-lifecycle-v1.service","hilega-e08-validation-monitor.service",
          "nifty-three-strike-oi-worker.service","hilega-production-source-worker.service",
          "hilega-upstox-sandbox.service","hilega-display-subscriptions.service",
          "hilega-worker.service","hilega-policy-observer.service")
ROUTES=("/api/health","/api/config-schema","/api/state?history_limit=1",
        "/api/live-shadow/hilega-pcr/context?horizon=300",
        "/api/live-shadow/hilega-directional/status?fast=true",
        "/api/live-shadow/hilega-directional/trade-dashboard",
        "/api/live-shadow/hilega-directional-candles/live?audit_only=true",
        "/api/live-shadow/hilega-rsi-two-route/e08/combined-live/status",
        "/api/nifty-three-strike-oi/data")

def need(ok,message):
    if not ok:raise RuntimeError(message)

def regular(path):
    need(path.is_file() and not path.is_symlink(),"NOT_REGULAR: "+str(path))
    return path.read_bytes()

def blob(raw):
    return hashlib.sha1(b"blob "+str(len(raw)).encode()+b"\0"+raw).hexdigest()

def unit(name):
    raw=sp.check_output(["systemctl","--user","show",name,"-p","MainPID,ActiveState,NRestarts,InvocationID"],text=True)
    return dict(line.split("=",1) for line in raw.splitlines() if "=" in line)

def protected():
    raw=sp.check_output(["systemctl","--user","list-units","--type=service","--state=running","--no-legend","--plain"],text=True)
    units={line.split()[0] for line in raw.splitlines() if line.strip()}|set(CRITICAL)
    return {name:unit(name) for name in sorted(units-{API})}

def api_pid(repo):
    info=unit(API);pid=int(info["MainPID"])
    need(info["ActiveState"]=="active" and pid>0,"API_NOT_ACTIVE")
    cwd=Path(f"/proc/{pid}/cwd").resolve()
    need(cwd==repo,"API_WORKING_DIRECTORY_MISMATCH: "+str(cwd))
    return pid

def sample(pid):
    base=Path(f"/proc/{pid}")
    fields=(base/"stat").read_text().rsplit(")",1)[1].split()
    io=dict(line.split(": ",1) for line in (base/"io").read_text().splitlines())
    rss=next(int(x.split()[1])/1024 for x in (base/"status").read_text().splitlines() if x.startswith("VmRSS:"))
    return (time.monotonic(),int(fields[11])+int(fields[12]),float(rss),int(io["rchar"]),int(io["write_bytes"]))

def resource_window(repo,pid,seconds):
    first=sample(pid);readings=[first[2]];deadline=first[0]+seconds
    while time.monotonic()<deadline:
        time.sleep(min(5,max(0,deadline-time.monotonic())))
        need(api_pid(repo)==pid,"API_PID_CHANGED_DURING_SAMPLE")
        last=sample(pid);readings.append(last[2])
    return {"seconds":seconds,"cpu_pct":round((last[1]-first[1])/os.sysconf("SC_CLK_TCK")/(last[0]-first[0])*100,2),
            "rss_mib":round(last[2],2),"median_rss_mib":round(statistics.median(readings),2),
            "max_sampled_rss_mib":round(max(readings),2),"logical_read_mib":round((last[3]-first[3])/1048576,2),
            "accounted_write_mib":round((last[4]-first[4])/1048576,2)}

def get(path,attempts=8):
    for i in range(attempts):
        try:
            with urlopen("http://127.0.0.1:8123"+path,timeout=12) as r:
                need(r.status==200,"HTTP_NOT_200: "+path)
                result=json.loads(r.read())
                print("ROUTE_HTTP_200:",path,flush=True)
                return result
        except HTTPError as exc:
            if exc.code not in (502,503,504) or i==attempts-1:raise
            reason="HTTP "+str(exc.code)
        except (URLError,TimeoutError,ConnectionError) as exc:
            if i==attempts-1:raise
            reason=type(exc).__name__
        delay=min(8,2**(i+1))
        print("ROUTE_RETRY:",path,reason,"wait",delay,flush=True);time.sleep(delay)

def smoke():
    for path in ROUTES:
        result=get(path)
        if path=="/api/health":
            need(result.get("status")=="ok" and result.get("execution")=="not_enabled","API_OBSERVATION_HEALTH_MISMATCH")
        if path.endswith("/trade-dashboard"):
            need(result.get("observation_only") is True and result.get("execution_enabled") is False,"DASHBOARD_SAFETY_MISMATCH")

def atomic(src,dst):
    fd,tmp=tempfile.mkstemp(dir=dst.parent,prefix=".phase9c-")
    try:
        with os.fdopen(fd,"wb") as f:
            f.write(regular(src));f.flush();os.fsync(f.fileno())
        os.chmod(tmp,src.stat().st_mode&0o777)
        os.replace(tmp,dst)
    finally:
        if os.path.exists(tmp):os.unlink(tmp)

def restart(repo,old):
    sp.run(["systemctl","--user","restart",API],check=True,timeout=60)
    health=get("/api/health",attempts=12)
    need(health.get("status")=="ok" and health.get("execution")=="not_enabled","API_STARTUP_HEALTH_FAILED")
    new=api_pid(repo);need(new!=old,"API_PID_NOT_CHANGED")
    return new

def rollback(repo,backup,changed,restart_attempted):
    for name in reversed(changed):
        atomic(backup/name,repo/"backend/market_lab"/name)
    if restart_attempted:
        state=unit(API)
        old=int(state.get("MainPID",0))
        # Recover if systemd throttled the approved API restart, never touch others.
        sp.run(["systemctl","--user","reset-failed",API],check=True)
        restart(repo,old)
    smoke()
    print("ROLLBACK_PASS — API RECOVERED",flush=True)

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--repo",type=Path,required=True);parser.add_argument("--package",type=Path,required=True)
    parser.add_argument("--apply",action="store_true",required=True)
    a=parser.parse_args();os.umask(0o077)
    repo=a.repo.resolve();package=a.package.resolve();base=repo/"backend/market_lab"
    need(base.is_dir() and not base.is_symlink(),"LIVE_BACKEND_INVALID")
    qualifier=package/"scripts/qualify_hilega_phase9_c_v1.py"
    need(hashlib.sha256(regular(qualifier)).hexdigest()==QUAL_SHA,"QUALIFIER_SHA_MISMATCH")
    def hashes():
        for name,(old,new) in FILES.items():
            need(blob(regular(base/name))==old,"LIVE_BASELINE_HASH_MISMATCH: "+name)
            need(blob(regular(package/"backend/market_lab"/name))==new,"PACKAGE_HASH_MISMATCH: "+name)
    hashes()
    first=api_pid(repo);other=protected()
    need(all(other[u]["ActiveState"]=="active" for u in CRITICAL),"PROTECTED_UNIT_NOT_ACTIVE")
    initial=resource_window(repo,first,10)
    print("BASELINE_RESOURCE",json.dumps(initial),flush=True)
    backup=Path(tempfile.mkdtemp(prefix="hilega-phase9c-backup-"+datetime.now(ZoneInfo("Asia/Kolkata")).strftime("%Y%m%d-%H%M%S")+"-",dir=Path.home()))
    for name in FILES:shutil.copy2(base/name,backup/name)
    (backup/"protected-before.json").write_text(json.dumps(other,indent=2))
    print("BACKUP_DIRECTORY:",backup,flush=True)
    # Requalify the exact package against a private real-journal snapshot.
    sp.run([sys.executable,"-I","-B",str(qualifier),"--repo",str(repo),"--package",str(package)],check=True,timeout=1500)
    smoke()
    hashes();need(protected()==other and api_pid(repo)==first,"PRE_APPLY_STATE_CHANGED")
    changed=[];attempted=False
    try:
        for name in FILES:
            changed.append(name)
            atomic(package/"backend/market_lab"/name,base/name)
        for name,(_,new) in FILES.items():need(blob(regular(base/name))==new,"INSTALLED_SOURCE_HASH_MISMATCH")
        need(protected()==other and api_pid(repo)==first,"PRE_RESTART_STATE_CHANGED")
        started=time.time()
        attempted=True;current=restart(repo,first);smoke()
        need(protected()==other,"PROTECTED_SERVICE_CHANGED")
        short=resource_window(repo,current,30)
        print("RESOURCE_30_SECONDS",json.dumps(short),flush=True)
        long=resource_window(repo,current,120)
        print("RESOURCE_120_SECONDS",json.dumps(long),flush=True)
        # Full audit verification can briefly exceed the warm RSS target.
        # Gate sustained and final RSS, not an isolated transient sample.
        need(short["median_rss_mib"]<400 and long["median_rss_mib"]<400 and long["rss_mib"]<400,"WARM_API_RSS_TARGET_NOT_MET")
        smoke()
        need(api_pid(repo)==current and protected()==other,"POST_DEPLOY_SERVICE_STATE_CHANGED")
        final_rss=round(sample(current)[2],2)
        need(final_rss<400,"FINAL_API_RSS_TARGET_NOT_MET")
        log=sp.check_output(["journalctl","--user","-u",API,"--since","@"+str(int(started)),"--no-pager","-o","cat"],text=True)
        need(not any(x in log for x in ("Traceback (most recent call last)", "Failed with result", "Start request repeated too quickly")),"API_STARTUP_JOURNAL_ERROR")
        report={"backup":str(backup),"before_pid":first,"after_pid":current,
                "before_rss_mib":initial["rss_mib"],"after_rss_mib":final_rss,
                "sample_30s":short,"sample_120s":long,"restarted_only":API,
                "protected_services_unchanged":True}
        (backup/"deployment-result.json").write_text(json.dumps(report,indent=2))
        print("DEPLOYMENT_PASS",json.dumps(report),flush=True)
    except BaseException:
        print("ROLLBACK_ATTEMPT",flush=True)
        rollback(repo,backup,changed,attempted)
        raise

if __name__=="__main__":main()
