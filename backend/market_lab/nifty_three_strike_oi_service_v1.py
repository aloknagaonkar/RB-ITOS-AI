"""Independent, display-only NIFTY OI analysis; no broker or collector mutations."""
from __future__ import annotations

import json
import math
import os
import tempfile
from datetime import date, datetime, timedelta, timezone, time as boundary_time
from pathlib import Path
from zoneinfo import ZoneInfo
from contextlib import contextmanager
import fcntl
import time

IST = ZoneInfo("Asia/Kolkata")
UNDERLYING = "NSE_INDEX|Nifty 50"
WALL = 1_000_000
TACTICAL_DISTANCE = 150
ENTRY_DISTANCE = 25
ROW_E_MAX_WALL_DISTANCE = 20.0
ROW_E_ENTRY_START = (9, 30)
# Row E/F includes the 14:00 IST boundary, unlike HILEGA V1.5 (<14:00).
ROW_E_ENTRY_CUTOFF = (14, 0)
NET_CONFIRMATION = 600_000  # explicit 6L directional net OI threshold
COMMENTARY_SCHEMA = 2
MAX_AGE = 120
ROOT = Path(__file__).resolve().parents[2]
HISTORY = ROOT / "data" / "nifty_three_strike_history.json"


def row_e_wall_distance(raw_distance):
    """Zero is a real wall touch, not missing evidence."""
    return 999 if raw_distance is None else raw_distance


def row_e_pcr_reason(pcr, bull):
    """Directional PCR thresholds, with missing/invalid evidence fail closed."""
    if pcr is None:
        return "pcr_missing"
    if valid(pcr) is None:
        return "pcr_invalid"
    if not (pcr >= 0.90 if bull else pcr <= 1.15):
        return "pcr_directional_threshold"
    return None


def row_e_entry_window(at):
    """Completed 3-minute boundary in IST; 14:00 exactly is eligible."""
    ist_time = clock(at).time()
    return boundary_time(*ROW_E_ENTRY_START) <= ist_time <= boundary_time(*ROW_E_ENTRY_CUTOFF)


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
    if not eligible:
        return []
    nearby = [r for r in eligible if abs(r["strike"] - spot) <= TACTICAL_DISTANCE]
    active = min(nearby, key=lambda r: (abs(r["strike"] - spot), -r[f"{side}_oi"])) if nearby else eligible[0]
    further = [r for r in eligible if (r["strike"] < active["strike"] if is_put else r["strike"] > active["strike"])]
    chosen = [active] + further[:1]
    result = []
    for i, r in enumerate(chosen):
        chg = r[f"{side}_chg"]
        status = ("Unavailable" if chg is None else
                  ("Strengthening (Fresh Put Writing)" if is_put else "Strengthening (Fresh Call Writing)")
                  if chg >= 0 else ("Weakening (Put Unwinding)" if is_put else "Weakening (Call Unwinding / Short Covering)"))
        result.append(dict(strike=r["strike"], oi=r[f"{side}_oi"], change=chg,
                           distance=abs(spot-r["strike"]), status=status,
                           role="TACTICAL" if i == 0 and nearby else "FALLBACK" if i == 0 else "POSITIONAL"))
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


def number(v):
    if v is None:
        return "—"
    sign = "-" if v < 0 else ""
    whole, _, fraction = f"{abs(v):.2f}".partition(".")
    tail, rest = whole[-3:], whole[:-3]
    pairs = []
    while rest:
        pairs.insert(0, rest[-2:]); rest = rest[:-2]
    return sign + ",".join(pairs + [tail]) + ("." + fraction.rstrip("0") if fraction.rstrip("0") else "")


def lacs(v, signed=False):
    return "—" if v is None else f"{v/100000:+.1f}L" if signed else f"{v/100000:.2f}L"


