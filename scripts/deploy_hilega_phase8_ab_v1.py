"""Deploy only the two qualified Phase 8 consumers; no time-of-day gate.
No source release, unit configuration, control state, journal or frontend writes.
Require actual workspace module launches; refuse unknown/pinned target bundles.
"""
import argparse
import ast
import fcntl
import hashlib
import json
import os
import shlex
import signal
import stat
import subprocess
import sys
import tempfile
import time
from datetime import datetime
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import build_opener, ProxyHandler

COMMIT = "f7611563ae66e3a39b855cb43d57469ce118db11"
API = "hilega-api.service"
SANDBOX = "hilega-upstox-sandbox.service"
TARGETS = (API, SANDBOX)
WORKSPACE = "backend/market_lab/hilega_production_workspace_v1.py"
BRIDGE = "backend/market_lab/hilega_sandbox_event_bridge_v1.py"
FILES = {
    API: (WORKSPACE, "9f4f54f1acebfde86f2db1612bbe9b855c58f583", "9e34f304f12df75b82d80a72b32dba61539215f5"),
    SANDBOX: (BRIDGE, "d74c75675f1ff34dfc3cf7130a03b5c7b269a4cf", "4f68a2d8ed8df2fed92ca845bffed58cdc7a09f4"),
}
DEPENDENCIES = {
    "hilega_verified_audit_reader_v2.py": {"8ef0d1fdb42b1e57a0daf84f275e21fa37a0c757"},
    "hilega_verified_audit_reader_v2_1.py": {"0893bb0776d922f0c46724165460814763fcc36e"},
    "hilega_verified_audit_reader_v2_2.py": {"38c976bb1b1e0d53ab2a982d6ae0390e638aa8bb"},
    # V2.2's deployed snapshot and the unified review's snapshot are both known.
    "hilega_verified_audit_snapshot_v1.py": {"cdffb56ee485c08d7d879d139c5e958453f0d482", "06ee19887cdb39a2b0987c570a232e74254ad2f5"},
}
MODULES = {API: "market_lab.runtime", SANDBOX: "market_lab.hilega_upstox_sandbox_basket_v2"}
ROUTES = (
    "/api/health", "/api/config-schema", "/api/state?history_limit=1",
    "/api/live-shadow/hilega-pcr/context?horizon=300",
    "/api/live-shadow/hilega-directional/status?fast=true",
    "/api/live-shadow/hilega-rsi-two-route/e08/combined-live/status",
    "/api/nifty-three-strike-oi/data",
)
PROPS = ("ActiveState", "SubState", "MainPID", "NRestarts", "InvocationID",
         "ExecMainStartTimestamp", "WorkingDirectory", "FragmentPath", "DropInPaths",
         "ControlGroup", "ConsistsOf", "BoundBy", "PropagatesStopTo", "RequiredBy",
         "Requires", "Wants", "BindsTo", "OnFailure", "OnSuccess")
OPENER = build_opener(ProxyHandler({}))

def need(ok, reason):
    if not ok:
        raise RuntimeError(reason)

def out(label, value=None):
    print(label if value is None else label + ": " + json.dumps(value, sort_keys=True), flush=True)

def run(args, **kw):
    return subprocess.run(args, check=True, text=True, capture_output=True, timeout=kw.pop("timeout", 90), **kw).stdout

def system(*args):
    if args[0] in ("stop","start","restart","reset-failed"):
        need(len(args)==2 and args[1] in TARGETS,"UNAUTHORIZED_SERVICE_MUTATION")
    return run(["systemctl", "--user", *args])

def show(unit, *props):
    raw = system("show", unit, "--no-pager", *["--property="+p for p in (props or PROPS)])
    return dict(line.split("=", 1) for line in raw.splitlines() if "=" in line)

def blob(raw):
    return hashlib.sha1(b"blob "+str(len(raw)).encode()+b"\0"+raw).hexdigest()

def regular(path):
    need(path.is_file() and not path.is_symlink(), "NOT_REGULAR: "+str(path))
    return path

def safe_repo_file(repo, rel):
    path = repo / rel
    need(path.resolve(strict=True) == path, "SYMLINK_OR_REDIRECT: "+str(path))
    return regular(path)

