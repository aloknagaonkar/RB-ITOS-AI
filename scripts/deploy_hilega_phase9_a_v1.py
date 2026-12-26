"""Phase 9A: stage and test frontend; additive SQLite index; zero service restarts."""
import argparse
import ctypes
from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
from datetime import datetime
from urllib.request import urlopen
from zoneinfo import ZoneInfo

IST = ZoneInfo("Asia/Kolkata")
UNITS = ("hilega-api.service", "hilega-worker.service", "hilega-policy-observer.service",
         "hilega-production-source-worker.service", "hilega-upstox-sandbox.service",
         "hilega-e08-lifecycle-v1.service", "hilega-e08-validation-monitor.service",
         "nifty-three-strike-oi-worker.service")
BASE = {"src/hilegaCombinedDecisionAudit.tsx": "64e4d67fabf12aa120a5c6bbe359ab06f330106e",
        "src/hilegaE08Workspace.tsx": "a8e5f961fe37bc6b0e5fab54ecf6db99b048b481"}
NEW = "src/hilegaE08Polling.ts"
INDEX = "ix_observations_session_date_id"
SQL = "CREATE INDEX IF NOT EXISTS ix_observations_session_date_id ON observations (session_date, id)"
QUERY = "EXPLAIN QUERY PLAN SELECT id FROM observations WHERE session_date=? ORDER BY id DESC LIMIT 1"

def need(ok, message):
    if not ok: raise RuntimeError(message)

def run(args, **kw):
    return subprocess.run(args, check=True, **kw)

def regular(p):
    need(p.is_file() and not p.is_symlink(), "NOT_REGULAR: "+str(p))
    return p.read_bytes()

def blob(raw):
    return hashlib.sha1(b"blob "+str(len(raw)).encode()+b"\0"+raw).hexdigest()

def manifest(root):
    return {str(p.relative_to(root)): hashlib.sha256(regular(p)).hexdigest()
            for p in sorted(root.rglob("*")) if p.is_file()
            and not any(x in ("node_modules", "dist", ".git") for x in p.relative_to(root).parts)}

def dist_manifest(root):
    return {str(p.relative_to(root)):hashlib.sha256(regular(p)).hexdigest() for p in sorted(root.rglob("*")) if p.is_file()}

def services():
    result={}
    for u in UNITS:
        raw=subprocess.check_output(["systemctl","--user","show",u,
                                     "-p","ActiveState,MainPID,NRestarts"],text=True)
        state=dict(row.split("=",1) for row in raw.splitlines() if "=" in row)
        result[u]=state
    for u in (UNITS[0],UNITS[5],UNITS[6]):
        need(result[u].get("ActiveState")=="active" and int(result[u].get("MainPID",0))>0,
             "PROTECTED_SERVICE_NOT_ACTIVE: "+u)
    return result

def http(path):
    with urlopen("http://127.0.0.1:8123"+path,timeout=10) as r:
        need(r.status==200, "HTTP_FAILURE: "+path)
        return r.read()

def smoke(dist):
    need(http("/")==regular(dist/"index.html"),"LIVE_INDEX_MISMATCH")
    for path in re.findall(r'(?:src|href)="(/assets/[^"]+)"',regular(dist/"index.html").decode()):
        need(http(path)==regular(dist/path.lstrip("/")),"LIVE_ASSET_MISMATCH: "+path)
    need(json.loads(http("/api/health")).get("status")=="ok","API_HEALTH_FAILED")

def inspect_index(db):
    cols=[r[1] for r in db.execute("PRAGMA table_info(observations)")]
    need("session_date" in cols and "id" in cols,"OBSERVATION_SCHEMA_MISMATCH")
    indexes=list(db.execute("PRAGMA index_list(observations)"))
    existing=db.execute("SELECT tbl_name FROM sqlite_master WHERE type='index' AND name=?",(INDEX,)).fetchone()
    if existing:
        need(existing[0]=="observations" and [r[2] for r in db.execute("PRAGMA index_info("+INDEX+")")]==["session_date","id"],
             "INDEX_NAME_COLLISION")
    return {"indexes":indexes,"index_present":bool(existing),
            "schema":list(db.execute("SELECT type,name,sql FROM sqlite_master WHERE tbl_name='observations'")),
            "journal_mode":db.execute("PRAGMA journal_mode").fetchone()[0],
            "plan":list(db.execute(QUERY,(datetime.now(IST).date().isoformat(),)))}