def cricket_hit(changes):
    c = changes[0] if changes else None
    hit = cricket(changes)
    if hit:
        count, name = {6:(1,"1 SIX HIT"),4:(2,"2 FOURS HIT"),1:(3,"3 SINGLES HIT")}[hit["score"]]
        text = f"{hit['direction']} — {name} (" + ", ".join(lacs(v, True) for v in changes[:count]) + ")"
        return dict(signal_hit=True, cricket_badge_type="HIT", cricket_badge=name, cricket_score=text, direction=hit["direction"])
    if c is None:
        return dict(signal_hit=False, cricket_badge_type="UNAVAILABLE", cricket_badge="UNAVAILABLE", cricket_score="No comparable 3-min OI change", direction=None)
    direction = "BULLISH" if c>0 else "BEARISH" if c<0 else None
    if abs(c)>=600_000:
        name, count = "1/2 FOUR BUILDING",1
    elif abs(c)>=200_000 and len(changes)>1 and changes[1] is not None and abs(changes[1])>=200_000 and c*changes[1]>0:
        name, count = "2/3 SINGLES BUILDING",2
    elif abs(c)>=200_000:
        name, count = "1/3 SINGLE BUILDING",1
    else:
        return dict(signal_hit=False, cricket_badge_type="DOT_BALL", cricket_badge="DOT BALL", cricket_score=f"DOT BALL ({lacs(c,True)})", direction=None)
    return dict(signal_hit=False, cricket_badge_type="BUILDING", cricket_badge=name, cricket_score=name+" ("+", ".join(lacs(v,True) for v in changes[:count])+")", direction=direction)


def wall_at(row, side):
    values = (row or {}).get(side, [])
    return values[0] if values else None


def level_context(row, prev, direction):
    spot, support, resistance = row["spot"], wall_at(row,"support"), wall_at(row,"resistance")
    bull = direction == "BULLISH"
    if not direction or not support or not resistance:
        return None, None, None
    prior = wall_at(prev,"resistance" if bull else "support")
    crossed = prior is not None and (spot > prior["strike"] >= prev["spot"] if bull else spot < prior["strike"] <= prev["spot"])
    if crossed:
        return "Chhat Tooti" if bull else "Farsh Toota", prior, abs(spot-prior["strike"])
    # Retain a same-direction broken wall only if it is not now an active opposing >=10L wall.
    old = (prev or {}).get("break_context")
    opposing_wall = resistance if not bull else support
    if old and old.get("direction")==direction and (spot>old["wall"]["strike"] if bull else spot<old["wall"]["strike"]):
        if not opposing_wall or old["wall"]["strike"] != opposing_wall["strike"]:
            return old["setup"], old["wall"], abs(spot-old["wall"]["strike"])
    reversal = support if bull else resistance
    if row_e_wall_distance(reversal.get("distance"))<=30 and reversal["change"] is not None and reversal["change"]>0:
        return "Farsh Bounce" if bull else "Chhat Rejection", reversal, reversal["distance"]
    return None,None,None


def candidate(row, bull, mode, reference=None):
    spot=row["spot"]
    strike=math.floor(spot/50+.5)*50 if mode=="ATM" else (math.floor((spot-25)/50)*50 if bull else math.ceil((spot+25)/50)*50)
    contract=next((r for r in row["ladder"] if r["strike"]==strike),None)
    ltp=contract.get("call_ltp" if bull else "put_ltp") if contract else None
    target_wall=wall_at(row,"resistance" if bull else "support")
    target=target_wall["strike"] if target_wall else spot+(80 if bull else -80)
    if (bull and target<=spot) or (not bull and target>=spot):target=spot+(80 if bull else -80)
    return dict(strike=strike,side="CE" if bull else "PE",ltp=ltp,stop=reference["strike"]+(-20 if bull else 20) if reference else None,target=target)


def gate(status,label,detail):
    return dict(status=status,label=label,detail=detail)


