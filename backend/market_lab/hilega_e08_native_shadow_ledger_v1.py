"""Isolated matched-native-entry Live Shadow E08 lifecycle.

Only the verified native event stream and NIFTY exchange ticks are inputs.
This ledger never calls the native gate, changes a native decision, emits an
execution event, or writes the shared option/strategy/audit stores.
"""
from datetime import datetime, timedelta, time
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
from zoneinfo import ZoneInfo

from .hilega_e08_native_exit_candidate_v1 import NativeE08, BOUNDARY_BLOCK_V1, boundary_policy as validate_boundary_policy
from .hilega_e08_native_observation_v1 import ENTRY, EXIT, POLICY, VERSION
from .hilega_e08_spot_trailing_v1 import BASELINE_PROFILE, profile_config, profile_details, REASON, positive, stamp

IST = ZoneInfo("Asia/Kolkata")
STRATEGY = "HILEGA_RSI_TWO_ROUTE_CONFIRMED_MIDPOINT"
FLAG = Path("config/hilega-e08-native-shadow.enabled")
FLAG_CONTENT = b"E08_NATIVE_MATCHED_SHADOW_ONLY_V1\n"
LEDGER = Path("data/live-observation/hilega-e08-native-shadow-v1/ledger.sqlite3")
MODEL = "E08_NATIVE_MATCHED_SHADOW_ONLY_V1"


def enabled(repo):
    path = Path(repo) / FLAG
    try:
        return path.is_file() and path.read_bytes() == FLAG_CONTENT
    except OSError:
        return False


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def digest(value):
    return sha256(canonical(value).encode()).hexdigest()


def session(at):
    return stamp(at).astimezone(IST).date().isoformat()


def in_session(at):
    return time(9, 15) <= stamp(at).astimezone(IST).time() < time(15, 30)