def atomic(path, raw, mode):
    fd, tmp = tempfile.mkstemp(prefix=".phase8-", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(raw)
            os.fchmod(f.fileno(), mode)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
        d = os.open(path.parent, os.O_DIRECTORY)
        try:
            os.fsync(d)
        finally:
            os.close(d)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)

def pid_identity(unit):
    x = show(unit, "MainPID", "ActiveState", "InvocationID", "NRestarts", "ExecMainStartTimestamp")
    need(x["ActiveState"] == "active" and int(x["MainPID"]) > 0, "UNIT_NOT_ACTIVE: "+unit)
    return x

def protected():
    units = system("list-units", "--type=service", "--state=running", "--plain", "--no-legend", "--no-pager")
    return {u:pid_identity(u) for line in units.splitlines() if line.split()
            for u in [line.split()[0]] if u not in TARGETS}

def check_protected(before):
    for u, identity in before.items():
        need(pid_identity(u) == identity, "PROTECTED_UNIT_CHANGED: "+u)

def stop_scope():
    for u in TARGETS:
        x = show(u)
        for k in ("ConsistsOf", "BoundBy", "PropagatesStopTo", "RequiredBy", "OnFailure", "OnSuccess"):
            need(not set(x.get(k, "").split()) - {u}, "UNREVIEWED_PROPAGATION: "+u+" "+k)
        for k in ("Requires", "Wants", "BindsTo"):
            for dep in set(x.get(k, "").split()) - set(TARGETS):
                # No new service may be pulled into the start transaction.
                if dep.endswith(".service"):
                    need(show(dep, "ActiveState").get("ActiveState") == "active", "INACTIVE_START_DEPENDENCY: "+dep)

def proc_env(pid):
    return dict(x.decode(errors="strict").split("=", 1) for x in
                (Path("/proc")/str(pid)/"environ").read_bytes().split(b"\0") if b"=" in x)

def inspect(unit, repo):
    x = show(unit)
    need(x["ActiveState"] == "active" and int(x["MainPID"]) > 0, "TARGET_NOT_RUNNING: "+unit)
    pid = int(x["MainPID"])
    proc = Path("/proc")/str(pid)
    cwd = (proc/"cwd").resolve(strict=True)
    need(cwd == repo and Path(x["WorkingDirectory"]).resolve() == repo, "UNREVIEWED_WORKDIR: "+unit)
    args = [v.decode() for v in (proc/"cmdline").read_bytes().split(b"\0") if v]
    need("-m" in args and args[args.index("-m")+1] == MODULES[unit], "UNKNOWN_RUNTIME_LAUNCHER: "+unit)
    need(not any(flag in args[:args.index("-m")] for flag in ("-I", "-E", "-P")), "ISOLATED_MODULE_PATH: "+unit)
    need((cwd/args[0]).absolute().parent == repo/".venv/bin", "UNREVIEWED_INTERPRETER: "+unit)
    if unit == API:
        need("api" in args[args.index("-m")+2:], "NOT_API_PROCESS")
    else:
        need("--serve" in args, "NOT_SANDBOX_SERVE_PROCESS")
    env = proc_env(pid)
    paths = [cwd] + [(cwd/p).resolve() for p in env.get("PYTHONPATH", "").split(os.pathsep) if p]
    root = next((p for p in paths if (p/"market_lab").exists()), None)
    need(root == repo/"backend", "ACTIVE_IMPORT_ROOT_NOT_WORKSPACE: "+unit)
    need(not (cwd/"market_lab.py").exists(), "SHADOWED_MODULE")
    unitfiles = [x["FragmentPath"], *shlex.split(x.get("DropInPaths", ""))]
    fingerprints = {str(p):hashlib.sha256(regular(Path(p)).read_bytes()).hexdigest() for p in unitfiles}
    result = dict(pid=pid, invocation=x["InvocationID"], restarts=x["NRestarts"], cwd=str(cwd),
                  import_root=str(root), module=MODULES[unit], unit_hashes=fingerprints)
    if unit == SANDBOX:
        for key, default in (
            ("HILEGA_SANDBOX_BRIDGE_SOURCE", "data/live-observation/hilega-directional-v1/step-audit.jsonl"),
            ("HILEGA_SANDBOX_BRIDGE_OUTPUT", "data/live-observation/hilega-upstox-sandbox-v1/would-submit.jsonl"),
        ):
            p = (cwd/env.get(key, default)).resolve(strict=True)
            need(p == repo/default and p.is_file(), "UNREVIEWED_SANDBOX_JOURNAL: "+key)
        # Inspect only the destination of stdout, never print credentials or args.
        log = (proc/"fd/1").resolve()
        if log.is_file():
            need(log.is_relative_to(Path.home()), "UNREVIEWED_SANDBOX_LOG_PATH")
            result["stdout_file"] = str(log)
    out("ACTIVE_RUNTIME", {"unit":unit, **result})
    return result

