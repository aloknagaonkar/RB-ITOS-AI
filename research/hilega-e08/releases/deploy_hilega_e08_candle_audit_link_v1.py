#!/usr/bin/env python3
"""Publish the VM-qualified native E08 UI correction without restarting services.

Only frontend/src/hilegaDecisionTable.tsx, new content-hashed assets, and
frontend/dist/index.html can be written. The old assets remain available.
No runtime, strategy, database, execution, credential or controller mutation.
"""
import argparse
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys
import tempfile
from urllib.request import build_opener, ProxyHandler, Request
from urllib.error import URLError

QUALIFICATION = "e08-candle-audit-link-qualification.tphlewgp"
TARGET = "hilegaDecisionTable.tsx"
PINS = {
    TARGET: "eac60071d68786134fa1bf80066e9c7ee3d1172d2240708c33c207c1bea7aea4",
    "hilegaDirectionalAuditOverlay.ts": "6a2e425462c497090d27e6eac3b00dcece5530e270c4b60aa601bc961af674b6",
    "hilegaE08TradeAudit.tsx": "085979680d8ef29aaf5476b59b78d6a1e5e08111b26b2cf322b33e114d786a80",
}
AFTER = "f6d1a66dac2ee143e1f2114d31423f4b11eea51499830063d1862991734f2dae"
OLD_INDEX_ASSET = "assets/index-uim5uOuY.js"
NEW_INDEX_ASSET = "assets/index-BHfqutNj.js"
NEW_AUDIT_ASSET = "assets/hilegaMilegaShadow-CrwNrZwh.js"
CONFIG = ("index.html","package.json","package-lock.json","tsconfig.json","vite.config.ts")
UNITS = (
    "hilega-api.service", "hilega-closed-pause-recovery.service",
    "hilega-display-subscriptions.service", "hilega-lifecycle-reference.service",
    "hilega-observation-analytics.service", "hilega-observation-readiness.service",
    "hilega-policy-observer.service", "hilega-production-source-worker.service",
    "hilega-upstox-sandbox.service", "hilega-vwap-collector.service",
    "hilega-worker.service", "hilega-e08-independent-feed-capture-20261221.service",
    "hilega-e08-profile-validation-20261221.service",
)
HTTP = build_opener(ProxyHandler({}))
ROOT = "http://127.0.0.1:8123"
LIMIT = 20 * 1024 * 1024

def need(ok, why):
    if not ok:
        raise RuntimeError(why)

def sha(data):
    return hashlib.sha256(data).hexdigest()

def regular(path):
    # No symlinks in the path to a file that will be read or modified.
    need(path.is_absolute() and path.resolve() == path, "UNEXPECTED_PATH_ALIAS:" + str(path))
    need(path.is_file() and not path.is_symlink(), "FILE_NOT_REGULAR:" + str(path))
    need(path.stat().st_size <= LIMIT, "FILE_TOO_LARGE:" + str(path))
    return path.read_bytes()

def snapshot(root):
    need(root.is_dir() and root.resolve() == root, "DIRECTORY_NOT_VERIFIED:" + str(root))
    result = {}
    for p in sorted(root.rglob("*")):
        need(not p.is_symlink(), "UNEXPECTED_SYMLINK:" + str(p))
        if p.is_file():
            result[p.relative_to(root).as_posix()] = sha(regular(p))
        else:
            need(p.is_dir(), "NONREGULAR_FRONTEND_ENTRY:" + str(p))
    return result

