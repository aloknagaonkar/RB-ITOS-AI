"""Isolated E08 + route-owned exit review model, never an execution source.

Inputs are ordered, explicit candle snapshots and spot observations. This module
does not subscribe to a feed, load a broker credential, or touch native state.
"""
from copy import deepcopy
from datetime import date, datetime, timedelta, time
import hashlib
import json
from math import isfinite
import os
from pathlib import Path
import sqlite3
import fcntl
from contextlib import closing

from .hilega_e08_native_exit_candidate_v1 import NativeE08, IST, BOUNDARY_BLOCK_V1, boundary_policy as validate_boundary_policy
from .hilega_e08_spot_trailing_v1 import BASELINE_PROFILE, profile_config, profile_details, positive, stamp
from .hilega_rsi_two_route_v1.engine import Engine
from .hilega_three_minute_v1.hilega_combined_policy_v1 import NativeGate, SIDE, VERSION

MODEL = "HILEGA_E08_INDEPENDENT_COMBINED_REVIEW_V1"
LEDGER_NAME = "e08-independent-review.sqlite3"
APPLICATION_ID = 0x45303843
SAFE = dict(review_only=True, observation_only=True, execution_enabled=False,
            broker_orders_sent=False, independent_entry_recomputation=True)


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def encode(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)


def digest(value):
    return hashlib.sha256(encode(value).encode()).hexdigest()


def local(v):
    return stamp(v).astimezone(IST)


def regular(day):
    # This review does not silently apply the regular session to the special grid.
    from .hilega_three_minute_v1.warmup import session_day, SPECIAL
    return session_day(day) and day != SPECIAL


def _number(v):
    require(type(v) in (float, int) and isfinite(v) and v > 0, "INVALID_OHLC")
    return float(v)


def _bar(row, key):
    at = local(row[key])
    require(at.second == 0 and at.microsecond == 0, "MINUTE_ALIGNMENT_REQUIRED")
    o, h, l, c = (_number(row[k]) for k in ("open", "high", "low", "close"))
    require(l <= min(o, c) <= max(o, c) <= h, "INVALID_OHLC")
    return {key: at.isoformat(), "open": o, "high": h, "low": l, "close": c}