def optimize(db):
    before=inspect_index(db)
    db.execute(SQL)
    db.execute("PRAGMA optimize")
    after=inspect_index(db)
    need(after["index_present"],"INDEX_CREATION_FAILED")
    return {"before":before,"after":after}

def maintenance_gate():
    now=datetime.now(IST)
    # SQLite index construction takes a writer lock; no market-hour maintenance.
    need(now.weekday()>=5 or not 905<=now.hour*100+now.minute<1540,
         "DB_INDEX_MAINTENANCE_OUTSIDE_09:05–15:40_IST_REQUIRED")

def exchange(a,b):
    # Linux atomic directory exchange: old dist remains available; no API restart.
    fn=ctypes.CDLL(None,use_errno=True).renameat2
    fn.argtypes=[ctypes.c_int,ctypes.c_char_p,ctypes.c_int,ctypes.c_char_p,ctypes.c_uint]
    fn.restype=ctypes.c_int
    if fn(-100,os.fsencode(a),-100,os.fsencode(b),2)!=0:
        raise OSError(ctypes.get_errno(),"atomic directory exchange failed")

def copy_atomic(src,dst):
    fd,tmp=tempfile.mkstemp(dir=dst.parent,prefix=".phase9a-")
    try:
        with os.fdopen(fd,"wb") as f:
            f.write(regular(src));f.flush();os.fsync(f.fileno())
        os.chmod(tmp,src.stat().st_mode & 0o777)
        os.replace(tmp,dst)
    finally:
        if os.path.exists(tmp):os.unlink(tmp)

