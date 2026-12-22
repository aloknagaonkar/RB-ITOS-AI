#!/usr/bin/env python3
"""Guarded read-only E08 trade audit integration.
Only API and read-only reference service restart. No strategy, observer, feed or broker changes.
"""
import argparse
import ast
import fcntl
import hashlib
import json
import os
from pathlib import Path
import shlex
import stat
import subprocess
import sys
import tempfile
import time
from datetime import datetime, time as clock, timezone
from urllib.request import urlopen
from zoneinfo import ZoneInfo

BASE = "56438e223590eb4a468b9c290a0af62d8978194a"
TARGET = "cb276e62194e846a0c0245abda439b89c4c9094f"
TREE = "01226c8d912f17295f26ca0f79679da90806cd26"
HEARTBEAT = "4d8bb0d8d38191e85d511177b1b69502179742def0c57c3969f722f19f664947"
HEARTBEAT_PLAN = "e08-heartbeat-release-review.6lCpyOjv/deployment-prep.KX6GkhPA"
MODEL = "E08_NATIVE_MATCHED_SHADOW_ONLY_V1"
STRATEGY = "HILEGA_RSI_TWO_ROUTE_CONFIRMED_MIDPOINT"
API = "hilega-api.service"
NATIVE = "hilega-observation-analytics.service"
COMP = "hilega-lifecycle-reference.service"
SOURCE = "hilega-production-source-worker.service"
PUB_UNIT = "hilega-policy-observer.service"
IST = ZoneInfo("Asia/Kolkata")
HTTP = "http://127.0.0.1:8123"
MARKER = "config/hilega-e08-native-shadow.enabled"
OLD_REFERENCE_DIR = "hilega-lifecycle-e08-successor.uqloqqzk"
PRIOR_FRONTEND_STAGE = "e08-native-cutover.nat8prmb/frontend-baseline-0"
PRIOR_FRONTEND_SOURCE = "data/recovery/e08-observation-pkb0zirw/frontend-baseline-0"
REFERENCE_DROPIN = "90-reviewed-lifecycle-package.conf"
API_PATH = "/api/live-shadow/hilega-rsi-two-route/e08/native-shadow/status"
PATHS = {
    ".gitignore",
    "backend/market_lab/hilega_e08_native_exit_candidate_v1.py",
    "backend/market_lab/hilega_e08_native_shadow_ledger_v1.py",
    "backend/market_lab/hilega_e08_publisher_adapter_v1.py",
    "backend/market_lab/hilega_e08_shadow_api_v1.py",
    "backend/market_lab/hilega_three_minute_v1/hilega_alignment_dual_exit_live_v1.py",
    "backend/market_lab/hilega_three_minute_v1/hilega_combined_policy_v1.py",
    "config/hilega-e08-native-shadow.enabled.example",
    "frontend/src/hilegaE08Workspace.tsx",
    "hilega_policy_live/publisher.py",
    "research/hilega-e08/NATIVE_EXIT_REVIEW_20261217.md",
    "research/hilega-e08/NATIVE_MATCHED_SHADOW_INTEGRATION_20261217.md",
    "research/hilega-e08/tests/test_native_exit_candidate.py",
    "research/hilega-e08/tests/test_native_shadow_ledger.py",
}


def need(ok, reason):
    if not ok:
        raise RuntimeError(reason)



# A native service restart can append verified audit records while the unchanged
# preparation worker consumes its snapshot. Do not treat a positive backlog as
# success. Retry *sampling* only; never advance a cursor or alter a journal.
CONTROLLER_WAIT_SECONDS = 240
CONTROLLER_RETRY_SECONDS = 4
CONTROLLER_MAX_SAMPLES = 16
SAFE_CONTROLLER_STATUSES = {
    "PAUSED_SAFE_WAITING_FOR_FRESH_SOURCE", "PAUSED_SAFE_SOURCE_FRESH",
}
REQUIRED_ACTIVITY_COUNTS = {
    "intents", "sim_orders", "sim_fills", "sim_allocation_reservations",
    "preparation_plans", "preparation_shadow_holds", "preparation_outbox",
}


