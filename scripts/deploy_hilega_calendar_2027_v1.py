"""Install only the already-qualified two calendar modules. No service or broker actions."""
import argparse
import fcntl
import hashlib
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
from datetime import datetime, time
from urllib.request import build_opener, ProxyHandler
from zoneinfo import ZoneInfo

QUALIFIER_SHA = "4a6a85c176d4ece1b1bb91de146b84dde52c3ae027108a9bce3df09c06157ee9"
NEW = {
    "backend/market_lab/hilega_rsi_two_route_v1/calendar.py": "ea5f528d190a5f37f7b52c6133ab220e162551046067de68a510c106d83b48de",
    "backend/market_lab/hilega_three_minute_v1/warmup.py": "15c46d93c35e090a46db22345888dc415ae7730ea70adf71ccdece48cfd582ec",
}
def need(ok, reason):
    if not ok:
        raise RuntimeError(reason)
def sha(raw):
    return hashlib.sha256(raw).hexdigest()
def regular(path):
    need(path.is_file() and not any(p.is_symlink() for p in (path,*path.parents)), "REGULAR_SOURCE_REQUIRED:"+str(path))
    return path.read_bytes()
def outside_market():
    n = datetime.now(ZoneInfo("Asia/Kolkata"))
    need(n.weekday() >= 5 or n.time() > time(15,35), "AFTER_MARKET_OR_WEEKEND_ONLY")
def health():
    with build_opener(ProxyHandler({})).open("http://127.0.0.1:8123/api/health",timeout=10) as r:
        need(json.load(r)=={"status":"ok","execution":"not_enabled"}, "API_EXECUTION_SAFETY")
def atomic(path, raw, mode):
    fd, tmp = tempfile.mkstemp(prefix=".calendar-2027-", dir=path.parent)
    try:
        with os.fdopen(fd,"wb") as f:
            os.fchmod(f.fileno(),mode & 0o777)
            f.write(raw); f.flush(); os.fsync(f.fileno())
        os.replace(tmp,path)
        dfd=os.open(path.parent,os.O_RDONLY)
        try:os.fsync(dfd)
        finally:os.close(dfd)
    finally:
        Path(tmp).unlink(missing_ok=True)
def stage(repo,q):
    staged={}
    for rel, old_pin in q.PINS.items():
        raw=regular(repo/rel)
        need(sha(raw)==old_pin,"LIVE_SOURCE_PIN_MISMATCH:"+rel)
        updated=q.candidate(raw.decode()).encode()
        need(sha(updated)==NEW[rel],"CANDIDATE_PIN_MISMATCH:"+rel)
        q.validate(raw.decode(),updated.decode())
        staged[rel]=(raw,updated,(repo/rel).stat().st_mode)
    return staged
def install(repo,q,apply):
    staged=stage(repo,q)
    health()
    print("CALENDAR_STAGE_AND_API_SAFETY_PASS",flush=True)
    if not apply:
        print("CALENDAR_DEPLOYMENT_CHECK_PASS; NO_SOURCE_CHANGES")
        return
    outside_market()
    # No service stop/restart here, including sandbox and sealed reference.
    backup=Path(tempfile.mkdtemp(prefix="hilega-calendar-2027-backup-",dir=Path.home()))
    print("BACKUP_DIRECTORY",backup,flush=True)
    for rel,(old,new,mode) in staged.items():
        target=backup/rel;target.parent.mkdir(parents=True,exist_ok=True)
        shutil.copy2(repo/rel,target)
        need(sha(regular(target))==q.PINS[rel],"BACKUP_PIN_MISMATCH:"+rel)
    (backup/"manifest.json").write_text(json.dumps({"old":q.PINS,"new":NEW,"activation":"NOT_PERFORMED"},indent=2)+"\n")
    changed=[]
    try:
        for rel,(old,new,mode) in staged.items():
            need(regular(repo/rel)==old,"SOURCE_CHANGED_DURING_INSTALL:"+rel)
        for rel,(old,new,mode) in staged.items():
            changed.append(rel)
            atomic(repo/rel,new,mode)
            need(sha(regular(repo/rel))==NEW[rel],"INSTALLED_PIN_MISMATCH:"+rel)
        health()
    except BaseException:
        for rel in reversed(changed):
            old,new,mode=staged[rel]
            # Do not clobber an independent concurrent modification.
            need(sha(regular(repo/rel)) in (q.PINS[rel],NEW[rel]),"ROLLBACK_CONFLICT:"+rel)
            atomic(repo/rel,old,mode)
            need(sha(regular(repo/rel))==q.PINS[rel],"ROLLBACK_PIN_MISMATCH:"+rel)
        print("CALENDAR_SOURCE_ROLLBACK_PASS",flush=True)
        raise
    print(json.dumps(dict(status="CALENDAR_2027_SOURCE_DEPLOYMENT_PASS",backup=str(backup),
        files=NEW,activation_pending=True,service_restarts=False,database_writes=False,
        broker_execution_enabled=False)),flush=True)

def rollback(repo,q,backup):
    outside_market()
    need(backup.parent==Path.home() and backup.name.startswith("hilega-calendar-2027-backup-"),"INVALID_BACKUP")
    manifest=json.loads(regular(backup/"manifest.json"))
    need(manifest.get("old")==q.PINS and manifest.get("new")==NEW,"BACKUP_MANIFEST_MISMATCH")
    staged={}
    for rel in q.PINS:
        original=regular(backup/rel)
        current=regular(repo/rel)
        need(sha(original)==q.PINS[rel] and sha(current)==NEW[rel],"ROLLBACK_PIN_MISMATCH:"+rel)
        staged[rel]=(original,current,(backup/rel).stat().st_mode)
    done=[]
    try:
        for rel,(raw,current,mode) in staged.items():
            need(regular(repo/rel)==current,"ROLLBACK_SOURCE_CHANGED:"+rel)
            done.append(rel);atomic(repo/rel,raw,mode)
            need(sha(regular(repo/rel))==q.PINS[rel],"RESTORED_PIN_MISMATCH:"+rel)
    except BaseException:
        for rel in reversed(done):
            raw,current,mode=staged[rel]
            need(sha(regular(repo/rel)) in (q.PINS[rel],NEW[rel]),"ROLLBACK_RECOVERY_CONFLICT:"+rel)
            atomic(repo/rel,current,mode)
        raise
    print("CALENDAR_SOURCE_ROLLBACK_PASS; SERVICE_RELOAD_NOT_PERFORMED")

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo",required=True,type=Path)
    mode=parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--check",action="store_true")
    mode.add_argument("--apply",action="store_true")
    mode.add_argument("--rollback",type=Path)
    a=parser.parse_args()
    root=Path(__file__).resolve().parent
    need(sha(regular(root/"qualify_hilega_calendar_2027_v1.py"))==QUALIFIER_SHA,"QUALIFIER_PIN_MISMATCH")
    sys.path.insert(0,str(root))
    import qualify_hilega_calendar_2027_v1 as q
    repo=a.repo.resolve()
    if a.check:
        install(repo,q,False)
        return
    outside_market()
    lock=Path.home()/".hilega-calendar-2027-deployment.lock"
    fd=os.open(lock,os.O_WRONLY|os.O_CREAT|os.O_NOFOLLOW,0o600)
    with os.fdopen(fd,"a") as f:
        fcntl.flock(f,fcntl.LOCK_EX|fcntl.LOCK_NB)
        if a.rollback:rollback(repo,q,a.rollback.absolute())
        else:install(repo,q,True)
if __name__=="__main__":
    main()
