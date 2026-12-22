#!/usr/bin/env python3
"""Source-only HILEGA heartbeat cutover for the reviewed VM plan ef670ce4.

Run as aloknagaonkar46 with the RB-ITOS-AI virtualenv. Default: preflight
only. --apply explicitly authorizes the cutover. Never activates E08,
resumes the controller, changes broker configuration or restores databases.
On failure after cutover begins, attempts to restore the original bindings
and restart ONLY the previous source worker, if safety checks permit.
"""
import argparse
import fcntl
import hashlib
import json
import os
import shutil
import sqlite3
import stat
import subprocess
import tempfile
import time
from contextlib import closing
from datetime import datetime, time as clock
from pathlib import Path
from zoneinfo import ZoneInfo

BASE = "56438e223590eb4a468b9c290a0af62d8978194a"
EXPECTED_PLAN = "ef670ce4e5baf5471c5349f564602b4b9915610549d2e92c148134e67087128c"
OLD_SHA = "1c70eb2440c3872c8d14397bf9e911fe444c3ddc9221f15db896fa176f885d14"
NEW_SHA = "4d8bb0d8d38191e85d511177b1b69502179742def0c57c3969f722f19f664947"
OLD_CFG_SHA = "0b8ab42f8b3053f9d8acb4f2b65314e6d289aa67320486a62e0af9fcc6658a4d"
NEW_CFG_SHA = "219895907bb59dd44ac731cde7a85a8c787fd4f12c8f60669e198bf36e920c27"
SOURCE = "hilega-production-source-worker.service"
RECOVERY = "hilega-closed-pause-recovery.service"
IST = ZoneInfo("Asia/Kolkata")
TABLES = (
    "intents", "sim_orders", "sim_fills", "sim_allocation_reservations",
    "preparation_plans", "preparation_shadow_holds", "preparation_outbox",
)
CHANGES = {
    "backend/market_lab/hilega_production_simulator_bridge_v1.py",
    "backend/market_lab/hilega_verified_disk_prefix_v1.py",
    "scripts/hilega_production_simulator_bridge.py",
}
PLAN_REL = "e08-heartbeat-release-review.6lCpyOjv/deployment-prep.KX6GkhPA"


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


