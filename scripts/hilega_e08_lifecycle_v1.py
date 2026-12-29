#!/usr/bin/env python3
"""E08 session orchestrator. No order transport, strategy calculations or shared service restart."""
from __future__ import annotations
import argparse
import fcntl
import hashlib
import json
import os
import signal
import stat
import subprocess
import sys
import tempfile
import time
from datetime import datetime, time as clock
from pathlib import Path
from urllib.request import urlopen
from zoneinfo import ZoneInfo

IST = ZoneInfo("Asia/Kolkata")
MODE = "HILEGA_LIVE_SHADOW_ROUTE_EXITS_PLUS_E08_20_20"
MARKER = "E08_INDEPENDENT_SPOT_CAPTURE_ONLY_V1\n"
ROOT_API = "/api/live-shadow/hilega-rsi-two-route/e08"
START = clock(9, 5)
# Existing validator requires startup strictly before 09:14:30.
LAST_START = clock(9, 14, 20)
OPEN = clock(9, 15)
CLOSE = clock(15, 30)
CAP_PREFIX = "hilega-e08-independent-feed-capture-"
VAL_PREFIX = "hilega-e08-primary-live-shadow-"
CONTINUITY_V1_SHA = "3dfc7558e8bdc276d641acdfb3811feee7dc4d29cef8b41d3a85dcad2a1dfa72"
CONTINUITY_V2_SHA = "5bdef6f2dd104a18502cd3ab57db0da0c63bc0f2452b7722c1a77729600c3d44"
CONTINUITY_V2_PATH = "research/hilega-e08/continuity_v2/live_profile_validation.py"
V14_POLICY_SHA = "c81515bc78ebc5d21d60c90611da2cb83e8e68f72eef8f060b9fb5487a8a0f48"
V15_POLICY_SHA = "9f976c61e524f3b8ddcabf8f44f97b9427b16c8d99c253e25dfe1f6e0ffcb13b"
V15_POLICY_PATH = "research/hilega-e08/upgrade_v15_stage/hilega_combined_policy_v1.py"
V15_ENGINE_INIT = "backend/market_lab/hilega_rsi_two_route_v1/__init__.py"
V15_ENGINE_INIT_SHA = "fc05e49f9d887de5e4bdb3ae135aa48b339e299c9aba20540409576aa3ad650d"



def need(ok, reason):
    if not ok:
        raise RuntimeError(reason)


def local_now():
    return datetime.now(IST)


def within_start_window(at):
    return START <= at.astimezone(IST).time() < LAST_START


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def regular(path):
    need(path.is_file() and not any(p.is_symlink() for p in (path, *path.parents)),
         "REGULAR_FILE_REQUIRED:" + path.name)
    return path.read_bytes()


def read(path):
    return json.loads(regular(path))


def atomic(path, value):
    need(not path.is_symlink(), "UNSAFE_TARGET:" + path.name)
    raw = value if isinstance(value, bytes) else (json.dumps(value, indent=2, allow_nan=False) + "\n").encode()
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
            temporary = Path(f.name)
            f.write(raw)
            f.flush()
            os.fsync(f.fileno())
        os.replace(temporary, path)
        fd = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
    finally:
        if temporary is not None and temporary.exists():
            temporary.unlink()


def private_dir(path):
    need(not any(p.is_symlink() for p in (path, *path.parents)), "UNSAFE_DIRECTORY")
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    s = path.stat()
    need(stat.S_ISDIR(s.st_mode) and s.st_uid == os.getuid() and not s.st_mode & 0o077,
         "PRIVATE_DIRECTORY_REQUIRED:" + path.name)


