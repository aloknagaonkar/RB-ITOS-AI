"""Read exact primary-engine candle decisions from a published ledger prefix.

No engine replay, market-data requests, broker transport or database writes.
The caller supplies a read-only SQLite snapshot and validated primary status.
"""
import hashlib
import json
import re
import time
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

MODEL = "HILEGA_E08_INDEPENDENT_COMBINED_REVIEW_V1"
POLICY = "DEFER_AND_RECHECK_FRESH_SPOT_V2"
APP_ID = 0x45303843
IST = ZoneInfo("Asia/Kolkata")
MAX_EVENTS = 300000
MAX_BYTES = 256 * 1024 * 1024


def need(ok, reason):
    if not ok:
        raise ValueError(reason)


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()).hexdigest()


def ts(value):
    need(isinstance(value, str) and len(value) <= 48, "INVALID_AUDIT_TIMESTAMP")
    result = datetime.fromisoformat(value)
    need(result.tzinfo is not None and result.utcoffset() is not None, "TIMEZONE_REQUIRED")
    return result.astimezone(timezone.utc)


def checkpoint_time(session, checkpoint):
    at = ts(checkpoint)
    start = datetime.fromisoformat(session + "T09:15:00+05:30")
    delta = (at - start).total_seconds()
    need(180 <= delta <= 125 * 180 and delta % 180 == 0, "NOT_A_COMPLETED_CANDLE_BOUNDARY")
    return at


def scan(db, session, version, checkpoint, selected):
    """Verify the whole published prefix, not the moving unpublished tail."""
    target = checkpoint_time(session, checkpoint)
    seq = selected["ledger_sequence"]
    final_hash = selected["ledger_hash"]
    need(type(seq) is int and 0 < seq <= MAX_EVENTS and isinstance(final_hash, str)
         and re.fullmatch(r"[0-9a-f]{64}", final_hash), "INVALID_PUBLISHED_LEDGER_ANCHOR")
    compact = selected["decision_candles"]
    need(isinstance(compact, list) and 0 < len(compact) <= 125, "INVALID_CANDLE_SUMMARY")
    need(any(ts(c["checkpoint"]) == target for c in compact), "CANDLE_NOT_PUBLISHED")
    need(db.execute("PRAGMA query_only").fetchone()[0] == 1, "AUDIT_REQUIRES_READ_ONLY")
    need(db.execute("PRAGMA application_id").fetchone()[0] == APP_ID, "WRONG_LEDGER")
    need({n for (n,) in db.execute("SELECT name FROM sqlite_master WHERE type='table'")} ==
         {"review_meta", "review_events"}, "WRONG_LEDGER_SCHEMA")
    meta = json.loads(db.execute("SELECT value FROM review_meta WHERE id=1").fetchone()[0])
    need(meta.get("model") == MODEL and meta.get("version") == version and meta.get("session") == session
         and meta.get("trailing_enabled") is True and meta.get("e08_profile") == "20/20"
         and meta.get("boundary_policy") == POLICY, "PRIMARY_LEDGER_CONTRACT_MISMATCH")
    previous = digest(meta)
    size = count = 0
    last_at = last_spot = last_fault = None
    summaries = []
    result = None
    deadline = time.monotonic() + 8
    for n, body, h in db.execute("SELECT seq, body, hash FROM review_events WHERE seq<=? ORDER BY seq", (seq,)):
        count += 1
        size += len(body.encode())
        need(time.monotonic() < deadline and size <= MAX_BYTES, "CANDLE_AUDIT_RESOURCE_LIMIT")
        row = json.loads(body)
        need(n == count and row["seq"] == n and row["previous_hash"] == previous and digest(row) == h,
             "CANDLE_AUDIT_CHAIN_INVALID")
        previous = h
        e, out = row["input"], row["output"]
        at = ts(e["processed_at"])
        need(last_at is None or at >= last_at, "CANDLE_AUDIT_CLOCK_REGRESSION")
        last_at = at
        kind = e["kind"]
        if kind == "SPOT":
            need(e["instrument"] == "NSE_INDEX|Nifty 50", "CANDLE_AUDIT_INSTRUMENT_MISMATCH")
            last_spot = {"exchange_at": e["exchange_at"], "processed_at": e["processed_at"], "sequence": n}
        elif kind in ("DISCONNECT", "RESTART", "QUEUE_DROP"):
            last_fault = {"event": kind, "processed_at": e["processed_at"], "sequence": n}
        elif kind == "BOUNDARY":
            boundary = checkpoint_time(session, e["boundary"])
            need(boundary == datetime.fromisoformat(session + "T09:15:00+05:30") + timedelta(minutes=3*(len(summaries)+1)),
                 "NONSEQUENTIAL_CANDLE")
            audit = out["decision"]
            frame = audit["frame"]
            need(out["kind"] == "BOUNDARY" and ts(audit["decision_time"]) == boundary and
                 ts(frame["start"]) == boundary - timedelta(minutes=3) and
                 set(audit["entry_evaluation"]) == {"CE", "PE"} and
                 type(e["feed_ready"]) is bool and type(e["recovered"]) is bool, "INVALID_RECORDED_CANDLE")
            summaries.append(dict(checkpoint=audit["decision_time"], open=frame["open"], close=frame["close"],
                                  owner_after=audit["owner_after"]))
            if boundary == target:
                need(result is None, "DUPLICATE_CANDLE_AUDIT")
                result = dict(
                    status="CANDLE_AUDIT_AVAILABLE", source="PRIMARY_VERIFIED_EVENT_LEDGER",
                    observation_only=True, execution_enabled=False, broker_orders_sent=False,
                    session=session, strategy_version=version, checkpoint=audit["decision_time"],
                    sequence=n, audit=audit,
                    boundary_inputs=dict(feed_ready=e["feed_ready"], recovered=e["recovered"],
                        source_as_of=e["source_as_of"], acquired_at=e["acquired_at"],
                        processed_at=e["processed_at"],
                        prior_accepted_spot=last_spot,
                        prior_accepted_spot_age_seconds=round((at-ts(last_spot["exchange_at"])).total_seconds(), 3) if last_spot else None,
                        last_recorded_feed_fault=last_fault,
                        # V2 recorded the boolean only, not the individual tail/freshness gates.
                        individual_feed_gates_recorded=False))
    need(count == seq and previous == final_hash, "PUBLISHED_LEDGER_ANCHOR_MISMATCH")
    need(summaries == compact, "PUBLISHED_CANDLE_SUMMARY_MISMATCH")
    need(result is not None, "CANDLE_NOT_FOUND")
    return dict(result, chain_verified=True, ledger_sequence=seq, ledger_hash=previous)
