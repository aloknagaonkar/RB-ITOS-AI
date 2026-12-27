"""Controlled deploy of the qualified BE30 shadow candidate; no broker calls."""
import argparse
import fcntl
import hashlib
import json
import os
import shutil
import signal
import subprocess
import tempfile
import time
from datetime import datetime, time as walltime
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import build_opener, ProxyHandler
from zoneinfo import ZoneInfo

API = "hilega-api.service"
OI = "nifty-three-strike-oi-worker.service"
BASE = "backend/market_lab/"
FILES = {
    BASE+"nifty_three_strike_oi_service_v1.py": (
        "58c71fc05eae08697ba40f25e9507ac751c72fd02d6fcd0e51ea8f2bdb7525c4",
        "7477ebda2343cda61d333012599f45d7ae98b754cb32c2e69c7dfd856ac1e720"),
    BASE+"nifty_oi_row_f_shadow_v1.py": (
        "0bab3fcce1079ec3c78632148eb14a346c0d78407cd066599673d758decd2bef",
        "c173eeea7a3238811f5020fbcdb6950218dae915f1427d6b32a84c787ecbc8f1"),
}
UNCHANGED = {
    BASE+"nifty_oi_quadrant_v1.py": "7e322f1b3c14d8bac0d61aa5f3a0ff93937b061d45429daef6422e6ca875932a",
    BASE+"nifty_three_strike_oi_worker_v1.py": "aa0719c7db903a1c2f1a085947db59a7f769f2355f8895c71c2d1023ac0b857a",
    BASE+"nifty_three_strike_oi_api_v1.py": "e8c02e9f126aac0d4588f4f7ecd3490b75dd3412d7efccaa98ded437ababaaec",
    BASE+"hilega_rsi_two_route_v1/__init__.py": "fc05e49f9d887de5e4bdb3ae135aa48b339e299c9aba20540409576aa3ad650d",
}
DIR = Path("data/live-observation/nifty-three-strike-oi")
REFS = (DIR/"backtest_trade_ledger_v2.json", DIR/"row_f_qualified_v1.json")
ROUTES = (
    "/api/health", "/", "/api/config-schema", "/api/state?history_limit=1",
    "/api/live-shadow/hilega-pcr/context?horizon=300",
    "/api/live-shadow/hilega-directional/status?fast=true",
    "/api/live-shadow/hilega-rsi-two-route/e08/combined-live/status",
    "/api/nifty-three-strike-oi/data", "/api/nifty-three-strike-oi/backtest-ledger",
    "/nifty-three-strike-oi", "/api/nifty-three-strike-oi/trades",
    "/api/live-shadow/hilega-rsi-two-route/trades",
)
TESTS = ("test_nifty_three_strike_oi_v1.py", "test_nifty_three_strike_oi_commentary_v1.py",
         "test_nifty_row_f_v1.py", "test_nifty_row_f_be30_v1.py",
         "test_nifty_row_f_be30_deploy_v1.py")
IST = ZoneInfo("Asia/Kolkata")


def need(value, message):
    if not value:
        raise RuntimeError(message)


def sha(p):
    need(p.is_file() and not p.is_symlink(), "NOT_REGULAR_FILE:"+str(p))
    return hashlib.sha256(p.read_bytes()).hexdigest()


def pins(repo, pkg, applied=False):
    for rel, pair in FILES.items():
        need(sha(repo/rel) == pair[int(applied)], "LIVE_SOURCE_HASH_MISMATCH:"+rel)
        need(sha(pkg/rel) == pair[1], "CANDIDATE_HASH_MISMATCH:"+rel)
    for rel, digest in UNCHANGED.items():
        need(sha(repo/rel) == digest, "PROTECTED_SOURCE_HASH_MISMATCH:"+rel)


def system(*args):
    return subprocess.run(["systemctl", "--user", *args], check=True, text=True,
                          capture_output=True, timeout=90).stdout


def identity(unit):
    fields = dict(line.split("=", 1) for line in system(
        "show", unit, "-p", "MainPID,ActiveState,NRestarts,InvocationID").splitlines())
    need(fields.get("ActiveState") == "active" and int(fields.get("MainPID", 0)) > 0,
         "UNIT_NOT_ACTIVE:"+unit)
    return fields


def protected():
    units = {line.split()[0] for line in system("list-units", "--state=running", "--type=service",
        "--plain", "--no-legend").splitlines() if line.split()}
    units |= {"hilega-e08-lifecycle-v1.service", "hilega-e08-validation-monitor.service"}
    return {u: identity(u) for u in sorted(units) if u.startswith(("hilega-", "nifty-")) and u not in (API, OI)}


