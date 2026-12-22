"""Staged, in-process E08 native-owner integration primitives.

No broker transport, background thread, flag activation, audit consumers, or
restart recovery. The live coordinator must not call this until its intrabar
journal/recovery and all downstream consumers have been reviewed.
"""
from dataclasses import dataclass
from datetime import time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from .hilega_e08_spot_trailing_v1 import BASELINE_PROFILE, profile_config, REASON, Store, positive, stamp

IST = ZoneInfo("Asia/Kolkata")
BOUNDARY_BLOCK_V1 = "BLOCK_OWNER_ON_DUE_BOUNDARY_V1"
BOUNDARY_DEFER_V2 = "DEFER_AND_RECHECK_FRESH_SPOT_V2"


def boundary_policy(value):
    if value not in (BOUNDARY_BLOCK_V1, BOUNDARY_DEFER_V2):
        raise ValueError("UNKNOWN_E08_BOUNDARY_POLICY")
    return value

BOUNDARY_POLICY_MARKER = Path("config/hilega-e08-native-boundary-policy.enabled")
BOUNDARY_POLICY_CONTENT = ("E08_NATIVE_BOUNDARY_POLICY_V2\n"+BOUNDARY_DEFER_V2+"\n").encode()


def configured_boundary_policy(repo):
    path = Path(repo) / BOUNDARY_POLICY_MARKER
    if not path.exists() and not path.is_symlink():
        return BOUNDARY_BLOCK_V1
    if path.is_symlink() or not path.is_file() or path.read_bytes() != BOUNDARY_POLICY_CONTENT:
        raise ValueError("INVALID_E08_NATIVE_BOUNDARY_POLICY_MARKER")
    return BOUNDARY_DEFER_V2



@dataclass(frozen=True)
class ExitRequest:
    trade_id: str
    side: str
    entry_at: str
    bound_at: str
    reference_at: str
    reference_spot: str
    exchange_at: str
    trigger_at: str
    spot: str
    highest: str
    lowest: str
    trail: str
    reason: str = REASON