def commentary(row, prev, hit, mode):
    s,r=wall_at(row,"support"),wall_at(row,"resistance")
    spot=row["spot"]; direction=hit["direction"]; bull=direction=="BULLISH"
    setup,reference,distance=level_context(row,prev,direction)
    broke=setup in ("Chhat Tooti","Farsh Toota")
    # A dot ball can still have a price-level event, but cannot open an entry window.
    price_setup,price_ref=setup,reference
    if direction is None:
        for d in ("BULLISH","BEARISH"):
            q,w,_=level_context(row,prev,d)
            if q:price_setup,price_ref=q,w;break
    if s and r:
        range_text=f"Active range {number(s['strike'])}–{number(r['strike'])}: Put OI {lacs(s['oi'])} ({number(s['distance'])} pts below), Call OI {lacs(r['oi'])} ({number(r['distance'])} pts above)." + (" Distant positional fallback used." if any(w.get('role')=='FALLBACK' for w in (s,r)) else " Both tactical walls within 150 pts.")
        distances=f"Support {number(s['distance'])} pts / resistance {number(r['distance'])} pts away."
    else:
        range_text="A ≥10L wall is missing on one or both sides; range incomplete."
        distances=range_text
    g1_detail = (
        f"Testing Chhat Resistance at {number(price_ref['strike'])} ({number(price_ref['distance'])} pts away)."
        if price_setup == "Chhat Rejection"
        else f"Testing Farsh Support at {number(price_ref['strike'])} ({number(price_ref['distance'])} pts away)."
        if price_setup == "Farsh Bounce"
        else f"{price_setup} at {number(price_ref['strike'])}."
        if price_ref
        else distances
    )
    g1=gate("PASS" if price_ref else "FAIL","Price level", g1_detail)
    g2=gate("PASS" if hit["signal_hit"] else "BUILDING" if hit["cricket_badge_type"]=="BUILDING" else "FAIL","Cricket signal",hit["cricket_score"])
    opposing=reference if broke else r if bull else s
    leg=next((x for x in row["ladder"] if opposing and x["strike"]==opposing["strike"]),None)
    change=leg.get("call_chg" if bull else "put_chg") if leg and direction else None
    unwind=change is not None and change<0
    net=row["difference"]; net_confirm=direction is not None and net is not None and (net if bull else -net)>=NET_CONFIRMATION
    both_strong=bool(s and r and s["change"] is not None and r["change"] is not None and s["change"]>=0 and r["change"]>=0)
    reaction=(unwind or net_confirm) and not (both_strong and not price_ref)
    g3=gate("PASS" if reaction else "NEUTRAL" if both_strong or direction is None or change is None else "FAIL","Wall OI reaction",
            (f"{'Call' if bull else 'Put'} unwinding {lacs(change,True)} at {number(opposing['strike'])}." if unwind and reaction else f"Directional net OI {lacs(net,True)} confirms setup (≥6L magnitude)." if net_confirm and reaction else "Both walls strengthening; no confirmed opposing unwind or directional net ≥6L." if both_strong else "Opposing unwind / directional net ≥6L not confirmed."))
    count=sum(g["status"]=="PASS" for g in (g1,g2,g3))
    t=stamp(row["time"]).astimezone(IST); nxt=t+timedelta(minutes=3); last=t-timedelta(minutes=3)
    window=lambda a,b:f"{a:%H:%M}–{b:%H:%M} IST"
    prop_bull = bull if direction is not None else ((s["distance"] <= r["distance"]) if (s and r) else bool(s) or ((net or 0) >= 0))
    prior_wall=wall_at(prev,"resistance" if prop_bull else "support") or (r if prop_bull else s)
    contract=candidate(row,prop_bull,mode,reference or (s if prop_bull else r) or prior_wall)
    c_extra = contract or {}
    cname=f"NIFTY {number(contract['strike'])} {contract['side']}" if contract else "candidate contract"
    sl=number(contract["stop"]) if contract else "—"; target=number(contract["target"]) if contract else "—"
    sig_sc = row["signal"]["score"] if row.get("signal") else 0
    action=dict(action="NO TRADE / WAIT",confidence=None,reason="Observing — wait for ≥10L wall test + Score 4/6 signal.",**c_extra)
    stage="SIDEWAYS / DO NOT ENTER"; candle="No entry candle active"
    rule=range_text+" Ignore intra-range wicks."; execution=f"Stay flat — proposed strike {cname} (LTP ₹{contract['ltp']:.2f}) if setup forms." if contract and contract.get("ltp") else "Stay flat — wait for cricket momentum and a ≥10L wall test."
    note="Strict range | "+hit["cricket_badge"]
    if hit["cricket_badge_type"]=="UNAVAILABLE":
        note="No comparable three-minute OI change yet"; rule="Comparison unavailable (opening row, range/expiry change, gap or missing fields)."
    elif hit["cricket_badge_type"]=="BUILDING":
        stage="TRADE NEARING · GET READY"; candle="Watch "+window(t,nxt);rule=f"Momentum building ({hit['cricket_score']}). Pre-stage {cname}; do not enter until Score 4/6 passes.";execution=f"Pre-stage {cname} (LTP ₹{contract['ltp']:.2f}) | Spot SL {sl} | Target {target}. Wait for signal pass at {nxt:%H:%M}." if contract and contract.get("ltp") else f"Wait for the {nxt:%H:%M} snapshot.";note=hit["cricket_badge"]+" | Trade nearing";action=dict(action="TRADE NEARING · GET READY",confidence="PRE-ALERT",reason=f"Trade nearing ({hit['cricket_score']}) — pre-stage {cname}, do not enter until signal passes",**c_extra)
    elif hit["signal_hit"] and broke and distance>ENTRY_DISTANCE:
        stage="LATE / DO NOT CHASE";candle=f"Initial break at {number(reference['strike'])}";rule=f"Spot {number(spot)} is {number(distance)} pts past {number(reference['strike'])}. Late entry risks a pullback.";execution=f"Wait for retest near {number(reference['strike'])}; proposed strike {cname}.";note=f"{setup} {number(reference['strike'])} | Late, do not chase";action=dict(action="TRADE NEARING · GET READY",confidence="LOW",reason=rule,**c_extra)
    pcr_val = row.get("pcr")
    pcr_reason = row_e_pcr_reason(pcr_val, bull)
    pcr_ok = pcr_reason is None
    if hit["signal_hit"] and setup and count==3 and row_e_wall_distance(distance)<=ROW_E_MAX_WALL_DISTANCE and sig_sc in (1,4,6) and pcr_ok and contract and contract["ltp"] is not None and contract["ltp"]>0:
        stage="ENTRY WINDOW OPEN";candle="Snapshot setup: "+window(last,t);rule=f"Snapshot {setup} at {number(reference['strike'])}; verify completed 3-min candle body close on chart (skip wicks).";execution=f"Conditional {'BUY CE' if bull else 'BUY PE'} {cname} (LTP ₹{contract['ltp']:.2f}) | Spot SL {sl} (No Trail on 1 lot; book 50% at +25p on 2 lots) | Target {target} (15:15 exit).";note=f"{setup} {number(reference['strike'])} | Confirm candle close";action=dict(action="BUY CALL (CE)" if bull else "BUY PUT (PE)",confidence="HIGH CONFIDENCE" if unwind else "MEDIUM CONFIDENCE",reason=f"{setup}: {number(reference['strike'])} + {row['signal']['label']}"+(" + Call Unwinding" if bull and unwind else " + Put Unwinding" if unwind else " + Net OI confirmation")+" · confirm 3-min candle body close",**contract)
    elif hit["signal_hit"] and (prior_wall or reference):
        close=bool((prior_wall and abs(spot-prior_wall["strike"])<=30) or (reference is not None and distance<=30))
        stage="TRADE NEARING · GET READY" if close else "SIGNAL HIT / WAIT FOR LEVEL"
        candle=("Trigger Candle: " if close else "Watch ")+window(t,nxt)
        check=("above " if bull else "below ")+number((reference or prior_wall)["strike"])
        why_wait = "Fresh PCR observation required" if pcr_reason in ("pcr_missing", "pcr_invalid") else f"Counter-macro PCR ({number(pcr_val)}) — requires {'PCR ≥ 0.90' if bull else 'PCR ≤ 1.15'}" if (count==3 and row_e_wall_distance(distance)<=ROW_E_MAX_WALL_DISTANCE and not pcr_ok) else f"Wait for ≤20p wall test + 3m body close {check}"
        rule=f"Trade nearing: {why_wait}. Pre-stage {cname}; do not buy until signal passes."
        execution=f"Pre-stage {cname} (LTP ₹{contract['ltp']:.2f}) | Spot SL {sl} | Target {target}." if contract and contract.get("ltp") else f"Watch {cname}; review at {nxt:%H:%M}.";note=hit["cricket_badge"]+" | Trade nearing"
        action=dict(action="TRADE NEARING · GET READY",confidence="PRE-ALERT" if close else "LOW",reason=f"Trade nearing ({row['signal']['label']}) — {why_wait}",**c_extra)
    if (t.hour, t.minute) < ROW_E_ENTRY_START:
        stage="EARLY SESSION — WAIT UNTIL 09:30";candle="No entry before 09:30 IST"; execution="Observe only until 09:30 IST; opening volatility guard.";note="Early session | Wait until 09:30";action=dict(action="NO TRADE / WAIT",confidence="PRE-OPEN",reason="EARLY SESSION — Wait until 09:30 AM IST (proposed strike shown below)",**c_extra)
    if not row_e_entry_window(t) and (t.hour, t.minute) >= ROW_E_ENTRY_CUTOFF and t.hour*60+t.minute<930:
        stage="AFTER 14:00 IST CUTOFF";candle="Prime entry window ended at 14:00 IST";execution="No new entries after 14:00 IST — manage existing trades only.";note="After 14:00 cutoff | Observe only";action=dict(action="NO TRADE / WAIT",confidence="CUTOFF",reason="After 14:00 IST prime cutoff — no new entries (proposed strike for reference only)",**c_extra)
    if t.hour*60+t.minute>=930:
        stage="SESSION END / DO NOT ENTER";candle="No entry candle active";execution="Session close — historical review only.";note="Session end | Historical review only";action=dict(action="NO TRADE / WAIT",confidence=None,reason="Session closed",**c_extra)
    if not s or not r:
        stage="SIDEWAYS / DO NOT ENTER";candle="No entry candle active";rule=range_text;execution="Wait for valid ≥10L levels on both sides.";note="Missing ≥10L walls | Wait for confirmation";action=dict(action="NO TRADE / WAIT",confidence=None,reason="Wait for valid ≥10L levels on both sides.",**c_extra)
    if pcr_reason in ("pcr_missing", "pcr_invalid"):
        action["eligibility_reason"] = pcr_reason
        if hit["signal_hit"] and setup and count == 3 and row_e_entry_window(t) and s and r:
            action["reason"] = "Fresh PCR observation required"
    reason=f"{count}/3 gates passed. {execution}"
    return dict(**hit, gate_1_level=g1,gate_2_signal=g2,gate_3_oi_reaction=g3,gates_passed_count=count,
                candle_execution_guide=dict(stage_badge=stage,target_candle_window=candle,chart_rule=rule,execution_action=execution, candle_close_verified=False),
                market_range_details=range_text+f" PCR {number(row.get('pcr'))}; net 3-strike diff {lacs(net,True)}.",
                bullish_next_step=f"BUY CE (conditional): Chhat Tooti above {number(r['strike']) if r else 'a ≥10L resistance'} or Farsh bounce within 30 pts; bullish hit + OI reaction + verified candle close.",
                bearish_next_step=f"BUY PE (conditional): Farsh Toota below {number(s['strike']) if s else 'a ≥10L support'} or Chhat rejection within 30 pts; bearish hit + OI reaction + verified candle close.",
                why_trade_decision=reason,table_note=note,recommendation=action)


