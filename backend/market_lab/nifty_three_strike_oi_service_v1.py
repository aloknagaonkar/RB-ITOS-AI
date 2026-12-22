"""Independent, display-only NIFTY OI analysis; no broker or collector mutations."""
from __future__ import annotations

import json
import math
import os
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo
from contextlib import contextmanager
import fcntl
import time

IST = ZoneInfo("Asia/Kolkata")
UNDERLYING = "NSE_INDEX|Nifty 50"
WALL = 1_000_000
MAX_AGE = 120
ROOT = Path(__file__).resolve().parents[2]
HISTORY = ROOT / "data" / "nifty_three_strike_history.json"


def clock(now=None):
    return (now or datetime.now(timezone.utc)).astimezone(IST)


def market_open(now):
    now = clock(now)
    return now.weekday() < 5 and 555 <= now.hour * 60 + now.minute <= 930


def slot(now):
    now = clock(now)
    return now.replace(minute=now.minute // 3 * 3, second=0, microsecond=0)


def stamp(value):
    dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if dt.tzinfo is None:
        raise ValueError("Timezone missing")
    return dt


def valid(value, integer=False):
    if type(value) not in (int, float) or not math.isfinite(value) or value < 0:
        return None
    if integer:
        return int(value) if int(value) == value else None
    return float(value)


def diff(a, b):
    return a - b if a is not None and b is not None else None


def total(values):
    vals = list(values)
    return sum(vals) if vals and all(v is not None for v in vals) else None


def unpack(snapshot):
    """Reuse validated PCR catalog/quotes; never interpret absent OI as zero."""
    spot = valid(snapshot.get("spot"))
    raw_chain = snapshot.get("raw", {}).get("chain", {}).get("data", [])
    chain_spots = {valid(r.get("underlying_spot_price")) for r in raw_chain if isinstance(r, dict)}
    if len(chain_spots) == 1 and None not in chain_spots and next(iter(chain_spots)) > 0:
        spot = next(iter(chain_spots))
    if not spot:
        raise ValueError("Spot unavailable")
    quotes = {q["key"]: q for q in snapshot["quotes"]}
    rows = {}
    for contract in snapshot["catalog"]:
        strike = valid(contract["strike"])
        if strike is None or contract["side"] not in ("CE", "PE"):
            continue
        row = rows.setdefault(strike, {"strike": strike})
        prefix = "call" if contract["side"] == "CE" else "put"
        q = quotes.get(contract["key"], {})
        for key in ("oi", "prev_oi", "volume", "ltp"):
            row[f"{prefix}_{key}"] = valid(q.get(key), key != "ltp")
        row[f"{prefix}_chg"] = diff(row[f"{prefix}_oi"], row[f"{prefix}_prev_oi"])
    for row in rows.values():
        for side in ("call", "put"):
            for field in ("oi", "prev_oi", "volume", "ltp", "chg"):
                row.setdefault(f"{side}_{field}", None)
        row["net_chg"] = diff(row["put_chg"], row["call_chg"])
        row["net_oi"] = diff(row["put_oi"], row["call_oi"])
        row["verdict"] = verdict(row["call_chg"], row["put_chg"])
    return spot, rows


def verdict(call, put):
    if call is None or put is None:
        return "Unavailable"
    if put > call and put > 0 and put > 1.5 * call:
        return "Strong Support"
    if call > put and call > 0 and call > 1.5 * put:
        return "Strong Resistance"
    return "Support" if put > call else "Resistance" if call > put else "Neutral"


def zones(rows, spot, side):
    is_put = side == "put"
    eligible = [r for r in rows if (r["strike"] <= spot if is_put else r["strike"] >= spot)
                and r[f"{side}_oi"] is not None and r[f"{side}_oi"] >= WALL]
    eligible.sort(key=lambda r: (-r[f"{side}_oi"], abs(r["strike"] - spot), r["strike"]))
    result = []
    for r in eligible[:2]:
        chg = r[f"{side}_chg"]
        status = ("Unavailable" if chg is None else
                  ("Strengthening (Fresh Put Writing)" if is_put else "Strengthening (Fresh Call Writing)")
                  if chg >= 0 else ("Weakening (Put Unwinding)" if is_put else "Weakening (Call Unwinding / Short Covering)"))
        result.append(dict(strike=r["strike"], oi=r[f"{side}_oi"], change=chg,
                           distance=abs(spot-r["strike"]), status=status))
    return result


def cricket(changes):
    for count, threshold, score in ((1, 1_200_000, 6), (2, 600_000, 4), (3, 200_000, 1)):
        if len(changes) >= count and all(c is not None for c in changes[:count]):
            for sign, label in ((1, "BULLISH"), (-1, "BEARISH")):
                if all(sign*c >= threshold for c in changes[:count]):
                    return {"direction": label, "score": score, "label": f"{label} ({score})"}
    return None


def wait(reason="NO TRADE — Wait for >10L Level + Signal Confirmation"):
    return {"action": "NO TRADE / WAIT", "confidence": None, "reason": reason}


def recommendation(row, prev, mode="ITM"):
    signal = row["signal"]
    if not signal:
        return wait()
    spot = row["spot"]
    support, resistance = row["support"], row["resistance"]
    if not support or not resistance:
        return wait()
    bull = signal["direction"] == "BULLISH"
    score = signal["score"]
    prior = (prev or {}).get("resistance" if bull else "support", [])
    wall = prior[0] if prior else None
    opposite = support if bull else resistance
    reversal = opposite[0] if opposite else None
    broke = wall is not None and (spot > wall["strike"] if bull else spot < wall["strike"])
    bounced = reversal is not None and reversal["change"] is not None and reversal["change"] > 0 and (
        reversal["strike"] <= spot <= reversal["strike"] + 30 if bull else reversal["strike"] - 30 <= spot <= reversal["strike"])
    # Check unwinding on the actual broken wall, even after it moves to the other side of spot.
    reference = wall if broke else reversal if bounced else None
    unwind_level = wall if broke else (resistance[0] if bull and resistance else support[0] if not bull and support else None)
    unwind_row = next((r for r in row["ladder"] if unwind_level and r["strike"] == unwind_level["strike"]), None)
    change = unwind_row["call_chg" if bull else "put_chg"] if unwind_row else None
    unwinding = change is not None and change < 0
    action = wait()
    if reference and (support or resistance):
        confidence = "HIGH CONFIDENCE" if score in (6, 4) and unwinding else "MEDIUM CONFIDENCE" if score in (1, 4) else None
        if confidence:
            setup = ("Chhat Tooti" if bull else "Farsh Toota") if broke else ("Farsh Bounce" if bull else "Chhat Rejection")
            side = "CE" if bull else "PE"
            strike = math.floor(spot / 50 + .5)*50 if mode == "ATM" else (
                math.floor((spot - 25)/50)*50 if bull else math.ceil((spot + 25)/50)*50)
            contract = next((r for r in row["ladder"] if r["strike"] == strike), None)
            ltp = contract["call_ltp" if bull else "put_ltp"] if contract else None
            secondary = resistance if bull else support
            target = secondary[1]["strike"] if len(secondary) > 1 else spot + (80 if bull else -80)
            # A target must be in the favourable direction; a reversal/breakout never uses a wall behind spot.
            if (bull and target <= spot) or (not bull and target >= spot):
                target = spot + (80 if bull else -80)
            if ltp is None or ltp <= 0:
                return wait("Recommended contract LTP unavailable")
            action = {"action": "BUY CALL (CE)" if bull else "BUY PUT (PE)", "confidence": confidence,
                      "reason": f"{setup}: {reference['strike']:g} + {signal['label']}" + (" + Call Unwinding" if bull and unwinding else " + Put Unwinding" if unwinding else ""),
                      "strike": strike, "side": side, "ltp": ltp,
                      "stop": reference["strike"] + (-20 if bull else 20), "target": target}
    if action["action"] == "NO TRADE / WAIT" and score in (6, 4) and wall and not broke:
        action = {"action": "WATCHLIST", "confidence": "LOW",
                  "reason": f"{'Bullish' if bull else 'Bearish'} momentum building — wait for {'breakout above' if bull else 'breakdown below'} {wall['strike']:g}"}
    if action["action"] != "NO TRADE / WAIT" and stamp(row["time"]).astimezone(IST).hour == 9 and stamp(row["time"]).astimezone(IST).minute < 30:
        action.update(action="WATCHLIST", reason="EARLY SESSION — Wait until 09:30 AM · " + action["reason"])
        for key in ("strike", "side", "ltp", "stop", "target"):
            action.pop(key, None)
    return action


def make_row(snapshot, observation_id, at, base, rows):
    spot, strikes = unpack(snapshot)
    ladder = sorted((r for k, r in strikes.items() if abs(k - spot) <= 500), key=lambda r: r["strike"])
    selected = [strikes.get(k, {"strike": k, "call_chg": None, "put_chg": None, "verdict": "Unavailable"}) for k in (base, base + 50, base + 100)]
    ce, pe = total(r["call_chg"] for r in selected), total(r["put_chg"] for r in selected)
    call, put = total(r["call_oi"] for r in ladder), total(r["put_oi"] for r in ladder)
    row = dict(time=slot(at).isoformat(), observed_at=snapshot["received_at"], observation_id=observation_id,
               expiry=snapshot["expiry"], spot=spot, base=base, selected=selected, ladder=ladder,
               support=zones(ladder, spot, "put"), resistance=zones(ladder, spot, "call"),
               call_change=ce, put_change=pe, difference=diff(pe, ce), pcr=put/call if call and put is not None else None,
               bases=[int(k) for k in sorted(strikes) if abs(k-spot)<=500 and k+50 in strikes and k+100 in strikes])
    prev = rows[-1] if rows else None
    contiguous = prev and prev["base"] == base and prev["expiry"] == row["expiry"] and stamp(row["time"]) - stamp(prev["time"]) == timedelta(minutes=3)
    row["change"] = diff(row["difference"], prev["difference"]) if contiguous else None
    changes = [row["change"]]
    if contiguous:
        for prior in reversed(rows[-2:]):
            if prior["base"] != base or prior["expiry"] != row["expiry"] or stamp(row["time"]) - stamp(prior["time"]) != timedelta(minutes=3*len(changes)):
                break
            changes.append(prior["change"])
    row["signal"] = cricket(changes)
    row["recommendations"] = {mode: recommendation(row, prev if contiguous else None, mode) for mode in ("ITM", "ATM")}
    return row


def _source_query(db, at, full=False):
    from sqlalchemy import select
    from .storage import Observation
    day = clock(at).date().isoformat()
    cutoff = at.astimezone(timezone.utc).isoformat()
    received = Observation.snapshot["received_at"].as_string()
    expiry = Observation.snapshot["expiry"].as_string()
    fields = (Observation.id, Observation.snapshot, Observation.recorded_at) if full else (
        Observation.id, received, Observation.recorded_at, expiry)
    return db.execute(select(*fields).where(
        Observation.session_date == day, Observation.recorded_at <= cutoff,
        Observation.snapshot["provider"].as_string() == "upstox",
        Observation.snapshot["underlying"].as_string() == UNDERLYING, expiry >= day,
    ).order_by(expiry.asc(), Observation.id.desc()).limit(1)).first()


def _fresh(received, recorded, at):
    return 0 <= (at - stamp(received)).total_seconds() <= MAX_AGE and stamp(recorded) <= at


def read_source(engine, at):
    """One bounded read; reuse the same normalized observation used by PCR."""
    from sqlalchemy.orm import Session
    with Session(engine, autoflush=False) as db:
        hit = _source_query(db, at, full=True)
    if not hit:
        return None
    ident, snap, recorded = hit
    return (ident, snap) if _fresh(snap["received_at"], recorded, at) else None


def source_info(engine, at):
    """Lightweight freshness/expiry check for UI polling; never load full option chain."""
    from sqlalchemy.orm import Session
    with Session(engine, autoflush=False) as db:
        hit = _source_query(db, at)
    if not hit:
        return None
    ident, received, recorded, expiry = hit
    return {"id": ident, "received_at": received, "expiry": expiry} if _fresh(received, recorded, at) else None


class History:
    """Private JSON file, serialized across API and worker processes; atomic replace."""
    def __init__(self, path=HISTORY):
        self.path = Path(path)

    @contextmanager
    def locked(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with open(self.path.with_suffix(".lock"), "a") as fd:
            deadline = time.monotonic() + 2
            while True:
                try:
                    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except BlockingIOError:
                    if time.monotonic() >= deadline:
                        raise TimeoutError("Three-strike history busy") from None
                    time.sleep(.05)
            try:
                yield
            finally:
                fcntl.flock(fd, fcntl.LOCK_UN)

    def load(self, at):
        day = clock(at).date().isoformat()
        state = json.loads(self.path.read_text()) if self.path.exists() else {}
        if state.get("date") != day:
            return {"date": day, "base": None, "rows": []}
        return state

    def save(self, state):
        fd, tmp = tempfile.mkstemp(dir=self.path.parent, prefix=".three-strike-")
        try:
            with os.fdopen(fd, "w") as f:
                json.dump(state, f, allow_nan=False, separators=(",", ":"))
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, self.path)
        finally:
            if os.path.exists(tmp):
                os.unlink(tmp)

    def capture(self, engine, at=None, base=None):
        at = clock(at)
        with self.locked():
            state = self.load(at)
            if self.path.exists() and not state["rows"]:
                self.save(state)
            if not market_open(at):
                if base is not None:
                    raise ValueError("Market closed")
                return self.view(state, at, "MARKET_CLOSED")
            source = read_source(engine, at)
            if source is None:
                if base is not None:
                    raise ValueError("Fresh data required")
                return self.view(state, at, "STALE_OR_MISSING_PCR_DATA")
            ident, snap = source
            spot, strikes = unpack(snap)
            active = base if base is not None else state["base"] if state["base"] is not None else math.floor(spot/100)*100
            if base is not None and not (base % 50 == 0 and abs(base-spot) <= 500 and all(k in strikes for k in (base, base+50, base+100))):
                raise ValueError("Base must be an available 50-point strike with two consecutive strikes")
            prior = state["rows"]
            # One row per slot. A manual base override may replace the current slot, but never mix ranges.
            same_slot = bool(prior and prior[-1]["time"] == slot(at).isoformat())
            if not same_slot and prior and prior[-1]["observation_id"] == ident:
                return self.view(state, at, "STALE_OR_MISSING_PCR_DATA")
            if same_slot and prior[-1]["observation_id"] == ident and prior[-1]["base"] == active:
                return self.view(state, at)
            earlier = prior[:-1] if same_slot else prior
            state["base"] = active
            state["rows"] = earlier + [make_row(snap, ident, at, active, earlier)]
            self.save(state)
            return self.view(state, at)

    def view(self, state, at, reason=None):
        latest = state["rows"][-1] if state["rows"] else None
        if reason is None:
            reason = "MARKET_CLOSED" if not market_open(at) else "STALE_OR_MISSING_PCR_DATA" if (
                not latest or not 0 <= (at - stamp(latest["observed_at"])).total_seconds() <= MAX_AGE) else "AVAILABLE"
        return {"date": state["date"], "base": state["base"], "status": reason,
                "latest": latest, "rows": list(reversed(state["rows"])),
                "outside_range": bool(latest and not state["base"] <= latest["spot"] <= state["base"]+100)}

    def data(self, at=None, engine=None):
        at = clock(at)
        with self.locked():
            state = self.load(at)
        if engine is None or not market_open(at):
            return self.view(state, at)
        source = source_info(engine, at)
        latest = state["rows"][-1] if state["rows"] else None
        reason = "STALE_OR_MISSING_PCR_DATA" if not source else "AVAILABLE"
        if source and (not latest or latest["expiry"] != source["expiry"]
                       or not 0 <= (at - stamp(latest["time"])).total_seconds() <= 195):
            reason = "SCHEDULER_BEHIND"
        result = self.view(state, at, reason)
        result["source_observed_at"] = source["received_at"] if source else None
        return result
