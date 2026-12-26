"""Read-only, point-in-time OI quadrant evidence; no provider or broker access."""
from datetime import datetime
import json
import math

VERSION = "NIFTY_OI_QUADRANT_V1"
PASS = {"SHORT_COVERING", "LONG_UNWINDING"}

def stamp(s):
    t = datetime.fromisoformat(s.replace("Z", "+00:00"))
    if t.tzinfo is None:
        raise ValueError("naive timestamp")
    return t

def number(v):
    return type(v) in (float, int) and math.isfinite(v) and v >= 0

def leg(s, strike, side):
    keys = [c["key"] for c in s["catalog"] if c["strike"] == strike and c["side"] == side]
    if len(keys) != 1:
        return None
    qs = [q for q in s["quotes"] if q["key"] == keys[0]]
    if len(qs) != 1:
        return None
    p, o = qs[0].get("ltp"), qs[0].get("oi")
    if not number(p) or not number(o) or p <= 0:
        return None
    return keys[0], p, o

def unavailable(strike, side, reason):
    return dict(strike=strike, side=side, quadrant="UNAVAILABLE", reason=reason)

def compare(records, row, strike, side, at):
    """records: newest first, (id, snapshot), exact trigger observation first."""
    bad = lambda why: unavailable(strike, side, why)
    try:
        if len(records) != 13 or records[0][0] != row["observation_id"]:
            return bad("MISSING")
        a, b = records[0][1], records[-1][1]
        ta, tb = stamp(a["received_at"]), stamp(b["received_at"])
        if ta != stamp(row["observed_at"]) or not 0 <= (at-ta).total_seconds() <= 120:
            return bad("STALE")
        span = (ta-tb).total_seconds()
        if not 120 <= span <= 240:
            return bad("INVALID_LOOKBACK")
        if any(s["expiry"] != row["expiry"] or s.get("provider") != "upstox" or
               s.get("underlying") != "NSE_INDEX|Nifty 50" for s in (a,b)):
            return bad("EXPIRY_OR_SOURCE_MISMATCH")
        x,y = leg(a,strike,side),leg(b,strike,side)
        if not x or not y or x[0]!=y[0]:
            return bad("MISSING_CONTRACT")
        dp, do = x[1]-y[1], x[2]-y[2]
        q = ("FLAT" if not dp or not do else
             "LONG_BUILDUP" if dp>0 and do>0 else
             "SHORT_BUILDUP" if dp<0 and do>0 else
             "SHORT_COVERING" if dp>0 else "LONG_UNWINDING")
        return dict(strike=strike, side=side, key=x[0], quadrant=q,
                    reason="COMPARABLE" if q != "FLAT" else "FLAT",
                    price_before=y[1], price_now=x[1], oi_before=y[2], oi_now=x[2],
                    price_change=round(dp,4), price_pct=round(dp/y[1]*100,4),
                    oi_change=do, oi_change_lakhs=round(do/100000,4),
                    from_at=tb.isoformat(), to_at=ta.isoformat(), span_seconds=span)
    except (ValueError, KeyError, TypeError, IndexError, OverflowError):
        return bad("INVALID_EVIDENCE")

SQL = """SELECT id,snapshot FROM observations INDEXED BY ix_observations_session_date_id
 WHERE session_date=? AND id<=? AND julianday(json_extract(snapshot,'$.received_at'))<=julianday(?)
 ORDER BY id DESC LIMIT 13"""

def records(query, row, at):
    raw = query(SQL,(at.date().isoformat(),row["observation_id"],row["observed_at"]))
    return [(i,json.loads(s) if isinstance(s,str) else s) for i,s in raw]

def candidate(row):
    ri = row.get("recommendations",{}).get("ITM",{})
    if ri.get("side") in ("CE","PE") and ri.get("strike") is not None:
        return ri["strike"],ri["side"]
    # Same proposal fallback as existing ITM recommendation card. Not an entry.
    s = (row.get("support") or [None])[0]
    r = (row.get("resistance") or [None])[0]
    bull = s["distance"] <= r["distance"] if s and r else bool(s) or (row.get("difference") or 0)>=0
    atm = math.floor(row["spot"]/50+0.5)*50
    return atm-50 if bull else atm+50,"CE" if bull else "PE"

def evidence(rows, row, at):
    strike,side = candidate(row)
    wall = (row.get("support" if side=="CE" else "resistance") or [None])[0]
    other = "PE" if side=="CE" else "CE"
    traded = compare(rows,row,strike,side,at)
    opposing = compare(rows,row,wall["strike"],other,at) if wall else unavailable(None,other,"MISSING_WALL")
    return dict(version=VERSION,traded=traded,opposing_wall=opposing)

def gate(q):
    if q in PASS: return "PASS"
    if q in ("LONG_BUILDUP","SHORT_BUILDUP"): return "BLOCKED"
    return "UNAVAILABLE"
