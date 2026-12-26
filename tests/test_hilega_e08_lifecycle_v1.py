"""Offline lifecycle/reconnect qualification; no SDK transport, no live VM."""
import ast
import hashlib
import importlib.util
import json
import os
import queue
import sqlite3
import sys
import tempfile
import threading
import types
import unittest
from datetime import datetime, timedelta, timezone, date
from pathlib import Path
from unittest.mock import patch
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "scripts"), str(ROOT / "hilega_policy_live")]
import hilega_e08_lifecycle_v1 as life
from reconnect_policy_v1 import ReconnectPolicy

IST = ZoneInfo("Asia/Kolkata")


class Clock:
    def __init__(self):
        self.t = 0
        self.wall = datetime(2026, 12, 23, 9, 6, tzinfo=IST)

    def __call__(self):
        return self.t

    def tick(self, seconds):
        self.t += seconds


def extracted_class(file, name, names, globals_):
    # Exercise exact production methods, without importing the SDK/strategy graph.
    node = next(n for n in ast.parse(file.read_text()).body
                if isinstance(n, ast.ClassDef) and n.name == name)
    if names:
        node.body = [n for n in node.body if isinstance(n, ast.FunctionDef) and n.name in names]
    module = ast.Module(body=[node], type_ignores=[])
    ast.fix_missing_locations(module)
    exec(compile(module, str(file), "exec"), globals_)
    return globals_[name]


class ReconnectTests(unittest.TestCase):
    def test_backoff_and_generation(self):
        clock = Clock()
        policy = ReconnectPolicy(clock)
        for delay in (1, 2, 5, 15, 15):
            g = policy.begin()
            self.assertTrue(policy.failed(g))
            self.assertFalse(policy.failed(g))   # duplicate error/close
            self.assertFalse(policy.opened(g))   # late callback
            clock.tick(delay - 0.1)
            self.assertFalse(policy.due())
            clock.tick(0.1)
            self.assertTrue(policy.due())
        g = policy.begin()
        self.assertTrue(policy.opened(g))
        self.assertTrue(policy.fresh_spot(g))
        self.assertTrue(policy.failed(g))
        clock.tick(1)
        self.assertTrue(policy.due())

    def test_handshake_and_stale_spot(self):
        clock = Clock()
        p = ReconnectPolicy(clock)
        g = p.begin()
        clock.tick(15)
        self.assertTrue(p.timed_out(clock.wall))
        p.failed(g)
        clock.tick(1)
        g = p.begin()
        p.opened(g)
        clock.tick(100)
        self.assertFalse(p.timed_out(clock.wall))  # premarket: no spot expected
        clock.wall = clock.wall.replace(hour=9, minute=16)
        self.assertFalse(p.timed_out(clock.wall, spot_expected=False))
        self.assertFalse(p.timed_out(clock.wall))
        clock.tick(15)
        self.assertTrue(p.timed_out(clock.wall))
        p.fresh_spot(g)
        self.assertFalse(p.timed_out(clock.wall))

    def test_publisher_real_methods_no_duplicate_socket(self):
        clock = Clock()
        opened = []
        class Socket:
            sock = None
            keep_running = False
        class FakeStream:
            def __init__(self, *args):
                self.feeder = types.SimpleNamespace(ws=Socket())
                self.handlers = {}
                self.retries = None
                self.block_close = False
            def on(self, name, callback):
                self.handlers[name] = callback
            def auto_reconnect(self, enable):
                self.retries = enable
            def connect(self):
                self.feeder.ws.sock = object()
                self.feeder.ws.keep_running = True
                opened.append(self)
                self.handlers["open"]()
            def disconnect(self):
                if self.block_close:
                    return
                self.feeder.ws.sock = None
                self.feeder.ws.keep_running = False
                self.handlers["close"]()
        sdk = types.SimpleNamespace(Configuration=types.SimpleNamespace,
                                    ApiClient=lambda cfg: cfg,
                                    MarketDataStreamerV3=FakeStream)
        httpx = types.SimpleNamespace(Client=lambda **kw: types.SimpleNamespace(close=lambda: None))
        names = {"start_stream", "stream_open", "stream_closed", "retire_stream", "maintain_stream"}
        cls = extracted_class(ROOT / "hilega_policy_live/publisher.py", "Publisher", names,
                              dict(os=os, ROOT=ROOT, dotenv_values=lambda p: {"UPSTOX_ACCESS_TOKEN":"fake"},
                                   httpx=httpx, queue=queue, now=lambda: clock.wall,
                                   UNDERLYING="NSE_INDEX|Nifty 50"))
        p = cls()
        p.missing = []
        p.stream_lock = threading.RLock()
        p.reconnect = ReconnectPolicy(clock)
        p.streamer = None
        p.cache = {}
        p.messages = queue.Queue()
        p.e08_disconnect = threading.Event()
        p.independent_stream_epoch = 0
        p.connected = False
        p.subscribed = set()
        p.drops = 0
        with patch.dict(sys.modules, {"upstox_client": sdk}), patch.dict(os.environ, {}, clear=True):
            p.maintain_stream()
            self.assertEqual(len(opened), 1)
            self.assertFalse(opened[0].retries)
            first = opened[0]
            first.handlers["error"]()
            first.handlers["close"]()
            self.assertTrue(p.e08_disconnect.is_set())
            first.block_close = True
            clock.tick(1)
            p.maintain_stream()
            self.assertEqual(len(opened), 1)
            first.block_close = False
            p.maintain_stream()
            self.assertEqual(len(opened), 2)
            self.assertIsNone(first.feeder.ws.sock)
            first.handlers["message"]({"late": 1})
            first.handlers["open"]()
            self.assertTrue(p.messages.empty())
            self.assertTrue(p.connected)
            opened[1].handlers["message"]({"new": 1})
            self.assertFalse(p.messages.empty())

    def test_marker_hot_reload(self):
        clock = Clock()
        captures = []
        class Tap:
            def __init__(self, session):
                self.session, self.closed = session, False
                captures.append(self)
            def close(self):
                self.closed = True
        module = types.SimpleNamespace(FeedTap=Tap,
            marker_session=lambda raw, _: raw.decode().splitlines()[1])
        with tempfile.TemporaryDirectory() as tmp, patch.dict(sys.modules, {"e08_independent_feed_tap": module}):
            root = Path(tmp)
            (root / "config").mkdir()
            marker = root / "config/hilega-e08-independent-feed.enabled"
            cls = extracted_class(ROOT / "hilega_policy_live/publisher.py", "Publisher",
                {"refresh_independent_tap"}, dict(ROOT=root, now=lambda: clock.wall,
                                           time=types.SimpleNamespace(monotonic=clock)))
            p = cls()
            p.independent_feed_tap = None
            p.tap_refresh_at = 0
            marker.write_text(life.MARKER + "2026-12-23\n")
            p.refresh_independent_tap(force=True)
            self.assertEqual(captures[-1].session, "2026-12-23")
            marker.write_text(life.MARKER + "2026-12-24\n")
            clock.tick(2)
            p.refresh_independent_tap()
            self.assertTrue(captures[0].closed)
            self.assertEqual(captures[1].session, "2026-12-24")
            p.refresh_independent_tap(force=True)
            self.assertEqual(len(captures), 2)