class CombinedModel:
    """One independent engine instance. Existing policy is not modified."""
    def __init__(self, day, warmup_bars, *, trailing_enabled=True, id_namespace="E08C", profile=BASELINE_PROFILE, boundary_policy=BOUNDARY_BLOCK_V1):
        self.day = date.fromisoformat(day)
        require(regular(self.day), "REGULAR_REVIEW_SESSION_REQUIRED")
        require(type(trailing_enabled) is bool, "INVALID_TRAILING_SWITCH")
        require(id_namespace == "E08C", "ISOLATED_ID_NAMESPACE_REQUIRED")
        profile_config(profile)
        self.profile = profile
        self.boundary_policy = validate_boundary_policy(boundary_policy)
        self.enabled = trailing_enabled
        bars = [_bar(r, "start") for r in warmup_bars]
        ts = [local(r["start"]) for r in bars]
        require(len(bars) >= 30 and ts == sorted(set(ts)) and
                all(t.date() < self.day and t.minute % 3 == 0 for t in ts),
                "INVALID_WARMUP_GRID")
        self.start = datetime.combine(self.day, time(9, 15), IST)
        self.end = datetime.combine(self.day, time(15, 30), IST)
        self.engine = Engine(day, bars)
        self.gate = NativeGate()
        self.gate.native_engine = self.engine
        self.tracker = NativeE08(enabled=trailing_enabled, profile=profile)
        self.last_at = None
        self.last_boundary = None
        self.minutes = {}
        self.sequence = 0
        self.entry_block = None
        self.unpriced_exits = []
        self.manual_block_until = None

    def close(self):
        self.tracker.close()

    def _sync_gate(self):
        a = self.engine.active
        self.gate.owner = SIDE[a["side"]] if a else "NONE"
        self.gate.active = (dict(time=local(a["entry_time"]), price=a["entry_price"],
                                 route_name=a["route_name"], exit_policy_owner=a.get("exit_policy_owner"))
                            if a else None)
        self.gate.locked = self.last_boundary == self.end

    def _expire(self, at):
        if not self.tracker.position or self.tracker.block_reason:
            return
        pos = self.tracker.position
        s = self.tracker.store.get(pos["trade_id"])
        if s is None and (at - local(pos["bound_at"])).total_seconds() > 15:
            self.tracker.block("NO_FRESH_SPOT_WITHIN_15_SECONDS")
        elif s and (at - local(s["last_at"])).total_seconds() > 5:
            self.tracker.block("SPOT_OBSERVATION_GAP")

    def _boundary(self, e, at):
        b = local(e["boundary"])
        expected = self.start + timedelta(minutes=3 * (len(self.engine.audits) + 1))
        require(b == expected and b <= self.end and b <= at, "NONSEQUENTIAL_OR_FUTURE_BOUNDARY")
        observed = local(e["source_as_of"])
        acquired = local(e["acquired_at"])
        require(b <= observed <= acquired <= at, "CAUSAL_CANDLE_CLOCKS_REQUIRED")
        require(type(e["recovered"]) is bool and type(e["feed_ready"]) is bool, "INVALID_INPUT_FLAGS")
        # Consume complete minute history only through this boundary, and the
        # next minute's OPEN only. Never read its H/L/C for indicators/economics.
        expected_stamps = [self.start + timedelta(minutes=i)
                           for i in range(int((b-self.start).total_seconds()//60))]
        if b < self.end:
            expected_stamps.append(b)
        rows = {}
        for raw in e["minutes"]:
            t = local(raw["timestamp"])
            require(t in expected_stamps and t not in rows, "UNEXPECTED_OR_DUPLICATE_MINUTE")
            if t == b:
                require(set(raw) == {"timestamp", "open"}, "FORMING_MINUTE_OPEN_ONLY")
                row = dict(timestamp=t.isoformat(), open=_number(raw["open"]))
            else:
                row = _bar(raw, "timestamp")
            previous = self.minutes.get(t)
            if previous:
                require(all(row.get(k) == v for k, v in previous.items()), "CONSUMED_CANDLE_CHANGED")
            rows[t] = row
        require(set(rows) == set(expected_stamps), "MISSING_CAUSAL_MINUTE")
        self.minutes = rows
        three = [rows[b-timedelta(minutes=n)] for n in (3,2,1)]
        bar = dict(start=three[0]["timestamp"], open=three[0]["open"],
                   high=max(r["high"] for r in three), low=min(r["low"] for r in three),
                   close=three[-1]["close"])
        block = None
        if e["recovered"] or at >= b+timedelta(minutes=3):
            block = "RECOVERY_WITHOUT_AUDITED_ENTRY"
        elif self.manual_block_until and b <= self.manual_block_until:
            block = "MANUAL_EXIT_OR_SESSION_ENTRY_BLOCK"
        # Preserve native entry/exit rules. A delayed acquisition can still
        # retire an existing owner; it may not create a backdated new owner.
        if not block and (at-acquired).total_seconds() > 5:
            block = "SOURCE_DELIVERY_NOT_FRESH"
        audit = self.engine.advance(bar, [rows[t] for t in sorted(rows)], entry_block_reason=block)
        self.last_boundary = b
        self.entry_block = block
        for event in audit["events"]:
            if event["event"] == "EXIT":
                self.tracker.retire()
            if event["event"] == "ENTRY":
                self.sequence += 1
                new_id = f"{self.day.isoformat()}-E08C-{self.sequence:03d}"
                self.engine.active["trade_id"] = new_id
                event["trade_id"] = new_id
                if self.enabled and e["feed_ready"]:
                    self.tracker.bind(self.engine.active, at)
                else:
                    self.tracker.retire()
        self._sync_gate()
        return {"kind": "BOUNDARY", "decision": deepcopy(audit)}

    def _tick(self, e, at):
        # A valid observation needs actual exchange, receipt and process clocks.
        exchange, received = local(e["exchange_at"]), local(e["received_at"])
        require(e["instrument"] == "NSE_INDEX|Nifty 50", "WRONG_SPOT_INSTRUMENT")
        positive(e["spot"])
        if not self.tracker.position or self.tracker.block_reason:
            return {"kind": "SPOT", "decision": "NO_ARMED_OWNER"}
        if not (0 <= (received-exchange).total_seconds() <= 5 and
                0 <= (at-received).total_seconds() <= 5):
            self.tracker.block("SPOT_DELIVERY_NOT_FRESH")
            return {"kind": "SPOT", "decision": "BLOCKED"}
        self._expire(at)
        req, boundary_event = self.tracker.tick_for_boundary(self.engine.active, spot=e["spot"], exchange_at=exchange, received_at=at,
                                                              boundary=self.last_boundary, policy=self.boundary_policy)
        if req:
            closed = self.gate.accept_e08_candidate(req, now=at, enabled=self.enabled, profile=self.profile)
            if closed is None:
                self.tracker.block("NATIVE_BOUNDARY_NOT_CURRENT_AT_TRIGGER")
                return {"kind": "SPOT", "decision": "BLOCKED"}
            self.tracker.retire()
            return {"kind": "SPOT", "decision": "E08_MODELED_EXIT",
                    "trade": deepcopy(self.engine.trades[-1]), **({"boundary_event":boundary_event} if boundary_event else {})}
        return {"kind": "SPOT", "decision": "BLOCKED" if self.tracker.block_reason else (boundary_event or "OBSERVED")}

    def apply(self, e):
        at = local(e["processed_at"])
        require(at.date() == self.day and (self.last_at is None or at >= self.last_at),
                "EVENT_CLOCK_REGRESSION_OR_SESSION_MISMATCH")
        kind = e["kind"]
        # Tick gaps must not silently be bridged by subsequent candle data.
        if kind != "SPOT":
            self._expire(at)
        if kind == "BOUNDARY":
            outcome = self._boundary(e, at)
        elif kind == "SPOT":
            outcome = self._tick(e, at)
        elif kind in ("RESTART", "DISCONNECT", "QUEUE_DROP", "HEARTBEAT"):
            if kind != "HEARTBEAT":
                self.tracker.block({"RESTART":"PROCESS_RESTART",
                                    "DISCONNECT":"SPOT_STREAM_DISCONNECTED",
                                    "QUEUE_DROP":"SPOT_QUEUE_DROP"}[kind])
            outcome = {"kind": kind, "decision": "CONTINUITY_CHECK"}
        elif kind == "MANUAL_RESET":
            a = self.engine.active
            require(a is not None and a["trade_id"] == e["trade_id"], "MANUAL_OWNER_MISMATCH")
            # This is an isolated manual reset, NOT an execution command.
            self.unpriced_exits.append(dict(trade_id=a["trade_id"], side=a["side"],
                                            at=at.isoformat(), reason="MANUAL_EXIT", exit_price=None))
            self.engine.active = None
            self.engine.clear_pending()
            self.tracker.retire()
            self.manual_block_until = at
            self._sync_gate()
            outcome = {"kind": kind, "decision": "ENDED_NO_FILL"}
        else:
            raise ValueError("UNKNOWN_REVIEW_EVENT")
        self.last_at = at
        return outcome

    def status(self):
        state = None
        if self.tracker.position:
            state = self.tracker.store.get(self.tracker.position["trade_id"])
        return dict(model=MODEL, **SAFE, session_date=str(self.day),
                    trailing_enabled=self.enabled, e08_configuration=profile_details(self.profile), owner=self.gate.owner,
                    active_trade=deepcopy(self.engine.active), trailing_state=state,
                    trailing_block_reason=self.tracker.block_reason,
                    last_boundary=self.last_boundary.isoformat() if self.last_boundary else None,
                    last_event_at=self.last_at.isoformat() if self.last_at else None,
                    trades=deepcopy(self.engine.trades), unpriced_exits=deepcopy(self.unpriced_exits),
                    entry_block_reason=self.entry_block,
                    **({} if self.boundary_policy==BOUNDARY_BLOCK_V1 else dict(boundary_policy=self.boundary_policy,
                         boundary_deferred=deepcopy(self.tracker.boundary_deferred))))


class ReviewLedger:
    """Hash-chained, single-writer event tape, atomic input + resulting decision.

    Restart restores from verified inputs, not an untrusted mutable snapshot.
    A restarting live caller must record a RESTART event before admitting data.
    """
    def __init__(self, path, day, warmup_bars, *, trailing_enabled=True, restart_at=None, profile=BASELINE_PROFILE, boundary_policy=BOUNDARY_BLOCK_V1):
        self.path = Path(path).absolute()
        require(not any(p.is_symlink() for p in (self.path, *self.path.parents)), "UNSAFE_REVIEW_PATH")
        require(self.path.name == LEDGER_NAME, "ISOLATED_REVIEW_DATABASE_NAME_REQUIRED")
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.lock = os.open(str(self.path)+".lock", os.O_CREAT|os.O_RDWR|os.O_NOFOLLOW, 0o600)
        self.db = None
        self.model = None
        self.poisoned = False
        try:
            fcntl.flock(self.lock, fcntl.LOCK_EX|fcntl.LOCK_NB)
            meta = dict(model=MODEL, version=VERSION, session=day,
                        trailing_enabled=trailing_enabled, warmup=list(warmup_bars))
            # Keep the historical default metadata/hash exactly compatible.
            # The alternate profile must have its own independently named report directory.
            profile_config(profile)
            if profile != BASELINE_PROFILE:
                meta["e08_profile"] = profile
            validate_boundary_policy(boundary_policy)
            if boundary_policy != BOUNDARY_BLOCK_V1:meta["boundary_policy"]=boundary_policy
            meta_text = encode(meta)
            self.model = CombinedModel(day, meta["warmup"], trailing_enabled=trailing_enabled, profile=profile, boundary_policy=boundary_policy)
            existing = self.path.exists()
            if existing:
                # Inspect before opening a writable connection. A foreign DB
                # with the same filename is never migrated or modified.
                require(self.path.is_file(), "REVIEW_REGULAR_DATABASE_REQUIRED")
                with closing(sqlite3.connect(self.path.as_uri()+"?mode=ro", uri=True)) as probe:
                    names = {r[0] for r in probe.execute("SELECT name FROM sqlite_master WHERE type='table'")}
                    require(probe.execute("PRAGMA application_id").fetchone()[0] == APPLICATION_ID and
                            names == {"review_meta","review_events"}, "FOREIGN_REVIEW_DATABASE")
                    saved = probe.execute("SELECT value FROM review_meta WHERE id=1").fetchone()
                    require(saved is not None and saved[0] == meta_text, "REVIEW_SESSION_OR_WARMUP_CHANGED")
                require(restart_at is not None, "RESTART_CLOCK_REQUIRED")
            else:
                fd = os.open(self.path, os.O_CREAT|os.O_EXCL|os.O_WRONLY|os.O_NOFOLLOW, 0o600)
                os.close(fd)
            self.db = sqlite3.connect(self.path, isolation_level=None)
            self.db.execute("PRAGMA journal_mode=WAL")
            self.db.execute("PRAGMA synchronous=FULL")
            if not existing:
                self.db.execute("BEGIN IMMEDIATE")
                self.db.execute(f"PRAGMA application_id={APPLICATION_ID}")
                self.db.execute("CREATE TABLE review_meta(id INTEGER PRIMARY KEY CHECK(id=1), value TEXT NOT NULL)")
                self.db.execute("CREATE TABLE review_events(seq INTEGER PRIMARY KEY, body TEXT NOT NULL, hash TEXT NOT NULL)")
                self.db.execute("INSERT INTO review_meta VALUES(1,?)",(meta_text,))
                self.db.execute("COMMIT")
            self.previous = digest(meta)
            self.sequence = 0
            for seq, body, h in self.db.execute("SELECT seq,body,hash FROM review_events ORDER BY seq"):
                row = json.loads(body)
                require(seq == self.sequence+1 and row["seq"] == seq and
                        row["previous_hash"] == self.previous and digest(row) == h, "REVIEW_CHAIN_INVALID")
                actual = self.model.apply(row["input"])
                require(encode(actual) == encode(row["output"]), "REVIEW_REPLAY_DIVERGENCE")
                self.previous = h
                self.sequence = seq
            if existing:
                require(restart_at is not None, "RESTART_CLOCK_REQUIRED")
                self.append(dict(kind="RESTART", processed_at=restart_at))
        except BaseException:
            self.close()
            raise

    def append(self, event):
        require(not self.poisoned, "REVIEW_REOPEN_REQUIRED")
        try:
            # Freeze input before model execution.
            event = json.loads(encode(event))
            output = self.model.apply(event)
            row = dict(seq=self.sequence+1, previous_hash=self.previous, input=event, output=output)
            h = digest(row)
            self.db.execute("BEGIN IMMEDIATE")
            self.db.execute("INSERT INTO review_events VALUES(?,?,?)",(row["seq"],encode(row),h))
            self.db.execute("COMMIT")
            self.sequence += 1
            self.previous = h
            return output
        except BaseException:
            if self.db.in_transaction:
                self.db.execute("ROLLBACK")
            self.poisoned = True
            raise

    def status(self):
        require(not self.poisoned, "REVIEW_REOPEN_REQUIRED")
        return dict(self.model.status(), ledger_sequence=self.sequence, ledger_hash=self.previous)

    def close(self):
        if self.model is not None:
            self.model.close()
            self.model = None
        if self.db is not None:
            self.db.close()
            self.db = None
        if self.lock is not None:
            os.close(self.lock)
            self.lock = None