def atomic(path, data, mode):
    parent = path.parent
    need(parent.is_dir() and parent.resolve() == parent, "ATOMIC_PARENT_UNVERIFIED")
    fd, name = tempfile.mkstemp(prefix=".e08-ui-", dir=parent)
    tmp = Path(name)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            os.fchmod(f.fileno(), mode)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
        dfd = os.open(parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(dfd)
        finally:
            os.close(dfd)
    finally:
        if tmp.exists():
            tmp.unlink()

def emit(path, value):
    atomic(path, (json.dumps(value, indent=2, sort_keys=True) + "\n").encode(), 0o600)

def properties(unit, fields):
    proc = subprocess.run(["systemctl","--user","show",unit,"--no-pager",
                           *("-p"+x for x in fields)], capture_output=True,
                          text=True, timeout=10, check=True)
    result = dict(line.split("=",1) for line in proc.stdout.splitlines() if "=" in line)
    need(all(x in result for x in fields), "SERVICE_PROPERTIES_MISSING:" + unit)
    return result

def service_snapshot():
    return {u: properties(u, ("MainPID","ActiveState","SubState","NRestarts",
                              "ActiveEnterTimestampMonotonic","InvocationID")) for u in UNITS}

def get(path):
    # Read-only localhost check, with no proxy or credential forwarding.
    with HTTP.open(Request(ROOT + path, headers={"Cache-Control":"no-cache"}), timeout=15) as r:
        need(r.status == 200, "HTTP_NOT_OK:" + path)
        need(r.geturl() == ROOT+path, "HTTP_REDIRECT_REFUSED:" + path)
        data = r.read(LIMIT+1)
        need(len(data) <= LIMIT, "HTTP_RESOURCE_LIMIT:" + path)
        return data

def health():
    need(json.loads(get("/api/health")) == {"status":"ok","execution":"not_enabled"},
         "API_HEALTH_OR_EXECUTION_CHANGED")

def reference_manifest(repo, before, changes):
    pid = int(before["hilega-lifecycle-reference.service"]["MainPID"])
    need(pid > 0, "REFERENCE_PID_NOT_RUNNING")
    proc = Path("/proc")/str(pid)
    argv = [os.fsdecode(x) for x in (proc/"cmdline").read_bytes().split(b"\0") if x]
    # Require the actual read-only reference companion, not an assumed folder.
    need((proc/"cwd").resolve() == repo and argv.count("--package") == 1
         and argv.count("--watch") == 1 and argv.count("--repo") == 1
         and any(Path(x).name == "lifecycle_reference_service.py" for x in argv),
         "REFERENCE_PROCESS_IDENTITY_UNVERIFIED")
    need((repo/argv[argv.index("--repo")+1]).resolve() == repo, "REFERENCE_REPO_MISMATCH")
    package = (repo/argv[argv.index("--package")+1]).resolve()
    path = package/"manifest.json"
    data = regular(path)
    manifest = json.loads(data)
    need(manifest.get("model") == "HILEGA_OPERATIONAL_LIFECYCLE_PACKAGE_V1"
         and manifest.get("production_execution_enabled") is False
         and manifest.get("order_actions_available") is False
         and isinstance(manifest.get("runtime"), dict), "REFERENCE_AUTHORITY_UNVERIFIED")
    # Stop if any affected source or static file is pinned by the companion.
    for rel in manifest["runtime"]:
        p = Path(rel)
        need(not p.is_absolute() and ".." not in p.parts, "REFERENCE_PATH_INVALID")
        if rel in changes or any(rel.startswith(x+"/") for x in changes):
            raise RuntimeError("REFERENCE_RUNTIME_PIN_INTERSECTS_UI_UPDATE:" + rel)
    return path, sha(data)

def validate_qualified(repo, qual):
    front = repo/"frontend"
    qfront = qual/"frontend"
    report = json.loads(regular(qual/"qualification.json"))
    need(report.get("status")=="E08_CANDLE_AUDIT_LINK_QUALIFICATION_PASS"
         and report.get("candidate_sha256")==AFTER
         and report.get("frontend_build")=="PASS"
         and report.get("native_entry_active_exit_and_reversal_tests")=="PASS"
         and report.get("deployment_performed") is False
         and report.get("changed_frontend_files")==[TARGET]
         and report.get("candidate_source")==str(qfront/"src"/TARGET)
         and report.get("candidate_dist")==str(qfront/"dist"), "QUALIFICATION_RECEIPT_MISMATCH")
    current = snapshot(front/"src")
    for name, expected in PINS.items():
        need(current.get(name)==expected, "LIVE_FRONTEND_PIN_MISMATCH:" + name)
    candidate = dict(current)
    candidate[TARGET] = AFTER
    need(snapshot(qfront/"src")==candidate, "QUALIFIED_SOURCE_TREE_MISMATCH")
    for name in CONFIG:
        need(regular(front/name)==regular(qfront/name), "FRONTEND_CONFIG_MISMATCH:" + name)
    live_public, qual_public = front/"public", qfront/"public"
    need(live_public.exists()==qual_public.exists(), "PUBLIC_TREE_MISMATCH")
    if live_public.exists():
        need(snapshot(live_public)==snapshot(qual_public), "PUBLIC_TREE_MISMATCH")
    return current, candidate

def rebuild(repo, qual, report_dir, candidate):
    """Rebuild independently and verify exact parity with the qualified assets."""
    front = qual/"frontend"
    out = report_dir/"rebuild"
    out.mkdir()
    shutil.copytree(front/"src",out/"src")
    for name in CONFIG:
        (out/name).write_bytes(regular(front/name))
    if (front/"public").exists():
        shutil.copytree(front/"public",out/"public")
    need(snapshot(out/"src")==candidate, "REBUILD_SOURCE_COPY_MISMATCH")
    node=shutil.which("node")
    npm=shutil.which("npm")
    need(node and npm, "NODE_OR_NPM_MISSING")
    env={k:os.environ[k] for k in ("HOME","PATH","LANG","LC_ALL","TMPDIR") if k in os.environ}
    # Use the same dependency and build commands as the VM qualification.
    for cmd in ([npm,"ci","--no-audit","--no-fund","--offline"],[npm,"run","build"]):
        subprocess.run(cmd,cwd=out,env=env,check=True,timeout=180)
    need(snapshot(out/"src")==candidate, "REBUILD_SOURCE_CHANGED")
    built=snapshot(out/"dist")
    need(built==snapshot(front/"dist"), "REBUILT_ASSETS_DIFFER_FROM_QUALIFICATION")
    need(NEW_INDEX_ASSET in built and NEW_AUDIT_ASSET in built, "QUALIFIED_BUNDLE_NOT_FOUND")
    need(NEW_INDEX_ASSET.encode() in regular(out/"dist"/"index.html"), "INDEX_BUNDLE_MISMATCH")
    for rel in built:
        need(rel=="index.html" or re.fullmatch(r"assets/[A-Za-z0-9][A-Za-z0-9_.-]*-[A-Za-z0-9_-]{8,}\.(?:js|css)",rel),
             "UNEXPECTED_NONHASHED_BUILD_FILE:"+rel)
    return out/"dist", built

def main():
    ap=argparse.ArgumentParser(description=__doc__)
    mode=ap.add_mutually_exclusive_group(required=True)
    mode.add_argument("--check",action="store_true")
    mode.add_argument("--apply",action="store_true")
    args=ap.parse_args()
    os.umask(0o077)
    repo=Path.cwd().resolve()
    need(repo==Path.home()/"RB-ITOS-AI" and (repo/".git").exists(), "RUN_FROM_RB_ITOS_AI")
    os.environ["XDG_RUNTIME_DIR"] = f"/run/user/{os.getuid()}"
    os.environ["DBUS_SESSION_BUS_ADDRESS"] = "unix:path="+os.environ["XDG_RUNTIME_DIR"]+"/bus"
    qual=Path.home()/QUALIFICATION
    front=repo/"frontend"
    target=front/"src"/TARGET
    dist=front/"dist"
    index=dist/"index.html"
    report_dir=Path(tempfile.mkdtemp(prefix="e08-candle-audit-link-deployment.",dir=Path.home()))
    print("REPORT_DIRECTORY:",report_dir,flush=True)
    # Exclusive coordination with this deployer; no service locks or signals.
    lock=Path.home()/".hilega-e08-candle-audit-link-deployment.lock"
    fd=os.open(lock,os.O_CREAT|os.O_RDWR|os.O_NOFOLLOW,0o600)
    with os.fdopen(fd,"r+") as guard:
        fcntl.flock(guard, fcntl.LOCK_EX|fcntl.LOCK_NB)
        print("===== VERIFY EXACT QUALIFICATION AND REBUILD =====",flush=True)
        current,candidate=validate_qualified(repo,qual)
        build,assets=rebuild(repo,qual,report_dir,candidate)
        print("REBUILT_ASSET_PARITY_PASS",flush=True)
        need(validate_qualified(repo,qual)==(current,candidate), "QUALIFICATION_OR_LIVE_SOURCE_CHANGED")
        old_dist=snapshot(dist)
        old_index=regular(index)
        old_source=regular(target)
        new_source=regular(qual/"frontend"/"src"/TARGET)
        new_index=regular(build/"index.html")
        need(OLD_INDEX_ASSET.encode() in old_index and OLD_INDEX_ASSET in old_dist,
             "UNEXPECTED_CURRENT_LIVE_BUILD")
        need(sha(old_source)==PINS[TARGET] and sha(new_source)==AFTER,"SOURCE_HASH_MISMATCH")
        for rel,digest in assets.items():
            if rel!="index.html":
                need(rel not in old_dist or old_dist[rel]==digest,"HASHED_ASSET_COLLISION:"+rel)
        before=service_snapshot()
        for unit in ("hilega-api.service","hilega-lifecycle-reference.service"):
            need(before[unit]["ActiveState"]=="active" and int(before[unit]["MainPID"])>0,
                 "REQUIRED_SERVICE_NOT_RUNNING:"+unit)
        api_pid=before["hilega-api.service"]["MainPID"]
        need((Path("/proc")/api_pid/"cwd").resolve()==repo,"API_WORKING_DIRECTORY_MISMATCH")
        health()
        need(get("/")==old_index, "LIVE_STATIC_INDEX_NOT_BOUND_TO_DISK")
        changes={"frontend/src/"+TARGET,"frontend/dist/index.html"}
        changes.update("frontend/dist/"+rel for rel in assets if rel not in old_dist)
        reference, reference_sha=reference_manifest(repo,before,changes)
        print("LIVE_STATIC_BINDING_AND_REFERENCE_PINS_PASS",flush=True)
        source_mode=stat.S_IMODE(target.stat().st_mode)
        index_mode=stat.S_IMODE(index.stat().st_mode)
        (report_dir/"previous-source.tsx").write_bytes(old_source)
        (report_dir/"previous-index.html").write_bytes(old_index)
        emit(report_dir/"before.json",{"source_sha256":sha(old_source),"index_sha256":sha(old_index),
            "source_mode":source_mode,"index_mode":index_mode,"service_identity":before,
            "reference_manifest":str(reference),"candidate_sha256":AFTER,"old_dist":old_dist,
            "candidate_dist":assets})
        if not args.apply:
            print("E08_CANDLE_AUDIT_LINK_DEPLOYMENT_CHECK_PASS",flush=True)
            return
        need(snapshot(front/"src")==current and snapshot(dist)==old_dist,
             "LIVE_FRONTEND_CHANGED_BEFORE_PUBLISH")
        need(service_snapshot()==before and sha(regular(reference))==reference_sha,
             "SERVICE_BINDING_CHANGED_BEFORE_PUBLISH")
        print("===== PUBLISH NEW ASSETS WITHOUT REPLACING OLD ASSETS =====",flush=True)
        try:
            for rel,digest in assets.items():
                if rel=="index.html" or rel in old_dist:
                    continue
                dest=dist/rel
                need(not dest.exists() and not dest.is_symlink(),"ASSET_APPEARED:"+rel)
                data=regular(build/rel)
                need(sha(data)==digest,"ASSET_CHANGED:"+rel)
                atomic(dest,data,0o644)
            # Verify every new file is already served before publishing index.
            for rel,digest in assets.items():
                if rel!="index.html":
                    need(sha(get("/"+rel))==digest,"ASSET_HTTP_MISMATCH:"+rel)
            need(regular(target)==old_source and regular(index)==old_index,"SOURCE_OR_INDEX_CHANGED")
            need(service_snapshot()==before,"SERVICE_CHANGED_BEFORE_INDEX_SWITCH")
            atomic(target,new_source,source_mode)
            atomic(index,new_index,index_mode)
            print("===== VERIFY LIVE STATIC CUTOVER =====",flush=True)
            need(get("/")==new_index,"NEW_INDEX_HTTP_MISMATCH")
            health()
            need(snapshot(front/"src")==candidate,"LIVE_SOURCE_NOT_CANDIDATE")
            expected_dist=dict(old_dist)
            expected_dist.update(assets)
            need(snapshot(dist)==expected_dist,"LIVE_DIST_NOT_EXPECTED")
            need(service_snapshot()==before,"PROTECTED_SERVICE_IDENTITY_CHANGED")
            need(sha(regular(reference))==reference_sha,"REFERENCE_MANIFEST_CHANGED")
            result={"phase":"E08_CANDLE_AUDIT_LINK_DEPLOYMENT_PASS","candidate_sha256":AFTER,
                    "new_index_asset":NEW_INDEX_ASSET,"new_audit_asset":NEW_AUDIT_ASSET,
                    "static_http_verified":True,"protected_service_identities_unchanged":True,
                    "old_assets_preserved":True,"reference_manifest_unchanged":True,
                    "services_restarted":False,"backend_or_ledger_modified":False,
                    "broker_execution_enabled_by_this_script":False,
                    "browser_trade_audit_verified":False,"report_directory":str(report_dir)}
            emit(report_dir/"RESULT.json",result)
            print(json.dumps(result,indent=2),flush=True)
        except BaseException as exc:
            # Compare current bytes instead of overwriting an unrelated change.
            rollback_errors=[]
            for p,old,new,m in ((index,old_index,new_index,index_mode),
                               (target,old_source,new_source,source_mode)):
                try:
                    now=regular(p)
                    if now==new:
                        atomic(p,old,m)
                    elif now!=old:
                        raise RuntimeError("ROLLBACK_CONFLICT:"+str(p))
                except BaseException as rollback_error:
                    rollback_errors.append(str(rollback_error))
            restored=False
            try:
                restored=regular(index)==old_index and regular(target)==old_source and get("/")==old_index
            except Exception:
                pass
            emit(report_dir/"RESULT.json",{"phase":"E08_CANDLE_AUDIT_LINK_ROLLBACK" if restored and not rollback_errors else "ROLLBACK_REVIEW_REQUIRED",
                "previous_source_and_index_restored":restored,"cause":str(exc),
                "rollback_errors":rollback_errors,"old_and_new_hashed_assets_retained":True,
                "services_restarted":False})
            print("FRONTEND_ROLLBACK_RESTORED" if restored and not rollback_errors else "ROLLBACK_REVIEW_REQUIRED",flush=True)
            raise

if __name__=="__main__":
    try:
        main()
    except (RuntimeError, OSError, ValueError, subprocess.SubprocessError, URLError) as exc:
        print("DEPLOYMENT_STOPPED:",exc,file=sys.stderr,flush=True)
        sys.exit(1)