class FakeSystem:
    def __init__(self, repo, now):
        self.repo, self.now, self.units = repo, now, set()
        self.starts = []
        self.token_checks = 0

    def capture_socket(self):
        # Never inspect the VM's actual AF_UNIX capture socket in fake tests.
        return self.repo / "fake-runtime" / "tap.sock"

    def current_units(self):
        return set(self.units)

    def token_ready(self):
        self.token_checks += 1
        return True

    def api(self, path):
        if path == "/api/health":
            return dict(status="ok", execution="not_enabled")
        p = life.read(self.repo / "config/hilega-e08-combined-live-view.json")
        return dict(session=p["session"], enabled=True, observation_only=True,
                    execution_enabled=False, status="WAITING_FOR_SESSION", spot_ready=False)

    def start(self, name, script, *args):
        assert name not in self.units
        self.units.add(name)
        self.starts.append(name)
        day = self.now().date().isoformat()
        report = script.parent
        if name.startswith(life.CAP_PREFIX):
            life.atomic(report / "capture/capture-status.json", dict(
                session=day, capture_only=True, observation_only=True,
                execution_enabled=False, broker_orders_sent=False, invalid_frames=0,
                status="WAITING_FOR_SESSION", records=0,
                sender=dict(connected=True, received_at=self.now().isoformat())))
        else:
            life.atomic(report / "STATUS.json", dict(
                session=day, status="WAITING_FOR_SESSION",
                strategy_mode=life.MODE, observation_only=True, validation_only=True,
                broker_execution_enabled=False, native_owner_mutation=False,
                timestamp=self.now().isoformat(), spot_records=0, market_records=0,
                models={"combined-20-20": dict(ledger_sequence=0, owner="NONE",
                        decision_candles=[], trades=[], unpriced_exits=[], active_trade=None)}))


class LifecycleTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = Path(self.tmp.name)
        self.repo = self.home / "RB-ITOS-AI"
        (self.repo / "config").mkdir(parents=True)
        collector = self.repo / "data/live-observation/hilega-strike-observation-v1"
        collector.mkdir(parents=True)
        life.atomic(collector / "collector-status.json",
                    dict(observation_only=True, execution_enabled=False))
        self.now = datetime(2026, 12, 23, 9, 6, tzinfo=IST)
        old = self.home / "e08-20-20-live-validation.old"
        old.mkdir(mode=0o700)
        names = ("primary_stage_loader.py", "run_primary_live_shadow.py",
                 "live_profile_validation.py", "e08_independent_feed_tap.py",
                 "hilega_e08_independent_combined_v1.py", "hilega_combined_policy_v1.py")
        pins = {}
        for name in names:
            raw = ((ROOT / "research/hilega-e08/live_profile_validation.py").read_bytes()
                   if name == "live_profile_validation.py" else b"# fixture\n")
            (old / name).write_bytes(raw)
            pins[name] = hashlib.sha256(raw).hexdigest()
        life.atomic(old / "PLAN.json", dict(stage_hashes=pins))
        candidate = self.repo / life.CONTINUITY_V2_PATH
        candidate.parent.mkdir(parents=True)
        candidate.write_bytes((ROOT / life.CONTINUITY_V2_PATH).read_bytes())
        self.old_pointer = dict(model="HILEGA_E08_COMBINED_LIVE_VIEW_V1",
                                profile="20/20", strategy_mode=life.MODE,
                                session="2026-12-22", report_directory=str(old))
        life.atomic(self.repo / "config/hilega-e08-combined-live-view.json", self.old_pointer)
        life.atomic(self.repo / "config/hilega-e08-independent-feed.enabled",
                    (life.MARKER + "2026-12-22\n").encode())
        self.system = FakeSystem(self.repo, lambda: self.now)
        self.seed = lambda _: ([dict(start="seed")] * 2500, {"verified": True})
        self.manager = self.new_manager()
        life.private_dir(self.manager.root)

    def tearDown(self):
        self.tmp.cleanup()

    def new_manager(self):
        return life.Lifecycle(self.repo, self.home, self.system,
                              now=lambda: self.now,
                              calendar=lambda d: d.weekday() < 5,
                              seed_provider=self.seed)

    def rollover(self):
        self.assertEqual(self.manager.step()["status"], "CAPTURE_STARTING")
        self.assertEqual(self.manager.step()["status"], "VALIDATOR_STARTING")
        self.assertEqual(self.manager.step()["status"], "PREOPEN_READY")

    def test_rollover_and_idempotence(self):
        self.rollover()
        self.assertEqual(life.read(self.manager.pointer)["session"], "2026-12-23")
        self.assertEqual(life.read(self.manager.pointer.parent /
                    "hilega-e08-combined-live-view-2026-12-22.json"), self.old_pointer)
        self.assertEqual(self.manager.step()["status"], "SESSION_MONITORING")
        self.assertEqual(len(self.system.starts), 2)
        self.assertEqual(self.system.token_checks, 1)

    def test_continuity_v2_new_stage_only(self):
        before = Path(self.old_pointer["report_directory"])
        old_plan = (before / "PLAN.json").read_bytes()
        old_validator = (before / "live_profile_validation.py").read_bytes()
        self.rollover()
        report = Path(life.read(self.manager.pointer)["report_directory"])
        pins = life.read(report / "PLAN.json")["stage_hashes"]
        self.assertEqual(pins["live_profile_validation.py"], life.CONTINUITY_V2_SHA)
        self.assertEqual(life.sha((report / "live_profile_validation.py").read_bytes()), life.CONTINUITY_V2_SHA)
        self.assertEqual((before / "PLAN.json").read_bytes(), old_plan)
        self.assertEqual((before / "live_profile_validation.py").read_bytes(), old_validator)

    def test_tampered_continuity_candidate_fails_closed(self):
        (self.repo / life.CONTINUITY_V2_PATH).write_bytes(b"tampered")
        with self.assertRaisesRegex(RuntimeError, "CONTINUITY_V2_PIN_MISMATCH"):
            self.manager.step()
        self.assertFalse(self.system.starts)
        self.assertEqual(life.read(self.manager.pointer), self.old_pointer)

    def test_manager_reboot_adopts_running_attempt(self):
        self.manager.step()
        self.manager = self.new_manager()
        self.manager.step()
        self.manager = self.new_manager()
        self.manager.step()
        self.assertEqual(len(self.system.starts), 2)

    def test_preopen_vm_reboot_after_publish(self):
        self.rollover()
        first = life.read(self.manager.pointer)
        self.system.units.clear()   # transient units lost on reboot
        self.manager = self.new_manager()
        self.rollover()
        second = life.read(self.manager.pointer)
        self.assertNotEqual(first["report_directory"], second["report_directory"])
        self.assertTrue(Path(first["report_directory"]).exists())
        self.assertEqual(len(self.system.starts), 4)

    def test_market_reboot_requires_review_no_duplicate(self):
        self.rollover()
        self.system.units.clear()
        self.now = self.now.replace(hour=10)
        self.manager = self.new_manager()
        self.assertEqual(self.manager.step()["status"],
                         "LATE_OR_INTERRUPTED_SESSION_REQUIRES_REVIEW")
        self.assertEqual(len(self.system.starts), 2)

    def test_midnight_no_early_start(self):
        self.now = self.now.replace(hour=0)
        self.assertEqual(self.manager.step()["status"], "WAITING_FOR_PREOPEN")
        self.assertFalse(self.system.starts)

    def test_unmanaged_duplicate_rejected(self):
        self.system.units.add(life.CAP_PREFIX + "unknown.service")
        self.assertEqual(self.manager.step()["status"], "UNMANAGED_WORKER_REVIEW")
        self.assertFalse(self.system.starts)

    def test_token_failure_does_not_start_workers(self):
        def expired():
            raise RuntimeError("UPSTOX_TOKEN_AUTHORIZATION_FAILED")
        self.system.token_ready = expired
        with self.assertRaisesRegex(RuntimeError, "UPSTOX_TOKEN_AUTHORIZATION_FAILED"):
            self.manager.step()
        self.assertFalse(self.system.starts)
        self.assertEqual(life.read(self.manager.pointer), self.old_pointer)

    def test_warmup_missing_no_token_or_worker(self):
        def missing(_):
            raise ValueError("RECENT_WARMUP_MISSING")
        self.manager.seed_provider = missing
        with self.assertRaisesRegex(ValueError, "RECENT_WARMUP_MISSING"):
            self.manager.step()
        self.assertFalse(self.system.starts)
        self.assertEqual(self.system.token_checks, 0)

    def test_foreign_socket_guard_uses_private_fixture(self):
        socket = self.system.capture_socket()
        socket.parent.mkdir()
        socket.touch()
        with self.assertRaisesRegex(RuntimeError, "EXISTING_CAPTURE_SOCKET_REQUIRES_REVIEW"):
            self.manager.step()
        self.assertTrue(socket.exists())
        self.assertFalse(self.system.starts)

    def test_adopt_existing_intraday_manual_units_without_restart(self):
        self.rollover()
        self.manager.attempt_path("2026-12-23").unlink()
        self.system.units = {life.CAP_PREFIX + "20261223.service",
                             life.VAL_PREFIX + "20261223.service"}
        previous_pointer = life.read(self.manager.pointer)
        self.now = self.now.replace(hour=10)
        self.manager = self.new_manager()
        self.assertEqual(self.manager.step()["status"], "SPOT_FEED_RECOVERING")
        self.assertEqual(life.read(self.manager.pointer), previous_pointer)
        self.assertEqual(len(self.system.starts), 2)

    def test_single_instance_lock(self):
        lock = self.manager.root / "test.lock"
        first = life.single_instance(lock)
        try:
            with self.assertRaises(BlockingIOError):
                life.single_instance(lock)
        finally:
            os.close(first)
        second = life.single_instance(lock)
        os.close(second)