def get(route):
    opener = build_opener(ProxyHandler({}))
    for attempt in range(9):
        try:
            with opener.open("http://127.0.0.1:8123"+route, timeout=15) as resp:
                need(resp.status == 200, "HTTP_NOT_200:"+route)
                return resp.read()
        except HTTPError as exc:
            if exc.code not in (502, 503, 504) or attempt == 8:
                raise
        except (URLError, TimeoutError, ConnectionError):
            if attempt == 8:
                raise
        print("ROUTE_RETRY", route, flush=True)
        time.sleep(min(2**(attempt+1), 8))


def smoke():
    for route in ROUTES:
        raw = get(route)
        if route == "/api/health":
            h = json.loads(raw)
            need(h.get("status") == "ok" and h.get("execution") == "not_enabled", "EXECUTION_SAFETY")
        elif route.endswith("/trades"):
            h = json.loads(raw)
            need(h.get("observation_only") is True and h.get("execution_enabled") is False
                 and h.get("broker_execution_enabled") is not True, "MONITOR_SAFETY")
        elif route.endswith("/backtest-ledger"):
            trades = json.loads(raw)["trades_by_variant"]
            for variant, count, pnl in (("finalized_row_e", 80, 27407.25), ("row_f_oi_decreasing", 72, 31596.5)):
                rows = trades[variant]
                need(len(rows) == count and abs(sum(t["itm_pnl"] for t in rows)-pnl) < .01,
                     "REFERENCE_PARITY:"+variant)
        print("ROUTE_HTTP_200", route, flush=True)


def closed_hours(now=None):
    now = now or datetime.now(IST)
    need(now.weekday() >= 5 or now.time() < walltime(9, 0) or now.time() >= walltime(15, 35),
         "DEPLOY_OUTSIDE_09_00_TO_15_35_IST_WEEKDAYS")


def protected_files(repo):
    paths = set(repo/rel for rel in UNCHANGED)
    paths.update(repo/rel for rel in REFS)
    paths.update((repo/BASE/"hilega_rsi_two_route_v1").rglob("*.py"))
    paths.update((repo/BASE).glob("hilega_e08*.py"))
    paths.update((repo/BASE/"hilega_three_minute_v1").glob("*.py"))
    paths.update((repo/"frontend/src").rglob("*.tsx"))
    paths.update((repo/"frontend/src").rglob("*.ts"))
    paths.update((repo/"frontend/src").rglob("*.css"))
    paths.add(repo/"frontend/dist/index.html")
    paths.add(repo/"scripts/hilega_e08_lifecycle_v1.py")
    paths.add(repo/"research/hilega-e08/continuity_v2/live_profile_validation.py")
    return {str(p.relative_to(repo)): sha(p) for p in sorted(paths)}


def shadow_files(repo):
    root = repo/DIR
    return {str(p.relative_to(repo)): sha(p) for p in sorted(root.glob("row_f_shadow_*.json"))}


def atomic_copy(src, dst):
    fd, tmp = tempfile.mkstemp(prefix="."+dst.name+".", dir=dst.parent)
    os.close(fd)
    try:
        shutil.copy2(src, tmp)
        with open(tmp, "rb") as handle:
            os.fsync(handle.fileno())
        os.replace(tmp, dst)
    finally:
        Path(tmp).unlink(missing_ok=True)


def stop_pair():
    for unit in (OI, API):
        system("stop", unit)


def start_pair():
    for unit in (API, OI):
        system("reset-failed", unit)
        system("start", unit)
        if unit == API:
            get("/api/health")


def run_tests(repo, pkg):
    # Isolated imports: the VM virtualenv can contain an editable live install.
    with tempfile.TemporaryDirectory(prefix="be30-test-home.") as tmp:
        env = dict(os.environ, HOME=tmp, PYTHONPATH="", PYTHONDONTWRITEBYTECODE="1")
        for name in list(env):
            if "UPSTOX" in name or name in ("DBUS_SESSION_BUS_ADDRESS", "XDG_RUNTIME_DIR", "DATABASE_URL"):
                env.pop(name, None)
        code = "import sys,pytest;sys.path.insert(0,sys.argv.pop(1));raise SystemExit(pytest.main(sys.argv[1:]))"
        subprocess.run([str(repo/".venv/bin/python"), "-I", "-B", "-c", code,
            str(pkg/"backend"), "-q", "-p", "no:cacheprovider", *(str(pkg/"tests"/n) for n in TESTS)],
            cwd=pkg, env=env, check=True)