def dependency_check(repo):
    for name, hashes in DEPENDENCIES.items():
        raw = safe_repo_file(repo, "backend/market_lab/"+name).read_bytes()
        need(blob(raw) in hashes, "READER_DEPENDENCY_MISMATCH: "+name)

def files_check(repo, package):
    payload = {}
    for unit, (rel, before, after) in FILES.items():
        target = safe_repo_file(repo, rel)
        old = target.read_bytes()
        new = safe_repo_file(package, rel).read_bytes()
        need(blob(old) == before, "LIVE_BASELINE_HASH_MISMATCH: "+rel)
        need(blob(new) == after, "QUALIFIED_CANDIDATE_HASH_MISMATCH: "+rel)
        ast.parse(new)
        payload[unit] = (target, old, new, stat.S_IMODE(target.stat().st_mode))
    dependency_check(repo)
    out("EXACT_BASELINE_AND_CANDIDATE_HASHES_PASS")
    return payload

def request(path, timeout=150):
    deadline = time.monotonic()+timeout
    attempt = 0
    while True:
        attempt += 1
        try:
            with OPENER.open("http://127.0.0.1:8123"+path, timeout=10) as r:
                need(r.status == 200, "UNEXPECTED_HTTP_STATUS: "+path)
                data = json.loads(r.read())
            out("ROUTE_HTTP_200", path)
            return data
        except HTTPError as exc:
            code = exc.code
            exc.close()
            need(code in (429, 502, 503, 504), "NON_RETRYABLE_HTTP: "+path+" "+str(code))
            reason = "HTTP "+str(code)
        except (URLError, TimeoutError, ConnectionError) as exc:
            reason = type(exc).__name__
        remaining = deadline-time.monotonic()
        need(remaining > 0, "ROUTE_WARMUP_TIMEOUT: "+path+" "+reason)
        delay = min(2**min(attempt, 3), remaining)
        out("ROUTE_RETRY", {"path":path, "reason":reason, "attempt":attempt, "wait_seconds":delay})
        time.sleep(delay)

def smoke():
    health = request(ROUTES[0])
    need(health.get("status") == "ok" and health.get("execution") == "not_enabled", "API_EXECUTION_SAFETY_CHANGED")
    for path in ROUTES[1:]:
        request(path)

def sandbox_state(repo, flat=False):
    # Use the same pure ledger projection as the V2.2 installer. No credentials,
    # network, controller writes, transport construction, or worker invocation.
    code = """import sys,json
from pathlib import Path
sys.path.insert(0,str(Path(sys.argv[1])/'backend'))
root=Path(sys.argv[1])/'data/live-observation/hilega-upstox-sandbox-v2'
def guard(event,args):
    if event in {'socket.connect','socket.getaddrinfo','subprocess.Popen','os.system'}:raise RuntimeError('EXTERNAL_ACTIVITY_BLOCKED')
sys.addaudithook(guard)
from market_lab.hilega_upstox_sandbox_basket_v2 import BasketStore
rows=[json.loads(x) for x in (root/'basket-events.jsonl').read_bytes().splitlines() if x.strip()]
obj=BasketStore.__new__(BasketStore);obj.rows=lambda:rows
c=json.loads((root/'control.json').read_text())
print(json.dumps(dict(open_legs=len(obj.open_legs()),pending=len(obj.pending_fills()),uncertain=len(obj.uncertain()),armed=c.get('armed'),kill_switch=c.get('kill_switch'),session_date=c.get('session_date'),strategy_id=c.get('strategy_id'))))
"""
    state = json.loads(run([sys.executable,"-I","-B","-c",code,str(repo)],cwd=repo,
                           env={"PATH":os.defpath,"HOME":str(Path.home()),"PYTHONDONTWRITEBYTECODE":"1"},timeout=30))
    if flat:
        need(not any(state[k] for k in ("open_legs","pending","uncertain")), "SANDBOX_OPEN_PENDING_OR_UNCERTAIN")
    out("SANDBOX_STATE", state)
    return state