def recommendation(row, prev, mode="ITM"):
    hit=cricket_hit([row.get("change")])
    if row.get("signal"):
        hit.update(signal_hit=True,cricket_badge_type="HIT",direction=row["signal"]["direction"],cricket_badge={6:"1 SIX HIT",4:"2 FOURS HIT",1:"3 SINGLES HIT"}[row["signal"]["score"]])
        hit["cricket_score"]=row["signal"]["label"]
    return commentary(row,prev,hit,mode)["recommendation"]


def consecutive(row, prev):
    return bool(prev and prev["base"]==row["base"] and prev["expiry"]==row["expiry"] and stamp(row["time"])-stamp(prev["time"])==timedelta(minutes=3))


def market_outlook(row, prev, hit, snapshot_count):
    """Display-only conditional outlook; never changes the existing trade gates."""
    s,r=wall_at(row,"support"),wall_at(row,"resistance")
    spot=row["spot"]
    def result(label,tone,outlook):
        return dict(market_bias=dict(label=label,tone=tone),outlook_ahead=outlook)
    sup=number(s["strike"]) if s else "support unavailable"
    res=number(r["strike"]) if r else "resistance unavailable"
    t=stamp(row["time"]).astimezone(IST)
    if t.hour*60+t.minute<570 or snapshot_count<2:
        return result("OPENING WARMUP (Wait until 09:30)","WARMUP",
            f"Opening spreads and initial >10L walls are still forming ({sup} vs {res}). Wait until 09:30 AM IST and at least two snapshots for reliable 3-minute velocity.")
    if not s or not r:
        return result("CHOPPY / RANGE-BOUND","CHOPPY","A qualifying wall is missing; wait for both ≥10L levels and comparable OI before assessing either direction.")
    def target(bull, beyond):
        key="call_oi" if bull else "put_oi"
        eligible=[x["strike"] for x in row["ladder"] if x.get(key) is not None and x[key]>=WALL
                  and (x["strike"]>beyond if bull else x["strike"]<beyond)]
        return number(min(eligible) if bull else max(eligible)) if eligible else number(beyond+(80 if bull else -80))+" (80-pt fallback)"
    for bull in (True,False):
        direction="BULLISH" if bull else "BEARISH"
        setup,wall,_=level_context(row,prev,direction)
        if hit["signal_hit"] and hit["direction"]==direction and setup==("Chhat Tooti" if bull else "Farsh Toota"):
            broken=number(wall["strike"]); sl=number(wall["strike"]+(-20 if bull else 20))
            dest=target(bull,max(spot,wall["strike"]) if bull else min(spot,wall["strike"]))
            if bull:
                return result("BULLISH BREAKOUT ACTIVE",direction,f"Bullish snapshot breakout active above {broken}. Holding above {sl} favors continuation toward {dest}; slipping back below {sl} invalidates the breakout. Verify the 3-min candle close.")
            return result("BEARISH BREAKDOWN ACTIVE",direction,f"Bearish snapshot breakdown active below {broken}. Staying below {sl} favors continuation toward {dest}; reclaiming {sl} invalidates the breakdown. Verify the 3-min candle close.")
    c=row.get("change") if prev else None
    p=prev.get("change") if prev else None
    inside=s["strike"]<=spot<=r["strike"]
    flipped=c is not None and p is not None and c*p<0
    strong=all(w.get("change") is not None and w["change"]>0 for w in (s,r))
    choppy=inside and strong and (hit["cricket_badge_type"]=="DOT_BALL" or flipped)
    bull=inside and ((hit["cricket_badge_type"]=="BUILDING" and hit["direction"]=="BULLISH") or (r["change"] is not None and r["change"]<0))
    bear=inside and ((hit["cricket_badge_type"]=="BUILDING" and hit["direction"]=="BEARISH") or (s["change"] is not None and s["change"]<0))
    if not choppy and bull and not bear:
        return result("BULLISH MOMENTUM BUILDING","BULLISH",f"Bullish pressure is building ({hit['cricket_score']}), testing {res} ({number(r['distance'])} pts above). A 3-min close above {res} opens a move toward {target(True,r['strike'])}; failure to break keeps price range-bound toward {sup}.")
    if not choppy and bear and not bull:
        return result("BEARISH MOMENTUM BUILDING","BEARISH",f"Bearish pressure is building ({hit['cricket_score']}), pressing against {sup} ({number(s['distance'])} pts below). A 3-min close below {sup} opens a move toward {target(False,s['strike'])}; holding {sup} favors a bounce back toward {res}.")
    reason="conflicting 3-min OI shifts" if choppy or (bull and bear) else "no confirmed directional breakout"
    return result("CHOPPY / RANGE-BOUND","CHOPPY",f"Nifty is between {sup} ({lacs(s['oi'])}) and {res} ({lacs(r['oi'])}) with {reason}. Expect sideways chop until either {res} or {sup} breaks on a 3-min close.")


