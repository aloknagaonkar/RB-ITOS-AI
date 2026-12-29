"""Read-only formation sequences from the verified wall-discovery report.
No broker, database, live-state or trade simulation. Historical cohorts already inspected.
"""
import argparse
from collections import Counter, defaultdict
from datetime import datetime, timedelta
import hashlib
import json
from pathlib import Path
from statistics import median
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
import research_nifty_oi_wall_fingerprints_v1 as f

MODEL = "NIFTY_OI_WALL_FORMATION_V1"
COHORTS = ("DEVELOPMENT", "LATER_RETROSPECTIVE", "KNOWN_EXAMPLES")
ROOTS = ("FARSH|HOLD", "CHHAT|HOLD", "FARSH|BREAK", "CHHAT|BREAK")
OFFSETS = (-15, -12, -9, -6, -3, 0, 3, 6, 9)
PRE = (-9, -6, -3, 0)
SOURCE_PIN = "ca43c7f76ae3973359a10fb15e381e7cb9063a4f878ac6e292b34bf1ae486975"

def stamp(x):
    t = datetime.fromisoformat(x)
    if t.utcoffset() is None:
        raise ValueError("NAIVE_TIMESTAMP")
    return t

def trace_points(r, future=False):
    """Reject invalid identity, ambiguous duplicates, misaligned or noncausal snapshots."""
    boundary = stamp(r["time"])
    decision = stamp(r["quote_received_at"])
    selected = defaultdict(list)
    for x in r["trace"]:
        o = x.get("offset_min")
        if o not in OFFSETS or (o > 0 and not future):
            continue
        if x.get("fixed_strike") != r["wall_strike"] or x.get("expiry") != r["expiry"]:
            continue
        try:
            at = stamp(x["observed_at"])
            expected = boundary + timedelta(minutes=o)
            if "time" in x and stamp(x["time"]) != expected:
                continue
            if not expected <= at <= expected + timedelta(seconds=60):
                continue
            if (o <= 0 and at > decision) or (o > 0 and at <= decision):
                continue
        except (TypeError, KeyError, ValueError):
            continue
        selected[o].append(x)
    return {o:xs[0] for o,xs in selected.items() if len(xs)==1}

def delta(a,b,k):
    x = a.get("fixed_leg",{}).get(k)
    y = b.get("fixed_leg",{}).get(k)
    return y-x if f.num(x) and f.num(y) else None

def quadrant(dp,do):
    if not (f.num(dp) and f.num(do)):return "MISSING"
    if dp==0 or do==0:return "FLAT"
    if dp>0:return "LONG_BUILDUP" if do>0 else "SHORT_COVERING"
    return "SHORT_BUILDUP" if do>0 else "LONG_UNWINDING"

def interval(points,start,end):
    a,b=points.get(start),points.get(end)
    if not a or not b:
        return None
    if stamp(a["observed_at"])>=stamp(b["observed_at"]):
        return None
    out={}
    for leg in ("call","put"):
        do=delta(a,b,leg+"_oi"); dp=delta(a,b,leg+"_ltp")
        out[leg]={"oi_delta":do,"premium_delta":dp,"quadrant":quadrant(dp,do)}
    out["spot_delta"]=b["spot"]-a["spot"] if f.num(a.get("spot")) and f.num(b.get("spot")) else None
    return out

def sequence(r):
    """Precontact features only. The future trace cannot enter this function."""
    p=trace_points(r)
    wall="put" if r["kind"]=="FARSH" else "call"
    opp="call" if wall=="put" else "put"
    side=1 if r["kind"]=="FARSH" else -1
    sense=side if f.setup(r)=="HOLD" else -side
    intervals=[interval(p,a,b) for a,b in zip(PRE,PRE[1:])]
    w=[x[wall]["oi_delta"] if x else None for x in intervals]
    o=[x[opp]["oi_delta"] if x else None for x in intervals]
    def persist(xs,s):
        return "MISSING" if not all(f.num(x) for x in xs) else "YES" if sum(s*x>0 for x in xs)>=2 else "NO"
    wall_key="support" if wall=="put" else "resistance"
    strikes=[(p.get(i,{}).get(wall_key) or {}).get("strike") for i in PRE]
    stable="MISSING" if not all(f.num(x) for x in strikes) else "YES" if all(x==r["wall_strike"] for x in strikes) else "NO"
    flow=r.get("flow_changes") or []
    # latest first, exactly the recorded locked-basket series; not total session OI
    flow_persist=persist(list(flow[:3]),sense) if len(flow)>=3 else "MISSING"
    sig=f.features(dict(r,trace=list(p.values())))
    full=all(i in p and all(f.num(p[i].get("fixed_leg",{}).get(k)) for k in ("call_oi","put_oi","call_ltp","put_ltp")) for i in PRE)
    prior=p.get(-9,{}).get("spot")
    move=sense*(r["spot"]-prior) if f.num(prior) and f.num(r.get("spot")) else None
    return {"valid_offsets":sorted(p),"complete_9m":full,
            "wall_oi_rise_2of3":persist(w,1),"wall_oi_fall_2of3":persist(w,-1),
            "opposite_oi_rise_2of3":persist(o,1),"opposite_oi_fall_2of3":persist(o,-1),
            "wall_stayed_same_9m":stable,"flow_aligned_2of3":flow_persist,
            "directional_approach_points_9m":move,
            "wall_quadrants":[x[wall]["quadrant"] if x else "MISSING" for x in intervals],
            "opposite_quadrants":[x[opp]["quadrant"] if x else "MISSING" for x in intervals],
            "intervals":intervals,"contact_features":sig}