def single_instance(path):
    fd = os.open(path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return fd
    except BaseException:
        os.close(fd)
        raise


def decision(at, trading_day, pointer_today, active, attempt):
    """Pure scheduler; recovery must never fork an existing session ledger."""
    if not trading_day:
        return "NON_TRADING_DAY"
    if pointer_today and active:
        return "MONITOR_EXISTING"
    if at.time() < START:
        return "WAITING_FOR_PREOPEN"
    if within_start_window(at):
        if active:
            return "RESUME_PREOPEN_TRANSACTION" if attempt else "UNMANAGED_WORKER_REVIEW"
        return "INITIALIZE_PREOPEN"
    if at.time() >= CLOSE:
        return "SESSION_CLOSED"
    return "LATE_OR_INTERRUPTED_SESSION_REQUIRES_REVIEW"


class System:
    def __init__(self, repo):
        self.repo = repo
        self.python = repo / ".venv/bin/python"

    def systemctl(self, *args):
        return subprocess.check_output(["systemctl", "--user", *args], text=True, timeout=15).strip()

    def active(self, unit):
        return subprocess.run(["systemctl", "--user", "is-active", "--quiet", unit],
                              timeout=10).returncode == 0

    def capture_socket(self):
        return Path(f"/run/user/{os.getuid()}/hilega-e08c/tap.sock")

    def current_units(self):
        rows = self.systemctl("list-units", "--type=service", "--state=active,activating",
                              "--no-legend", "--plain", CAP_PREFIX + "*", VAL_PREFIX + "*")
        return {line.split()[0] for line in rows.splitlines() if line.split()}

    def start(self, name, script, *args):
        # Refuse to replace any loaded/running service; unique attempt names.
        need(not self.active(name), "DUPLICATE_UNIT:" + name)
        subprocess.run(["systemd-run", "--user", "--unit=" + name,
                        "--property=Type=exec", "--property=UMask=0077",
                        "--property=NoNewPrivileges=yes", "--working-directory=" + str(self.repo),
                        str(self.python), "-I", "-B", "-u", str(script), *map(str, args)],
                       check=True, timeout=30)

    def api(self, path):
        with urlopen("http://127.0.0.1:8123" + path, timeout=10) as response:
            return json.load(response)

    def token_ready(self):
        # Match the observer publisher's .env-first token selection and
        # supported HTTP client. Do not start a socket or expose credentials.
        import httpx
        from dotenv import dotenv_values
        supervisor = read(self.repo / "data/live-observation/hilega-strike-observation-v1/service.json")
        pid = int(supervisor["child_pid"])
        proc = Path("/proc") / str(pid)
        need(proc.stat().st_uid == os.getuid() and
             str(self.repo / "hilega_policy_live/publisher.py").encode() in
             (proc / "cmdline").read_bytes().split(b"\0"), "OBSERVER_IDENTITY_MISMATCH")
        env = dict(x.split(b"=", 1) for x in (proc / "environ").read_bytes().split(b"\0") if b"=" in x)
        token = dotenv_values(self.repo / ".env").get("UPSTOX_ACCESS_TOKEN") or env.get(b"UPSTOX_ACCESS_TOKEN", b"").decode()
        need(bool(token), "UPSTOX_TOKEN_MISSING")
        from urllib.parse import urlsplit
        try:
            with httpx.Client(base_url="https://api.upstox.com",
                              headers={"Authorization": "Bearer " + token,
                                       "Accept": "application/json"},
                              timeout=15, follow_redirects=False) as client:
                response = client.get("/v3/feed/market-data-feed/authorize")
                need(response.status_code == 200,
                     "UPSTOX_WS_AUTH_HTTP_" + str(response.status_code))
                try:
                    result = response.json()
                    uri = urlsplit(result["data"]["authorized_redirect_uri"])
                    valid = result["status"] == "success" and uri.scheme == "wss" and bool(uri.hostname)
                except (ValueError, KeyError, TypeError, AttributeError):
                    valid = False
        except httpx.RequestError:
            raise RuntimeError("UPSTOX_WS_AUTH_TRANSPORT_ERROR") from None
        need(valid, "UPSTOX_TOKEN_AUTHORIZATION_FAILED")
        return True


class Lifecycle:
    def __init__(self, repo, home, system, *, now=local_now, calendar=None, seed_provider=None):
        self.repo, self.home, self.system, self.now = repo, home, system, now
        self.root = repo / "data/runtime/hilega-e08-lifecycle-v1"
        self.pointer = repo / "config/hilega-e08-combined-live-view.json"
        self.marker = repo / "config/hilega-e08-independent-feed.enabled"
        self.calendar, self.seed_provider = calendar, seed_provider

    def trading_day(self, day):
        if self.calendar:
            return self.calendar(day)
        from market_lab.hilega_three_minute_v1.warmup import session_day
        return session_day(day)

    def seed(self, day):
        if self.seed_provider:
            return self.seed_provider(day)
        from market_lab.hilega_three_minute_v1.warmup import load_warmup, warmup_bars
        from market_lab.hilega_three_minute_v1.hilega_v2_alignment_replay_v1 import cache_index
        from datetime import date
        warm, coverage = load_warmup(cache_index(), day, source=None)
        seed = [dict(start=b.ts.isoformat(), open=float(b.open), high=float(b.high),
                     low=float(b.low), close=float(b.close))
                for d, rows in warm for b in warmup_bars(rows, date.fromisoformat(d))]
        need(len(seed) == 2500, "WARMUP_2500_BARS_REQUIRED")
        return seed, coverage

    def status(self, state, **extra):
        body = dict(session=self.now().date().isoformat(), status=state,
                    checked_at=self.now().isoformat(), observation_only=True,
                    broker_execution_enabled=False, **extra)
        atomic(self.root / "STATUS.json", body)
        print(json.dumps(body), flush=True)
        return body

    def attempt_path(self, day):
        return self.root / (day + ".json")

    def save_attempt(self, attempt):
        atomic(self.attempt_path(attempt["session"]), attempt)

    def safety(self):
        h = self.system.api("/api/health")
        need(h["status"] == "ok" and h["execution"] == "not_enabled",
             "OBSERVATION_API_SAFETY_FAILED")
        c = read(self.repo / "data/live-observation/hilega-strike-observation-v1/collector-status.json")
        need(c["observation_only"] is True and c["execution_enabled"] is False,
             "OBSERVER_EXECUTION_SAFETY_FAILED")

    def source_report(self, pointer):
        need(pointer["model"] == "HILEGA_E08_COMBINED_LIVE_VIEW_V1"
             and pointer["profile"] == "20/20" and pointer["strategy_mode"] == MODE,
             "PREVIOUS_POINTER_CONTRACT_INVALID")
        path = Path(pointer["report_directory"])
        need(path.parent == self.home and path.name.startswith("e08-20-20-live-validation."),
             "REPORT_NOT_IN_PRIVATE_HOME")
        need(path.is_dir(), "PREVIOUS_REPORT_MISSING")
        private_dir(path)
        return path

    def stage(self, day, pointer, prepared=None):
        # Warmup is read-only: rely on existing premarket collector/cache.
        seed, coverage = prepared if prepared is not None else self.seed(day)
        need(len(seed) == 2500, "WARMUP_2500_BARS_REQUIRED")
        source = self.source_report(pointer)
        plan = read(source / "PLAN.json")
        pins = plan["stage_hashes"]
        required = {"primary_stage_loader.py", "run_primary_live_shadow.py",
                    "live_profile_validation.py", "e08_independent_feed_tap.py",
                    "hilega_e08_independent_combined_v1.py", "hilega_combined_policy_v1.py"}
        need(required <= set(pins), "PREVIOUS_STAGE_PINS_MISSING")
        need("warmup.json" not in pins, "WARMUP_STAGE_PIN_UNEXPECTED")
        for name, digest in pins.items():
            need(Path(name).name == name and sha(regular(source / name)) == digest,
                 "STAGE_PIN_MISMATCH:" + name)
        # Upgrade only a brand-new report; never edit prior session evidence.
        need(pins["live_profile_validation.py"] in (CONTINUITY_V1_SHA, CONTINUITY_V2_SHA),
             "UNREVIEWED_PREVIOUS_VALIDATOR")
        candidate = regular(self.repo / CONTINUITY_V2_PATH)
        need(sha(candidate) == CONTINUITY_V2_SHA, "CONTINUITY_V2_PIN_MISMATCH")
        need(pins["hilega_combined_policy_v1.py"] in (V14_POLICY_SHA, V15_POLICY_SHA),
             "UNREVIEWED_PREVIOUS_POLICY")
        policy = regular(self.repo / V15_POLICY_PATH)
        need(sha(policy) == V15_POLICY_SHA, "V15_POLICY_PIN_MISMATCH")
        need(sha(regular(self.repo / V15_ENGINE_INIT)) == V15_ENGINE_INIT_SHA,
             "V15_ENGINE_VERSION_PIN_MISMATCH")
        need(within_start_window(self.now()), "PREOPEN_WINDOW_EXPIRED")
        report = Path(tempfile.mkdtemp(prefix="e08-20-20-live-validation.", dir=self.home))
        token = report.name.rsplit(".", 1)[-1]
        for name, digest in pins.items():
            raw = regular(source / name)
            need(sha(raw) == digest, "STAGE_PIN_MISMATCH:" + name)
            (report / name).write_bytes(candidate if name == "live_profile_validation.py"
                                        else policy if name == "hilega_combined_policy_v1.py" else raw)
        plan["stage_hashes"] = {**pins, "live_profile_validation.py": CONTINUITY_V2_SHA,
                                "hilega_combined_policy_v1.py": V15_POLICY_SHA}
        capture = report / "capture"
        private_dir(capture)
        raw = json.dumps(seed, allow_nan=False).encode()
        (report / "warmup.json").write_bytes(raw)
        plan.update(session=day.isoformat(), repo=str(self.repo), capture=str(capture),
                    seed_hash=sha(raw), allow_previous_after_close=False)
        atomic(report / "PLAN.json", plan)
        atomic(report / "WARMUP_COVERAGE.json", coverage)
        atomic(report / "PREVIOUS_POINTER.json", pointer)
        attempt = dict(session=day.isoformat(), report=str(report),
                       capture_unit=CAP_PREFIX + day.strftime("%Y%m%d") + "-" + token + ".service",
                       validator_unit=VAL_PREFIX + day.strftime("%Y%m%d") + "-" + token + ".service",
                       phase="STAGED", source_pointer=pointer)
        self.save_attempt(attempt)
        return attempt

    def update_phase(self, a, phase):
        a["phase"] = phase
        self.save_attempt(a)

    def fresh(self, value, limit):
        return 0 <= (self.now() - datetime.fromisoformat(value)).total_seconds() <= limit

    def capture_ready(self, capture, day):
        if not (capture / "capture-status.json").exists():
            return False
        c = read(capture / "capture-status.json")
        sender = c.get("sender") or {}
        return (c["session"] == day and c["capture_only"] is True
                and c["observation_only"] is True and c["execution_enabled"] is False
                and c["broker_orders_sent"] is False and c["invalid_frames"] == 0
                and c["status"] == "WAITING_FOR_SESSION" and c["records"] == 0
                and sender.get("connected") is True
                and self.fresh(sender["received_at"], 8))

    def validator_ready(self, report, day):
        if not (report / "STATUS.json").exists():
            return False
        v = read(report / "STATUS.json")
        return (v["session"] == day and v["status"] == "WAITING_FOR_SESSION"
                and v["strategy_mode"] == MODE and v["observation_only"] is True
                and v["validation_only"] is True and v["broker_execution_enabled"] is False
                and v["native_owner_mutation"] is False and self.fresh(v["timestamp"], 8))

    def empty_preopen(self, pointer):
        s = read(self.source_report(pointer) / "STATUS.json")
        model = s["models"]["combined-20-20"]
        return (s["session"] == pointer["session"] and s["status"] == "WAITING_FOR_SESSION"
                and s["broker_execution_enabled"] is False and s["native_owner_mutation"] is False
                and s["spot_records"] == 0 and s["market_records"] == 0
                and model["ledger_sequence"] == 0 and model["owner"] == "NONE"
                and not model["decision_candles"] and not model["trades"]
                and not model["unpriced_exits"] and model["active_trade"] is None)

    def publish(self, a, previous):
        previous_day = previous["session"]
        need(read(self.pointer) == previous, "POINTER_CHANGED_CONCURRENTLY")
        need(previous_day <= a["session"], "SESSION_ROLLOVER_NOT_MONOTONIC")
        if previous_day == a["session"]:
            # Same-day boot before open: only a verified empty preopen report
            # can be superseded. Preserve its files and previous pointer in PLAN.
            need(self.empty_preopen(previous), "CURRENT_DAY_LEDGER_RESTART_REQUIRES_REVIEW")
        else:
            archive = self.pointer.parent / ("hilega-e08-combined-live-view-" + previous_day + ".json")
            if archive.exists():
                need(read(archive) == previous, "ARCHIVE_POINTER_CONFLICT")
            else:
                atomic(archive, previous)
        p = dict(model="HILEGA_E08_COMBINED_LIVE_VIEW_V1", profile="20/20",
                 strategy_mode=MODE, session=a["session"], report_directory=a["report"])
        atomic(self.pointer, p)
        self.update_phase(a, "PUBLISHED")
        # API reads pointer on every request. No API restart.
        try:
            v = self.system.api(ROOT_API + "/combined-live/status")
            need(v["session"] == a["session"] and v["enabled"] is True
                 and v["observation_only"] is True and v["execution_enabled"] is False,
                 "API_ROLLOVER_NOT_VERIFIED")
        except Exception:
            # Only undo the pointer we published; preserve report/capture.
            if read(self.pointer) == p:
                atomic(self.pointer, previous)
            self.update_phase(a, "VALIDATOR_STARTED")
            raise

    def step(self):
        at = self.now()
        day = at.date().isoformat()
        trading = self.trading_day(at.date())
        pointer = read(self.pointer)
        attempt_file = self.attempt_path(day)
        attempt = read(attempt_file) if attempt_file.exists() else None
        units = self.system.current_units()
        current_attempt_pointer = bool(attempt and attempt["report"] == pointer["report_directory"])
        pending_preopen = bool(attempt and not current_attempt_pointer
                               and attempt["source_pointer"] == pointer and within_start_window(at))
        action = decision(at, trading, pointer["session"] == day and not pending_preopen, bool(units), attempt)
        if action == "MONITOR_EXISTING":
            # Never create a second validator for a session, even if degraded.
            v = self.system.api(ROOT_API + "/combined-live/status")
            pair = (sum(u.startswith(CAP_PREFIX) for u in units) == 1
                    and sum(u.startswith(VAL_PREFIX) for u in units) == 1)
            safe = (pair and v.get("session") == day and v.get("enabled") is True
                    and v.get("observation_only") is True and v.get("execution_enabled") is False)
            model = v.get("selected") or {}
            candles = model.get("decision_candles") or []
            expected = max(0, min(125, int((at - datetime.combine(at.date(), OPEN, IST)).total_seconds() // 180)))
            pending = max(0, expected - len(candles))
            state = "SESSION_MONITORING" if safe else "SESSION_DEGRADED"
            if safe and OPEN <= at.time() < CLOSE and not v.get("spot_ready"):
                state = "SPOT_FEED_RECOVERING"
            return self.status(state, validator_status=v.get("status"),
                               spot_ready=v.get("spot_ready"), complete_candles=len(candles),
                               expected_completed_boundaries=expected, candle_backfill_pending=pending,
                               live_full_spot_continuity_claimed=False)
        if action not in ("INITIALIZE_PREOPEN", "RESUME_PREOPEN_TRANSACTION"):
            return self.status(action)
        self.safety()
        need(pointer["session"] <= day, "FUTURE_POINTER_NOT_ALLOWED")
        if pointer["session"] == day:
            need(self.empty_preopen(pointer), "CURRENT_DAY_LEDGER_RESTART_REQUIRES_REVIEW")
        # Retry only our known attempt. A new attempt after an overnight reboot
        # is safe before open, and retains the old report without rewriting it.
        if units:
            need(attempt and units <= {attempt["capture_unit"], attempt["validator_unit"]},
                 "UNMANAGED_OR_DUPLICATE_WORKERS")
            need(attempt["source_pointer"] == pointer, "ATTEMPT_SOURCE_POINTER_CHANGED")
        else:
            sock = self.system.capture_socket()
            need(not sock.exists() and not sock.is_symlink(), "EXISTING_CAPTURE_SOCKET_REQUIRES_REVIEW")
            # Verify warmup first; do not hammer token authorization while the
            # existing warmup service has not finished.
            seed, coverage = self.seed(at.date())
            self.system.token_ready()
            attempt = self.stage(at.date(), pointer, prepared=(seed, coverage))
        report = Path(attempt["report"])
        need(report.parent == self.home and report.name.startswith("e08-20-20-live-validation."),
             "ATTEMPT_REPORT_INVALID")
        private_dir(report)
        capture = report / "capture"
        cap, val = attempt["capture_unit"], attempt["validator_unit"]
        need(within_start_window(self.now()), "PREOPEN_WINDOW_EXPIRED")
        if cap not in units:
            need(val not in units, "VALIDATOR_WITHOUT_CAPTURE")
            self.system.start(cap, report / "e08_independent_feed_tap.py",
                              "--capture", "--session", day, "--repo", self.repo, "--output", capture)
            self.update_phase(attempt, "CAPTURE_STARTED")
            return self.status("CAPTURE_STARTING")
        # Publisher polls this marker, no shared observer restart.
        raw = (MARKER + day + "\n").encode()
        if (capture / "capture-status.json").exists() and regular(self.marker) != raw:
            atomic(self.marker, raw)
        if not self.capture_ready(capture, day):
            return self.status("WAITING_FOR_FRESH_PREOPEN_WEBSOCKET")
        if val not in units:
            need(not (report / "STATUS.json").exists() and not (report / "combined-20-20").exists(),
                 "VALIDATOR_LEDGER_ALREADY_EXISTS")
            self.system.start(val, report / "run_primary_live_shadow.py", "--plan", report / "PLAN.json")
            self.update_phase(attempt, "VALIDATOR_STARTED")
            return self.status("VALIDATOR_STARTING")
        if not self.validator_ready(report, day):
            return self.status("WAITING_FOR_VALIDATOR")
        self.publish(attempt, pointer)
        return self.status("PREOPEN_READY", spot_websocket_connected=True,
                           token_authorized=True, warmup_bars=2500, report=str(report))


def main():
    p = argparse.ArgumentParser(description=__doc__)
    mode = p.add_mutually_exclusive_group(required=True)
    mode.add_argument("--watch", action="store_true")
    mode.add_argument("--once", action="store_true")
    mode.add_argument("--check", action="store_true")
    a = p.parse_args()
    os.umask(0o077)
    repo, home = Path.cwd().resolve(), Path.home()
    need(repo == home / "RB-ITOS-AI" and os.getuid() != 0, "EXPECTED_APP_USER_AND_REPO")
    sys.path[:0] = [str(repo / "backend"), str(repo)]
    system = System(repo)
    lifecycle = Lifecycle(repo, home, system)
    if a.check:
        lifecycle.safety()
        print(json.dumps(dict(session=local_now().date().isoformat(),
                              current_pointer=read(lifecycle.pointer),
                              existing_units=sorted(system.current_units()),
                              no_changes=True), indent=2))
        return
    private_dir(lifecycle.root)
    fd = single_instance(lifecycle.root / "manager.lock")
    stopping = False
    def stop(*_):
        nonlocal stopping
        stopping = True
    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    try:
        while not stopping:
            try:
                lifecycle.step()
            except Exception as exc:
                # Do not log bearer tokens, redirect URLs or raw transport errors.
                reason = str(exc) if type(exc) is RuntimeError and str(exc).split(":")[0].replace("_", "").isalnum() else type(exc).__name__
                lifecycle.status("REQUIRES_REVIEW", reason=reason)
                if a.once:
                    raise SystemExit(1)
            if a.once:
                break
            time.sleep(3 if within_start_window(local_now()) else 15)
    finally:
        os.close(fd)


if __name__ == "__main__":
    main()