def base_guidance(base,spot,bases):
    if base is None or spot is None:
        return None
    distance=max(base-spot,spot-(base+100),0)
    new=math.floor(spot/100)*100
    if distance==0:
        return dict(tone="INSIDE",distance=0,label="Spot inside locked range",suggested_base=None,can_shift=False)
    if distance<100:
        return dict(tone="KEEP",distance=distance,label=f"Spot {number(distance)} pts outside — Keep {number(base)}–{number(base+100)} locked to track wall unwinding",suggested_base=None,can_shift=False)
    return dict(tone="SHIFT",distance=distance,label=f"Spot {number(distance)} pts outside — Recommended: Shift Base Strike to {number(new)}–{number(new+100)}",suggested_base=new,can_shift=new in bases)


def enrich(row, rows):
    for side, leg in (("support","put"),("resistance","call")):
        walls=zones(row["ladder"],row["spot"],leg)
        row[side]=walls
        row["active_"+side]=walls[0] if walls else None
        row["major_"+side]=walls[1] if len(walls)>1 else None
    prev=rows[-1] if rows and consecutive(row,rows[-1]) else None
    changes=[row["change"] if prev else None]
    if prev:
        changes.append(prev["change"])
        if len(rows)>1 and consecutive(prev,rows[-2]):changes.append(rows[-2]["change"])
    row["signal"]=cricket(changes)
    hit=cricket_hit(changes)
    setup,wall,_=level_context(row,prev,hit["direction"])
    row["break_context"]=dict(direction=hit["direction"],setup=setup,wall=wall) if setup in ("Farsh Toota","Chhat Tooti") else None
    row["market_commentary"]=commentary(row,prev,hit,"ITM")
    row["market_commentary_atm"]=commentary(row,prev,hit,"ATM")
    outlook=market_outlook(row,prev,hit,len(rows)+1)
    row.update(outlook)
    row["market_commentary"].update(outlook)
    row["market_commentary_atm"].update(outlook)
    row["recommendations"]={"ITM":row["market_commentary"]["recommendation"],"ATM":row["market_commentary_atm"]["recommendation"]}
    row.update(cricket_score=hit["cricket_score"],candle_action=row["market_commentary"]["candle_execution_guide"]["stage_badge"],table_note=row["market_commentary"]["table_note"],commentary_schema=COMMENTARY_SCHEMA)
    return row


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
    return enrich(row, rows)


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

    def archive_path(self, day):
        if date.fromisoformat(day).isoformat()!=day:
            raise ValueError("Invalid IST date")
        return self.path.with_name(f"{self.path.stem}_{day}.json")

    def available_dates(self):
        days=set()
        if self.path.exists():
            current=json.loads(self.path.read_text()).get("date")
            if current:
                self.archive_path(current)
                days.add(current)
        for p in self.path.parent.glob(self.path.stem+"_*.json"):
            day=p.stem[len(self.path.stem)+1:]
            try:
                if p.is_file() and not p.is_symlink() and self.archive_path(day)==p:
                    days.add(day)
            except ValueError:
                continue
        return sorted(days,reverse=True)

    def migrate(self,state):
        if any(r.get("commentary_schema") != COMMENTARY_SCHEMA for r in state["rows"]):
            earlier=[]
            for row in state["rows"]:
                enrich(row,earlier)
                earlier.append(row)
            return True
        return False

    def load(self, at, persist_migration=False):
        day = clock(at).date().isoformat()
        state = json.loads(self.path.read_text()) if self.path.exists() else {}
        if state.get("date") != day:
            if persist_migration and state.get("date"):
                old=state["date"]
                if old>=day:
                    raise ValueError("History date ahead of IST session")
                archive=self.archive_path(old)
                if archive.exists():
                    if archive.is_symlink() or json.loads(archive.read_text())!=state:
                        raise ValueError("Existing daily archive differs; refusing overwrite")
                else:
                    self.save(state,path=archive)
            return {"date": day, "base": None, "rows": []}
        if self.migrate(state) and persist_migration:
            self.save(state)
        return state

    def replay(self, day, at=None):
        at=clock(at)
        path=self.archive_path(day)
        if day>=at.date().isoformat():
            raise ValueError("Replay requires a previous IST date")
        with self.locked():
            state=json.loads(self.path.read_text()) if self.path.exists() else {}
            if state.get("date")!=day:
                if not path.is_file() or path.is_symlink():
                    raise FileNotFoundError("Date not archived")
                state=json.loads(path.read_text())
            if state.get("date")!=day:
                raise ValueError("Archive date mismatch")
            self.migrate(state)
            return self.view(state,at,"REPLAY")

    def save(self, state, path=None):
        path=path or self.path
        fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".three-strike-")
        try:
            with os.fdopen(fd, "w") as f:
                json.dump(state, f, allow_nan=False, separators=(",", ":"))
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, path)
        finally:
            if os.path.exists(tmp):
                os.unlink(tmp)

    def capture(self, engine, at=None, base=None):
        at = clock(at)
        with self.locked():
            state = self.load(at, persist_migration=True)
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
            # Additive evidence: failure cannot alter the existing Row E data.
            from . import nifty_oi_quadrant_v1 as q
            new=state["rows"][-1]
            try:
                with engine.connect() as conn:
                    new["quadrants"]=q.evidence(q.records(conn.exec_driver_sql,new,at),new,at)
            except Exception:
                new["quadrants"]={"version":q.VERSION,"traded":q.unavailable(None,None,"READ_UNAVAILABLE"),
                                  "opposing_wall":q.unavailable(None,None,"READ_UNAVAILABLE")}
            self.save(state)
            return self.view(state, at)

    def view(self, state, at, reason=None):
        latest = state["rows"][-1] if state["rows"] else None
        if reason is None:
            reason = "MARKET_CLOSED" if not market_open(at) else "STALE_OR_MISSING_PCR_DATA" if (
                not latest or not 0 <= (at - stamp(latest["observed_at"])).total_seconds() <= MAX_AGE) else "AVAILABLE"
        return {"date": state["date"], "base": state["base"], "status": reason,
                "latest": latest, "market_commentary": latest.get("market_commentary") if latest else None, "rows": list(reversed(state["rows"])),
                "outside_range": bool(latest and not state["base"] <= latest["spot"] <= state["base"]+100),
                "base_guidance": base_guidance(state["base"],latest["spot"],latest.get("bases",[])) if latest else None,
                "available_dates": self.available_dates(), "replay": reason=="REPLAY"}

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