def variants(r,s):
    """Fixed hypotheses, not optimized levels. Missing is never an admitted test."""
    v=s["contact_features"]; root=r["kind"]+"|"+f.setup(r)
    a=(v["wall_quadrant"],v["opposite_quadrant"],v["flow"])
    result=["ALL_CONTACTS"]
    if s["complete_9m"]:result.append("TRACE_COMPLETE_9M")
    if root=="FARSH|HOLD" and a==("LONG_BUILDUP","SHORT_BUILDUP","ALIGNED"):
        result.append("FB_PHASE2_FROZEN")
        for k in ("wall_oi_rise_2of3","flow_aligned_2of3","wall_stayed_same_9m"):
            if s[k]=="YES":result.append("FB_PHASE2_PLUS_"+k)
        if all(s[k]=="YES" for k in ("wall_oi_rise_2of3","flow_aligned_2of3")):
            result.append("FB_PHASE2_PLUS_RISE_AND_FLOW")
    if root=="CHHAT|HOLD":
        if a==("SHORT_BUILDUP","SHORT_COVERING","ALIGNED"):result.append("CR_PHASE2_A")
        if a==("SHORT_COVERING","SHORT_BUILDUP","OPPOSED"):result.append("CR_PHASE2_B")
    if s["wall_stayed_same_9m"]=="YES":result.append("WALL_STABLE_9M")
    if s["flow_aligned_2of3"]=="YES":result.append("FLOW_ALIGNED_2OF3")
    if root.endswith("BREAK"):
        if s["wall_oi_fall_2of3"]=="YES":result.append("POST_CROSS_PRIOR_WALL_EROSION")
        if s["wall_oi_fall_2of3"]=="YES" and s["flow_aligned_2of3"]=="YES":
            result.append("POST_CROSS_PRIOR_EROSION_AND_FLOW")
    return result

def summarize(items):
    rows=[r for r,s in items]
    out={"horizons":{str(h):f.metrics(rows,h) for h in f.HORIZONS}}
    for h in f.HORIZONS:
        xs=[r["outcomes"][str(h)] for r in rows if f.outcome(r,h)!="MISSING"]
        reverse=bool(rows and f.setup(rows[0])=="BREAK")
        good="mae" if reverse else "mfe"; bad="mfe" if reverse else "mae"
        a=[x[good] for x in xs if f.num(x.get(good))]; b=[x[bad] for x in xs if f.num(x.get(bad))]
        out["horizons"][str(h)].update(median_favorable_excursion=round(median(a),2) if a else None,
                                      median_adverse_excursion=round(median(b),2) if b else None)
    return out

def compact_point(r,p,i):
    x=p.get(i)
    if not x:return dict(offset=i,status="UNAVAILABLE")
    return dict(offset=i,phase="AFTER_OUTCOME_ONLY" if i>0 else "CONTACT_OR_BEFORE",
                observed_at=x["observed_at"],spot=x.get("spot"),pcr=x.get("pcr"),
                fixed_leg=x.get("fixed_leg"),support=x.get("support"),resistance=x.get("resistance"))

