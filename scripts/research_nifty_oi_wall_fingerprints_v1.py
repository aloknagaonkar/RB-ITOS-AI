"""Read-only second stage of wall discovery. Report inputs only; no trading or DB access."""
import argparse
from collections import Counter, defaultdict
from datetime import date, datetime
import json
import math
from pathlib import Path
from statistics import median

MODEL = "NIFTY_OI_WALL_FINGERPRINT_DISCOVERY_V1"
SOURCE = "NIFTY_OI_WALL_REACTION_DISCOVERY_V1"
KNOWN_DAYS = {"2026-12-07","2026-12-11","2026-12-18","2026-12-23","2026-12-29"}
CUTOFF = "2026-12-01"
HORIZONS = (5, 15, 30, 60)
THRESHOLD = 20
MIN_DEV = 10
MIN_DAYS = 5

def num(x):
    return isinstance(x, (int,float)) and not isinstance(x,bool) and math.isfinite(x)

def cohort(day):
    if day in KNOWN_DAYS:
        return "KNOWN_EXAMPLES"
    return "DEVELOPMENT" if day < CUTOFF else "LATER_RETROSPECTIVE"

def setup(r):
    prev = r.get("previous_close_signed_distance")
    close = r["reaction"]["close_signed_distance"]
    spot = r.get("spot_signed_distance")
    if not all(num(x) for x in (prev, close, spot)):
        return "MISSING_CONTEXT"
    if prev <= 0:
        return "ALREADY_AT_OR_BEYOND"
    if close > 0 and spot > 0:
        return "HOLD"
    if close < 0 and spot < 0:
        return "BREAK"
    return "DISAGREEMENT_OR_AT_WALL"

def state(delta):
    return "MISSING" if not num(delta) else "UP" if delta > 0 else "DOWN" if delta < 0 else "FLAT"

def fixed_changes(r, offset):
    """Fixed strike and expiry; offsets at/before contact only. No wall substitution."""
    if offset >= 0:
        raise ValueError("FUTURE_FEATURE")
    def valid(x):
        return (x.get("fixed_strike") == r["wall_strike"]
                and x.get("expiry") == r["expiry"]
                and datetime.fromisoformat(x["observed_at"]) <= datetime.fromisoformat(r["quote_received_at"]))
    trace = {x["offset_min"]:x for x in r["trace"] if x["offset_min"] <= 0 and valid(x)}
    a = trace.get(0,{}).get("fixed_leg",{})
    b = trace.get(offset,{}).get("fixed_leg",{})
    out = {}
    for k in ("call_oi","put_oi","call_ltp","put_ltp"):
        v,w = a.get(k),b.get(k)
        out[k] = v-w if num(v) and num(w) else None
    return out

def features(r):
    kind = r["kind"]
    sign = 1 if kind == "FARSH" else -1
    direction = sign if setup(r) == "HOLD" else -sign
    legs = r["quadrants"]
    wall = "put_at_wall" if kind == "FARSH" else "call_at_wall"
    other = "call_at_wall" if kind == "FARSH" else "put_at_wall"
    d3, d9 = fixed_changes(r,-3), fixed_changes(r,-9)
    key = "put_oi" if kind == "FARSH" else "call_oi"
    opposing = "call_oi" if kind == "FARSH" else "put_oi"
    flow = r.get("flow_changes") or []
    cr = (r.get("signal") or {}).get("direction")
    net = r.get("net_oi")
    p = r.get("pcr")
    mood = lambda x: "MISSING" if not num(x) else "ALIGNED" if direction*x>0 else "OPPOSED" if direction*x<0 else "FLAT"
    shift = r.get("wall_shift")
    return {
        "wall_quadrant":legs[wall].get("quadrant","UNAVAILABLE"),
        "opposite_quadrant":legs[other].get("quadrant","UNAVAILABLE"),
        # This ITM leg was captured for reversal, never for continuation.
        "reversal_itm":legs["candidate_itm"].get("quadrant","UNAVAILABLE"),
        "wall_oi_3":state(d3[key]),"wall_oi_9":state(d9[key]),
        "opposite_oi_3":state(d3[opposing]),
        "flow":mood(flow[0] if flow else None),"net":mood(net),
        "cricket":"MISSING" if cr is None else "ALIGNED" if cr==("BULLISH" if direction==1 else "BEARISH") else "OPPOSED" if cr in ("BULLISH","BEARISH") else "NEUTRAL",
        "pcr":"MISSING" if not num(p) else "LT_090" if p<.9 else "090_TO_115" if p<=1.15 else "GT_115",
        "wall_shift":"MISSING" if not num(shift) else "SAME" if shift==0 else "UP" if shift>0 else "DOWN",
        "body":"ALIGNED" if r["reaction"]["color"]==("GREEN" if direction==1 else "RED") else "OPPOSED" if r["reaction"]["color"] in ("GREEN","RED") else "DOJI",
    }