class CausalBackfillTests(unittest.TestCase):
    def test_existing_validator_backfills_only_complete_boundaries(self):
        def local(v):
            return datetime.fromisoformat(v).astimezone(IST) if isinstance(v, str) else v.astimezone(IST)
        def require(ok, reason):
            if not ok:
                raise ValueError(reason)
        cls = extracted_class(ROOT / "research/hilega-e08/live_profile_validation.py", "Candles", None,
            dict(local=local, require=require, timedelta=timedelta, hashlib=hashlib,
                 json=json, encode=lambda v: json.dumps(v, sort_keys=True)))
        db = sqlite3.connect(":memory:")
        try:
            candles = cls("2026-12-23", db)
            start = datetime(2026, 12, 23, 9, 15, tzinfo=IST)
            def evidence(n, received=None):
                at = start + timedelta(minutes=n)
                return dict(kind="underlying", status="OK", args={"now": at.isoformat()},
                    acquired_utc=(received or at).isoformat(), sequence=n, record_hash="fixture",
                    response=[dict(timestamp=(start+timedelta(minutes=i)).isoformat(),
                                   open=100.0, high=102.0, low=99.0, close=101.0)
                              for i in range(n+1)])
            first = candles.ingest(evidence(3), start+timedelta(minutes=3), False)
            self.assertEqual(len(first), 1)
            # Feed drops; later cumulative evidence contains all missed minutes.
            back = candles.ingest(evidence(12), start+timedelta(minutes=12, seconds=1), True)
            self.assertEqual([e["boundary"][11:16] for e in back], ["09:21", "09:24", "09:27"])
            self.assertEqual([e["recovered"] for e in back], [True, True, False])
            self.assertEqual(set(back[-1]["minutes"][-1]), {"timestamp","open"})
            self.assertEqual(candles.ingest(evidence(12), start+timedelta(minutes=12, seconds=2), True), [])
        finally:
            db.close()


if __name__ == "__main__":
    unittest.main()