class NativeE08:
    """One native live entry, then fresh, ordered spot ticks; never reconstruct.

    Bind only when the owner accepts a NEW non-recovered native entry. A
    modeled candle boundary can be old: freshness is measured from acceptance
    and the real spot reference, not from that historical boundary. One
    unobserved gap blocks this position until its owner closes it.
    """

    def __init__(self, *, enabled=False, profile=BASELINE_PROFILE):
        self.profile = profile
        self.config = profile_config(profile, enabled=enabled, mode="C" if enabled else "A")
        self.store = Store(":memory:")
        self.position = None
        self.block_reason = None
        self.seen_ids = set()
        self.boundary_deferred = None

    def close(self):
        self.store.close()

    def retire(self):
        self.position = None
        self.block_reason = None
        self.boundary_deferred = None

    def bind(self, active, accepted_at, *, recovered=False):
        if not self.config.enabled or recovered:
            self.retire()
            return False
        if active["trade_id"] in self.seen_ids:
            return False
        self.retire()
        entry = stamp(active["entry_time"])
        accepted = stamp(accepted_at)
        pid = active["trade_id"]
        if (not isinstance(pid, str) or not pid or active["side"] not in ("CE", "PE")
                or entry > accepted or entry.astimezone(IST).date() != accepted.astimezone(IST).date()
                or not time(9, 15) <= accepted.astimezone(IST).time() < time(15, 30)
                or self.store.get(pid) is not None):
            raise ValueError("E08_INVALID_NATIVE_ENTRY")
        self.position = dict(trade_id=pid, side=active["side"],
                             entry_at=entry.isoformat(), bound_at=accepted.isoformat(),
                             entry_price=str(positive(active["entry_price"])))
        self.seen_ids.add(pid)
        return True

    def block(self, reason):
        if self.position is not None:
            self.block_reason = reason

    def tick(self, active, *, spot, exchange_at, received_at, allow_trailing_claim=True):
        if not self.position or self.block_reason:
            return None
        p = self.position
        if not active or (active.get("trade_id"), active.get("side"), stamp(active["entry_time"])) != (
                p["trade_id"], p["side"], stamp(p["entry_at"])):
            self.retire()
            return None
        t, seen = stamp(exchange_at), stamp(received_at)
        if not time(9, 15) <= seen.astimezone(IST).time() < time(15, 30):
            self.block("OUTSIDE_SESSION")
            return None
        if seen.astimezone(IST).date() != stamp(p["bound_at"]).astimezone(IST).date():
            self.block("SESSION_CHANGED")
            return None
        price = positive(spot)
        bound = stamp(p["bound_at"])
        state = self.store.get(p["trade_id"])
        max_age = float(self.config.max_age_seconds)
        if state is None:
            if (seen-bound).total_seconds() > 15:
                self.block("NO_FRESH_SPOT_WITHIN_15_SECONDS")
                return None
            if t < bound or not 0 <= (seen-t).total_seconds() <= max_age:
                return None
            self.store.open(p["trade_id"], p["side"], price, t, t, seen, self.config,
                            native_reference=dict(signal_at=p["entry_at"],
                                                  received_at=p["bound_at"], signal_spot=p["entry_price"]))
            return None
        if t <= stamp(state["last_at"]):
            return None
        if (t-stamp(state["last_at"])).total_seconds() > max_age:
            self.block("SPOT_OBSERVATION_GAP")
            return None
        if not 0 <= (seen-t).total_seconds() <= max_age:
            self.block("STALE_OR_FUTURE_SPOT")
            return None
        outcome = self.store.evaluate(p["trade_id"], now=seen, spot=price, spot_at=t, allow_trailing_claim=allow_trailing_claim)
        if not outcome["intent"]:
            return None
        s = self.store.get(p["trade_id"])
        return ExitRequest(**{k: p[k] for k in ("trade_id", "side", "entry_at", "bound_at")},
                           reference_at=s["entry_spot_at"], reference_spot=s["entry_spot"],
                           exchange_at=t.isoformat(), trigger_at=seen.isoformat(), spot=str(price),
                           highest=s["highest"], lowest=s["lowest"], trail=s["trail"])


    def tick_for_boundary(self, active, *, spot, exchange_at, received_at, boundary, policy=BOUNDARY_BLOCK_V1):
        """Defer only the E08 claim, not fresh spot monitoring.

        V1 is deliberately preserved for existing ledgers. In V2 a crossing
        while the next candle decision is unavailable records a pending
        boundary, NOT a request or fill. The first distinct fresh sample after
        that exact boundary may claim if it still crosses the ratcheted stop.
        An unavailable/skipped next decision or real stream gap fails closed.
        """
        if boundary_policy(policy) == BOUNDARY_BLOCK_V1:
            return self.tick(active, spot=spot, exchange_at=exchange_at, received_at=received_at), None
        if not self.position or self.block_reason:
            return None, None
        t, at = stamp(exchange_at), stamp(received_at)
        b = stamp(boundary) if boundary is not None else None
        pending = self.boundary_deferred
        # A genuine clock or owner problem is not eligible for deferral.
        if b is None or b > at or t > at or at >= b+timedelta(minutes=6):
            self.block("NATIVE_BOUNDARY_DEFER_UNAVAILABLE")
            return None, None
        if pending:
            due = stamp(pending["required_boundary"])
            if b > due or at >= due+timedelta(minutes=3):
                self.block("NATIVE_BOUNDARY_DEFER_TIMEOUT_OR_SKIPPED")
                return None, None
        current = b <= t <= at < b+timedelta(minutes=3)
        old = self.store.get(self.position["trade_id"])
        request = self.tick(active, spot=spot, exchange_at=t, received_at=at, allow_trailing_claim=current)
        if not self.position or self.block_reason:
            return None, None
        state = self.store.get(self.position["trade_id"])
        if not state or (old and old["last_at"] == state["last_at"]):
            return None, None  # repeated timestamp is never a recheck
        if current:
            if pending and b == stamp(pending["required_boundary"]):
                self.boundary_deferred = None
                return request, "E08_BOUNDARY_RECHECK_EXIT" if request else "E08_BOUNDARY_RECHECK_CLEARED"
            return request, None
        # No claim was allowed above. Keep the tracker OPEN and its stop
        # ratcheting on real observations; retain the first crossing as evidence.
        crossed = state["active"] and (positive(spot) <= positive(state["trail"])
                                       if state["side"] == "CE" else positive(spot) >= positive(state["trail"]))
        if crossed and not pending:
            due = b+timedelta(minutes=3) if at >= b+timedelta(minutes=3) else b
            self.boundary_deferred = dict(required_boundary=due.isoformat(), exchange_at=t.isoformat(),
                observed_at=at.isoformat(), spot=str(positive(spot)), trail=state["trail"])
            return None, "E08_BOUNDARY_DEFERRED"
        return None, None


def handoff_timing(row, received, handled=None):
    """Pure instrumentation: distinguish candle-boundary age, publication and routing.

    Publication is measured immediately BEFORE the append, not a claim that the
    audit fsync has finished. Old records have no publication clock.
    """
    p = row.get("payload") or {}
    if (row.get("stage") != "DIRECTIONAL_DECISION" or row.get("status") != "PROCESSED"
            or p.get("reconstructed") is True):
        return []
    from .hilega_e08_native_observation_v1 import ENTRY, POLICY, VERSION
    if p.get("policy_id") != POLICY or p.get("strategy_version") != VERSION:
        return []
    received = stamp(received)
    handled = stamp(handled) if handled is not None else received
    published = stamp(p["native_publish_started_at"]) if p.get("native_publish_started_at") else None
    output = []
    for d in p.get("event_details") or []:
        if d.get("event_type") not in ENTRY or d.get("event_type") not in p.get("accepted_events", []):
            continue
        signal = stamp(d["entry_time"])
        output.append(dict(
            native_trade_id=d.get("native_trade_id"), side=ENTRY[d["event_type"]],
            signal_at=signal.isoformat(), native_publish_started_at=published.isoformat() if published else None,
            publisher_received_at=received.isoformat(), e08_handled_at=handled.isoformat(),
            signal_to_publish_start_seconds=(published-signal).total_seconds() if published else None,
            publish_start_to_receipt_seconds=(received-published).total_seconds() if published else None,
            publisher_routing_seconds=(handled-received).total_seconds(),
            signal_to_receipt_seconds=(received-signal).total_seconds(),
            clock_order_valid=signal <= received <= handled and (published is None or signal <= published <= received),
        ))
    return output