def outcome(r,h,threshold=THRESHOLD):
    """Label endpoint only; no claim of first target hit or a trade fill."""
    v=r["outcomes"].get(str(h))
    if not v or not num(v.get("points")):
        return "MISSING"
    s=setup(r)
    p=v["points"]; wall=r["spot_signed_distance"]+p
    if s=="HOLD":
        if p>=threshold and wall>0:return "REVERSAL_FOLLOWTHROUGH"
        if p<=-threshold and wall<0:return "HOLD_FAILED_BREAK"
    elif s=="BREAK":
        if p<=-threshold and wall<0:return "BREAK_FOLLOWTHROUGH"
        if p>=threshold and wall>0:return "FALSE_BREAK_RECLAIM"
    return "OTHER"

def metrics(rows,h):
    labels=Counter(outcome(r,h) for r in rows)
    ps=[r["outcomes"][str(h)]["points"]*(1 if setup(r)=="HOLD" else -1)
        for r in rows if outcome(r,h)!="MISSING"]
    success=labels["REVERSAL_FOLLOWTHROUGH"]+labels["BREAK_FOLLOWTHROUGH"]
    failure=labels["HOLD_FAILED_BREAK"]+labels["FALSE_BREAK_RECLAIM"]
    return dict(n=len(rows),days=len({r["time"][:10] for r in rows}),covered=len(ps),
                success=success,failure=failure,other=labels["OTHER"],missing=labels["MISSING"],
                success_pct=round(100*success/len(ps),2) if ps else None,
                failure_pct=round(100*failure/len(ps),2) if ps else None,
                median_directional_points=round(median(ps),2) if ps else None,
                labels=dict(labels))

def groups(rows):
    result=defaultdict(list)
    for r in rows:
        s=setup(r)
        if s not in ("HOLD","BREAK"):continue
        f=features(r); root=r["kind"]+"|"+s
        result[root+"|ALL"].append(r)
        for k,v in f.items():
            if k=="reversal_itm" and s=="BREAK":continue
            result[root+"|"+k+"="+v].append(r)
        for fields in (("wall_quadrant","opposite_quadrant"),
                       ("wall_oi_3","wall_oi_9"),
                       ("wall_oi_3","opposite_oi_3","flow"),
                       ("wall_quadrant","opposite_quadrant","flow")):
            result[root+"|"+";".join(k+"="+f[k] for k in fields)].append(r)
        if s=="HOLD":
            fields=("wall_quadrant","opposite_quadrant","reversal_itm")
            result[root+"|"+";".join(k+"="+f[k] for k in fields)].append(r)
    return result

def trace_example(r):
    return dict(time=r["time"],kind=r["kind"],setup=setup(r),wall=r["wall_strike"],spot=r["spot"],
                expiry=r["expiry"],reaction=r["reaction"],features=features(r),quadrants=r["quadrants"],
                outcome30=outcome(r,30),outcomes=r["outcomes"],trace=r["trace"])

