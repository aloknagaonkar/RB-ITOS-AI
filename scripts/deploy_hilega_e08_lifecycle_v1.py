#!/usr/bin/env python3
"""Deploy observation-only lifecycle V1 while preserving today's running report.
No clock gate. Requires explicit --apply, qualification, shadow-only controller,
active capture/validator, exact pins and targeted backup/rollback.
"""
import argparse
import hashlib
import inspect
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
from datetime import datetime
from pathlib import Path
from urllib.request import urlopen
from zoneinfo import ZoneInfo

IST = ZoneInfo("Asia/Kolkata")
OBS = "hilega-policy-observer.service"
MANAGER = "hilega-e08-lifecycle-v1.service"
CAP_PREFIX = "hilega-e08-independent-feed-capture-"
VAL_PREFIX = "hilega-e08-primary-live-shadow-"
API = "/api/live-shadow/hilega-rsi-two-route/e08/combined-live/status"
BASE_PUBLISHER = "16f8f8a5e12e7e3c815adf9b471f86a15867307ee6d6a320674df8b7579167a6"
PINS = {
    "hilega_policy_live/publisher.py": "39d4dfbdafc80a2b5cd483c1cdd1eee4d53cfe37f559a32ba754421c9270931e",
    "hilega_policy_live/reconnect_policy_v1.py": "b95edd3af2ff20710cc357834446842947618455009035998ec9bdc7e96b5a36",
    "scripts/hilega_e08_lifecycle_v1.py": "286271b942da2227fb629d51a15ecc41f680554a2fa49e403db69f994b966593",
    "scripts/nifty_oi_worker_guard_v1.py": "d94d86eacc7da388eeeb6afc3ea67ec1834e0e4ee977cb1b1317a79dc4394bca",
    "deploy/systemd/user/hilega-e08-lifecycle-v1.service": "d854060bed0b8eb73fbd54ac66fd5486c6d1e30106ac1a1217251676afd3a620",
    "tests/test_hilega_e08_lifecycle_v1.py": "c769fc9007ce950018fd7a9358622b20a97c30bac775e8b9d590f5e70ff0ba81",
    "research/hilega-e08/live_profile_validation.py": "3dfc7558e8bdc276d641acdfb3811feee7dc4d29cef8b41d3a85dcad2a1dfa72",
}
RUNTIME = tuple(PINS)[:4]
PROTECTED = ("hilega-api.service", "hilega-worker.service",
             "hilega-production-source-worker.service", "hilega-upstox-sandbox.service",
             "hilega-e08-validation-monitor.service", "hilega-vwap-collector.service",
             "nifty-three-strike-oi-worker.service")


def need(ok, reason):
    if not ok:
        raise RuntimeError(reason)


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def read_bytes(path):
    need(not any(p.is_symlink() for p in (path, *path.parents)) and path.is_file(),
         "UNSAFE_OR_MISSING_FILE:" + path.name)
    return path.read_bytes()


def read(path):
    return json.loads(read_bytes(path))


def atomic(path, raw, mode=0o600):
    need(not any(p.is_symlink() for p in (path, *path.parents)),
         "UNSAFE_TARGET:" + path.name)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
            temporary = Path(f.name)
            os.fchmod(f.fileno(), mode)
            f.write(raw)
            f.flush()
            os.fsync(f.fileno())
        os.replace(temporary, path)
    finally:
        if temporary is not None and temporary.exists():
            temporary.unlink()


def ctl(*args, timeout=45):
    return subprocess.check_output(["systemctl", "--user", *args], text=True, timeout=timeout).strip()


def pid(unit):
    return int(ctl("show", unit, "-p", "MainPID", "--value") or "0")


def active(unit):
    return subprocess.run(["systemctl", "--user", "is-active", "--quiet", unit]).returncode == 0


def api(path):
    with urlopen("http://127.0.0.1:8123" + path, timeout=15) as r:
        return json.load(r)


def age(value):
    return (datetime.now(IST) - datetime.fromisoformat(value)).total_seconds()


