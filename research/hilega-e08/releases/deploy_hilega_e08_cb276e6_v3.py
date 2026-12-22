#!/usr/bin/env python3
"""Deploy qualified E08 matched-native-entry Live Shadow overlay only.

Usage (as aloknagaonkar46, after 15:40 IST):
    ~/RB-ITOS-AI/.venv/bin/python -I -B -u deploy_hilega_e08_cb276e6_v3.py --apply

Default --check stages/tests only. Never resumes the controller, generates an
order, changes the sandbox or source worker, or restores an audit/database.
V3 waits for the verified source cursor to catch up at each safety gate;
no pending record, stale heartbeat or unverified prefix is accepted.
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
OLD_REFERENCE_DIR = "hilega-lifecycle-sandbox-auto-review.qdgwOKX8"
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


def reuse_frontend(repo, qual, component_before, component_after):
    previous = Path.home() / PRIOR_FRONTEND_STAGE
    source = repo / PRIOR_FRONTEND_SOURCE
    live = tree(repo / "frontend/dist")
    old = tree(source / "dist")
    need(old and old.get("index.html") == live.get("index.html")
         and all(live.get(k) == v for k, v in old.items()),
         "PREVIOUS_FRONTEND_BASELINE_NO_LONGER_LIVE")
    rel = "src/hilegaE08Workspace.tsx"
    need(read(source / rel) == component_before
         and read(previous / rel) == component_after,
         "PREVIOUS_FRONTEND_COMPONENT_CHANGED")
    a, b = frontend_inputs(source), frontend_inputs(previous)
    need(set(a) == set(b) and {n for n in b if a[n] != b[n]} == {rel},
         "PREVIOUS_FRONTEND_SOURCE_DELTA_CHANGED")
    staged = tree(previous / "dist")
    qualified = tree(qual / "frontend/dist")
    need(staged and staged == qualified,
         "PREVIOUS_FRONTEND_DIST_NOT_IDENTICAL_TO_QUALIFIED_BUILD")
    print("REUSED_VERIFIED_FRONTEND_BUILD:", previous, flush=True)
    return previous / "dist", live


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


def run(apply):
    home = Path.home()
    need(home.name == "aloknagaonkar46" and os.getuid() != 0, "EXPECTED_VM_USER_REQUIRED")
    repo = home / "RB-ITOS-AI"
    qual = home / "RB-ITOS-AI-e08-qualification-cb276e6"
    python = repo / ".venv/bin/python"
    os.chdir(repo)
    os.umask(0o077)
    os.environ["XDG_RUNTIME_DIR"] = f"/run/user/{os.getuid()}"
    os.environ["DBUS_SESSION_BUS_ADDRESS"] = "unix:path=" + os.environ["XDG_RUNTIME_DIR"] + "/bus"
    os.environ["PYTHONDONTWRITEBYTECODE"] = "1"
    lockfile = repo / ".hilega-closed-rollout.lock"
    lock = os.open(lockfile, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    try:
        info = os.fstat(lock)
        need(stat.S_ISREG(info.st_mode) and info.st_uid == os.getuid()
             and stat.S_IMODE(info.st_mode) & 0o077 == 0, "PRIVATE_LOCK_REQUIRED")
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        need(datetime.now(IST).time() >= clock(15, 40), "WAIT_UNTIL_AFTER_MARKET_CLOSE")
        need(git(repo, "rev-parse", "HEAD").decode().strip() == BASE, "PRODUCTION_BASE_CHANGED")
        need(git(qual, "rev-parse", "HEAD").decode().strip() == TARGET
             and git(qual, "rev-parse", "HEAD^{tree}").decode().strip() == TREE,
             "QUALIFIED_COMMIT_OR_TREE_CHANGED")
        marker = repo / MARKER
        need(snapshot(marker) is None, "E08_ALREADY_ENABLED")
        tx = json.loads(read(home / HEARTBEAT_PLAN / "TRANSACTION.json"))
        need(tx["phase"] == "HEARTBEAT_DEPLOYMENT_PASS" and tx["release"] == HEARTBEAT
             and tx["protected_services_unchanged"] is True
             and tx["production_execution_enabled"] is False, "HEARTBEAT_DEPLOYMENT_NOT_VERIFIED")

        backup = Path(tempfile.mkdtemp(prefix="e08-native-cutover.", dir=home))
        print("REPORT_DIRECTORY:", backup, flush=True)
        pyenv = dict(os.environ)
        pyenv["PYTHONPATH"] = str(repo / "backend") + ":" + str(repo)
        pyenv.pop("PYTHONOPTIMIZE", None)
        observer_command = [str(python), str(repo / "scripts/hilega_policy_observer_service.py")]

        def observer():
            raw = command(observer_command + ["status"], cwd=repo, timeout=20).decode()
            return json.loads(raw.split("\n", 1)[1])

        def observe_healthy(expect_enabled=False):
            s = observer()
            supervisor = s.get("supervisor")
            need(isinstance(supervisor, dict) and supervisor.get("child_pid") == s.get("pid")
                 and int(s["pid"]) > 0 and s["observation_only"] is True
                 and s["execution_enabled"] is False and s["status"] == "RUNNING",
                 "POLICY_OBSERVER_IDENTITY_OR_STATE")
            need(s.get("e08_shadow_error") is None and not s.get("config_missing"),
                 "POLICY_OBSERVER_ERROR")
            age = (datetime.now(timezone.utc) - datetime.fromisoformat(s["timestamp"])).total_seconds()
            need(0 <= age <= 20, "POLICY_OBSERVER_STATUS_STALE")
            if expect_enabled:
                need(s.get("e08_native_shadow_attached") is True
                     and s.get("e08_native_shadow_error") is None,
                     "E08_NATIVE_OBSERVER_NOT_ATTACHED")
            return s

        def position_safety():
            health = get("/api/health", timeout=15)
            need(health.get("status") == "ok" and health.get("execution") == "not_enabled",
                 "API_EXECUTION_MODE_MISMATCH")
            live = get("/api/live-shadow/hilega-directional/status?fast=true")
            need(live["observation_only"] is True and live["execution_enabled"] is False
                 and live["paper_order_enabled"] is False
                 and live["active_strategy_id"] == STRATEGY, "NATIVE_MODE_CHANGED")
            need(live["current_session_ready"] is True
                 and live["current_session_date"] == datetime.now(IST).date().isoformat()
                 and live["current"]["trade_owner"] == "NONE", "NATIVE_OWNER_NOT_FLAT")
            op = live["operational"]
            need(op["cutoff"]["processed"] is True
                 and op["directional"]["trade_owner"] == "NONE"
                 and op["option_lifecycle"]["active_count"] == 0
                 and op["option_lifecycle"]["pending_exit_count"] == 0,
                 "SESSION_CUTOFF_OR_OPTION_LIFECYCLE_NOT_FLAT")
            sandbox = get("/api/live-shadow/hilega-upstox-sandbox/dashboard")
            need(sandbox["safety"]["sandbox_only"] is True
                 and sandbox["safety"]["live_execution_enabled"] is False
                 and not sandbox.get("active_trade") and not sandbox.get("active_trades")
                 and not sandbox.get("pending_trades"), "SANDBOX_NOT_FLAT")
            return {"native_strategy": live["strategy_version"], "native_owner": "NONE",
                    "session": live["current_session_date"], "cutoff_processed": True,
                    "sandbox_flat": True, "execution_enabled": False}

        safety_day = datetime.now(IST).date()
        source_identity = service(SOURCE)
        need(source_identity["ActiveState"] == "active"
             and int(source_identity["MainPID"]) > 0, "SOURCE_NOT_RUNNING_AT_START")

        def controller(label, protect=None):
            def sample(attempt, timeout):
                now = datetime.now(IST)
                need(now.date() == safety_day and now.time() >= clock(15, 40),
                     "MAINTENANCE_WINDOW_ENDED")
                if protect is not None:
                    protect()
                need(service(SOURCE) == source_identity, "SOURCE_WORKER_IDENTITY_CHANGED")
                result = subprocess.run([str(python), "-B", str(repo / "check-preparation-paused.py")],
                                        cwd=repo, env=pyenv, capture_output=True, timeout=timeout)
                evidence = json.loads(result.stdout)
                save(backup / f"{label}.sample-{attempt:02d}.json", evidence)
                save(backup / (label + ".json"), evidence)
                need(service(SOURCE) == source_identity, "SOURCE_WORKER_IDENTITY_CHANGED")
                if protect is not None:
                    protect()
                disposition = controller_sample(evidence, result.returncode,
                                                int(source_identity["MainPID"]))
                return disposition, evidence

            def on_wait(attempt, disposition, evidence):
                print(label, "WAIT", disposition, "sample", attempt,
                      "tail_records", evidence["journal_tail_remaining_records"],
                      "heartbeat_age_seconds", evidence["bridge_health"]["heartbeat_age_seconds"],
                      flush=True)

            evidence = await_controller(sample, on_wait)
            print(label, evidence["status"], "tail_records", 0, flush=True)
            return evidence

        print("===== PRE-DEPLOYMENT SAFETY =====", flush=True)
        version = position_safety()
        controller("preparation-before")
        need(service(PUB_UNIT)["ActiveState"] == "inactive", "UNEXPECTED_SYSTEMD_OBSERVER_MODE")
        prior_observer = observe_healthy()
        for unit in (API, NATIVE, COMP, SOURCE):
            s = service(unit)
            need(s["ActiveState"] == "active" and int(s["MainPID"]) > 0,
                 "EXPECTED_SERVICE_NOT_RUNNING:" + unit)
        print("NATIVE_AND_SANDBOX_FLAT", flush=True)

        print("===== QUALIFIED SOURCE / TEST INTEGRITY =====", flush=True)
        diff = git(qual, "diff", "--name-status", BASE, TARGET).decode().splitlines()
        entries = dict((line.split("\t")[1], line.split("\t")[0]) for line in diff)
        need(set(entries) == PATHS and set(entries.values()) <= {"M", "A"},
             "UNEXPECTED_QUALIFIED_CHANGE_SET")
        changes = {}
        for name, kind in sorted(entries.items()):
            path = repo / name
            before = snapshot(path)
            # Disallow unrelated staged edits on these specific paths only.
            need(not git(repo, "diff", "--cached", "--name-only", "--", name).strip(),
                 "INDEX_CHANGED:" + name)
            if kind == "M":
                need(before is not None and before[0] == git(qual, "show", BASE + ":" + name),
                     "LIVE_SOURCE_DIVERGED:" + name)
            else:
                need(before is None, "NEW_FILE_ALREADY_EXISTS:" + name)
            new = git(qual, "show", TARGET + ":" + name)
            if name.endswith(".py"):
                compile(new, name, "exec")
            changes[path] = (before, new)

        qenv = dict(pyenv, PYTHONPATH=str(qual / "backend") + ":" + str(qual))
        command([str(python), "-B", "-m", "unittest", "discover",
                 "-s", "research/hilega-e08/tests", "-v"], cwd=qual,
                env=qenv, timeout=120, stream=True)

        print("===== FRONTEND BASELINE AND BUILD =====", flush=True)
        component = repo / "frontend/src/hilegaE08Workspace.tsx"
        dist, old_dist = reuse_frontend(repo, qual, changes[component][0][0],
                                        changes[component][1])
        need(tree(repo / "frontend/dist") == old_dist, "LIVE_FRONTEND_CHANGED_DURING_BUILD")
        for name, digest in sorted(tree(dist).items()):
            path = repo / "frontend/dist" / name
            old = snapshot(path)
            new = read(dist / name)
            if old and sha(old[0]) == digest:
                continue
            need(old is None or name == "index.html", "EXISTING_HASHED_ASSET_COLLISION:"+name)
            changes[path] = (old, new)

        print("===== VERIFY REFERENCE SERVICE PIN SUCCESSOR =====", flush=True)
        check_reference, check_old_reference, verify_reference_loaded = companion_payload(repo, changes, python, backup)
        marker_bytes = changes[repo / (MARKER + ".example")][1]
        need(marker_bytes == (MODEL + "\n").encode(), "MARKER_VALUE_MISMATCH")
        changes[marker] = (None, marker_bytes)
        units = (NATIVE, COMP, API)
        allowed = set(units)
        for unit in units:
            dep = props(unit, "RequiredBy", "BoundBy", "ConsistsOf", "PropagatesStopTo")
            for name in ("RequiredBy", "BoundBy", "ConsistsOf", "PropagatesStopTo"):
                need(set(dep.get(name, "").split()) <= allowed,
                     "UNEXPECTED_STOP_DEPENDENCY:" + unit + ":" + name)

        (backup / "originals").mkdir(mode=0o700)
        (backup / "candidate").mkdir(mode=0o700)
        receipt = {}
        for i, (path, (old, new)) in enumerate(changes.items()):
            name = str(i)
            if old is not None:
                atomic(backup / "originals" / name, old[0])
            atomic(backup / "candidate" / name, new)
            receipt[str(path)] = {
                "slot": name, "before": sha(old[0]) if old else None,
                "mode": old[1] if old else None, "after": sha(new)}
        save(backup / "PLAN.json", {"base": BASE, "qualified_commit": TARGET,
             "tree": TREE, "files": receipt, "services_to_restart": list(units),
             "policy_observer_restart": "existing_manual_supervisor",
             "production_execution_enabled": False})
        print("===== E08 RELEASE_STAGED =====", flush=True)
        if not apply:
            print("PREFLIGHT_AND_STAGE_PASS: no installed files or services changed")
            return 0

        need(datetime.now(IST).time() >= clock(15, 40), "MAINTENANCE_WINDOW_ENDED")
        need(position_safety() == version, "POSITION_OR_STRATEGY_STATE_CHANGED")
        controller("preparation-immediately-before")
        prior_observer = observe_healthy()
        need(service(PUB_UNIT)["ActiveState"] == "inactive", "OBSERVER_MANAGEMENT_CHANGED")
        need(all(snapshot(p) == old for p, (old, _) in changes.items()), "LIVE_INPUT_CHANGED")

        journal = repo / "data/live-observation/hilega-directional-v1/step-audit.jsonl"
        original_journal = prefix(journal)
        need(original_journal is not None, "NATIVE_JOURNAL_MISSING")
        order_paths = [repo / r for r in (
            "data/live-observation/hilega-upstox-sandbox-v1/live-control.json",
            "data/live-observation/hilega-upstox-sandbox-v1/live-dispatch.jsonl",
            "data/live-observation/hilega-upstox-sandbox-v2/control.json",
            "data/live-observation/hilega-upstox-sandbox-v2/basket-events.jsonl",
        )]
        old_orders = {str(p): prefix(p) for p in order_paths}
        names = {line.split()[0] for line in ctl(
            "list-units", "--type=service", "--all", "--no-legend", "--plain",
            "hilega-*.service").splitlines() if line.split() and line.split()[0].endswith(".service")}
        protected = {u: service(u) for u in sorted(names - allowed)}
        need(SOURCE in protected and "hilega-worker.service" in protected
             and "hilega-upstox-sandbox.service" in protected, "PROTECTED_SERVICE_INVENTORY_INCOMPLETE")
        save(backup / "protected-before.json", protected)
        save(backup / "journal-before.json", {"native": original_journal, "sandbox": old_orders})
        originals = {u: service(u) for u in units}

        def protected_ok():
            need({u: service(u) for u in protected} == protected, "PROTECTED_SERVICES_CHANGED")

        def observer_stop():
            command(observer_command + ["stop"], cwd=repo, timeout=30, stream=True)
            need(observer().get("supervisor") is None, "OBSERVER_NOT_STOPPED")

        def stop_services():
            for unit in units:
                if service(unit)["ActiveState"] != "inactive":
                    ctl("stop", unit)
                need(service(unit)["MainPID"] == "0", "SERVICE_NOT_STOPPED:" + unit)

        def start_services():
            for unit in reversed(units):
                ctl("start", unit)
                need(service(unit)["ActiveState"] == "active", "SERVICE_NOT_STARTED:" + unit)
            command(observer_command + ["start"], cwd=repo, timeout=30, stream=True)

        def check_journal():
            need(prefix(journal, original_journal["bytes"]) == original_journal,
                 "NATIVE_JOURNAL_ORIGINAL_PREFIX_CHANGED")
            need({str(p): prefix(p) for p in order_paths} == old_orders,
                 "SANDBOX_CONTROL_OR_ORDER_JOURNAL_CHANGED")

        save(backup / "TRANSACTION.json", {"phase": "E08_CUTOVER_STARTING"})
        changed = []
        try:
            print("===== STOP OBSERVATION / REFERENCE SERVICES ONLY =====", flush=True)
            protected_ok()
            observer_stop()
            stop_services()
            protected_ok()
            check_journal()

            print("===== INSTALL E08 REVIEWED FILES =====", flush=True)
            # Add hashed assets first; replace index and enable marker last.
            ordered = sorted(changes.items(), key=lambda item: (
                item[0] == marker, item[0].name == "index.html", str(item[0])))
            for path, (old, new) in ordered:
                need(snapshot(path) == old, "CUTOVER_INPUT_CHANGED:" + str(path))
                # Record before replacement; a failed fsync may follow replace.
                changed.append(path)
                atomic(path, new, old[1] if old else 0o644)
                need(sha(read(path)) == sha(new), "INSTALLED_FILE_HASH_MISMATCH")
            check_reference()
            ctl("daemon-reload")
            verify_reference_loaded(True)
            protected_ok()
            print("===== START OBSERVATION AND REFERENCE SERVICES =====", flush=True)
            start_services()
            deadline = time.monotonic() + 240
            native_status = None
            publisher = None
            while time.monotonic() < deadline:
                try:
                    protected_ok()
                    need(all(service(u)["ActiveState"] == "active"
                             and int(service(u)["MainPID"]) > 0
                             and service(u)["MainPID"] != originals[u]["MainPID"] for u in units),
                         "OBSERVATION_PROCESS_NOT_REPLACED")
                    publisher = observe_healthy(expect_enabled=True)
                    need(publisher["pid"] != prior_observer["pid"], "OBSERVER_PID_NOT_REPLACED")
                    native_status = get(API_PATH, timeout=15)
                    need(native_status["model"] == MODEL and native_status["enabled"] is True
                         and native_status["observation_only"] is True
                         and native_status["execution_enabled"] is False
                         and native_status["independent_entry_recomputation"] is False
                         and native_status.get("collector_error") is None,
                         "E08_SHADOW_API_CONTRACT_MISMATCH")
                    need(native_status["status"] in
                         {"RUNNING_MATCHED_NATIVE_SHADOW", "NOT_CONFIRMED_RUNNING"},
                         "E08_LEDGER_NOT_READY")
                    need(position_safety() == version, "POST_CUTOVER_POSITION_STATE_CHANGED")
                    with urlopen(HTTP + "/", timeout=15) as r:
                        need(r.read() == read(dist / "index.html"), "UI_INDEX_NOT_DEPLOYED")
                    break
                except (RuntimeError, OSError, ValueError, KeyError) as error:
                    print("POST_CUTOVER_WAIT:", type(error).__name__, flush=True)
                    time.sleep(3)
            else:
                raise RuntimeError("POST_CUTOVER_VERIFICATION_TIMEOUT")

            # After-hours feed may be idle. Attachment and ledger are required;
            # actual fresh spot/entry evidence must be qualified next session.
            check_reference()
            verify_reference_loaded(True)
            protected_ok()
            check_journal()
            controller("preparation-after", protect=protected_ok)
            # A retry may have taken several minutes; refresh live evidence
            # rather than relying on the earlier startup sample.
            publisher = observe_healthy(expect_enabled=True)
            need(publisher["pid"] != prior_observer["pid"], "OBSERVER_PID_NOT_REPLACED")
            native_status = get(API_PATH, timeout=15)
            need(native_status["model"] == MODEL and native_status["enabled"] is True
                 and native_status["observation_only"] is True
                 and native_status["execution_enabled"] is False
                 and native_status["independent_entry_recomputation"] is False
                 and native_status.get("collector_error") is None
                 and native_status["status"] in
                 {"RUNNING_MATCHED_NATIVE_SHADOW", "NOT_CONFIRMED_RUNNING"},
                 "E08_SHADOW_API_CONTRACT_MISMATCH_AFTER_CATCHUP")
            need(position_safety() == version, "POST_CATCHUP_POSITION_STATE_CHANGED")
            with urlopen(HTTP + "/", timeout=15) as r:
                need(r.read() == read(dist / "index.html"), "UI_INDEX_NOT_DEPLOYED_AFTER_CATCHUP")
            check_journal()
            protected_ok()
            for path, (_, new) in changes.items():
                need(sha(read(path)) == sha(new), "FINAL_FILE_CHANGED")
            result = {"phase": "E08_LIVE_SHADOW_DEPLOYMENT_PASS",
                      "qualified_commit": TARGET, "e08_enabled": True,
                      "api_status": native_status["status"], "stream_connected": publisher["stream_connected"],
                      "publisher_attached": True, "native_owner_mutation": False,
                      "broker_execution_enabled": False, "controller_mode": "PAUSED",
                      "production_source_worker_unchanged": True, "protected_services_unchanged": True,
                      "verified_source_cursor_tail_remaining_records": 0,
                      "original_reference_package_preserved": True,
                      "reference_successor": json.loads(read(backup / "REFERENCE-SUCCESSOR.json"))["successor_launcher"],
                      "original_native_journal_prefix_preserved": True,
                      "sandbox_control_and_order_journals_unchanged": True,
                      "first_fresh_live_capture_verified": False,
                      "report_directory": str(backup)}
            save(backup / "TRANSACTION.json", result)
            print(json.dumps(result, indent=2), flush=True)
            return 0
        except BaseException as error:
            print("E08_CUTOVER_FAILED:", str(error), flush=True)
            try:
                observer_stop()
                stop_services()
                # Never restore or delete any audit/ledger/database/offset.
                for path in reversed(changed):
                    old, new = changes[path]
                    current = snapshot(path)
                    if current == old:
                        continue
                    need(current is not None and sha(current[0]) == sha(new),
                         "ROLLBACK_TARGET_CHANGED:" + str(path))
                    if old is None:
                        path.unlink()
                    else:
                        atomic(path, old[0], old[1])
                need(snapshot(marker) is None, "E08_MARKER_REMAINS")
                check_old_reference()
                ctl("daemon-reload")
                verify_reference_loaded(False)
                start_services()
                protected_ok()
                save(backup / "TRANSACTION.json", {"phase": "E08_PREVIOUS_BINDINGS_RESTORED",
                     "failure": str(error), "service_start_requested": True})
                print("E08_PREVIOUS_BINDINGS_RESTORED", flush=True)
            except BaseException as rollback:
                save(backup / "TRANSACTION.json", {"phase": "E08_ROLLBACK_REQUIRES_REVIEW",
                     "failure": str(error), "rollback_failure": str(rollback)})
                print("E08_ROLLBACK_REQUIRES_REVIEW:", str(rollback), flush=True)
            return 1
        finally:
            print("REPORT_DIRECTORY:", backup, flush=True)
    finally:
        os.close(lock)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--check", action="store_true", help="Stage/check only (default)")
    modes.add_argument("--apply", action="store_true", help="Execute qualified observation-only cutover")
    args = parser.parse_args()
    try:
        return run(args.apply)
    except (RuntimeError, OSError, KeyError, ValueError, subprocess.SubprocessError) as error:
        print("E08_PREFLIGHT_BLOCKED:", str(error), flush=True)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