def controller_sample(evidence, returncode, source_pid):
    """Return PASS or a narrow retry reason; raise for all other conditions."""
    counts = evidence["activity_counts"]
    health = evidence["bridge_health"]
    checks = {
        "PROCESS_IDENTITIES": evidence["process_identities_match"] is True,
        "CONTROLLER_PAUSED": evidence["controller_mode"] == "PAUSED",
        "PREPARATION_ONLY": evidence["execution_route"] == "PREPARATION_ONLY",
        "ACTIVITY_EMPTY": isinstance(counts, dict)
            and set(counts) == REQUIRED_ACTIVITY_COUNTS
            and all(type(v) is int and v == 0 for v in counts.values()),
        "LOCAL_RESERVATIONS_EMPTY": type(evidence["local_cash_reservation_count"]) is int
            and evidence["local_cash_reservation_count"] == 0,
        "EXECUTION_DISABLED": health["production_execution_enabled"] is False,
        "SOURCE_IDENTITY": type(source_pid) is int and source_pid > 0
            and type(health["pid"]) is int and health["pid"] == source_pid,
        "SOURCE_RUNNING": health["phase"] == "RUNNING",
        "HEARTBEAT_LIMIT_PRESERVED": health["heartbeat_limit_seconds"] == 15,
        "HEARTBEAT_FRESH": type(health["heartbeat_age_seconds"]) in (int, float)
            and 0 <= health["heartbeat_age_seconds"] <= 15,
        "NO_BROKER_READS": evidence["broker_reads_performed_by_this_check"] is False,
        "OUTSIDE_ENTRY_WINDOW": evidence["within_configured_entry_clock_window"] is False,
    }
    failures = [name for name, ok in checks.items() if not ok]
    need(not failures, "PRODUCTION_CONTROLLER_UNSAFE:" + ",".join(failures))
    tail = evidence["journal_tail_remaining_records"]
    match = evidence["journal_prefix_matches"]
    need(type(tail) is int and type(match) is bool, "INVALID_JOURNAL_PROOF")
    if tail < 0:
        # Cursor advanced beyond the locked journal snapshot before SQL was
        # sampled. No successful verification is possible from this sample.
        # A fresh full verification must establish the hash/path and zero tail.
        need(match is False and returncode == 1 and
             evidence["status"] == "PAUSED_SAFETY_CHECK_FAILED",
             "UNEXPECTED_CURSOR_SNAPSHOT_RESULT")
        return "CURSOR_AHEAD_OF_VERIFIED_SNAPSHOT"
    need(match is True, "PRODUCTION_JOURNAL_PREFIX_UNVERIFIED")
    need(returncode == 0 and evidence["status"] in SAFE_CONTROLLER_STATUSES,
         "PRODUCTION_HEARTBEAT_OR_IDENTITY_NOT_READY:" + str(evidence["status"]))
    if tail > 0:
        return "VERIFIED_JOURNAL_BACKLOG"
    return "PASS"


def await_controller(sample, on_wait, *, max_seconds=CONTROLLER_WAIT_SECONDS,
                     max_samples=CONTROLLER_MAX_SAMPLES,
                     monotonic=time.monotonic, sleep=time.sleep):
    """Bounded, read-only rechecks. All hard failures propagate immediately."""
    deadline = monotonic() + max_seconds
    for attempt in range(1, max_samples + 1):
        remaining = deadline - monotonic()
        need(remaining > 0, "CONTROLLER_CATCHUP_TIMEOUT")
        disposition, evidence = sample(attempt, min(120, remaining))
        if disposition == "PASS":
            return evidence
        need(disposition in {"VERIFIED_JOURNAL_BACKLOG", "CURSOR_AHEAD_OF_VERIFIED_SNAPSHOT"},
             "UNEXPECTED_CONTROLLER_RETRY_STATE")
        on_wait(attempt, disposition, evidence)
        remaining = deadline - monotonic()
        if attempt == max_samples or remaining <= 0:
            break
        sleep(min(CONTROLLER_RETRY_SECONDS, remaining))
    raise RuntimeError("CONTROLLER_CATCHUP_TIMEOUT: exact zero-tail proof not obtained")


def sha(b):
    return hashlib.sha256(b).hexdigest()


def safe_path(p):
    need(p.is_absolute() and not any(a.is_symlink() for a in (p, *p.parents)),
         "UNSAFE_OR_SYMLINK_PATH: " + str(p))


def read(p):
    safe_path(p)
    need(p.is_file(), "REQUIRED_FILE_MISSING: " + str(p))
    return p.read_bytes()


def snapshot(p):
    safe_path(p)
    if not p.exists():
        return None
    return (read(p), stat.S_IMODE(p.stat().st_mode))