def wait_for(fn, limit, message):
    deadline = time.monotonic() + limit
    while time.monotonic() < deadline:
        try:
            value = fn()
            if value:
                return value
        except (OSError, ValueError, KeyError, TypeError):
            pass
        time.sleep(2)
    raise RuntimeError(message)


def observation_safety(repo):
    h = api("/api/health")
    need(h["status"] == "ok" and h["execution"] == "not_enabled", "API_EXECUTION_ENABLED")
    native = api("/api/live-shadow/hilega-directional/status?fast=true")
    need(native["observation_only"] is True and native["execution_enabled"] is False
         and native["paper_order_enabled"] is False, "NATIVE_EXECUTION_ENABLED")
    dbpath = repo / "data/research/hilega-production-workspace/sim.sqlite"
    with sqlite3.connect(dbpath.as_uri() + "?mode=ro", uri=True, timeout=5) as db:
        db.execute("PRAGMA query_only=ON")
        c = json.loads(db.execute("SELECT data FROM control WHERE id=1").fetchone()[0])
        r = json.loads(db.execute("SELECT data FROM preparation_route WHERE id=1").fetchone()[0])
        need(c["mode"] == "PAUSED" and c["simulation_only"] is True
             and c["production_execution_enabled"] is False and r["route"] == "PREPARATION_ONLY",
             "PRODUCTION_CONTROLLER_NOT_PAUSED")
    seen = False
    for name in ("hilega-upstox-sandbox-v1/live-control.json",
                 "hilega-upstox-sandbox-v2/control.json"):
        p = repo / "data/live-observation" / name
        if p.exists():
            s = read(p)
            need(s.get("sandbox_only") is True and s.get("live_execution_enabled") is False,
                 "SANDBOX_MODE_NOT_CONFIRMED")
            seen = True
    need(seen, "SANDBOX_CONTROL_MISSING")
    print("SHADOW_SANDBOX_AND_PAUSED_CONTROLLER_PASS", flush=True)
    return native["current"]["trade_owner"]


def sdk_check():
    # Actual installed SDK, no authorize request or transport connection.
    import upstox_client
    from upstox_client.feeder.market_data_feeder_v3 import MarketDataFeederV3
    import importlib.metadata
    source = inspect.getsource(MarketDataFeederV3.connect)
    need("WebSocketApp" in source and "self.ws" in source and "Thread" in source,
         "SDK_FEEDER_INTERFACE_REQUIRES_REVIEW")
    streamer = upstox_client.MarketDataStreamerV3(
        upstox_client.ApiClient(upstox_client.Configuration()), [], "full")
    streamer.on("message", lambda data: None)
    streamer.on("open", lambda: None)
    streamer.on("close", lambda *a: None)
    streamer.on("error", lambda *a: None)
    streamer.auto_reconnect(False)
    need(streamer.enable_auto_reconnect is False, "SDK_RECONNECT_DISABLE_FAILED")
    # Verify the actual Streamer.disconnect delegates to a feeder without network.
    class MockFeeder:
        closed = False
        def disconnect(self):
            self.closed = True
    feeder = MockFeeder()
    streamer.feeder = feeder
    streamer.disconnect()
    need(feeder.closed, "SDK_DISCONNECT_DELEGATION_FAILED")
    print("INSTALLED_SDK_INTERFACE_PASS", importlib.metadata.version("upstox-python-sdk"), flush=True)


def ledger_hash(report, seq):
    path = report / "combined-20-20/e08-independent-review.sqlite3"
    need(path.is_file() and not path.is_symlink(), "REVIEW_LEDGER_MISSING")
    with sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=5) as db:
        db.execute("PRAGMA query_only=ON")
        row = db.execute("SELECT hash FROM review_events WHERE seq=?", (seq,)).fetchone()
        need(row is not None, "REVIEW_LEDGER_SEQUENCE_MISSING")
        return row[0]