def log_anchor(info):
    if "stdout_file" not in info:
        return None
    p = Path(info["stdout_file"])
    s = p.stat()
    return (str(p),s.st_dev,s.st_ino,s.st_size)

def heartbeat(info, anchor, timeout=120, since=None):
    since = int(time.time()) if since is None else int(since)
    deadline = time.monotonic()+timeout
    while True:
        need(pid_identity(SANDBOX)["InvocationID"] == info["invocation"], "SANDBOX_INVOCATION_CHANGED")
        try:
            logs = run(["journalctl","--user","-u",SANDBOX,"_SYSTEMD_INVOCATION_ID="+info["invocation"],
                        "--since=@"+str(since),"-n","50","--no-pager","-o","cat"],timeout=15)
        except subprocess.CalledProcessError:
            if "stdout_file" not in info:
                raise
            logs = ""
        if "stdout_file" in info:
            p=Path(info["stdout_file"]);s=p.stat()
            floor=anchor[3] if anchor and anchor[:3]==(str(p),s.st_dev,s.st_ino) and s.st_size>=anchor[3] else 0
            with p.open("rb") as f:
                f.seek(max(floor,s.st_size-131072))
                logs += "\n"+f.read(131072).decode(errors="replace")
        for line in reversed(logs.splitlines()):
            try:
                row=json.loads(line)
            except ValueError:
                continue
            if not isinstance(row,dict) or "live_order_sent" not in row:
                continue
            need(row.get("live_order_sent") is False, "SANDBOX_LIVE_ORDER_FLAG")
            need(row.get("status") in ("PROCESSED","DISARMED","WAITING_FOR_ARMED_SESSION"), "SANDBOX_POLL_NOT_HEALTHY: "+str(row.get("status")))
            out("SANDBOX_POLL_HEARTBEAT_PASS", {"status":row["status"],"invocation":info["invocation"]})
            return
        need(time.monotonic()<deadline, "SANDBOX_POLL_HEARTBEAT_TIMEOUT")
        time.sleep(3)

def ledger_anchor(repo):
    paths = ("data/live-observation/hilega-upstox-sandbox-v1/would-submit.jsonl",
             "data/live-observation/hilega-upstox-sandbox-v2/basket-events.jsonl")
    return {rel:regular(repo/rel).read_bytes() for rel in paths}

def ledger_check(repo, anchors):
    for rel, old in anchors.items():
        for attempt in range(6):
            raw=regular(repo/rel).read_bytes()
            if not raw or raw.endswith(b"\n"):
                break
            time.sleep(.25)
        else:
            raise RuntimeError("LEDGER_INCOMPLETE_TAIL: "+rel)
        need(raw.startswith(old),"DURABLE_LEDGER_PREFIX_CHANGED: "+rel)
        if rel.endswith("would-submit.jsonl"):
            rows=[json.loads(x) for x in raw.splitlines() if x.strip()]
            ids=[r["intent_id"] for r in rows]
            need(len(ids)==len(set(ids)),"DUPLICATE_INTENT_ID")
    out("DURABLE_LEDGER_PREFIX_AND_INTENT_UNIQUENESS_PASS")

def metrics(unit):
    x=pid_identity(unit)
    p=Path("/proc")/x["MainPID"]
    fields=(p/"stat").read_text().rsplit(")",1)[1].split()
    io={k:int(v) for k,v in (line.split(": ",1) for line in (p/"io").read_text().splitlines())}
    return dict(identity=x,ticks=int(fields[11])+int(fields[12]),rss=int(fields[21])*os.sysconf("SC_PAGE_SIZE"),
                io=io,at=time.monotonic())