def example(r,s):
    p=trace_points(r,future=True)
    return dict(time=r["time"],kind=r["kind"],setup=f.setup(r),wall=r["wall_strike"],expiry=r["expiry"],
                observation_id=r.get("observation_id"),reaction=r["reaction"],signal=r.get("signal"),
                net_oi=r.get("net_oi"),flow_changes=r.get("flow_changes"),quadrants=r["quadrants"],
                precontact=s,outcomes=r["outcomes"],outcome30=f.outcome(r,30),
                trace=[compact_point(r,p,i) for i in OFFSETS])

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--source",type=Path,required=True);p.add_argument("--report",type=Path,required=True)
    a=p.parse_args();source=a.source.resolve();target=a.report.resolve()
    if target==source or source in target.parents:raise ValueError("OUTPUT_MUST_BE_SEPARATE")
    if hashlib.sha256(Path(f.__file__).read_bytes()).hexdigest()!=SOURCE_PIN:raise ValueError("PHASE2_SOURCE_PIN_MISMATCH")
    meta,rows=f.read(source)
    grouped=defaultdict(list);coverage=Counter(); outcome_groups=defaultdict(list); eligible=[]
    for r in rows:
        root=r["kind"]+"|"+f.setup(r); c=f.cohort(r["time"][:10])
        coverage["ALL_EPISODES"]+=1
        if root not in ROOTS:
            coverage["EXCLUDED_"+root]+=1;continue
        s=sequence(r); eligible.append((r,s));coverage["CLEAN_CONTACTS"]+=1
        for i in s["valid_offsets"]:coverage["TRACE_OFFSET_"+str(i)]+=1
        if s["complete_9m"]:coverage["COMPLETE_9M"]+=1
        for name in variants(r,s):grouped[root,name,c].append((r,s))
        label=f.outcome(r,30);outcome_groups[root,c,label].append((r,s))
    result=dict(model=MODEL,source=str(source),observation_only=True,broker_execution_enabled=False,
                trade_simulation=False,chronological_check_not_unseen=True,coverage=dict(coverage),
                notes=["Original report has -9/-6/-3/0/+3/+6/+9 anchors; -15/-12 not reconstructed.",
                       "Interval quadrants are calculated from fixed-strike sampled OI/premiums; contact quadrants use original evidence.",
                       "No first-hit ordering, traded premium P&L, or forward entry claimed.",
                       "Early-FEC/CEC fingerprints are different from these post-cross cohorts.",
                       "All historical cohorts are retrospective; Phase 2 candidates selected from previously inspected data."],
                variants={},formation_by_outcome={},examples=[])
    print("FORMATION_COVERAGE",json.dumps(result["coverage"],sort_keys=True))
    for root,name in sorted({(k[0],k[1]) for k in grouped}):
        g={c:summarize(grouped[root,name,c]) for c in COHORTS}
        result["variants"][root+"|"+name]=g
        print("FORMATION_VARIANT",root+"|"+name,json.dumps({c:g[c]["horizons"]["30"] for c in COHORTS},separators=(",",":")))
    keys=("wall_oi_rise_2of3","wall_oi_fall_2of3","opposite_oi_rise_2of3","opposite_oi_fall_2of3","flow_aligned_2of3","wall_stayed_same_9m")
    for (root,c,label),items in sorted(outcome_groups.items()):
        detail={k:dict(Counter(s[k] for r,s in items)) for k in keys}
        detail["n"]=len(items)
        detail["wall_quadrant_by_interval"]=[dict(Counter(s["wall_quadrants"][i] for r,s in items)) for i in range(3)]
        detail["opposite_quadrant_by_interval"]=[dict(Counter(s["opposite_quadrants"][i] for r,s in items)) for i in range(3)]
        result["formation_by_outcome"]["|".join((root,c,label))]=detail
        if label not in ("OTHER","MISSING") and c!="KNOWN_EXAMPLES":
            print("FORMATION_OUTCOME","|".join((root,c,label)),json.dumps({k:detail[k] for k in (*keys,"n")},separators=(",",":")))
    # Earliest example in each cohort/label for each pattern, plus all Phase 2 FB candidate episodes.
    for root in ROOTS:
        for c in COHORTS:
            for label in ("REVERSAL_FOLLOWTHROUGH","HOLD_FAILED_BREAK","BREAK_FOLLOWTHROUGH","FALSE_BREAK_RECLAIM"):
                items=outcome_groups.get((root,c,label),[])
                if items:result["examples"].append(example(*items[0]))
    candidate=[example(r,s) for r,s in eligible if "FB_PHASE2_FROZEN" in variants(r,s)]
    target.mkdir(parents=True,exist_ok=False)
    (target/"summary.json").write_text(json.dumps(result,indent=2,allow_nan=False))
    (target/"farsh_bounce_candidate_sequences.json").write_text(json.dumps(candidate,indent=2,allow_nan=False))
    (target/"all_clean_sequences.json").write_text(json.dumps([example(r,s) for r,s in eligible],separators=(",",":"),allow_nan=False))
    print("FARSH_BOUNCE_FROZEN_CANDIDATES",len(candidate))
    print("READ_ONLY_WALL_FORMATION_COMPLETE",target)

if __name__=="__main__":main()