def read(source):
    meta=json.loads((source/"summary.json").read_text())
    if (meta.get("model")!=SOURCE or meta.get("observation_only") is not True
        or meta.get("broker_execution_enabled") is not False or meta.get("trade_simulation") is not False):
        raise ValueError("UNEXPECTED_SOURCE_REPORT")
    rows=[]; total=Counter(); dates=meta["accepted_dates"]
    if len(dates)!=len(set(dates)) or not dates:
        raise ValueError("INVALID_DATES")
    for d in dates:
        if date.fromisoformat(d).isoformat()!=d:raise ValueError("INVALID_DATE")
        payload=json.loads((source/(d+".json")).read_text())
        if payload["day"]!=d:raise ValueError("DAY_MISMATCH")
        counts=Counter(r["kind"] for r in payload["contacts"])
        for k in ("FARSH","CHHAT"):
            if counts[k]!=payload["coverage"].get(k+"_contacts",0):raise ValueError("CONTACT_COUNT_MISMATCH")
        total.update(counts)
        for r in payload["contacts"]:
            if r["time"][:10]!=d or r["kind"] not in ("FARSH","CHHAT"):raise ValueError("ROW_MISMATCH")
            if r["episode_first"]:rows.append(r)
    for k in ("FARSH","CHHAT"):
        if total[k]!=meta["coverage"].get(k+"_contacts",0):raise ValueError("TOTAL_MISMATCH")
        if sum(r["kind"]==k for r in rows)!=meta["first_contacts"][k+"|all"]["contacts"]:raise ValueError("EPISODE_COUNT_MISMATCH")
    return meta,sorted(rows,key=lambda r:(r["time"],r["kind"],r["wall_strike"]))

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--source",type=Path,required=True);p.add_argument("--report",type=Path,required=True)
    a=p.parse_args();source=a.source.resolve();target=a.report.resolve()
    if target==source or source in target.parents:raise ValueError("OUTPUT_MUST_BE_SEPARATE")
    meta,rows=read(source)
    split={s:[r for r in rows if cohort(r["time"][:10])==s] for s in ("DEVELOPMENT","LATER_RETROSPECTIVE","KNOWN_EXAMPLES")}
    cohort_groups={s:groups(v) for s,v in split.items()}
    result={"model":MODEL,"source":str(source),"observation_only":True,"broker_execution_enabled":False,
            "trade_simulation":False,"threshold_points":THRESHOLD,"chronological_check_not_unseen":True,
            "cohorts":{s:sorted({r["time"][:10] for r in v}) for s,v in split.items()},
            "setup_counts":{s:dict(Counter(r["kind"]+"|"+setup(r) for r in v)) for s,v in split.items()},
            "groups":{},"examples":[]}
    keys=sorted(set().union(*(set(g) for g in cohort_groups.values())))
    for k in keys:
        result["groups"][k]={s:{str(h):metrics(g.get(k,[]),h) for h in HORIZONS} for s,g in cohort_groups.items()}
    for s,rs in split.items():
        print("COHORT",s,len(result["cohorts"][s]),len(rs),json.dumps(result["setup_counts"][s],sort_keys=True))
    for root in ("FARSH|HOLD","CHHAT|HOLD","FARSH|BREAK","CHHAT|BREAK"):
        base=result["groups"].get(root+"|ALL",{})
        if base:print("BASELINE",root,json.dumps({s:{h:m for h,m in v.items() if h in ("15","30")} for s,v in base.items()},separators=(",",":")))
        # Print every sufficiently represented joint quadrant or OI-flow group, lexicographically.
        # Suppression is based only on development counts, never on later outcomes.
        for k,g in result["groups"].items():
            if not k.startswith(root+"|") or ";" not in k:continue
            d=g["DEVELOPMENT"]["30"]
            if d["covered"]<MIN_DEV or d["days"]<MIN_DAYS:continue
            print("JOINT",k,json.dumps({s:{x:v["30"][x] for x in ("covered","days","success","failure","other","success_pct","median_directional_points")} for s,v in g.items()},separators=(",",":")))
        for label in (("REVERSAL_FOLLOWTHROUGH","HOLD_FAILED_BREAK") if root.endswith("HOLD") else ("BREAK_FOLLOWTHROUGH","FALSE_BREAK_RECLAIM")):
            # Chronologically earliest later comparison example, not the largest move.
            candidates=[r for r in split["LATER_RETROSPECTIVE"] if r["kind"]+"|"+setup(r)==root and outcome(r,30)==label]
            if candidates:
                ex=trace_example(candidates[0]);result["examples"].append(ex)
                print("EXAMPLE",json.dumps({k:ex[k] for k in ("time","kind","setup","wall","spot","features","outcome30")},separators=(",",":")))
    target.mkdir(parents=True,exist_ok=False)
    (target/"summary.json").write_text(json.dumps(result,indent=2,allow_nan=False))
    print("READ_ONLY_WALL_FINGERPRINT_COMPLETE",target)

if __name__=="__main__":main()
