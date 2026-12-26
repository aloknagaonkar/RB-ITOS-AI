#!/usr/bin/env python3
"""One-time pre-market recovery of the existing closed source and observer.
No installation, controller arming, credential changes, or strategy activation.
Default: preflight only. --apply authorizes two narrowly guarded restarts.
"""
import argparse, fcntl, hashlib, json, os, sqlite3, stat, subprocess, tempfile, time, shlex
from contextlib import closing
from datetime import datetime, time as clock, timezone
from pathlib import Path
from urllib.request import urlopen
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

BASE="56438e223590eb4a468b9c290a0af62d8978194a"
RELEASE="4d8bb0d8d38191e85d511177b1b69502179742def0c57c3969f722f19f664947"
RECOVERY_SHA="219895907bb59dd44ac731cde7a85a8c787fd4f12c8f60669e198bf36e920c27"
PLAN_SHA="ef670ce4e5baf5471c5349f564602b4b9915610549d2e92c148134e67087128c"
SOURCE="hilega-production-source-worker.service"
RECOVERY="hilega-closed-pause-recovery.service"
OBSERVER="hilega-policy-observer.service"
IST=ZoneInfo("Asia/Kolkata")
HTTP="http://127.0.0.1:8123"
API="/api/live-shadow/hilega-rsi-two-route/e08/native-shadow/status"
DAY="2026-12-18"
PREVIOUS="2026-12-17"
TABLES=("intents","sim_orders","sim_fills","sim_allocation_reservations","preparation_plans","preparation_shadow_holds","preparation_outbox")
HASHES={"worker.py":"818fbc28b297f79b59479612141b3f7658267e3436ef564e38f3b8ab60c1040a",
"check-preparation-paused.py":"8ac5a4444a8cbda4aadbe6ec84cfa078c0f99f368fbec26fef859774950829da",
RECOVERY:"505202be39542ef3bc6f740c51406384f93415610173ae25e790818511e10028",
"CONFIG.json":RECOVERY_SHA,
"live_recovery.py":"9cb88dc4b3116f5e1189813f9006c2c1980add9e23e7f13c505357adc6c7da24"}
GOOD={"PAUSED_SAFE_WAITING_FOR_FRESH_SOURCE","PAUSED_SAFE_SOURCE_FRESH"}
NO_ACTIVATION={"HILEGA_DISABLED_HANDOFF_CONFIG","HILEGA_DISABLED_HANDOFF_CONFIG_SHA256",
"HILEGA_FACTORY_ATTACHMENT_FILE","HILEGA_FACTORY_ATTACHMENT_SHA256"}

def need(ok, reason):
    if not ok:
        raise RuntimeError(reason)

def sha(data):
    return hashlib.sha256(data).hexdigest()

def regular(path):
    need(path.is_file(), "REQUIRED_FILE_MISSING: " + str(path))
    need(not any(p.is_symlink() for p in (path, *path.parents)),
         "SYMLINK_NOT_ALLOWED: " + str(path))
    return path.read_bytes()

def cmd(*args, timeout=90):
    result = subprocess.run(
        [str(a) for a in args], capture_output=True, text=True, timeout=timeout
    )
    need(result.returncode == 0, "COMMAND_FAILED: " + str(args[:3]))
    return result.stdout.strip()

def systemctl(*args):
    return cmd("systemctl", "--user", *args)

def properties(unit, *names):
    args = ["show", unit]
    for name in names:
        args.extend(["-p", name])
    return dict(
        line.split("=", 1) for line in systemctl(*args).splitlines() if "=" in line
    )

def state(unit):
    return properties(unit, "MainPID", "ActiveState", "SubState",
                      "ActiveEnterTimestampMonotonic")