class NativeShadowLedger:
    """Single-writer SQLite journal; position and modeled close commit together.

    Recovered positions never re-arm: unknown tick coverage is not evidence.
    The baseline remains the entry source; this is not an independent entry
    recomputation or an option fill simulation.
    """
    def __init__(self, path, *, profile=BASELINE_PROFILE, boundary_policy=BOUNDARY_BLOCK_V1):
        profile_config(profile)
        self.profile = profile
        self.boundary_policy = validate_boundary_policy(boundary_policy)
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(path, timeout=5)
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("PRAGMA synchronous=FULL")
        self.db.execute("CREATE TABLE IF NOT EXISTS positions (id TEXT PRIMARY KEY, body TEXT NOT NULL)")
        self.db.execute("CREATE TABLE IF NOT EXISTS events (sequence INTEGER PRIMARY KEY, body TEXT NOT NULL)")
        self.db.execute("CREATE TABLE IF NOT EXISTS metadata (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
        self.tracker = NativeE08(enabled=True, profile=profile)
        self.boundary = None
        try:
            self.verify()
            self.block("RESTART_GAP_NOT_RECONCILED")
        except BaseException:
            self.close()
            raise

    def close(self):
        self.tracker.close()
        self.db.close()

    def _get(self, pid):
        result = self.db.execute("SELECT body FROM positions WHERE id=?", (pid,)).fetchone()
        return json.loads(result[0]) if result else None

    def positions(self):
        return [json.loads(body) for (body,) in self.db.execute("SELECT body FROM positions ORDER BY id")]

    def _baseline_open(self):
        return [p for p in self.positions() if p["baseline_open"]]

    def _save(self, p):
        self.db.execute("INSERT INTO positions VALUES (?, ?) ON CONFLICT(id) DO UPDATE SET body=excluded.body",
                        (p["position_id"], canonical(p)))

    def _event(self, kind, p, **fields):
        previous = self.db.execute("SELECT sequence,body FROM events ORDER BY sequence DESC LIMIT 1").fetchone()
        core = dict(model=MODEL, sequence=previous[0]+1 if previous else 1,
                    previous_hash=json.loads(previous[1])["record_hash"] if previous else None,
                    event=kind, position_id=p["position_id"], position=p, **fields)
        self.db.execute("INSERT INTO events VALUES (?,?)",
                        (core["sequence"], canonical(dict(core, record_hash=digest(core)))))

    def verify(self):
        previous = None
        latest = {}
        for expected, (seq, body) in enumerate(self.db.execute("SELECT sequence,body FROM events ORDER BY sequence"), 1):
            row = json.loads(body)
            h = row.pop("record_hash")
            if seq != expected or row["sequence"] != expected or row["model"] != MODEL or row["previous_hash"] != previous or digest(row) != h:
                raise ValueError("E08_SHADOW_JOURNAL_INVALID")
            latest[row["position_id"]] = row["position"]
            previous = h
        # Every persisted position update has a corresponding immutable event.
        if latest != {p["position_id"]: p for p in self.positions()}:
            raise ValueError("E08_SHADOW_POSITION_JOURNAL_MISMATCH")

    def _update(self, kind, p, **fields):
        self._save(p)
        self._event(kind, p, **fields)

    def block(self, reason):
        self.tracker.block(reason)
        with self.db:
            for p in self._baseline_open():
                if p["phase"] in ("WAITING_REFERENCE", "OPEN"):
                    p.update(phase="BLOCKED", continuity_block=reason)
                    self._update("CONTINUITY_BLOCK", p, reason=reason)

    def _end(self, p, at, *, reason, price, source):
        """Retire only the corresponding baseline; an E08 exit remains immutable."""
        p.update(baseline_open=False, baseline_exit_at=stamp(at).isoformat(),
                 baseline_exit_reason=reason, baseline_exit_price=price)
        if p["phase"] == "CLOSED" and stamp(at) <= stamp(p["modeled_exit_timestamp"]):
            # A manual reset can be published late. Preserve the E08 evidence,
            # but invalidate it as a competing model outcome.
            p.update(phase="INVALIDATED", continuity_block="BASELINE_EXIT_PRECEDES_E08")
        elif p["phase"] != "CLOSED":
            p.update(phase="CLOSED" if price is not None else "ENDED_NO_FILL",
                     modeled_exit_timestamp=stamp(at).isoformat() if price is not None else None,
                     modeled_exit_price=price, exit_reason=reason,
                     exit_fill_basis="NATIVE_MODELED_BOUNDARY" if price is not None else None)
            if price is not None:
                p["modeled_points"] = str((positive(price)-positive(p["native_entry_price"])) *
                                          (1 if p["side"] == "CE" else -1))
        if "boundary_deferred" in p:p["boundary_deferred"]=None
        self._update("BASELINE_EXIT", p, source=source)
        if self.tracker.position and self.tracker.position["trade_id"] == p["position_id"]:
            self.tracker.retire()

    def audit(self, row, received, feed_ready=True):
        """Consume only hash-verified native records, after existing routing.

        Publisher verifies the complete shared chain and supplies the record.
        Verify the individual record too; persist source watermark for replay.
        """
        at = stamp(received)
        p = row.get("payload") or {}
        if p.get("strategy_id") != STRATEGY or p.get("strategy_version") != VERSION or p.get("policy_id") != POLICY:
            return
        stage = row.get("stage")
        if row.get("status") != "PROCESSED" or p.get("reconstructed") is True or stage not in (
                "DIRECTIONAL_DECISION", "DIRECTIONAL_SESSION_CUTOFF", "DIRECTIONAL_MANUAL_EXIT_RESET"):
            return
        source = dict(sequence=row["sequence"], record_hash=row["record_hash"])
        if type(source["sequence"]) is not int or source["sequence"] < 1 or digest({k:v for k,v in row.items() if k!="record_hash"}) != source["record_hash"]:
            raise ValueError("E08_SHADOW_SOURCE_RECORD_INVALID")
        existing = self.db.execute("SELECT value FROM metadata WHERE key='source'").fetchone()
        if existing:
            old = json.loads(existing[0])
            if source["sequence"] == old["sequence"] and source != old:
                raise ValueError("E08_SHADOW_SOURCE_CONFLICT")
            if source["sequence"] <= old["sequence"]:
                return
        boundary = stamp(p.get("decision_timestamp") or p.get("cutoff_timestamp") or row["event_time"])
        local = boundary.astimezone(IST)
        if boundary > at or local.second or local.microsecond or not time(9,15) <= local.time() <= time(15,30):
            raise ValueError("E08_SHADOW_SOURCE_TIME_INVALID")
        if stage != "DIRECTIONAL_MANUAL_EXIT_RESET" and local.minute % 3:
            raise ValueError("E08_SHADOW_SOURCE_BOUNDARY_INVALID")
        if session(boundary) != session(at):
            return  # Do not build shadow positions by replaying historical audit backlog.
        with self.db:
            # A previous session with missing evidence is never given a made-up fill.
            for pos in self._baseline_open():
                if pos["session_date"] < session(boundary):
                    self._end(pos, boundary, reason="SESSION_ROLLOVER_WITHOUT_EXIT_EVIDENCE",
                              price=None, source=source)
            if stage == "DIRECTIONAL_MANUAL_EXIT_RESET":
                if p.get("trade_owner_after") != "NONE":
                    raise ValueError("E08_SHADOW_MANUAL_RESET_INVALID")
                effective = stamp(p["completed_at"])
                if effective > boundary or session(effective) != session(boundary):
                    raise ValueError("E08_SHADOW_MANUAL_TIME_INVALID")
                for pos in self._baseline_open():
                    if pos["session_date"] == session(boundary) and stamp(pos["entry_at"]) <= effective:
                        self._end(pos, effective, reason="MANUAL_EXIT", price=None, source=source)
            else:
                self._decision(row, boundary, at, source, feed_ready)
            self.db.execute("INSERT INTO metadata VALUES ('source',?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                            (canonical(source),))
        if stage != "DIRECTIONAL_MANUAL_EXIT_RESET" and session(boundary) == session(at):
            if self.boundary is None or boundary >= self.boundary:
                self.boundary = boundary

    def _decision(self, row, boundary, at, source, feed_ready):
        p = row["payload"]
        names = p.get("accepted_events", [])
        if not isinstance(names, list) or any(n not in ENTRY and n not in EXIT for n in names) or len(set(names)) != len(names) or sum(n in ENTRY for n in names)>1 or sum(n in EXIT for n in names)>1:
            raise ValueError("E08_SHADOW_NATIVE_EVENT_INVALID")
        if row["stage"] == "DIRECTIONAL_DECISION" and p.get("reconstructed") is not False:
            raise ValueError("E08_SHADOW_RECONSTRUCTION_FLAG_REQUIRED")
        if row["stage"] == "DIRECTIONAL_SESSION_CUTOFF" and (boundary.astimezone(IST).time() != time(15,30) or any(n in ENTRY for n in names)):
            raise ValueError("E08_SHADOW_CUTOFF_INVALID")
        for name in sorted(names, key=lambda x:x in ENTRY):
            ds = [d for d in p.get("event_details", []) if d.get("event_type") == name]
            if len(ds) != 1 or stamp(ds[0]["event_time"]) != boundary:
                raise ValueError("E08_SHADOW_EVENT_DETAIL_INVALID")
            d = ds[0]
            side = (ENTRY if name in ENTRY else EXIT)[name]
            pid = d.get("native_trade_id")
            if not isinstance(pid, str) or not pid or not pid.startswith(session(boundary)+"-"):
                raise ValueError("E08_SHADOW_NATIVE_TRADE_ID_REQUIRED")
            existing = self._get(pid)
            if name in EXIT:
                if existing and existing["baseline_open"]:
                    if existing["side"] != side or (d.get("entry_time") and stamp(d["entry_time"]) != stamp(existing["entry_at"])):
                        raise ValueError("E08_SHADOW_EXIT_OWNER_MISMATCH")
                    self._end(existing, boundary, reason=d.get("exit_reason") or name,
                              price=str(positive(d["price"])) if d.get("price") is not None else None, source=source)
                continue
            if existing:
                # Replay/duplicate entries cannot re-arm a tracker, even after E08 exit.
                if existing["side"] != side or stamp(existing["entry_at"]) != boundary:
                    raise ValueError("E08_SHADOW_ENTRY_CONFLICT")
                continue
            if self._baseline_open():
                raise ValueError("E08_SHADOW_BASELINE_OWNER_STILL_OPEN")
            if stamp(d["entry_time"]) != boundary:
                raise ValueError("E08_SHADOW_ENTRY_TIME_INVALID")
            # Use the actual append-start clock, not the frequently delayed
            # candle label. Never arm from backlog/recovered audit records.
            published = stamp(p["native_publish_started_at"]) if p.get("native_publish_started_at") else None
            fresh = (feed_ready is True and published is not None and boundary <= published <= at
                     and (at-published).total_seconds() <= 5
                     and session(at) == session(boundary) and in_session(at)
                     and at < boundary+timedelta(minutes=3))
            pos = dict(position_id=pid, side=side, session_date=session(boundary), entry_at=boundary.isoformat(),
                       native_entry_price=str(positive(d["entry_price"])), bound_at=at.isoformat(),
                       route_name=d.get("route_name"), exit_policy_owner=d.get("exit_policy_owner"),
                       phase="WAITING_REFERENCE" if fresh else "BLOCKED",
                       continuity_block=None if fresh else ("SPOT_STREAM_NOT_READY" if not feed_ready else "NATIVE_PUBLICATION_NOT_FRESH"),
                       baseline_open=True, source_entry=source, entry_spot=None,
                       modeled_exit_timestamp=None, modeled_exit_price=None, modeled_points=None,
                       actual_exit_timestamp=None, exit_reason=None, observation_only=True, broker_orders_sent=False)
            pos["e08_configuration"] = profile_details(self.profile)
            if self.boundary_policy != BOUNDARY_BLOCK_V1:pos["boundary_policy"]=self.boundary_policy
            if fresh:
                self.tracker.bind(dict(trade_id=pid, side=side, entry_time=boundary,
                                       entry_price=d["entry_price"]), at)
            self._update("NATIVE_ENTRY", pos, source=source)
        if row["stage"] == "DIRECTIONAL_SESSION_CUTOFF":
            # A missing owner-specific cutoff detail cannot masquerade as a fill.
            for pos in self._baseline_open():
                if pos["session_date"] == session(boundary):
                    self._end(pos, boundary, reason="SESSION_CUTOFF_NO_MATCHING_EXIT_EVIDENCE",
                              price=None, source=source)

    def sweep(self, now):
        """Expire an open reference or feed gap even if no next tick arrives."""
        if not self.tracker.position or self.tracker.block_reason:
            return
        at = stamp(now)
        pos = self.tracker.position
        if not in_session(at) or session(at) != session(pos["bound_at"]):
            self.block("OUTSIDE_SESSION")
            return
        state = self.tracker.store.get(pos["trade_id"])
        if state is None and (at-stamp(pos["bound_at"])).total_seconds() > 15:
            self.block("NO_FRESH_SPOT_WITHIN_15_SECONDS")
        elif state and (at-stamp(state["last_at"])).total_seconds() > 5:
            self.block("SPOT_OBSERVATION_GAP")

    def tick(self, feed, received, processed):
        """Use exact instrument trade time + actual receipt and processing clocks."""
        if not self.tracker.position or self.tracker.block_reason:
            return
        pos = self._get(self.tracker.position["trade_id"])
        if not pos or pos["phase"] not in ("WAITING_REFERENCE", "OPEN"):
            self.tracker.retire()
            return
        receipt, at = stamp(received), stamp(processed)
        if not in_session(at) or session(at)!=pos["session_date"]:
            self.block("OUTSIDE_SESSION")
            return
        ltpc = feed.get("ltpc") or (feed.get("fullFeed") or {}).get("indexFF", {}).get("ltpc")
        if not isinstance(ltpc, dict) or ltpc.get("ltt") is None or ltpc.get("ltp") is None:
            return
        from datetime import timezone
        exchange = datetime.fromtimestamp(float(ltpc["ltt"])/1000, timezone.utc)
        if not 0 <= (at-receipt).total_seconds() <= 5 or not 0 <= (receipt-exchange).total_seconds() <= 5:
            self.block("SPOT_DELIVERY_NOT_FRESH")
            return
        # Repeated last-trade snapshots are not new market ticks.
        state = self.tracker.store.get(pos["position_id"])
        if state and exchange <= stamp(state["last_at"]):
            return
        active = dict(trade_id=pos["position_id"], side=pos["side"], entry_time=pos["entry_at"])
        request, boundary_event = self.tracker.tick_for_boundary(active, spot=ltpc["ltp"], exchange_at=exchange, received_at=at,
                                                                 boundary=self.boundary, policy=self.boundary_policy)
        if self.tracker.block_reason:
            self.block(self.tracker.block_reason)
            return
        state = self.tracker.store.get(pos["position_id"])
        if not state:
            return
        pos.update({k:state[k] for k in ("entry_spot", "entry_spot_at", "last_at", "current_spot", "highest",
                                         "lowest", "mfe", "mae", "active", "trail")})
        pos.update(phase="OPEN", last_received_at=receipt.isoformat(), last_processed_at=at.isoformat())
        if self.boundary_policy != BOUNDARY_BLOCK_V1:
            pos["boundary_deferred"]=self.tracker.boundary_deferred
        if request is not None:
            # At/after a due but unprocessed candle boundary, the native exit
            # may already have priority. Never backdate a modeled E08 exit.
            if self.boundary is None or not self.boundary <= exchange <= at < self.boundary+timedelta(minutes=3):
                self.block("NATIVE_BOUNDARY_NOT_CURRENT_AT_TRIGGER")
                return
            points = (positive(request.spot)-positive(pos["native_entry_price"]))*(1 if pos["side"]=="CE" else -1)
            pos.update(phase="CLOSED", modeled_exit_timestamp=request.trigger_at,
                       modeled_exit_price=request.spot, modeled_points=str(points), exit_reason=REASON,
                       exit_fill_basis="FRESH_SPOT_TRIGGER_MODELED", intent=dict(trigger_at=request.trigger_at,
                       exchange_at=request.exchange_at, spot=request.spot), exit_evidence=vars(request))
        with self.db:
            self._update("E08_MODELED_EXIT" if request else (boundary_event or "SPOT_OBSERVATION"), pos,
                         received_at=receipt.isoformat(), processed_at=at.isoformat(),
                         **({"boundary_event":boundary_event} if boundary_event else {}))
        if request:
            self.tracker.retire()
