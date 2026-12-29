"""Isolated spot-subscription fix; restart only the observation publisher."""
import argparse
import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timezone

OLD="a06b72abe1a581cffe19c7c1426344832959654f8309159fbe5229d5c16ef80b"
NEW="038e9f59c1694ec273b621a3f725404b861216d61861ea7a068e8e458c60500f"
TEST="0db899e37e513ca03293c276d6f4b00ba7a4e33db989d27cf618200f28dd09b9"
UNIT="hilega-policy-observer.service"
REL="hilega_policy_live/publisher.py"
def need(ok,msg):
    if not ok:raise RuntimeError(msg)
def sha(p):
    need(p.is_file() and not p.is_symlink(),"INVALID_FILE:"+str(p))
    return hashlib.sha256(p.read_bytes()).hexdigest()
def atomic(src,dst):
    fd,name=tempfile.mkstemp(dir=dst.parent,prefix=".publisher-spot-");os.close(fd)
    try:
        shutil.copy2(src,name)
        os.replace(name,dst)
    finally:Path(name).unlink(missing_ok=True)
def main():
    p=argparse.ArgumentParser();p.add_argument("--repo",type=Path,required=True)
    p.add_argument("--package",type=Path,required=True);p.add_argument("--apply",action="store_true",required=True);a=p.parse_args()
    os.umask(0o077)
    repo=a.repo.resolve();package=a.package.resolve()
    os.chdir(repo);sys.path[:0]=[str(repo/"scripts"),str(repo/"backend")]
    import hilega_e08_lifecycle_v1 as life
    live=repo/REL;candidate=package/REL;test=package/"tests/test_hilega_independent_spot_subscription_v1.py"
    need(sha(live)==OLD and sha(candidate)==NEW and sha(test)==TEST,"EXACT_SOURCE_PINS")
    subprocess.run([str(repo/".venv/bin/python"),"-I","-B",str(test)],check=True)
    compile(candidate.read_bytes(),str(candidate),"exec")
    system=life.System(repo);manager=life.Lifecycle(repo,Path.home(),system)
    manager.safety()
    need(not system.current_units(),"E08_UNITS_ALREADY_PRESENT")
    need(not system.capture_socket().exists() and not system.capture_socket().is_symlink(),"CAPTURE_SOCKET_PRESENT")
    status_path=repo/"data/live-observation/hilega-strike-observation-v1/collector-status.json"
    previous=life.read(status_path)
    need(previous.get("pending_entries")==0 and previous.get("observation_only") is True
         and previous.get("execution_enabled") is False,"PUBLISHER_SAFETY")
    need(previous.get("status")=="DATA_OR_EVALUATION_ERROR" and previous.get("reason")=="SOURCE_POLICY_OR_VERSION_MISMATCH",
         "EXPECTED_POLICY_BLOCK_NOT_PRESENT")
    need(system.active(UNIT),"OBSERVER_NOT_ACTIVE")
    old_pid=int(previous["pid"])
    need(UNIT in Path(f"/proc/{old_pid}/cgroup").read_text(),"OBSERVER_PID_IDENTITY")
    def protected():
        rows=system.systemctl("list-units","--type=service","--state=running","--no-legend","--plain")
        names={line.split()[0] for line in rows.splitlines() if line.split()}
        return {u:system.systemctl("show",u,"-p","MainPID,InvocationID,NRestarts")
                for u in names if u!=UNIT and u.startswith(("hilega-","nifty-"))}
    before=protected()
    backup=Path(tempfile.mkdtemp(prefix="hilega-independent-spot-backup-",dir=Path.home()))
    shutil.copy2(live,backup/"publisher.py")
    print("BACKUP_DIRECTORY",backup,flush=True)
    try:
        atomic(candidate,live)
        system.systemctl("restart",UNIT)
        deadline=time.monotonic()+45
        while time.monotonic()<deadline:
            time.sleep(1)
            s=life.read(status_path)
            age=(datetime.now(timezone.utc)-datetime.fromisoformat(s["timestamp"])).total_seconds()
            if (s.get("pid")!=old_pid and s.get("stream_connected") is True and 0<=age<=10
                and s.get("execution_enabled") is False and s.get("observation_only") is True):
                break
        else:raise RuntimeError("PUBLISHER_RESTART_NOT_READY")
        need(system.active(UNIT) and protected()==before and sha(live)==NEW,"POST_DEPLOYMENT_GUARD")
        manager.safety()
        print("PUBLISHER_SPOT_SUBSCRIPTION_DEPLOYMENT_PASS",flush=True)
        print("NEW_PUBLISHER_PID",s["pid"],flush=True)
        print("POLICY_STATUS",s.get("status"),s.get("reason"),flush=True)
        print("ONLY_OBSERVATION_PUBLISHER_RESTARTED",flush=True)
    except BaseException:
        atomic(backup/"publisher.py",live)
        system.systemctl("restart",UNIT)
        print("PUBLISHER_ROLLBACK_REQUESTED",flush=True)
        raise
if __name__=="__main__":main()