def entry():
    p=argparse.ArgumentParser()
    p.add_argument("--repo",type=Path,required=True)
    p.add_argument("--package",type=Path,required=True)
    mode=p.add_mutually_exclusive_group(required=True)
    mode.add_argument("--qualify",action="store_true")
    mode.add_argument("--apply",action="store_true")
    args=p.parse_args()
    os.umask(0o077)
    repo=args.repo.resolve(); package=args.package.resolve(); front=repo/"frontend"
    dbfile=repo/"data/lab.db"
    need(dbfile.is_file() and not dbfile.is_symlink(),"LAB_DB_MISSING_OR_SYMLINK")
    need(front.is_dir() and not front.is_symlink() and (front/"dist").is_dir() and not (front/"dist").is_symlink(),"FRONTEND_DIST_INVALID")
    before=services()
    for relative,expected in BASE.items():
        need(blob(regular(front/relative))==expected,"LIVE_SOURCE_HASH_MISMATCH: "+relative)
    need(not (front/NEW).exists() and not (front/NEW).is_symlink(),"NEW_FILE_ALREADY_EXISTS")
    initial=manifest(front)
    original_dist=dist_manifest(front/"dist")
    with closing(sqlite3.connect(dbfile.as_uri()+"?mode=ro",uri=True,timeout=2)) as ro:
        info=inspect_index(ro)
    print("PRE_DEPLOY_QUERY_PLAN",info["plan"],flush=True)
    backup=None
    if args.apply:
        maintenance_gate()
        backup=Path(tempfile.mkdtemp(prefix="hilega-phase9a-backup-"+datetime.now(IST).strftime("%Y%m%d-%H%M%S")+"-",dir=Path.home()))
        print("BACKUP_DIRECTORY:",backup,flush=True)
        for path in BASE:
            (backup/path).parent.mkdir(parents=True,exist_ok=True)
            shutil.copy2(front/path,backup/path)
        shutil.copytree(front/"dist",backup/"dist")
        (backup/"sqlite-before.json").write_text(json.dumps(info,indent=2))
        (backup/"services-before.json").write_text(json.dumps(before,indent=2))
        (backup/"frontend-source-sha256.json").write_text(json.dumps(initial,indent=2))
    with tempfile.TemporaryDirectory(prefix=".hilega-phase9a-stage-",dir=repo.parent) as temp:
        stage=Path(temp)/"frontend"
        shutil.copytree(front,stage,ignore=shutil.ignore_patterns("node_modules","dist",".git","*.tsbuildinfo"))
        for path in (*BASE,NEW):
            shutil.copy2(package/"frontend"/path,stage/path)
        run(["npm","ci","--no-audit","--no-fund"],cwd=stage)
        run(["npm","run","build"],cwd=stage)
        verify=Path(temp)/"test";verify.mkdir()
        run([str(stage/"node_modules/.bin/tsc"),str(stage/NEW),"--target","ES2022","--module","ES2022","--lib","ES2022,DOM","--strict","--skipLibCheck","--outDir",str(verify)],cwd=stage)
        module=verify/"hilegaE08Polling.mjs"
        (verify/"hilegaE08Polling.js").rename(module)
        run(["node","--test",str(package/"frontend/tests/e08Polling.test.mjs")],env={**os.environ,"E08_POLLING_MODULE":module.as_uri()})
        run([sys.executable,"-I","-B",str(package/"tests/test_hilega_phase9_a_v1.py")])
        need(manifest(front)==initial and dist_manifest(front/"dist")==original_dist,"LIVE_FRONTEND_CHANGED_DURING_BUILD")
        need(services()==before,"SERVICE_STATE_CHANGED_DURING_BUILD")
        print("STAGED_FRONTEND_BUILD_AND_TESTS_PASS",flush=True)
        if args.qualify:
            print("QUALIFICATION_PASS — LIVE_FILES_UNCHANGED")
            return
        maintenance_gate()
        need(shutil.disk_usage(dbfile.parent).free>max(2*1024**3,dbfile.stat().st_size//5),"INSUFFICIENT_DB_DISK_HEADROOM")
        smoke(front/"dist")
        # Retain old hashed assets for already-open tabs; never replace a new asset.
        for src in (front/"dist/assets").rglob("*"):
            if src.is_file():
                dst=stage/"dist/assets"/src.relative_to(front/"dist/assets")
                if dst.exists():need(regular(dst)==regular(src),"HASHED_ASSET_COLLISION")
                else:dst.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(src,dst)
        need(manifest(front)==initial and dist_manifest(front/"dist")==original_dist and services()==before,"PRE_APPLY_STATE_CHANGED")
        conn=sqlite3.connect(dbfile.as_uri()+"?mode=rw",uri=True,timeout=2,isolation_level=None)
        changed=[];swapped=False;committed=False
        try:
            conn.execute("BEGIN IMMEDIATE")
            deadline=time.monotonic()+300
            conn.set_progress_handler(lambda: int(time.monotonic()>deadline),10000)
            report=optimize(conn)
            conn.set_progress_handler(None,0)
            print("POST_INDEX_QUERY_PLAN",report["after"]["plan"],flush=True)
            need(manifest(front)==initial and dist_manifest(front/"dist")==original_dist and services()==before,"PRE_PUBLISH_STATE_CHANGED")
            for path in (*BASE,NEW):
                copy_atomic(stage/path,front/path);changed.append(path)
            exchange(front/"dist",stage/"dist");swapped=True
            smoke(front/"dist")
            need(services()==before,"PROTECTED_SERVICE_STATE_CHANGED")
            (backup/"sqlite-plan-report.json").write_text(json.dumps(report,indent=2))
            # Commit only after frontend HTTP and protected PID checks.
            conn.execute("COMMIT");committed=True
        except BaseException:
            conn.set_progress_handler(None,0)
            try:
                if conn.in_transaction:conn.execute("ROLLBACK")
            finally:
                if swapped:exchange(front/"dist",stage/"dist")
                for path in reversed(changed):
                    if path==NEW:(front/path).unlink()
                    else:copy_atomic(backup/path,front/path)
            print("ROLLBACK_EXECUTED",flush=True)
            raise
        finally:conn.close()
        need(committed,"DATABASE_COMMIT_NOT_CONFIRMED")
        print("DEPLOYMENT_PASS",json.dumps({"backup":str(backup),"index":INDEX,
             "service_restarts":False,"protected_services_unchanged":True,"vacuum":False,
             "database_backup":"schema/index metadata; transactional DDL, no 30GB copy"}))
if __name__=="__main__":entry()