def main():
    p = argparse.ArgumentParser(description=__doc__)
    a = p.add_mutually_exclusive_group(required=True)
    a.add_argument("--qualify", action="store_true")
    a.add_argument("--apply", action="store_true")
    args = p.parse_args()
    os.umask(0o077)
    repo, home = Path.cwd().resolve(), Path.home()
    stage = Path(__file__).resolve().parents[1]
    need(repo == home / "RB-ITOS-AI" and os.getuid() != 0 and stage != repo,
         "REQUIRE_ISOLATED_STAGE_AND_APPLICATION_USER")
    os.environ.update(XDG_RUNTIME_DIR=f"/run/user/{os.getuid()}",
                      DBUS_SESSION_BUS_ADDRESS=f"unix:path=/run/user/{os.getuid()}/bus")
    for path, digest in PINS.items():
        need(sha(read_bytes(stage / path)) == digest, "STAGE_PIN_MISMATCH:" + path)
    print("PINNED_RELEASE_FILES_PASS", flush=True)
    need(sha(read_bytes(repo / RUNTIME[0])) == BASE_PUBLISHER, "LIVE_PUBLISHER_BASELINE_MISMATCH")
    for rel in RUNTIME[1:]:
        target = repo / rel
        need(not target.exists() and not target.is_symlink(), "NEW_TARGET_ALREADY_EXISTS:" + rel)
        need(target.parent.is_dir() and not target.parent.is_symlink(), "TARGET_PARENT_INVALID:" + rel)
    unit = home / ".config/systemd/user" / MANAGER
    need(unit.parent.is_dir() and not unit.exists() and not unit.is_symlink()
         and not active(MANAGER), "MANAGER_ALREADY_INSTALLED_OR_INVALID_TARGET")
    need(subprocess.check_output(["loginctl", "show-user", str(os.getuid()), "-p", "Linger", "--value"],
                                  text=True).strip() == "yes", "USER_LINGER_NOT_ENABLED")
    for u in ("hilega-api.service", "hilega-worker.service", "nifty-three-strike-oi-worker.service"):
        need(ctl("is-enabled", u) == "enabled", "BOOT_PERSISTENCE_NOT_ENABLED:" + u)

    owner_before = observation_safety(repo)
    pointer = repo / "config/hilega-e08-combined-live-view.json"
    marker = repo / "config/hilega-e08-independent-feed.enabled"
    pointer_raw, marker_raw = read_bytes(pointer), read_bytes(marker)
    cfg = json.loads(pointer_raw)
    report = Path(cfg["report_directory"])
    day = datetime.now(IST).date().isoformat()
    need(cfg["session"] == day and cfg["profile"] == "20/20"
         and cfg["strategy_mode"] == "HILEGA_LIVE_SHADOW_ROUTE_EXITS_PLUS_E08_20_20"
         and report.parent == home and report.name.startswith("e08-20-20-live-validation.")
         and not report.is_symlink() and report.is_dir() and (report.stat().st_mode & 0o077) == 0,
         "CURRENT_PRIVATE_SESSION_REQUIRED")
    need(marker_raw == ("E08_INDEPENDENT_SPOT_CAPTURE_ONLY_V1\n" + day + "\n").encode(),
         "CURRENT_CAPTURE_MARKER_REQUIRED")
    current = api(API)
    need(current["session"] == day and current["status"] == "VALIDATING_ACTIVE_MODEL_EXITS"
         and current["observation_only"] is True and current["execution_enabled"] is False
         and current["spot_ready"] is True, "CURRENT_VALIDATOR_NOT_HEALTHY")
    seq = current["selected"]["ledger_sequence"]
    need(seq > 0, "CURRENT_LEDGER_EMPTY")
    prefix = ledger_hash(report, seq)
    need(prefix == current["selected"]["ledger_hash"], "CURRENT_LEDGER_HASH_MISMATCH")
    rows = ctl("list-units", "--type=service", "--state=active",
               "--no-legend", "--plain", CAP_PREFIX + "*", VAL_PREFIX + "*").splitlines()
    names = [r.split()[0] for r in rows if r.split()]
    caps = [u for u in names if u.startswith(CAP_PREFIX)]
    vals = [u for u in names if u.startswith(VAL_PREFIX)]
    need(len(caps) == len(vals) == 1, "E08_UNIT_PAIR_NOT_UNIQUE")
    before = {u: pid(u) for u in (*PROTECTED, caps[0], vals[0])}
    need(all(before.values()), "PROTECTED_SERVICE_NOT_RUNNING")
    observer_before = pid(OBS)
    need(observer_before > 0, "OBSERVER_NOT_RUNNING")
    for name in ("RequiredBy", "BoundBy", "ConsistsOf", "PropagatesStopTo", "Triggers", "OnFailure", "OnSuccess"):
        need(not ctl("show", OBS, "-p", name, "--value"), "OBSERVER_DEPENDENCY_UNSAFE:" + name)
    observer_exec = ctl("show", OBS, "-p", "ExecStart", "--value")
    need(str(repo / "scripts/hilega_policy_observer_service.py") in observer_exec
         and " run " in observer_exec, "OBSERVER_UNIT_COMMAND_MISMATCH")

    def preserve():
        need(all(pid(u) == old for u, old in before.items()), "PROTECTED_PID_CHANGED")
        need(read_bytes(pointer) == pointer_raw and read_bytes(marker) == marker_raw,
             "CURRENT_SESSION_CONFIG_CHANGED")
        need(ledger_hash(report, seq) == prefix, "LEDGER_PREFIX_CHANGED")

    sdk_check()
    subprocess.run([str(repo / ".venv/bin/python"), "-B", "-m", "unittest", "discover",
                    "-s", "tests", "-p", "test_hilega_e08_lifecycle_v1.py", "-v"],
                   cwd=stage, check=True, timeout=60)
    print("OFFLINE_VM_TESTS_PASS", flush=True)
    preserve()
    if args.qualify:
        print("QUALIFICATION_ONLY_PASS — LIVE_FILES_MODIFIED: false")
        return

    backup = Path(tempfile.mkdtemp(prefix="e08-lifecycle-v1-backup-" +
                                  datetime.now(IST).strftime("%Y%m%d-%H%M%S") + "-", dir=home))
    print("BACKUP_DIRECTORY:", backup, flush=True)
    original = read_bytes(repo / RUNTIME[0])
    original_mode = (repo / RUNTIME[0]).stat().st_mode & 0o777
    need(sha(original) == BASE_PUBLISHER, "PUBLISHER_CHANGED_AFTER_QUALIFICATION")
    atomic(backup / "publisher.py", original, original_mode)
    atomic(backup / "current-pointer.json", pointer_raw)
    atomic(backup / "capture-marker", marker_raw)
    atomic(backup / "observer-unit.txt", ctl("cat", OBS).encode())
    atomic(backup / "protected-pids.json", json.dumps(before, indent=2).encode())
    atomic(backup / "ledger-prefix.json", json.dumps(dict(sequence=seq, hash=prefix)).encode())
    def fresh():
        c = read(repo / "data/live-observation/hilega-strike-observation-v1/collector-status.json")
        cap = read(report / "capture/capture-status.json")
        sender = cap.get("sender") or {}
        cont = cap["continuity"]
        v = api(API)
        t = cont.get("last_spot_at")
        if (c["observation_only"] is True and c["execution_enabled"] is False
            and c["stream_connected"] is True and 0 <= age(c["timestamp"]) <= 15
            and sender.get("pid") == c["pid"] and sender.get("connected") is True
            and t and 0 <= age(t) <= 5 and 0 <= age(sender["received_at"]) <= 5
            and v["session"] == day and v["spot_ready"] is True
            and v["execution_enabled"] is False and v["selected"]["ledger_sequence"] >= seq):
            return v

    installed = []
    unit_written = enabled = manager_started = restart_requested = False
    try:
        observation_safety(repo)
        preserve()
        for rel in RUNTIME[1:]:
            target = repo / rel
            need(not target.exists(), "NEW_TARGET_CHANGED_DURING_PREFLIGHT:" + rel)
            atomic(target, read_bytes(stage / rel), 0o644)
            installed.append(target)
        need(sha(read_bytes(repo / RUNTIME[0])) == BASE_PUBLISHER, "BASE_CHANGED_BEFORE_INSTALL")
        atomic(repo / RUNTIME[0], read_bytes(stage / RUNTIME[0]), original_mode)
        installed.append(repo / RUNTIME[0])
        need(not unit.exists(), "MANAGER_UNIT_CHANGED_DURING_PREFLIGHT")
        atomic(unit, read_bytes(stage / "deploy/systemd/user" / MANAGER), 0o644)
        unit_written = True
        ctl("daemon-reload")
        preserve()
        observation_safety(repo)
        restart_requested = True
        print("RESTARTING_POLICY_OBSERVER_ONLY", flush=True)
        ctl("restart", OBS, timeout=60)
        need(pid(OBS) > 0 and pid(OBS) != observer_before, "OBSERVER_RESTART_NOT_VERIFIED")
        preserve()

        result = wait_for(fresh, 120, "FRESH_POST_RESTART_FEED_NOT_VERIFIED")
        preserve()
        print("SAME_CAPTURE_VALIDATOR_AND_LEDGER_PREFIX_PASS", flush=True)
        enabled = True
        ctl("enable", MANAGER)
        manager_started = True
        ctl("start", MANAGER)
        def manager_ready():
            f = repo / "data/runtime/hilega-e08-lifecycle-v1/STATUS.json"
            if not f.exists():
                return False
            s = read(f)
            return s if (s["session"] == day and s["status"] == "SESSION_MONITORING"
                         and s["broker_execution_enabled"] is False
                         and 0 <= age(s["checked_at"]) <= 30 and active(MANAGER)) else False
        status = wait_for(manager_ready, 45, "LIFECYCLE_ADOPTION_NOT_VERIFIED")
        preserve()
        owner_after = observation_safety(repo)
        final = dict(status="DEPLOYMENT_PASS", manager_pid=pid(MANAGER),
                     observer_pid_before=observer_before, observer_pid_after=pid(OBS),
                     protected_pids_unchanged=True, report_directory=str(report),
                     preserved_ledger_sequence=seq, preserved_ledger_hash=prefix,
                     native_owner_before=owner_before, native_owner_after=owner_after,
                     spot_ready=result["spot_ready"], lifecycle_status=status,
                     full_session_continuity_claimed=False, backup_directory=str(backup))
        atomic(backup / "RESULT.json", json.dumps(final, indent=2).encode())
        print(json.dumps(final, indent=2))
        print("E08_LIFECYCLE_DEPLOYMENT_PASS", flush=True)
    except BaseException as exc:
        print("DEPLOYMENT_FAILED:", type(exc).__name__, str(exc), flush=True)
        # No deletion or rollback of live reports, captures, source/Sandbox data.
        try:
            if manager_started or active(MANAGER):
                ctl("stop", MANAGER)
            if enabled:
                ctl("disable", MANAGER)
            for target in reversed(installed):
                rel = str(target.relative_to(repo))
                if sha(read_bytes(target)) != PINS[rel]:
                    raise RuntimeError("CONCURRENT_TARGET_CHANGE:" + rel)
                if rel == RUNTIME[0]:
                    atomic(target, original, original_mode)
                else:
                    target.unlink()
            if unit_written:
                need(sha(read_bytes(unit)) == PINS["deploy/systemd/user/" + MANAGER],
                     "CONCURRENT_MANAGER_UNIT_CHANGE")
                unit.unlink()
            ctl("daemon-reload")
            if restart_requested:
                observation_safety(repo)
                ctl("restart", OBS, timeout=60)
                need(pid(OBS) > 0, "ROLLBACK_OBSERVER_NOT_RUNNING")
                wait_for(fresh, 120, "ROLLBACK_FRESH_FEED_NOT_VERIFIED")
            preserve()
            print("ROLLBACK_PASS", flush=True)
        except BaseException as rollback:
            print("ROLLBACK_REQUIRES_REVIEW:", type(rollback).__name__, str(rollback), flush=True)
        raise


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print("STOP:", type(exc).__name__, str(exc), flush=True)
        raise SystemExit(1)