def sample(seconds, label):
    a={u:metrics(u) for u in TARGETS}
    time.sleep(seconds)
    b={u:metrics(u) for u in TARGETS}
    result={}
    for u in TARGETS:
        x,y=a[u],b[u]
        need(x["identity"]==y["identity"],"SERVICE_CHANGED_DURING_SAMPLE: "+u)
        elapsed=y["at"]-x["at"]
        result[u]=dict(pid=y["identity"]["MainPID"],seconds=round(elapsed,3),
            cpu_pct=round(100*(y["ticks"]-x["ticks"])/os.sysconf("SC_CLK_TCK")/elapsed,3),
            rss_mib=round(y["rss"]/1048576,2),
            **{k+"_mib":round((y["io"][k]-x["io"][k])/1048576,3) for k in ("rchar","wchar","read_bytes","write_bytes")})
    out(label,result)
    return result

def start(unit, repo, original, expected, path):
    # A single explicit start; reset-failed prevents rate-limit lockout.
    system("reset-failed",unit)
    system("start",unit)
    deadline=time.monotonic()+30
    while True:
        x=show(unit,"ActiveState","MainPID")
        if x.get("ActiveState")=="active" and int(x.get("MainPID","0"))>0:
            try:
                info=inspect(unit,repo)
                break
            except (RuntimeError,FileNotFoundError):
                if time.monotonic()>=deadline:
                    raise
        need(time.monotonic()<deadline,"TARGET_START_TIMEOUT: "+unit)
        time.sleep(1)
    need(info["unit_hashes"]==original["unit_hashes"],"UNIT_CONFIG_CHANGED: "+unit)
    need(info["invocation"]!=original["invocation"],"RESTART_NOT_CONFIRMED: "+unit)
    need(info["restarts"]=="0","AUTOMATIC_RESTART_DETECTED: "+unit)
    need(path.read_bytes()==expected,"ACTIVE_SOURCE_BYTES_CHANGED: "+unit)
    return info

def stop(unit):
    need(unit in TARGETS,"UNAUTHORIZED_UNIT")
    system("stop",unit)
    state=show(unit,"ActiveState","MainPID")
    need(state["ActiveState"]=="inactive" and state["MainPID"]=="0","STOP_NOT_CONFIRMED: "+unit)