def install(repo, pkg, apply):
    pins(repo, pkg)
    closed_hours()
    before = {u: identity(u) for u in (API, OI)}
    protected_before = protected()
    unchanged = protected_files(repo)
    dated = shadow_files(repo)
    smoke()
    print("EXACT_BASELINE_AND_SAFETY_PASS", flush=True)
    if not apply:
        return
    backup = Path(tempfile.mkdtemp(prefix="nifty-be30-backup-"+datetime.now(IST).strftime("%Y%m%d-%H%M%S")+"-", dir=Path.home()))
    print("BACKUP_DIRECTORY:", backup, flush=True)
    for rel in (*FILES, *dated, *map(str, REFS)):
        dst = backup/rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(repo/rel, dst)
        need(sha(dst) == sha(repo/rel), "BACKUP_HASH_MISMATCH:"+rel)
    (backup/"manifest.json").write_text(json.dumps(dict(files={r: v[0] for r,v in FILES.items()},
        protected_files=unchanged, dated_shadow_files=dated, services=before, protected_services=protected_before), indent=2))
    run_tests(repo, pkg)
    print("STAGED_TESTS_PASS", flush=True)
    closed_hours()
    pins(repo, pkg)
    need(protected() == protected_before and all(identity(u) == before[u] for u in before), "SERVICE_CHANGED_DURING_STAGING")
    need(protected_files(repo) == unchanged and shadow_files(repo) == dated, "FILES_CHANGED_DURING_STAGING")
    try:
        stop_pair()
        need(shadow_files(repo) == dated, "SHADOW_HISTORY_CHANGED")
        for rel in FILES:
            atomic_copy(pkg/rel, repo/rel)
        pins(repo, pkg, True)
        start_pair()
        smoke()
        after = {u: identity(u) for u in before}
        need(all(after[u]["InvocationID"] != before[u]["InvocationID"] for u in before), "RESTART_NOT_CONFIRMED")
        time.sleep(15)
        need(all(identity(u) == after[u] for u in after), "SERVICE_UNSTABLE")
        smoke()
        pins(repo, pkg, True)
        need(protected() == protected_before, "PROTECTED_SERVICES_CHANGED")
        need(protected_files(repo) == unchanged and shadow_files(repo) == dated, "PROTECTED_FILES_CHANGED")
        receipt = dict(status="DEPLOYMENT_PASS", backup=str(backup), restarted_only=list(before),
            before=before, after=after, protected_services_unchanged=True, reference_ledgers_unchanged=True,
            existing_shadow_history_unchanged=True, files={r: sha(repo/r) for r in FILES},
            variants=["Row E", "Row F", "row_f_be30_shadow"], broker_execution_enabled=False,
            next_session_validation_pending=True, frontend_changed=False)
        (backup/"receipt.json").write_text(json.dumps(receipt, indent=2))
        print("DEPLOYMENT_PASS", json.dumps(receipt), flush=True)
    except BaseException:
        # Do not rewind any trade/history data. Restore only the two code files.
        try:
            stop_pair()
            for rel in FILES:
                need(sha(backup/rel) == FILES[rel][0], "BACKUP_CORRUPTED:"+rel)
                atomic_copy(backup/rel, repo/rel)
            pins(repo, pkg)
            start_pair()
            smoke()
            for unit in before:
                identity(unit)
            need(protected() == protected_before, "PROTECTED_SERVICES_CHANGED")
            print("ROLLBACK_PASS", str(backup), flush=True)
        except BaseException as failure:
            print("ROLLBACK_FAILED", str(backup), repr(failure), flush=True)
            raise
        raise


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--repo", required=True, type=Path)
    p.add_argument("--package", required=True, type=Path)
    g = p.add_mutually_exclusive_group(required=True)
    g.add_argument("--check", action="store_true")
    g.add_argument("--apply", action="store_true")
    a = p.parse_args()
    os.umask(0o077)
    # SIGTERM, like Ctrl-C, runs the guarded rollback once mutation begins.
    def interrupted(signum, frame):
        raise KeyboardInterrupt("signal "+str(signum))
    signal.signal(signal.SIGTERM, interrupted)
    with (Path.home()/".nifty-row-f-deploy.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        install(a.repo.resolve(), a.package.resolve(), a.apply)


if __name__ == "__main__":
    main()