def run(apply):
    home = Path.home()
    repo = home / "RB-ITOS-AI"
    python = repo / ".venv/bin/python"
    plan = home / PLAN_REL
    marker = repo / "config/hilega-e08-native-shadow.enabled"
    need(os.getuid() != 0, "DO_NOT_RUN_AS_ROOT")
    need(home.name == "aloknagaonkar46", "EXPECTED_VM_APPLICATION_USER_REQUIRED")
    os.chdir(repo)
    os.umask(0o077)
    os.environ["XDG_RUNTIME_DIR"] = f"/run/user/{os.getuid()}"
    os.environ["DBUS_SESSION_BUS_ADDRESS"] = (
        "unix:path=" + os.environ["XDG_RUNTIME_DIR"] + "/bus"
    )

    def safety_report(path, label, require_fresh):
        env = dict(os.environ)
        env.pop("PYTHONOPTIMIZE", None)
        env["PYTHONPATH"] = str(repo / "backend") + ":" + str(repo)
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        result = subprocess.run(
            [str(python), "-B", str(path)], cwd=repo, env=env,
            capture_output=True, text=True, timeout=120,
        )
        s = json.loads(result.stdout)
        save(plan, label + ".json", s)

        need(s["process_identities_match"] is True, "PROCESS_IDENTITY_FAILED")
        need(s["controller_mode"] == "PAUSED", "CONTROLLER_NOT_PAUSED")
        need(s["execution_route"] == "PREPARATION_ONLY", "ROUTE_CHANGED")
        need(not any(s["activity_counts"].values()), "ACTIVITY_PRESENT")
        need(s["local_cash_reservation_count"] == 0, "RESERVATION_PRESENT")
        need(s["journal_prefix_matches"] is True, "JOURNAL_PREFIX_MISMATCH")
        need(s["journal_tail_remaining_records"] == 0, "JOURNAL_NOT_AT_TAIL")
        h = s["bridge_health"]
        need(h["production_execution_enabled"] is False, "EXECUTION_ENABLED")

        good = {"PAUSED_SAFE_SOURCE_FRESH", "PAUSED_SAFE_WAITING_FOR_FRESH_SOURCE"}
        if require_fresh:
            need(result.returncode == 0 and s["status"] in good,
                 "FRESH_SAFETY_CHECK_FAILED")
        else:
            need(s["status"] in good | {"WORKER_HEALTH_REQUIRES_REVIEW"},
                 "BASELINE_UNSAFE")
            if s["status"] == "WORKER_HEALTH_REQUIRES_REVIEW":
                need(h["status"] == "HEARTBEAT_STALE",
                     "UNEXPECTED_EXISTING_HEALTH_PROBLEM")
        print(label, s["status"], flush=True)
        return s

    print("===== DEPLOYMENT SAFETY GATES =====", flush=True)
    need(datetime.now(IST).time() >= clock(15, 40), "WAIT_UNTIL_AFTER_MARKET_CLOSE")
    need(cmd("git", "rev-parse", "HEAD") == BASE, "PRODUCTION_BRANCH_CHANGED")
    need(not marker.exists() and not marker.is_symlink(), "E08_ALREADY_ENABLED")

    lock = os.open(repo / ".hilega-closed-rollout.lock",
                   os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    try:
        info = os.fstat(lock)
        need(stat.S_ISREG(info.st_mode) and info.st_uid == os.getuid()
             and stat.S_IMODE(info.st_mode) & 0o077 == 0,
             "PRIVATE_MAINTENANCE_LOCK_REQUIRED")
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        need(not (plan / "TRANSACTION.json").exists(), "DEPLOYMENT_ALREADY_ATTEMPTED")
        raw = regular(plan / "PLAN.json")
        need(sha(raw) == EXPECTED_PLAN, "DEPLOYMENT_PLAN_CHANGED")
        p = json.loads(raw)
        need(p["candidate_manifest"] == NEW_SHA
             and p["new_recovery_config_sha256"] == NEW_CFG_SHA
             and p["production_execution_enabled"] is False,
             "PLAN_BINDINGS_CHANGED")
        native = json.loads(regular(plan / "RECOVERY-RESULT.json"))
        need(native["status"] == "LIVE_ADAPTER_SYNTHETIC_REHEARSAL_PASS"
             and native["live_database_mutated"] is False,
             "RECOVERY_REHEARSAL_NOT_PASSED")
        need({r["scenario"] for r in native["scenarios"]} == {"paused-empty", "armed-empty"}
             and all(r["native_pause_verified"] is True
                     and r["disposable_database_only"] is True
                     for r in native["scenarios"]), "RECOVERY_SCENARIO_NOT_PASSED")

        release_store = repo / "data/runtime/hilega-closed-releases"
        recovery_store = repo / "data/runtime/hilega-closed-pause-recovery"
        old_bundle = release_store / OLD_SHA
        destination = release_store / NEW_SHA
        candidate = plan.parent / NEW_SHA
        old_recovery = recovery_store / OLD_CFG_SHA
        new_recovery = recovery_store / NEW_CFG_SHA
        need(Path(p["release_destination"]) == destination
             and Path(p["recovery_destination"]) == new_recovery,
             "PLAN_DESTINATION_MISMATCH")
        for path in (destination, new_recovery):
            need(not path.exists() and not path.is_symlink()
                 and not any(a.is_symlink() for a in path.parents),
                 "NEW_RELEASE_DESTINATION_ALREADY_EXISTS_OR_SYMLINK")

        old_manifest = verify_bundle(old_bundle, OLD_SHA)
        new_manifest = verify_bundle(candidate, NEW_SHA)
        a, b = old_manifest["files"], new_manifest["files"]
        need(len(a) == 102 and len(b) == 103 and set(a) <= set(b)
             and {n for n in b if a.get(n) != b[n]} == CHANGES,
             "UNEXPECTED_RELEASE_DELTA")
        need({k: v for k, v in old_manifest.items() if k != "files"} ==
             {k: v for k, v in new_manifest.items() if k != "files"},
             "RELEASE_METADATA_CHANGED")

        targets = {
            "worker.py": repo / "scripts/hilega_production_simulator_bridge.py",
            "check-preparation-paused.py": repo / "check-preparation-paused.py",
            RECOVERY: home / ".config/systemd/user" / RECOVERY,
        }
        expected_names = set(targets) | {"CONFIG.json", "live_recovery.py"}
        need(set(p["payload_hashes"]) == set(p["original_hashes"]) == expected_names,
             "PLAN_FILE_SET_CHANGED")
        for name, digest in p["payload_hashes"].items():
            need(sha(regular(plan / "payload" / name)) == digest, "PAYLOAD_CHANGED")
        for name, digest in p["original_hashes"].items():
            need(sha(regular(plan / "originals" / name)) == digest,
                 "ROLLBACK_FILE_CHANGED")
        for name, target in targets.items():
            need(sha(regular(target)) == p["original_hashes"][name],
                 "INSTALLED_FILE_CHANGED: " + name)
        for name in ("CONFIG.json", "live_recovery.py"):
            need(sha(regular(old_recovery / name)) == p["original_hashes"][name],
                 "OLD_RECOVERY_CHANGED")

        config = json.loads(regular(plan / "originals/CONFIG.json"))
        new_config = json.loads(regular(plan / "payload/CONFIG.json"))
        database = Path(config["application_db"])
        need(database == repo / "data/research/hilega-production-workspace/sim.sqlite",
             "UNEXPECTED_APPLICATION_DATABASE")
        need(config["production_execution_enabled"] is False
             and config["bundle"] == str(old_bundle)
             and config["release_manifest_sha256"] == OLD_SHA
             and config["worker"] == str(targets["worker.py"])
             and config["worker_sha256"] == p["original_hashes"]["worker.py"],
             "OLD_RECOVERY_CONFIG_MISMATCH")
        need(new_config == dict(config, bundle=str(destination),
             release_manifest_sha256=NEW_SHA, worker_sha256=p["payload_hashes"]["worker.py"])
             and p["payload_hashes"]["CONFIG.json"] == NEW_CFG_SHA
             and p["payload_hashes"]["live_recovery.py"] ==
                 p["original_hashes"]["live_recovery.py"],
             "NEW_RECOVERY_CONFIG_MISMATCH")

        old_state = state(SOURCE)
        old_pid = int(old_state["MainPID"])
        need(old_state["ActiveState"] == "active" and old_pid > 0, "SOURCE_NOT_RUNNING")
        deps = properties(SOURCE, "Requires", "RequiredBy", "BoundBy",
                           "ConsistsOf", "PartOf", "PropagatesStopTo")
        need(RECOVERY in deps["Requires"].split(), "RECOVERY_DEPENDENCY_CHANGED")
        for name in ("RequiredBy", "BoundBy", "ConsistsOf", "PartOf", "PropagatesStopTo"):
            need(not deps.get(name), "UNEXPECTED_SERVICE_DEPENDENCY_" + name)
        rec = properties(RECOVERY, "ActiveState", "SubState", "ExecStart",
                          "FragmentPath", "DropInPaths")
        need(rec["ActiveState"] == "active" and rec["SubState"] == "exited",
             "RECOVERY_NOT_ACTIVE_EXITED")
        need(OLD_CFG_SHA in rec["ExecStart"]
             and rec["FragmentPath"] == str(targets[RECOVERY])
             and not rec["DropInPaths"], "RECOVERY_BINDING_CHANGED")

        units = systemctl("list-units", "--type=service", "--all", "--no-legend",
                          "--plain", "hilega-*.service").splitlines()
        names = {line.split()[0] for line in units
                 if line.split() and line.split()[0].endswith(".service")}
        protected = {u: state(u) for u in sorted(names - {SOURCE})}
        need(RECOVERY in protected and "hilega-api.service" in protected
             and "hilega-worker.service" in protected, "PROTECTED_INVENTORY_INCOMPLETE")
        save(plan, "protected-before.json", protected)

        def verify_protected():
            need({u: state(u) for u in protected} == protected,
                 "PROTECTED_SERVICE_STATE_CHANGED")

        safety_report(plan / "payload/check-preparation-paused.py", "pre-deployment", False)
        baseline = database_safety(database)
        need(baseline["pid"] == old_pid and baseline["phase"] == "RUNNING"
             and baseline["session_date"] == datetime.now(IST).date().isoformat(),
             "SOURCE_IDENTITY_MISMATCH")
        verify_protected()
        print("===== SAFETY GATES PASSED =====", flush=True)
        if not apply:
            print("PREFLIGHT_PASS: No release installation or service restart performed.")
            print("Use --apply to execute the reviewed cutover.")
            return 0

        print("===== INSTALL SEPARATE IMMUTABLE RELEASE =====", flush=True)
        shutil.copytree(candidate, destination)
        verify_bundle(destination, NEW_SHA)
        new_recovery.mkdir(mode=0o700)
        for name in ("CONFIG.json", "live_recovery.py"):
            atomic(new_recovery / name, regular(plan / "payload" / name), 0o400)
        new_recovery.chmod(0o500)
        for path in destination.rglob("*"):
            if path.is_file():
                path.chmod(0o400)
        for path in sorted(destination.rglob("*"), key=lambda x: len(x.parts), reverse=True):
            if path.is_dir():
                path.chmod(0o500)
        destination.chmod(0o500)

        modes = {name: stat.S_IMODE(target.stat().st_mode)
                 for name, target in targets.items()}
        save(plan, "TRANSACTION.json", {
            "phase": "CUTOVER_STARTING", "old_pid": old_pid,
            "original_modes": modes, "old_release": OLD_SHA, "new_release": NEW_SHA,
        })

        try:
            print("===== STOP SOURCE WORKER ONLY =====", flush=True)
            database_safety(database)
            verify_protected()
            need(state(SOURCE) == old_state, "SOURCE_STATE_CHANGED_BEFORE_STOP")
            systemctl("stop", SOURCE)
            need(state(SOURCE)["MainPID"] == "0", "SOURCE_STOP_NOT_CONFIRMED")
            database_safety(database)
            verify_protected()

            print("===== INSTALL VERIFIED BINDINGS =====", flush=True)
            for name, target in targets.items():
                need(sha(regular(target)) == p["original_hashes"][name],
                     "INSTALLED_FILE_CHANGED_DURING_CUTOVER")
                atomic(target, regular(plan / "payload" / name), modes[name])
            systemctl("daemon-reload")
            loaded = properties(RECOVERY, "ActiveState", "ExecStart")
            need(loaded["ActiveState"] == "active", "RECOVERY_SERVICE_STATE_CHANGED")
            need(NEW_CFG_SHA in loaded["ExecStart"] and OLD_CFG_SHA not in loaded["ExecStart"],
                 "RECOVERY_REBIND_FAILED")
            verify_protected()
            database_safety(database)

            print("===== START OPTIMIZED SOURCE WORKER =====", flush=True)
            systemctl("start", SOURCE)
            new_pid = int(state(SOURCE)["MainPID"])
            need(new_pid > 0 and new_pid != old_pid, "NEW_SOURCE_PID_NOT_VERIFIED")
            print("NEW_SOURCE_PID:", new_pid, flush=True)

            print("===== VERIFY SIX LIVE HEARTBEAT INTERVALS =====", flush=True)
            heartbeat = wait_heartbeat(database, new_pid)
            save(plan, "heartbeat-after.json", heartbeat)
            print(json.dumps(heartbeat, indent=2), flush=True)
            print("===== FINAL PAUSED CONTROLLER CHECK =====", flush=True)
            final = safety_report(targets["check-preparation-paused.py"],
                                  "post-deployment", True)
            need(final["bridge_health"]["pid"] == new_pid, "FINAL_SOURCE_IDENTITY_MISMATCH")
            verify_protected()
            verify_bundle(destination, NEW_SHA)
            verify_bundle(old_bundle, OLD_SHA)
            need(database_safety(database)["pid"] == new_pid, "FINAL_LEASE_CHANGED")
            for name, target in targets.items():
                need(sha(regular(target)) == p["payload_hashes"][name],
                     "FINAL_BINDING_VERIFICATION_FAILED")
            need(not marker.exists() and not marker.is_symlink(), "E08_ACTIVATION_CHANGED")

            result = {
                "phase": "HEARTBEAT_DEPLOYMENT_PASS", "release": NEW_SHA,
                "previous_release": OLD_SHA, "source_pid": new_pid,
                "heartbeat": heartbeat, "protected_services_unchanged": True,
                "controller_mode": "PAUSED", "execution_route": "PREPARATION_ONLY",
                "production_execution_enabled": False, "e08_enabled": False,
            }
            save(plan, "TRANSACTION.json", result)
            print(json.dumps(result, indent=2), flush=True)
            return 0

        except BaseException as error:
            print("DEPLOYMENT_FAILED:", str(error), flush=True)
            print("===== ATTEMPT VERIFIED ROLLBACK =====", flush=True)
            try:
                systemctl("stop", SOURCE)
                need(state(SOURCE)["MainPID"] == "0", "ROLLBACK_SOURCE_STOP_NOT_CONFIRMED")
                database_safety(database)
                for name, target in targets.items():
                    current = sha(regular(target))
                    need(current in {p["original_hashes"][name], p["payload_hashes"][name]},
                         "ROLLBACK_TARGET_UNEXPECTEDLY_CHANGED")
                    atomic(target, regular(plan / "originals" / name), modes[name])
                systemctl("daemon-reload")
                need(OLD_CFG_SHA in properties(RECOVERY, "ExecStart")["ExecStart"],
                     "OLD_RECOVERY_NOT_RESTORED")
                verify_protected()
                database_safety(database)
                systemctl("start", SOURCE)
                save(plan, "TRANSACTION.json", {
                    "phase": "PREVIOUS_BINDINGS_RESTORED", "previous_release": OLD_SHA,
                    "source_start_requested": True, "deployment_failure": str(error),
                    "production_execution_enabled": False,
                })
                print("PREVIOUS_BINDINGS_RESTORED", flush=True)
                print("ORIGINAL_HEARTBEAT_ISSUE_MAY_REMAIN", flush=True)
            except BaseException as rollback_error:
                save(plan, "TRANSACTION.json", {
                    "phase": "ROLLBACK_REQUIRES_REVIEW", "deployment_failure": str(error),
                    "rollback_failure": str(rollback_error),
                })
                print("ROLLBACK_REQUIRES_REVIEW:", str(rollback_error), flush=True)
            return 1
        finally:
            print("REPORT_DIRECTORY:", plan, flush=True)
    finally:
        os.close(lock)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true", help="Preflight only (default)")
    mode.add_argument("--apply", action="store_true", help="Perform source-only cutover")
    args = parser.parse_args()
    try:
        return run(args.apply)
    except (RuntimeError, OSError, KeyError, ValueError, subprocess.SubprocessError) as error:
        print("PREFLIGHT_OR_STAGING_BLOCKED:", str(error), flush=True)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