def deploy(repo, package, apply):
    payload=files_check(repo,package)
    before={u:inspect(u,repo) for u in TARGETS}
    others=protected()
    stop_scope()
    sandbox_state(repo,flat=True)
    smoke()
    # Verify the baseline log mechanism now, before touching any live file.
    heartbeat(before[SANDBOX],log_anchor(before[SANDBOX]),timeout=45)
    if not apply:
        out("QUALIFICATION_ONLY_PASS")
        return
    pre=sample(30,"PRE_DEPLOY_30S_RESOURCE_SAMPLE")
    check_protected(others);stop_scope()
    for u in TARGETS:
        current=inspect(u,repo)
        need(current==before[u],"ACTIVE_RUNTIME_CHANGED: "+u)
    files_check(repo,package)
    sandbox_state(repo,flat=True)
    backup=Path(tempfile.mkdtemp(prefix="hilega-phase8-ab-backup-"+datetime.now().strftime("%Y%m%d-%H%M%S")+"-",dir=Path.home()))
    for u,(path,old,new,mode) in payload.items():
        atomic(backup/path.name,old,0o600)
        for i,name in enumerate(before[u]["unit_hashes"]):
            atomic(backup/(u+".unit-"+str(i)),Path(name).read_bytes(),0o600)
    atomic(backup/"MANIFEST.json",json.dumps(dict(commit=COMMIT,targets=before,files={
        u:dict(path=str(p),old_blob=blob(old),new_blob=blob(new),mode=mode) for u,(p,old,new,mode) in payload.items()
    }),indent=2).encode(),0o600)
    out("BACKUP_DIRECTORY",str(backup))
    attempted=[];new_info={};anchor=None;anchors=None
    try:
        # Sequentially deploy the API first. Sandbox continues running during API warmup.
        for u in TARGETS:
            check_protected(others);stop_scope()
            if u==SANDBOX:
                sandbox_state(repo,flat=True)
            attempted.append(u)
            stop(u)
            if u==SANDBOX:
                # Close the precheck/stop race: if a new Sandbox order appeared,
                # recover the original worker, not a new candidate.
                sandbox_state(repo,flat=True)
                anchors=ledger_anchor(repo)
                anchor=log_anchor(before[u])
            path,old,new,mode=payload[u]
            need(path.read_bytes()==old,"BASELINE_CHANGED_BEFORE_INSTALL: "+u)
            atomic(path,new,mode)
            started=time.time()
            new_info[u]=start(u,repo,before[u],new,path)
            if u==API:
                smoke()
            else:
                heartbeat(new_info[u],anchor,since=started)
                ledger_check(repo,anchors)
        check_protected(others)
        post30=sample(30,"POST_DEPLOY_30S_RESOURCE_SAMPLE")
        check_protected(others)
        post120=sample(120,"POST_DEPLOY_120S_RESOURCE_SAMPLE")
        smoke()
        heartbeat(new_info[SANDBOX],log_anchor(new_info[SANDBOX]))
        ledger_check(repo,anchors)
        sandbox_state(repo)
        check_protected(others)
        for u,(p,old,new,mode) in payload.items():
            need(pid_identity(u)["InvocationID"]==new_info[u]["invocation"],"TARGET_RESTARTED_AGAIN: "+u)
            need(p.read_bytes()==new,"FINAL_SOURCE_MISMATCH: "+u)
        atomic(backup/"RESULT.json",json.dumps(dict(status="DEPLOYMENT_PASS",before=pre,after30=post30,after120=post120,protected_services_unchanged=True),indent=2).encode(),0o600)
        out("DEPLOYMENT_PASS")
    except BaseException:
        out("ROLLBACK_ATTEMPT")
        failures=[]
        # Do not restore or truncate any state journals; only restore code.
        for u in attempted:
            try:
                path,old,new,mode=payload[u]
                need(path.read_bytes() in (old,new),"ROLLBACK_SOURCE_CONFLICT: "+u)
                system("stop",u)
                state=show(u,"ActiveState","MainPID")
                need(state.get("MainPID")=="0" and state.get("ActiveState") in ("inactive","failed"),"ROLLBACK_STOP_NOT_CONFIRMED: "+u)
                atomic(path,old,mode)
                rollback_anchor=log_anchor(before[u]) if u==SANDBOX else None
                rollback_started=time.time()
                system("reset-failed",u)
                system("start",u)
                if u==API:
                    health=request("/api/health")
                    need(health.get("status")=="ok" and health.get("execution")=="not_enabled","ROLLBACK_API_SAFETY")
                else:
                    deadline=time.monotonic()+30
                    while True:
                        try:
                            info=inspect(u,repo);break
                        except (RuntimeError,FileNotFoundError):
                            if time.monotonic()>=deadline:raise
                            time.sleep(1)
                    heartbeat(info,rollback_anchor,since=rollback_started)
                out("ROLLBACK_UNIT_RECOVERED",u)
            except BaseException as exc:
                failures.append(u+":"+type(exc).__name__+":"+str(exc))
        out("ROLLBACK_FAILED" if failures else "ROLLBACK_PASS", failures or str(backup))
        raise

def main():
    p=argparse.ArgumentParser()
    p.add_argument("--repo",type=Path,default=Path.home()/"RB-ITOS-AI")
    p.add_argument("--package",type=Path,required=True)
    g=p.add_mutually_exclusive_group(required=True)
    g.add_argument("--qualify",action="store_true");g.add_argument("--apply",action="store_true")
    p.add_argument("--confirm-shadow-sandbox",action="store_true")
    a=p.parse_args()
    need(not a.apply or a.confirm_shadow_sandbox,"EXPLICIT_SHADOW_SANDBOX_CONFIRMATION_REQUIRED")
    os.umask(0o077)
    # Lock only this installer, never a live strategy journal.
    lock=Path.home()/".hilega-phase8-ab-deploy.lock"
    with os.fdopen(os.open(lock,os.O_CREAT|os.O_RDWR|os.O_NOFOLLOW,0o600),"r+") as handle:
        fcntl.flock(handle,fcntl.LOCK_EX|fcntl.LOCK_NB)
        signal.signal(signal.SIGTERM,lambda *_: (_ for _ in ()).throw(KeyboardInterrupt()))
        deploy(a.repo.resolve(strict=True),a.package.resolve(strict=True),a.apply)

if __name__=="__main__":
    main()