def atomic(p, data, mode=0o600):
    safe_path(p)
    p.parent.mkdir(parents=True, exist_ok=True)
    fd, temp = tempfile.mkstemp(dir=p.parent)
    try:
        with os.fdopen(fd, "wb") as f:
            os.fchmod(f.fileno(), mode)
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.replace(temp, p)
        dfd = os.open(p.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(dfd)
        finally:
            os.close(dfd)
    finally:
        if os.path.exists(temp):
            os.unlink(temp)


def save(p, value):
    atomic(p, (json.dumps(value, indent=2, sort_keys=True) + "\n").encode())


def command(args, cwd=None, timeout=90, env=None, stream=False):
    result = subprocess.run([str(x) for x in args], cwd=cwd, env=env,
                            timeout=timeout, capture_output=not stream)
    need(result.returncode == 0, "COMMAND_FAILED: " + str(args[:2]))
    return result.stdout if not stream else b""


def git(root, *args):
    return command(["git", "-C", root, *args])


def ctl(*args):
    return command(["systemctl", "--user", *args]).decode().strip()


def props(unit, *names):
    args = ["show", unit]
    for name in names:
        args.extend(["-p", name])
    return dict(line.split("=", 1) for line in ctl(*args).splitlines() if "=" in line)


def service(unit):
    return props(unit, "MainPID", "ActiveState", "SubState", "ActiveEnterTimestampMonotonic")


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


def tree(root):
    need(root.is_dir(), "FRONTEND_DIST_NOT_PRESENT")
    out = {}
    for p in root.rglob("*"):
        need(not p.is_symlink(), "UNEXPECTED_FRONTEND_SYMLINK")
        if p.is_file():
            out[p.relative_to(root).as_posix()] = sha(read(p))
    return out


def pin_replace(source, old, new, variable):
    def value(raw):
        nodes = [n for n in ast.parse(raw).body if isinstance(n, ast.Assign)
                 and any(isinstance(t, ast.Name) and t.id == variable for t in n.targets)]
        need(len(nodes) == 1, "PIN_ASSIGNMENT_NOT_UNIQUE:" + variable)
        return ast.literal_eval(nodes[0].value)
    need(value(source) == old and source.count(old.encode()) == 1,
         "OLD_PIN_MISMATCH:" + variable)
    updated = source.replace(old.encode(), new.encode(), 1)
    need(value(updated) == new, "NEW_PIN_MISMATCH")
    return updated


def frontend_inputs(root):
    """Match the build inputs while excluding only build/dependency outputs."""
    out = {}
    for current, dirs, files in os.walk(root):
        dirs[:] = [d for d in dirs if d not in {"node_modules", "dist", ".git"}
                   and not d.startswith(".env")]
        for name in files:
            if name.startswith(".env") or name.endswith(".tsbuildinfo"):
                continue
            p = Path(current) / name
            out[p.relative_to(root).as_posix()] = sha(read(p))
    return out


def companion_payload(repo, changes, python, backup):
    """Create a successor of the external reviewed package; preserve original."""
    pid = int(service(COMP)["MainPID"])
    need(pid > 0, "REFERENCE_SERVICE_NOT_RUNNING")
    proc = Path("/proc") / str(pid)
    argv = [os.fsdecode(x) for x in (proc / "cmdline").read_bytes().split(b"\0") if x]
    need((proc / "cwd").resolve() == repo and argv.count("--watch") == 1
         and argv.count("--package") == 1 and argv.count("--repo") == 1,
         "REFERENCE_PROCESS_IDENTITY_UNRECOGNIZED")
    package = (repo / argv[argv.index("--package") + 1]).resolve()
    need((repo / argv[argv.index("--repo") + 1]).resolve() == repo,
         "REFERENCE_REPO_MISMATCH")
    launchers = [(repo / a).resolve() for a in argv if Path(a).name == "lifecycle_reference_service.py"]
    old_root = Path.home() / OLD_REFERENCE_DIR
    need(len(launchers) == 1 and package == old_root / "package"
         and launchers[0] == old_root / "lifecycle_reference_service.py",
         "REFERENCE_PATH_MISMATCH")
    launcher = launchers[0]
    manifest, cli = package / "manifest.json", package / "cli.py"
    old_manifest, old_cli, old_launcher = read(manifest), read(cli), read(launcher)
    m = json.loads(old_manifest)
    need(m["model"] == "HILEGA_OPERATIONAL_LIFECYCLE_PACKAGE_V1"
         and m["production_execution_enabled"] is False
         and m["order_actions_available"] is False, "REFERENCE_AUTHORITY_CHANGED")
    for group, root in (("runtime", repo), ("modules", package)):
        for name, digest in m[group].items():
            rel = Path(name)
            need(not rel.is_absolute() and ".." not in rel.parts,
                 "REFERENCE_MANIFEST_PATH_INVALID")
            need(sha(read(root / rel)) == digest, "REFERENCE_EXISTING_PIN_MISMATCH:" + name)

    old_command = list(argv)
    old_command[0] = str(python)
    def verify_reference(args, expected_root):
        check = list(args)
        check[check.index("--watch")] = "--check"
        check[check.index("--repo") + 1] = str(expected_root)
        result = subprocess.run([str(x) for x in check], cwd=repo,
                                capture_output=True, timeout=90)
        proof = json.loads(result.stdout)
        need(result.returncode == 0 and proof.get("status") == "SERVICE_STARTUP_CHECK_PASS"
             and proof.get("database_opened") is False and proof.get("token_loaded") is False
             and proof.get("production_execution_enabled") is False,
             "REFERENCE_STARTUP_CHECK_FAILED:" + str(proof.get("status")))
    verify_reference(old_command, repo)

    successor = Path(tempfile.mkdtemp(prefix="hilega-lifecycle-e08-successor.", dir=Path.home()))
    new_package = successor / "package"
    new_launcher = successor / "lifecycle_reference_service.py"
    new_package.mkdir(mode=0o700)
    original_files = {launcher: sha(old_launcher)}
    # Preserve the exact original release; copy its package without generated
    # bytecode or symlinks and do not change the old manifest or launcher.
    for current, dirs, files in os.walk(package):
        here = Path(current)
        for d in dirs:
            need(not (here / d).is_symlink(), "REFERENCE_PACKAGE_SYMLINK")
        dirs[:] = [d for d in dirs if d != "__pycache__"]
        for name in files:
            source = here / name
            if source.suffix == ".pyc":
                continue
            data = read(source)
            original_files[source] = sha(data)
            atomic(new_package / source.relative_to(package), data, 0o600)
    touched = []
    for target, (original, new) in changes.items():
        rel = target.relative_to(repo).as_posix()
        if rel in m["runtime"]:
            need(original is not None and m["runtime"][rel] == sha(original[0]),
                 "REFERENCE_PREVIOUS_BINDING_MISMATCH")
            m["runtime"][rel] = sha(new)
            touched.append(rel)
        elif rel.startswith("backend/") and rel.endswith(".py"):
            # All reviewed backend module updates receive successor pins.
            m["runtime"][rel] = sha(new)
            touched.append(rel)
    need(bool(touched), "REFERENCE_PIN_UPDATE_NOT_IDENTIFIED")
    updated_manifest = (json.dumps(m, indent=2, sort_keys=True) + "\n").encode()
    updated_cli = pin_replace(old_cli, sha(old_manifest), sha(updated_manifest), "EXPECTED_MANIFEST")
    updated_launcher = pin_replace(old_launcher, sha(old_cli), sha(updated_cli), "CLI_SHA")
    atomic(new_package / "manifest.json", updated_manifest)
    atomic(new_package / "cli.py", updated_cli)
    atomic(new_launcher, updated_launcher)

    dropin = Path.home() / ".config/systemd/user" / (COMP + ".d") / REFERENCE_DROPIN
    loaded = props(COMP, "FragmentPath", "DropInPaths", "ExecStart")
    paths = shlex.split(loaded["DropInPaths"])
    need(str(dropin) in paths and all(str(p) in loaded["ExecStart"] for p in (launcher, package)),
         "REFERENCE_DROPIN_OR_EFFECTIVE_BINDING_MISMATCH")
    old_dropin = read(dropin)
    body = old_dropin.decode()
    need(body.count(str(launcher)) == 1 and body.count(str(package)) == 1,
         "REFERENCE_DROPIN_BINDING_NOT_UNIQUE")
    lines = [l.split("=", 1)[1] for l in body.splitlines() if l.startswith("ExecStart=")]
    need(len(lines) == 2 and lines[0] == "" and shlex.split(lines[1]) == argv,
         "REFERENCE_DROPIN_COMMAND_NOT_IDENTICAL_TO_PROCESS")
    new_dropin = body.replace(str(launcher), str(new_launcher), 1).replace(
        str(package), str(new_package), 1).encode()
    new_command = list(old_command)
    new_command[argv.index(str(launcher))] = str(new_launcher)
    new_command[new_command.index("--package") + 1] = str(new_package)
    new_lines = [l.split("=", 1)[1] for l in new_dropin.decode().splitlines() if l.startswith("ExecStart=")]
    need(shlex.split(new_lines[1]) == new_command, "SUCCESSOR_DROPIN_COMMAND_MISMATCH")
    changes[dropin] = (snapshot(dropin), new_dropin)

    # Check the successor against an independent tree of only pinned Python
    # runtime inputs. No real database or credential is opened in --check.
    staged_repo = backup / "reference-runtime-check"
    staged_repo.mkdir(mode=0o700)
    for rel, digest in m["runtime"].items():
        target = repo / rel
        data = changes[target][1] if target in changes else read(target)
        need(sha(data) == digest, "SUCCESSOR_RUNTIME_PIN_MISMATCH:" + rel)
        atomic(staged_repo / rel, data)
    verify_reference(new_command, staged_repo)
    save(backup / "REFERENCE-SUCCESSOR.json", {
        "original_launcher": str(launcher), "original_package": str(package),
        "successor_launcher": str(new_launcher), "successor_package": str(new_package),
        "dropin": str(dropin), "runtime_pins_changed_or_added": sorted(touched),
        "original_file_hashes": {str(p): d for p,d in original_files.items()},
        "manifest_sha256": sha(updated_manifest), "cli_sha256": sha(updated_cli),
        "launcher_sha256": sha(updated_launcher), "production_execution_enabled": False,
        "staged_runtime_check_passed": True
    })
    print("REFERENCE_SUCCESSOR_STAGED_AND_VERIFIED:", successor, flush=True)
    print("READ_ONLY_REFERENCE_HASH_PINS_UPDATED:", touched, flush=True)

    def original_unchanged():
        need(all(sha(read(p)) == d for p,d in original_files.items()),
             "ORIGINAL_REFERENCE_PACKAGE_CHANGED")

    def verify_new():
        original_unchanged()
        need(sha(read(new_package / "manifest.json")) == sha(updated_manifest)
             and sha(read(new_package / "cli.py")) == sha(updated_cli)
             and sha(read(new_launcher)) == sha(updated_launcher),
             "SUCCESSOR_REFERENCE_PACKAGE_CHANGED")
        verify_reference(new_command, repo)

    def verify_old():
        original_unchanged()
        verify_reference(old_command, repo)

    def verify_loaded(expect_new):
        p = props(COMP, "FragmentPath", "DropInPaths", "ExecStart")
        need(p["FragmentPath"] == loaded["FragmentPath"] and p["DropInPaths"] == loaded["DropInPaths"],
             "REFERENCE_UNIT_DEFINITION_CHANGED")
        expect, absent = (new_launcher, launcher) if expect_new else (launcher, new_launcher)
        need(str(expect) in p["ExecStart"] and str(absent) not in p["ExecStart"],
             "REFERENCE_EFFECTIVE_LAUNCHER_MISMATCH")
        expect, absent = (new_package, package) if expect_new else (package, new_package)
        need(str(expect) in p["ExecStart"] and str(absent) not in p["ExecStart"],
             "REFERENCE_EFFECTIVE_PACKAGE_MISMATCH")

    return verify_new, verify_old, verify_loaded


# EMBEDDED_PAYLOAD
import base64
import shutil

SESSION="2026-12-18"
CAPTURE="e08-independent-feed-cutover.w5ptfwkh"
VALIDATOR="e08-20-20-live-validation.thfmolrj"
CAPTURE_UNIT="hilega-e08-independent-feed-capture-20261218.service"
VALIDATOR_UNIT="hilega-e08-profile-validation-20261218.service"
QUERY="/api/live-shadow/hilega-rsi-two-route/e08/combined-live/status"
FLAG="config/hilega-e08-validation-profile.enabled"
POINTER="config/hilega-e08-combined-live-view.json"

def window():
    at=datetime.now(IST)
    need(at.date().isoformat()==SESSION and at.time()<clock(8,0),"PREMARKET_WINDOW_BEFORE_0800_IST_REQUIRED")

def check_validation(home):
    path=home/VALIDATOR/"STATUS.json";s=json.loads(read(path))
    need(s["session"]==SESSION and s["status"]=="WAITING_FOR_SESSION" and s["validation_only"] is True and
         s["observation_only"] is True and s["broker_execution_enabled"] is False and s["native_owner_mutation"] is False and
         0<=(datetime.now(timezone.utc)-datetime.fromisoformat(s["timestamp"])).total_seconds()<=10,"VALIDATION_SERVICE_NOT_FRESH")
    need(set(s["models"])=={"legacy","combined-40-20","combined-20-20"} and
         s["models"]["combined-20-20"]["e08_configuration"]["activation_points"]==20 and
         all(m["execution_enabled"] is False and m["active_trade"] is None for m in s["models"].values()),
         "VALIDATION_PROFILES_NOT_FLAT")
    return s

def capture_health(home,obs=None):
    c=json.loads(read(home/CAPTURE/"capture/capture-status.json"))
    need(c["session"]==SESSION and c["status"]=="WAITING_FOR_SESSION" and c["capture_only"] is True and
         c["execution_enabled"] is False and c["records"]==0 and c["invalid_frames"]==0 and c["sender"]["connected"] is True and
         0<=(datetime.now(timezone.utc)-datetime.fromisoformat(c["sender"]["received_at"])).total_seconds()<=8,"CAPTURE_NOT_READY")
    if obs is not None:
        need(c["sender"]["pid"]==obs["pid"] and c["sender"]["run_id"]==obs["e08_independent_feed_capture"]["run_id"],"CAPTURE_SENDER_MISMATCH")
    return c

def positions():
    need(get("/api/health",timeout=15).get("execution")=="not_enabled","API_EXECUTION_ENABLED")
    live=get("/api/live-shadow/hilega-directional/status?fast=true")
    need(live["observation_only"] is True and live["execution_enabled"] is False and live["paper_order_enabled"] is False and
         live["active_strategy_id"]==STRATEGY and live["current_session_date"]==SESSION and live["current"]["trade_owner"]=="NONE","NATIVE_NOT_FLAT")
    op=live["operational"]
    need(op["session_date"]=="2026-12-17" and op["cutoff"]["processed"] is True and op["cutoff"]["record"]["payload"]["session_date"]=="2026-12-17" and
         op["directional"]["trade_owner"]=="NONE" and op["option_lifecycle"]["active_count"]==0 and op["option_lifecycle"]["pending_exit_count"]==0,
         "PREVIOUS_SESSION_NOT_FLAT")
    sandbox=get("/api/live-shadow/hilega-upstox-sandbox/dashboard")
    need(sandbox["safety"]["sandbox_only"] is True and sandbox["safety"]["live_execution_enabled"] is False and
         not sandbox.get("active_trade") and not sandbox.get("active_trades") and not sandbox.get("pending_trades"),"SANDBOX_NOT_FLAT")
    shadow=get(API_PATH)
    need(shadow["model"]==MODEL and shadow["enabled"] is True and shadow["execution_enabled"] is False and shadow["collector_error"] is None and
         shadow["status"]=="RUNNING_MATCHED_NATIVE_SHADOW" and
         not any(x.get("baseline_open") or x.get("phase") in ("OPEN","WAITING_REFERENCE") for x in shadow["positions"]),"MATCHED_SHADOW_NOT_FLAT")
    return shadow

def run(apply):
    home=Path.home();need(home.name=="aloknagaonkar46" and os.getuid()!=0,"VM_USER_REQUIRED")
    repo=home/"RB-ITOS-AI";qual=home/"RB-ITOS-AI-e08-qualification-cb276e6";python=repo/".venv/bin/python"
    os.chdir(repo);os.umask(0o077);os.environ.update(XDG_RUNTIME_DIR=f"/run/user/{os.getuid()}",
        DBUS_SESSION_BUS_ADDRESS=f"unix:path=/run/user/{os.getuid()}/bus",PYTHONDONTWRITEBYTECODE="1")
    backup=Path(tempfile.mkdtemp(prefix="e08-trade-audit-cutover.",dir=home));print("REPORT_DIRECTORY:",backup,flush=True)
    lock=os.open(repo/".hilega-closed-rollout.lock",os.O_CREAT|os.O_RDWR|os.O_NOFOLLOW,0o600)
    try:
        st=os.fstat(lock);need(stat.S_ISREG(st.st_mode) and st.st_uid==os.getuid() and stat.S_IMODE(st.st_mode)&0o077==0,"PRIVATE_LOCK_REQUIRED")
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB);window()
        need(git(repo,"rev-parse","HEAD").decode().strip()==BASE and git(qual,"rev-parse","HEAD").decode().strip()==TARGET and
             git(qual,"rev-parse","HEAD^{tree}").decode().strip()==TREE,"RELEASE_BASE_MISMATCH")
        need(not git(qual,"diff","HEAD","--name-only","--","backend","frontend/src","hilega_policy_live").strip(),"QUALIFIED_TREE_DIRTY")
        need(read(repo/MARKER)==b"E08_NATIVE_MATCHED_SHADOW_ONLY_V1\n" and read(repo/FLAG)==b"E08_VALIDATION_PROFILE_V1\n20/20\n","ACTIVE_PROFILE_MARKER_INVALID")
        need(json.loads(read(repo/POINTER))==dict(model="HILEGA_E08_COMBINED_LIVE_VIEW_V1",profile="20/20",session=SESSION,report_directory=str(home/VALIDATOR)),"ACTIVE_PROFILE_POINTER_MISMATCH")
        current_tx=json.loads(read(home/"e08-20-20-shadow-cutover.x04xaqfz/TRANSACTION.json"))
        need(current_tx["phase"]=="HILEGA_LIVE_SHADOW_20_20_ENABLED" and current_tx["broker_execution_enabled"] is False and current_tx["controller_mode"]=="PAUSED" and current_tx["protected_services_unchanged"] is True,"20_20_CUTOVER_NOT_VERIFIED")
        need(service(PUB_UNIT)["ActiveState"]=="inactive","OBSERVER_MANAGEMENT_CHANGED")
        old_tx=json.loads(read(home/"e08-native-cutover.ax_bryuf/TRANSACTION.json"))
        need(old_tx["phase"]=="E08_LIVE_SHADOW_DEPLOYMENT_PASS" and old_tx["broker_execution_enabled"] is False,"MATCHED_DEPLOYMENT_NOT_VERIFIED")
        cap_tx=json.loads(read(home/CAPTURE/"TRANSACTION.json"))
        need(cap_tx["phase"]=="INDEPENDENT_E08_SPOT_CAPTURE_DEPLOYMENT_PASS" and cap_tx["broker_execution_enabled"] is False,"CAPTURE_DEPLOYMENT_NOT_VERIFIED")
        observer_cmd=[str(python),str(repo/"scripts/hilega_policy_observer_service.py")]
        def observer():
            raw=command(observer_cmd+["status"],cwd=repo,timeout=20).decode()
            return json.loads(raw.split("\n",1)[1])
        def healthy(expect=True):
            s=observer()
            need(s["status"]=="RUNNING" and s["execution_enabled"] is False and s["observation_only"] is True and s["stream_connected"] is True and
                 s["e08_native_shadow_attached"] is True and s["e08_native_shadow_error"] is None and
                 s["e08_shadow_attached"] is True and s["e08_shadow_error"] is None and s["e08_independent_feed_error"] is None and
                 s["supervisor"]["child_pid"]==s["pid"] and s["pending_entries"]==0 and
                 0<=(datetime.now(timezone.utc)-datetime.fromisoformat(s["timestamp"])).total_seconds()<=15,"OBSERVER_NOT_HEALTHY")
            if expect:need(s["e08_native_shadow_profile"]=="20/20" and s["e08_advisory_profile"]=="20/20","PROFILE_NOT_RUNNING")
            return s
        prior=healthy();capture_health(home,prior);check_validation(home);need(positions()["active_profile"]=="20/20","PROFILE_NOT_RUNNING")
        view_before=get(QUERY)
        need(view_before["enabled"] is True and view_before["execution_enabled"] is False and view_before["active_profile"]=="20/20","COMBINED_VIEW_NOT_ACTIVE")
        def same_observer():
            obs=healthy()
            need(obs["pid"]==prior["pid"] and obs["supervisor"]==prior["supervisor"] and
                 obs["e08_independent_feed_capture"]["run_id"]==prior["e08_independent_feed_capture"]["run_id"],"OBSERVER_IDENTITY_CHANGED")
            return obs
        all_units={line.split()[0] for line in ctl("list-units","--type=service","--all","--no-legend","--plain","hilega-*.service").splitlines() if line.split() and line.split()[0].endswith(".service")}
        protected={u:service(u) for u in sorted(all_units-{API,COMP})}
        need({SOURCE,NATIVE,CAPTURE_UNIT,VALIDATOR_UNIT,"hilega-worker.service","hilega-upstox-sandbox.service"}<=set(protected),"PROTECTED_SERVICE_INVENTORY_INCOMPLETE")
        need(protected[CAPTURE_UNIT]["ActiveState"]=="active" and protected[VALIDATOR_UNIT]["ActiveState"]=="active","CAPTURE_OR_VALIDATOR_INACTIVE")
        marker_bytes={p:read(repo/p) for p in (MARKER,FLAG,POINTER)}
        def protect():
            need(all(read(repo/p)==v for p,v in marker_bytes.items()),"STRATEGY_MARKER_CHANGED")
            need({u:service(u) for u in protected}==protected,"PROTECTED_SERVICE_CHANGED")
        pyenv=dict(os.environ,PYTHONPATH=str(repo/"backend")+":"+str(repo))
        def controller(label):
            def sample(i,timeout):
                protect()
                r=subprocess.run([str(python),"-B",str(repo/"check-preparation-paused.py")],cwd=repo,env=pyenv,capture_output=True,timeout=timeout)
                e=json.loads(r.stdout);save(backup/f"{label}.{i}.json",e);protect()
                return controller_sample(e,r.returncode,int(protected[SOURCE]["MainPID"])),e
            e=await_controller(sample,lambda i,r,e:print(label,"WAIT",r,e["journal_tail_remaining_records"],flush=True))
            save(backup/(label+".json"),e);print(label,e["status"],flush=True)
        controller("preparation-before")
        need("INSTALL_PAYLOAD" in globals(),"STANDALONE_PAYLOAD_REQUIRED")
        changes={}
        for rel,record in INSTALL_PAYLOAD.items():
            path=repo/rel;old=snapshot(path);new=base64.b64decode(record["bytes"],validate=True)
            need((sha(old[0]) if old else None)==record["before"] and sha(new)==record["after"],"REVIEWED_FILE_MISMATCH:"+rel)
            changes[path]=(old,new)
        # Isolated full regression against the reviewed tree, including new profile and view.
        stage=backup/"tests-stage";stage.mkdir()
        for name,value in TEST_PAYLOAD.items():
            raw=base64.b64decode(value["bytes"],validate=True)
            need(sha(raw)==value["sha256"],"TEST_PAYLOAD_CORRUPT")
            atomic(stage/name,raw)
        runner='''import importlib,importlib.util,sys,unittest
from pathlib import Path
stage,qual=map(Path,sys.argv[1:3])
sys.path[:0]=[str(qual/"backend"),str(qual),str(stage)]
for name in ("market_lab.hilega_e08_spot_trailing_v1","market_lab.hilega_e08_native_exit_candidate_v1","market_lab.hilega_three_minute_v1.hilega_combined_policy_v1","market_lab.hilega_e08_native_observation_v1","market_lab.hilega_e08_native_shadow_ledger_v1","market_lab.hilega_e08_independent_combined_v1","market_lab.hilega_e08_trade_audit_v1","market_lab.hilega_e08_shadow_api_v1"):
 parent,leaf=name.rsplit(".",1)
 spec=importlib.util.spec_from_file_location(name,stage/(leaf+".py"))
 m=importlib.util.module_from_spec(spec);sys.modules[name]=m;spec.loader.exec_module(m);setattr(importlib.import_module(parent),leaf,m)
sys.exit(not unittest.TextTestRunner(verbosity=2).run(unittest.defaultTestLoader.discover(str(stage),pattern="test_*.py")).wasSuccessful())
'''
        atomic(stage/"run_tests.py",runner.encode())
        print("===== QUALIFY TRADE AUDIT AND EXISTING STRATEGY REGRESSION =====",flush=True)
        env=dict(os.environ,E08_TAP_PUBLISHER_TEST_FILE=str(stage/"publisher.py"))
        command([python,"-I","-B",stage/"run_tests.py",stage,qual],cwd=repo,env=env,timeout=90,stream=True)
        # Qualify a private frontend build without installing into the runtime or touching the qualified build.
        front=backup/"frontend-build"
        expected=tree(qual/"frontend/src")
        for name in ("hilegaE08Workspace.tsx","hilegaMilegaShadow.tsx"):
            expected[name]=INSTALL_PAYLOAD["frontend/src/"+name]["before"]
        need(tree(repo/"frontend/src")==expected,"FRONTEND_SOURCE_BASE_CHANGED")
        for name in ("index.html","package.json","package-lock.json","tsconfig.json","vite.config.ts"):
            need(read(repo/"frontend"/name)==read(qual/"frontend"/name),"FRONTEND_CONFIG_CHANGED:"+name)
        shutil.copytree(qual/"frontend",front,ignore=shutil.ignore_patterns("node_modules","dist","*.tsbuildinfo",".env*",".git"))
        need((qual/"frontend/node_modules/typescript/bin/tsc").is_file(),"QUALIFIED_NODE_DEPENDENCIES_MISSING")
        # Copy dependencies into private build; no symlinking writes into qualification tree.
        shutil.copytree(qual/"frontend/node_modules",front/"node_modules",symlinks=True)
        for path,(old,new) in list(changes.items()):
            if path.is_relative_to(repo/"frontend"):atomic(front/path.relative_to(repo/"frontend"),new,old[1] if old else 0o600)
        command(["nice","-n","10","npm","run","build"],cwd=front,timeout=180,stream=True)
        dist=front/"dist";old_dist=tree(repo/"frontend/dist")
        for rel in sorted(tree(dist),key=lambda p:p=="index.html"):
            path=repo/"frontend/dist"/rel;new=read(dist/rel);old=snapshot(path)
            if old is not None and new==old[0]:continue
            need(old is None or rel=="index.html","FRONTEND_HASHED_ASSET_COLLISION:"+rel)
            changes[path]=(old,new)
        check_reference,check_old_reference,verify_reference_loaded=companion_payload(repo,changes,python,backup)
        # All originals stored separately before any maintenance action.
        originals=backup/"original-files";originals.mkdir()
        inventory=[]
        for i,(path,(old,new)) in enumerate(changes.items()):
            prior_file=None
            if old is not None:
                prior_file=originals/f"{i:03d}";atomic(prior_file,old[0],old[1])
            inventory.append(dict(path=str(path),original=str(prior_file) if prior_file else None,
                                  old_mode=old[1] if old else None,old_sha256=sha(old[0]) if old else None,new_sha256=sha(new)))
        save(backup/"FILE_PLAN.json",inventory)
        protect();window();positions();capture_health(home,same_observer());check_validation(home);controller("preparation-immediately-before")
        if not apply:print("E08_TRADE_AUDIT_PREFLIGHT_PASS; NO SERVICES OR LIVE FILES CHANGED",flush=True);return 0
        need(all(snapshot(p)==old for p,(old,_) in changes.items()),"LIVE_FILES_CHANGED_AFTER_STAGE")
        journal=repo/"data/live-observation/hilega-directional-v1/step-audit.jsonl";native=prefix(journal)
        order_paths=[repo/r for r in ("data/live-observation/hilega-upstox-sandbox-v1/live-control.json",
            "data/live-observation/hilega-upstox-sandbox-v1/live-dispatch.jsonl","data/live-observation/hilega-upstox-sandbox-v2/control.json",
            "data/live-observation/hilega-upstox-sandbox-v2/basket-events.jsonl")]
        orders={str(p):prefix(p) for p in order_paths}
        def journals():
            need(prefix(journal,native["bytes"])==native,"NATIVE_PREFIX_CHANGED")
            need({str(p):prefix(p) for p in order_paths}==orders,"SANDBOX_CONTROL_OR_ORDER_JOURNAL_CHANGED")
        def stop():
            for u in (COMP,API):
                if service(u)["ActiveState"]!="inactive":ctl("stop",u)
                need(service(u)["MainPID"]=="0","SERVICE_NOT_STOPPED:"+u)
        def start():
            for u in (API,COMP):
                ctl("start",u);need(service(u)["ActiveState"]=="active","SERVICE_NOT_STARTED:"+u)
        save(backup/"TRANSACTION.json",dict(phase="CUTOVER_STARTING"))
        changed=[]
        try:
            window();protect();journals()
            print("===== STOP ONLY API AND READ-ONLY REFERENCE =====",flush=True);stop();protect()
            for path,(old,new) in changes.items():
                changed.append(path);atomic(path,new,old[1] if old else 0o600)
            check_reference();ctl("daemon-reload");verify_reference_loaded(True);start();protect()
            deadline=time.monotonic()+150
            while time.monotonic()<deadline:
                protect();window()
                try:
                    obs=same_observer()
                    cap=capture_health(home,obs);check_validation(home)
                    matched=positions();need(matched["active_profile"]=="20/20","MATCHED_API_PROFILE_MISMATCH")
                    view=get(QUERY,timeout=10)
                    need(view["enabled"] is True and view["execution_enabled"] is False and view["active_profile"]=="20/20" and
                         view["selected"]["e08_configuration"]["activation_points"]==20,"LIVE_SHADOW_VIEW_NOT_ACTIVE")
                    for suffix, expected_status in (
                        ("/combined-live/trade-audit?trade_id="+SESSION+"-E08C-999999","NO_COMBINED_POSITION"),
                        ("/native-shadow/trade-audit?position_id=__audit_preopen_missing__","NO_MATCHED_POSITION")):
                        proof=get("/api/live-shadow/hilega-rsi-two-route/e08"+suffix,timeout=15)
                        need(proof["status"]==expected_status and proof["observation_only"] is True and proof["execution_enabled"] is False and proof["broker_orders_sent"] is False,"READ_ONLY_AUDIT_ROUTE_NOT_VERIFIED")
                    with urlopen(HTTP+"/",timeout=15) as response:need(response.read()==read(dist/"index.html"),"UI_INDEX_MISMATCH")
                    break
                except (RuntimeError,ValueError,KeyError,TypeError,OSError) as e:
                    print("WAIT_SHADOW_HEALTH:",type(e).__name__,flush=True);time.sleep(3)
            else:raise RuntimeError("SHADOW_STARTUP_HEALTH_TIMEOUT")
            controller("preparation-after");protect();journals();capture_health(home,same_observer());check_validation(home)
            need(positions()["active_profile"]=="20/20" and get(QUERY)["enabled"] is True,"FINAL_PROFILE_NOT_ACTIVE")
            verify_reference_loaded(True)
            result=dict(phase="E08_TRADE_AUDIT_DEPLOYMENT_PASS",matched_and_combined_trade_audit=True,profile="20/20",
                        read_only_audit_routes_verified=True,observer_unchanged=True,native_execution_journal_unchanged=True,broker_execution_enabled=False,
                        controller_mode="PAUSED",capture_receiver_unchanged=True,combined_validator_unchanged=True,
                        protected_services_unchanged=True,existing_native_engine_owner_mutation=False,first_live_trade_audit_verified=False,report_directory=str(backup))
            save(backup/"TRANSACTION.json",result);print(json.dumps(result,indent=2),flush=True);return 0
        except BaseException as e:
            print("CUTOVER_FAILED:",str(e),flush=True)
            try:
                stop()
                for path in reversed(changed):
                    old,new=changes[path];current=snapshot(path)
                    if current==old:continue
                    need(current is not None and current[0]==new,"ROLLBACK_CONFLICT:"+str(path))
                    if old is None:path.unlink()
                    else:atomic(path,old[0],old[1])
                check_old_reference();ctl("daemon-reload");verify_reference_loaded(False);start();protect();journals();capture_health(home,same_observer());check_validation(home)
                save(backup/"TRANSACTION.json",dict(phase="PREVIOUS_BINDINGS_RESTORED",failure=str(e)))
                print("PREVIOUS_BINDINGS_RESTORED",flush=True)
            except BaseException as rb:
                save(backup/"TRANSACTION.json",dict(phase="ROLLBACK_REQUIRES_REVIEW",failure=str(e),rollback_failure=str(rb)))
                print("ROLLBACK_REQUIRES_REVIEW:",str(rb),flush=True)
            return 1
    finally:
        os.close(lock);print("REPORT_DIRECTORY:",backup,flush=True)

if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__);p.add_argument("--apply",action="store_true");args=p.parse_args()
    try:raise SystemExit(run(args.apply))
    except Exception as e:print("PREFLIGHT_BLOCKED:",str(e),flush=True);raise SystemExit(1)