def atomic(path, content, mode):
    fd, name = tempfile.mkstemp(dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as f:
            os.fchmod(f.fileno(), mode)
            f.write(content)
            f.flush()
            os.fsync(f.fileno())
        os.replace(name, path)
        dfd = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(dfd)
        finally:
            os.close(dfd)
    finally:
        if os.path.exists(name):
            os.unlink(name)

def save(folder, name, data):
    atomic(folder / name, (json.dumps(data, indent=2) + "\n").encode(), 0o600)

def verify_bundle(root, digest):
    raw = regular(root / "RELEASE-MANIFEST.json")
    need(sha(raw) == digest, "MANIFEST_DIGEST_MISMATCH")
    m = json.loads(raw)
    need(m["production_execution_enabled"] is False
         and m["execution_factory_configured"] is False,
         "CLOSED_RELEASE_REQUIRED")
    for name, expected in m["files"].items():
        rel = Path(name)
        need(not rel.is_absolute() and ".." not in rel.parts, "UNSAFE_MANIFEST_PATH")
        need(sha(regular(root / rel)) == expected, "RELEASE_FILE_MISMATCH: " + name)
    actual = set()
    for path in root.rglob("*"):
        need(not path.is_symlink(), "RELEASE_SYMLINK")
        if path.is_file():
            actual.add(path.relative_to(root).as_posix())
    need(actual == set(m["files"]) | {"RELEASE-MANIFEST.json"},
         "UNMANIFESTED_RELEASE_FILE")
    registration = json.loads(regular(root / "CLOSED-REGISTRATION.json"))
    need(registration["mode"] == "CLOSED_PREPARATION_ONLY"
         and registration["execution_factory_configured"] is False
         and registration["production_execution_enabled"] is False,
         "CLOSED_REGISTRATION_REQUIRED")
    return m

def database_safety(database):
    need(database.is_file() and not database.is_symlink(), "DATABASE_NOT_REGULAR")
    with closing(sqlite3.connect(database.as_uri() + "?mode=ro", uri=True,
                                 timeout=5)) as db:
        db.execute("PRAGMA query_only=ON")
        db.execute("BEGIN")

        def row(table):
            return json.loads(db.execute(
                "SELECT data FROM " + table + " WHERE id=1"
            ).fetchone()[0])

        control = row("control")
        route = row("preparation_route")
        need(control["mode"] == "PAUSED", "CONTROLLER_NOT_PAUSED")
        need(control["production_execution_enabled"] is False, "EXECUTION_ENABLED")
        need(control["simulation_only"] is True, "SIMULATION_ONLY_REQUIRED")
        need(route["route"] == "PREPARATION_ONLY", "ROUTE_CHANGED")
        for table in TABLES:
            need(db.execute("SELECT COUNT(*) FROM " + table).fetchone()[0] == 0,
                 "NONEMPTY_ACTIVITY: " + table)
        exists = db.execute(
            "SELECT 1 FROM sqlite_master WHERE "
            "type='table' AND name='preparation_cash_reservations'"
        ).fetchone()
        if exists:
            need(db.execute(
                "SELECT COUNT(*) FROM preparation_cash_reservations"
            ).fetchone()[0] == 0, "CASH_RESERVATION_PRESENT")
        generation, handled = db.execute(
            "SELECT generation, handled FROM sim_stop_state WHERE id=1"
        ).fetchone()
        need(generation == handled, "STOP_REQUEST_PENDING")
        return row("sim_bridge_health")

def wait_heartbeat(database, pid):
    deadline = time.monotonic() + 160
    previous = run_id = None
    intervals = []
    max_age = 0.0

    while time.monotonic() < deadline:
        observed = state(SOURCE)
        need(observed["ActiveState"] == "active" and int(observed["MainPID"]) == pid,
             "SOURCE_PID_OR_STATE_CHANGED")
        row = database_safety(database)
        if row["pid"] != pid or row["phase"] == "STARTING":
            time.sleep(0.75)
            continue
        need(row["phase"] == "RUNNING", "SOURCE_NOT_RUNNING")
        need(row["session_date"] == datetime.now(IST).date().isoformat(),
             "SOURCE_SESSION_MISMATCH")
        if run_id is None:
            run_id = row["run_id"]
        need(row["run_id"] == run_id, "SOURCE_LEASE_CHANGED")

        stamp = datetime.fromisoformat(row["heartbeat_at"])
        age = (datetime.now(IST) - stamp).total_seconds()
        max_age = max(max_age, age)
        need(0 <= age <= 15, "HEARTBEAT_AGE_EXCEEDED: " + str(round(age, 3)))
        if stamp != previous:
            if previous is not None:
                gap = (stamp - previous).total_seconds()
                intervals.append(round(gap, 3))
                print("HEARTBEAT_INTERVAL_SECONDS:", round(gap, 3), flush=True)
                need(0 < gap <= 15, "HEARTBEAT_INTERVAL_EXCEEDED")
            previous = stamp
        if len(intervals) >= 6:
            return {"pid": pid, "intervals": intervals,
                    "max_observed_age_seconds": round(max_age, 3),
                    "heartbeat_limit_seconds": 15}
        time.sleep(0.75)
    raise RuntimeError("HEARTBEAT_VERIFICATION_TIMEOUT")

def safe_path(p):
    need(p.is_absolute() and not any(a.is_symlink() for a in (p, *p.parents)),
         "UNSAFE_OR_SYMLINK_PATH: " + str(p))

def get(path, timeout=60):
    with urlopen(HTTP + path, timeout=timeout) as r:
        return json.load(r)

def prefix(p, length=None):
    safe_path(p)
    if not p.exists():
        need(length is None, "AUDIT_REMOVED")
        return None
    need(p.is_file(), "AUDIT_NOT_REGULAR")
    with p.open("rb") as f:
        fcntl.flock(f, fcntl.LOCK_SH)
        before = os.fstat(f.fileno())
        size = before.st_size if length is None else length
        need(before.st_size >= size, "AUDIT_TRUNCATED")
        digest = hashlib.sha256()
        left = size
        while left:
            block = f.read(min(left, 1024 * 1024))
            need(bool(block), "AUDIT_READ_INCOMPLETE")
            digest.update(block)
            left -= len(block)
        after = os.fstat(f.fileno())
        need(after.st_size >= size and (p.stat().st_dev, p.stat().st_ino) ==
             (before.st_dev, before.st_ino), "AUDIT_REPLACED")
        return {"bytes": size, "sha256": digest.hexdigest(),
                "dev": before.st_dev, "ino": before.st_ino}

def window():
    now=datetime.now(IST)
    need(now.date().isoformat()==DAY and now.time()<clock(8,0),"MAINTENANCE_WINDOW_ENDED")

def observer_identity(repo,python):
    s=json.loads(cmd(python,repo/"scripts/hilega_policy_observer_service.py","status").split("\n",1)[1])
    sup=s.get("supervisor")
    need(isinstance(sup,dict) and s.get("pid")==sup.get("child_pid") and type(s["pid"]) is int
         and s["pid"]>0 and s["status"]=="RUNNING" and s["observation_only"] is True
         and s["execution_enabled"] is False and s["e08_native_shadow_attached"] is True
         and s["e08_native_shadow_error"] is None and s["e08_shadow_error"] is None
         and not s["config_missing"],"OBSERVER_NOT_SAFE")
    need(0<=(datetime.now(timezone.utc)-datetime.fromisoformat(s["timestamp"])).total_seconds()<=20,
         "OBSERVER_STATUS_STALE")
    return s

def proc_args(pid):
    return [x.decode() for x in Path(f"/proc/{pid}/cmdline").read_bytes().split(b"\0") if x]

def proc_env(pid):
    return dict(v.decode().split("=",1) for v in Path(f"/proc/{pid}/environ").read_bytes().split(b"\0") if b"=" in v)

def authorize(repo,pid):
    # Do not print token, response body, or signed redirect URI.
    from dotenv import dotenv_values
    import httpx
    cfg=dotenv_values(repo/".env")
    previous=proc_env(pid).get("UPSTOX_ACCESS_TOKEN") or cfg.get("UPSTOX_ACCESS_TOKEN")
    current=os.getenv("UPSTOX_ACCESS_TOKEN") or cfg.get("UPSTOX_ACCESS_TOKEN")
    need(bool(current) and previous==current,"OBSERVER_TOKEN_SOURCE_MISSING_OR_CHANGED")
    try:
        with httpx.Client(timeout=12,follow_redirects=False) as c:
            r=c.get("https://api.upstox.com/v3/feed/market-data-feed/authorize",
                    headers={"Authorization":"Bearer "+current,"Accept":"application/json"})
        print("MARKET_DATA_AUTH_HTTP_STATUS:",r.status_code,flush=True)
        if r.status_code!=200:raise RuntimeError("MARKET_DATA_AUTHORIZATION_FAILED")
        body=r.json();uri=(body.get("data") or {}).get("authorized_redirect_uri","")
        need(body.get("status")=="success" and urlsplit(uri).scheme=="wss" and bool(urlsplit(uri).hostname),
             "MARKET_DATA_AUTHORIZATION_FAILED")
    except Exception:raise RuntimeError("MARKET_DATA_AUTHORIZATION_FAILED_OR_PROBE_UNAVAILABLE") from None
    print("MARKET_DATA_AUTHORIZATION_PASS",flush=True)

def flat():
    health=get("/api/health",15)
    need(health.get("status")=="ok" and health.get("execution")=="not_enabled","API_NOT_SAFE")
    live=get("/api/live-shadow/hilega-directional/status?fast=true")
    op=live["operational"]
    need(live["observation_only"] is True and live["execution_enabled"] is False and
         live["paper_order_enabled"] is False and live["active_strategy_id"]=="HILEGA_RSI_TWO_ROUTE_CONFIRMED_MIDPOINT"
         and live["current_session_date"]==DAY and live["current"]["trade_owner"]=="NONE"
         and op["session_date"]==PREVIOUS and op["directional"]["trade_owner"]=="NONE"
         and op["cutoff"]["processed"] is True and op["cutoff"]["record"]["payload"]["session_date"]==PREVIOUS
         and op["option_lifecycle"]["active_count"]==0 and op["option_lifecycle"]["pending_exit_count"]==0,
         "NATIVE_POSITION_OR_CUTOFF_NOT_SAFE")
    sandbox=get("/api/live-shadow/hilega-upstox-sandbox/dashboard")
    need(sandbox["safety"]["sandbox_only"] is True and sandbox["safety"]["live_execution_enabled"] is False
         and not any(sandbox.get(k) for k in ("active_trade","active_trades","pending_trades")),"SANDBOX_NOT_FLAT")
    sh=get(API)
    need(sh["model"]=="E08_NATIVE_MATCHED_SHADOW_ONLY_V1" and sh["observation_only"] is True
         and sh["execution_enabled"] is False and sh["enabled"] is True
         and sh["independent_entry_recomputation"] is False and sh["collector_error"] is None
         and sh["status"] in {"NOT_CONFIRMED_RUNNING","RUNNING_MATCHED_NATIVE_SHADOW"}
         and not any(x.get("baseline_open") or x.get("phase") in ("OPEN","WAITING_REFERENCE") for x in sh["positions"]),
         "MATCHED_E08_POSITION_OR_STATE_NOT_SAFE")
    return sh

def safety_evidence(s,rc,pid,rollover):
    counts=s["activity_counts"];h=s["bridge_health"]
    need(s["process_identities_match"] is True and s["controller_mode"]=="PAUSED"
         and s["execution_route"]=="PREPARATION_ONLY" and set(counts)==set(TABLES)
         and all(type(x) is int and x==0 for x in counts.values())
         and s["local_cash_reservation_count"]==0 and s["journal_prefix_matches"] is True
         and s["journal_tail_remaining_records"]==0 and s["within_configured_entry_clock_window"] is False
         and s["broker_reads_performed_by_this_check"] is False and h["pid"]==pid and h["phase"]=="RUNNING"
         and h["production_execution_enabled"] is False and h["heartbeat_limit_seconds"]==15
         and 0<=h["heartbeat_age_seconds"]<=15,"CONTROLLER_OR_HEARTBEAT_UNSAFE")
    need((rollover and rc==1 and s["status"]=="WORKER_HEALTH_REQUIRES_REVIEW" and h["status"]=="SESSION_MISMATCH")
         or (not rollover and rc==0 and s["status"] in GOOD),"UNEXPECTED_CONTROLLER_STATUS")

RUNNER_SHA="cd7286892f5099ab962d3a179aff15642cce20ccd59727e21c83ab3b6e707e8a"
REQUIRED_ENV={"HILEGA_PRODUCTION_EXECUTION_ROUTE":"PREPARATION_ONLY",
              "HILEGA_PRODUCTION_WORKSPACE_MODE":"SIMULATION_ONLY",
              "HILEGA_PREPARATION_ATOMIC_BINDING_ENABLED":"1",
              "HILEGA_PREPARATION_CAPTURE_ON_SIGNAL":"1"}

def validate_startup(config,permit,runner_digest,config_digest,env_digest,repo,python,worker,argv,process_env):
    need(runner_digest==RUNNER_SHA and permit.get("runner_sha256")==runner_digest
         and permit.get("config_sha256")==config_digest,"SUPERVISOR_APPROVAL_MISMATCH")
    need(config.get("root")==str(repo) and config.get("env_sha256")==env_digest,
         "SUPERVISOR_ROOT_OR_ENV_PIN_CHANGED")
    item=config["startup"]["production-source-worker"];captured=item["env"]
    need(isinstance(item["argv"],list) and item["argv"]==argv and
         argv[:3]==[str(python),"-u",str(worker)] and "--watch" in argv and
         "--env-file" in argv and "--source" in argv and
         not any(a.split("=",1)[0] in {"--demo","--once","--synthetic-cash","--synthetic-fills"} for a in argv),
         "APPROVED_SOURCE_ARGV_MISMATCH")
    need(all(captured.get(k)==v and process_env.get(k)==v for k,v in REQUIRED_ENV.items()),
         "APPROVED_CLOSED_ENV_MISMATCH")
    need(all(isinstance(k,str) and isinstance(v,str) and process_env.get(k)==v for k,v in captured.items()),
         "RUNNING_SOURCE_ENV_DIFFERS_FROM_APPROVED_CONFIG")
    need(not (NO_ACTIVATION & (set(captured)|set(process_env))),"SOURCE_ACTIVATION_NOT_APPROVED")
    env_files=[];sources=[]
    for i,arg in enumerate(argv):
        if arg=="--env-file":env_files.append(argv[i+1])
        elif arg.startswith("--env-file="):env_files.append(arg.split("=",1)[1])
        if arg=="--source":sources.append(argv[i+1])
        elif arg.startswith("--source="):sources.append(arg.split("=",1)[1])
    need(len(env_files)==1 and (repo/env_files[0]).resolve()==repo/".env" and len(sources)==1
         and (repo/sources[0]).resolve()==repo/"data/live-observation/hilega-directional-v1/step-audit.jsonl",
         "APPROVED_SOURCE_INPUT_PATH_MISMATCH")
    return captured

def verify_supervised_source(repo,home,python,worker,db,binding,argv,process_env,pid):
    from dotenv import dotenv_values
    from io import StringIO
    stage=home/"hilega-persistent-supervision-stage-v1"
    runner=stage/"runner.py";config_path=stage/"config-private.json";approval=stage/"MIGRATION_APPROVED.json"
    fragment=home/".config/systemd/user"/SOURCE
    dropin=fragment.parent/(SOURCE+".d")/"90-hilega-closed-pause-recovery.conf"
    need(binding["WorkingDirectory"]==str(repo) and binding["FragmentPath"]==str(fragment)
         and binding["DropInPaths"].split()==[str(dropin)] and Path(f"/proc/{pid}/cwd").resolve()==repo,
         "SOURCE_WRAPPER_UNIT_OR_CWD_MISMATCH")
    shown=binding["ExecStart"].split("argv[]=",1)[1].split(" ; ignore_errors=",1)[0]
    need(shlex.split(shown)==[str(python),str(runner),"production-source-worker"],
         "SOURCE_WRAPPER_COMMAND_NOT_VERIFIED")
    need(not any(k in binding["Environment"] for k in NO_ACTIVATION),"SOURCE_UNIT_ACTIVATION_PRESENT")
    unit_raw=regular(fragment);drop_raw=regular(dropin)
    staged_unit=regular(stage/SOURCE)
    need(unit_raw==staged_unit or unit_raw==staged_unit.replace(
         ('WorkingDirectory="'+str(repo)+'"\n').encode(),
         ('WorkingDirectory='+str(repo)+'\n').encode(),1),"SOURCE_STAGE_UNIT_MISMATCH")
    need(drop_raw==b"[Unit]\nRequires=hilega-closed-pause-recovery.service\nAfter=hilega-closed-pause-recovery.service\n",
         "SOURCE_RECOVERY_DROPIN_CHANGED")
    # Verify the existing private runner approval without executing it or
    # printing or modifying the configuration.
    runner_raw=regular(runner);config_raw=regular(config_path);permit_raw=regular(approval);env_raw=regular(repo/".env")
    config=json.loads(config_raw);permit=json.loads(permit_raw)
    captured=validate_startup(config,permit,sha(runner_raw),sha(config_raw),sha(env_raw),repo,python,worker,argv,process_env)
    parsed=dotenv_values(stream=StringIO(env_raw.decode()),interpolate=False)
    need(not (NO_ACTIVATION & set(parsed)),"DOTENV_ACTIVATION_NOT_APPROVED")
    defaults={"HILEGA_PRODUCTION_SIM_DB":"data/research/hilega-production-workspace/sim.sqlite",
              "HILEGA_PREPARATION_ADAPTER_DB":"data/research/hilega-broker-adapter-closed/adapter.sqlite"}
    for key,default in defaults.items():
        value=captured.get(key,parsed.get(key,default))
        need(isinstance(value,str) and "$"+"{" not in value and value.strip(),"DATABASE_SETTING_NOT_PINNED")
        path=repo/value
        need(path.resolve()==repo/default and not any(a.is_symlink() for a in (path,*path.parents)),
             "APPROVED_DATABASE_PATH_CHANGED")
    need(db==repo/defaults["HILEGA_PRODUCTION_SIM_DB"],"APPLICATION_DB_CHANGED")
    paths=(runner,config_path,approval,repo/".env",fragment,dropin)
    raw=(runner_raw,config_raw,permit_raw,env_raw,unit_raw,drop_raw)
    need(all(regular(path)==b for path,b in zip(paths,raw)),"STARTUP_INPUT_CHANGED_DURING_REVIEW")
    return tuple(sha(b) for b in raw)

def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument("--apply",action="store_true");a=p.parse_args()
    home=Path.home();repo=home/"RB-ITOS-AI";python=repo/".venv/bin/python";os.umask(0o077)
    need(os.getuid()!=0 and home.name=="aloknagaonkar46","EXPECTED_APPLICATION_USER")
    os.chdir(repo);window()
    os.environ["XDG_RUNTIME_DIR"]=f"/run/user/{os.getuid()}"
    os.environ["DBUS_SESSION_BUS_ADDRESS"]="unix:path="+os.environ["XDG_RUNTIME_DIR"]+"/bus"
    report=Path(tempfile.mkdtemp(prefix="e08-premarket-recovery.",dir=home));print("REPORT_DIRECTORY:",report,flush=True)
    plan=home/"e08-heartbeat-release-review.6lCpyOjv/deployment-prep.KX6GkhPA"
    release=repo/"data/runtime/hilega-closed-releases"/RELEASE
    recover=repo/"data/runtime/hilega-closed-pause-recovery"/RECOVERY_SHA
    db=repo/"data/research/hilega-production-workspace/sim.sqlite"
    worker=repo/"scripts/hilega_production_simulator_bridge.py"
    checker=repo/"check-preparation-paused.py"
    marker=repo/"config/hilega-e08-native-shadow.enabled";capture=repo/"config/hilega-e08-independent-feed.enabled"
    lock=os.open(repo/".hilega-closed-rollout.lock",os.O_CREAT|os.O_RDWR|os.O_NOFOLLOW,0o600)
    try:
        ls=os.fstat(lock)
        need(stat.S_ISREG(ls.st_mode) and ls.st_uid==os.getuid() and ls.st_mode&0o077==0,"PRIVATE_LOCK_REQUIRED")
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        def pins():
            need(cmd("git","rev-parse","HEAD")==BASE,"REPO_HEAD_CHANGED")
            need(regular(marker)==b"E08_NATIVE_MATCHED_SHADOW_ONLY_V1\n" and not capture.exists() and not capture.is_symlink(),"E08_MARKER_CHANGED")
            need(sha(regular(plan/"PLAN.json"))==PLAN_SHA,"HEARTBEAT_PLAN_CHANGED")
            tx=json.loads(regular(plan/"TRANSACTION.json"))
            need(tx["phase"]=="HEARTBEAT_DEPLOYMENT_PASS" and tx["release"]==RELEASE and tx["production_execution_enabled"] is False,"HEARTBEAT_RELEASE_NOT_VERIFIED")
            verify_bundle(release,RELEASE)
            need(sha(regular(repo/"hilega_policy_live/publisher.py"))==
                 "bf28a572ac89d1a9a1b93954019228c8923286b4a337476aadb2b057d4f2bfd3",
                 "MATCHED_PUBLISHER_BYTES_CHANGED")
            paths={"worker.py":worker,"check-preparation-paused.py":checker,RECOVERY:home/".config/systemd/user"/RECOVERY,
                   "CONFIG.json":recover/"CONFIG.json","live_recovery.py":recover/"live_recovery.py"}
            for k,v in paths.items():need(sha(regular(v))==HASHES[k],"INSTALLED_BINDING_CHANGED_"+k)
            cfg=json.loads(regular(paths["CONFIG.json"]))
            need(cfg["production_execution_enabled"] is False and cfg["bundle"]==str(release) and
                 cfg["release_manifest_sha256"]==RELEASE and cfg["worker"]==str(worker) and
                 cfg["worker_sha256"]==HASHES["worker.py"] and cfg["application_db"]==str(db),"CLOSED_RECOVERY_CONFIG_CHANGED")
            rec=properties(RECOVERY,"ActiveState","SubState","ExecStart","FragmentPath","DropInPaths")
            need(rec["ActiveState"]=="active" and rec["SubState"]=="exited" and RECOVERY_SHA in rec["ExecStart"]
                 and rec["FragmentPath"]==str(paths[RECOVERY]) and not rec["DropInPaths"],"RECOVERY_BINDING_CHANGED")
        pins()
        src=state(SOURCE);pid=int(src["MainPID"]);need(src["ActiveState"]=="active" and pid>0,"SOURCE_NOT_RUNNING")
        deps=properties(SOURCE,"Requires","RequiredBy","BoundBy","ConsistsOf","PartOf","PropagatesStopTo")
        need(RECOVERY in deps["Requires"].split() and not any(deps.get(k) for k in ("RequiredBy","BoundBy","ConsistsOf","PartOf","PropagatesStopTo")),"SOURCE_DEPENDENCIES_CHANGED")
        binding=properties(SOURCE,"ExecStart","WorkingDirectory","FragmentPath","DropInPaths","Environment","EnvironmentFiles")
        argv=proc_args(pid)
        startup_pins=verify_supervised_source(repo,home,python,worker,db,binding,argv,proc_env(pid),pid)
        print("APPROVED_SUPERVISION_RUNNER_PASS",flush=True)
        def supervise():
            current_pid=int(state(SOURCE)["MainPID"])
            current_binding=properties(SOURCE,*binding.keys())
            need(current_pid>0 and proc_args(current_pid)==argv and
                 {k:v for k,v in current_binding.items() if k!="ExecStart"}==
                 {k:v for k,v in binding.items() if k!="ExecStart"} and
                 current_binding["ExecStart"].split(" ; start_time=",1)[0]==binding["ExecStart"].split(" ; start_time=",1)[0],
                 "SOURCE_LAUNCH_IDENTITY_CHANGED")
            need(verify_supervised_source(repo,home,python,worker,db,current_binding,argv,proc_env(current_pid),
                                          current_pid)==startup_pins,"SUPERVISOR_BINDINGS_CHANGED")
        names={x.split()[0] for x in systemctl("list-units","--type=service","--all","--no-legend","--plain","hilega-*.service").splitlines() if x.split() and x.split()[0].endswith(".service")}
        protected={u:state(u) for u in sorted(names-{SOURCE})}
        need({RECOVERY,OBSERVER,"hilega-api.service","hilega-worker.service","hilega-observation-analytics.service",
              "hilega-lifecycle-reference.service","hilega-upstox-sandbox.service"}<=set(protected)
             and protected[OBSERVER]["ActiveState"]=="inactive","PROTECTED_UNIT_INVENTORY_OR_OBSERVER_MANAGEMENT_CHANGED")
        def protect():need({u:state(u) for u in protected}==protected,"PROTECTED_SERVICES_CHANGED")
        audit=repo/"data/live-observation/hilega-directional-v1/step-audit.jsonl";native=prefix(audit)
        need(native is not None,"NATIVE_AUDIT_MISSING")
        sand=[repo/"data/live-observation"/r for r in ("hilega-upstox-sandbox-v1/live-control.json","hilega-upstox-sandbox-v1/live-dispatch.jsonl","hilega-upstox-sandbox-v2/control.json","hilega-upstox-sandbox-v2/basket-events.jsonl")]
        sb={str(x):prefix(x) for x in sand}
        def journals():
            need(prefix(audit,native["bytes"])==native and {str(x):prefix(x) for x in sand}==sb,"NATIVE_OR_SANDBOX_JOURNAL_CHANGED")
        def check(label,expected_pid,rollover):
            window();protect()
            env=dict(os.environ,PYTHONPATH=str(repo/"backend")+":"+str(repo),PYTHONDONTWRITEBYTECODE="1");env.pop("PYTHONOPTIMIZE",None)
            r=subprocess.run([str(python),"-B",str(checker)],cwd=repo,env=env,capture_output=True,timeout=120)
            s=json.loads(r.stdout);save(report,label+".json",s);safety_evidence(s,r.returncode,expected_pid,rollover)
            print(label,s["status"],s["bridge_health"]["status"],flush=True);protect()
        row=database_safety(db)
        need(row["pid"]==pid and row["phase"]=="RUNNING" and row["session_date"] in {DAY,PREVIOUS},"SOURCE_LEASE_NOT_VERIFIED")
        rollover=row["session_date"]==PREVIOUS
        sh=flat();obs=observer_identity(repo,python)
        need(obs["stream_connected"] is False and sh["status"]=="NOT_CONFIRMED_RUNNING"
             or obs["stream_connected"] is True and sh["status"]=="RUNNING_MATCHED_NATIVE_SHADOW","OBSERVER_API_DISAGREEMENT")
        check("before",pid,rollover);authorize(repo,obs["pid"]);protect();journals();pins();supervise();window()
        print("RECOVERY_PREFLIGHT_PASS",flush=True)
        if not a.apply:return 0
        save(report,"TRANSACTION.json",dict(phase="RECOVERY_STARTING",controller_mode="PAUSED",broker_execution_enabled=False))
        if rollover:
            need(state(SOURCE)==src and database_safety(db)["pid"]==pid,"SOURCE_CHANGED_BEFORE_RESTART")
            print("===== RESTART CLOSED SOURCE WORKER ONLY =====",flush=True)
            systemctl("restart",SOURCE)
            new=state(SOURCE);new_pid=int(new["MainPID"])
            need(new["ActiveState"] in {"active","activating"} and new_pid>0 and new_pid!=pid,
                 "NEW_SOURCE_IDENTITY_NOT_VERIFIED")
            # Type=exec initially enters the verified runner, which then
            # execve()s the approved worker IN THE SAME PID.
            deadline=time.monotonic()+35
            while time.monotonic()<deadline:
                window();protect()
                new=state(SOURCE)
                need(int(new["MainPID"])==new_pid and new["ActiveState"] in {"active","activating"},
                     "SOURCE_CHANGED_DURING_WRAPPER_EXEC")
                actual=proc_args(new_pid)
                if actual==argv:break
                need(actual==[str(python),str(home/"hilega-persistent-supervision-stage-v1/runner.py"),
                             "production-source-worker"],"UNEXPECTED_WRAPPER_PROCESS_COMMAND")
                time.sleep(.25)
            else:raise RuntimeError("APPROVED_SOURCE_EXEC_TIMEOUT")
            supervise()
            rebound=properties(SOURCE,*binding.keys())
            need({k:v for k,v in rebound.items() if k!="ExecStart"}==
                 {k:v for k,v in binding.items() if k!="ExecStart"} and
                 rebound["ExecStart"].split(" ; start_time=",1)[0]==binding["ExecStart"].split(" ; start_time=",1)[0],
                 "SOURCE_LAUNCH_BINDING_CHANGED")
            protect();heartbeat=wait_heartbeat(db,new_pid);save(report,"heartbeat.json",heartbeat)
        else:new_pid=pid
        check("source-after",new_pid,False);journals();protect()
        window();flat();current=observer_identity(repo,python)
        need(current["pid"]==obs["pid"],"OBSERVER_CHANGED_DURING_SOURCE_RECOVERY")
        if current["stream_connected"] is False:
            print("===== RECONNECT POLICY OBSERVER ONLY =====",flush=True)
            # Check token again directly before stopping. No extra feed connection.
            authorize(repo,current["pid"])
            command=[python,repo/"scripts/hilega_policy_observer_service.py"]
            print(cmd(*command,"stop"),flush=True)
            print(cmd(*command,"start"),flush=True)
            deadline=time.monotonic()+120;last=None;stable=0
            while time.monotonic()<deadline:
                window();protect()
                try:
                    st=observer_identity(repo,python)
                    need(st["pid"]!=obs["pid"] and st["stream_connected"] is True and flat()["status"]=="RUNNING_MATCHED_NATIVE_SHADOW","WAIT_OBSERVER_CONNECTION")
                    if st["timestamp"]!=last:stable+=1;last=st["timestamp"]
                    if stable>=3:break
                except (RuntimeError,OSError,KeyError,ValueError):stable=0;last=None
                time.sleep(2)
            else:raise RuntimeError("OBSERVER_RECONNECT_NOT_CONFIRMED")
        final=observer_identity(repo,python);need(final["stream_connected"] is True and flat()["status"]=="RUNNING_MATCHED_NATIVE_SHADOW","MATCHED_E08_NOT_RUNNING")
        check("final",new_pid,False);pins();supervise();protect();journals()
        result=dict(phase="PREMARKET_RECOVERY_PASS",source_pid=new_pid,observer_pid=final["pid"],
                    source_restarted=rollover,stream_connected=True,controller_mode="PAUSED",execution_route="PREPARATION_ONLY",
                    protected_services_unchanged=True,broker_execution_enabled=False,independent_capture_enabled=False)
        save(report,"TRANSACTION.json",result);print(json.dumps(result,indent=2),flush=True);return 0
    except BaseException as e:
        print("RECOVERY_STOPPED:",str(e) if isinstance(e,RuntimeError) else type(e).__name__,flush=True)
        save(report,"FAILURE.json",dict(phase="RECOVERY_REQUIRES_REVIEW",error=str(e) if isinstance(e,RuntimeError) else type(e).__name__,
                                      broker_execution_changed_by_this_script=False,bindings_changed_by_this_script=False))
        return 1
    finally:os.close(lock);print("REPORT_DIRECTORY:",report,flush=True)

if __name__=="__main__":
    try:raise SystemExit(main())
    except (RuntimeError,OSError,KeyError,ValueError,subprocess.SubprocessError) as e:
        print("RECOVERY_PREFLIGHT_BLOCKED:",str(e) if isinstance(e,RuntimeError) else type(e).__name__,flush=True);raise SystemExit(1)
