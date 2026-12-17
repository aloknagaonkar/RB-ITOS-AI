"""Staged, in-process E08 native-owner integration primitives.

No broker transport, background thread, flag activation, audit consumers, or
restart recovery. The live coordinator must not call this until its intrabar
journal/recovery and all downstream consumers have been reviewed.
"""
from dataclasses import dataclass
from datetime import time
from zoneinfo import ZoneInfo

from .hilega_e08_spot_trailing_v1 import Config, REASON, Store, positive, stamp

IST = ZoneInfo("Asia/Kolkata")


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

    def __init__(self, *, enabled=False):
        self.config = Config(enabled, "C" if enabled else "A")
        self.store = Store(":memory:")
        self.position = None
        self.block_reason = None
        self.seen_ids = set()

    def close(self):
        self.store.close()

    def retire(self):
        self.position = None
        self.block_reason = None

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

    def tick(self, active, *, spot, exchange_at, received_at):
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
        outcome = self.store.evaluate(p["trade_id"], now=seen, spot=price, spot_at=t)
        if not outcome["intent"]:
            return None
        s = self.store.get(p["trade_id"])
        return ExitRequest(**{k: p[k] for k in ("trade_id", "side", "entry_at", "bound_at")},
                           reference_at=s["entry_spot_at"], reference_spot=s["entry_spot"],
                           exchange_at=t.isoformat(), trigger_at=seen.isoformat(), spot=str(price),
                           highest=s["highest"], lowest=s["lowest"], trail=s["trail"])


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
