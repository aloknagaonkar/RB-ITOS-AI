"""Predeclared independent early FEC research gates and sampled outcomes."""
from collections import Counter
from statistics import median
from math import isfinite
from nifty_oi_mp001_fec_overlap_core_v1 import context,stamp
POLICIES=("V2D","V2C")
VARIANTS=("A","B","C","D")
DISTANCE=20
BASE="FEC-BASE"
def num(x):return type(x) in (int,float) and isfinite(x)
def med(x):return round(median(x),4) if x else None

def early_gate(kind,c,spot,body,previous,flow,net,pcr_ok,signal,cross):
    """Return (trigger kind, level), reason. At this moment only, no future ACK."""
    if kind not in VARIANTS:raise ValueError("UNKNOWN_VARIANT")
    if c["state"]!="ACTIVE":return None,"MP_NOT_ACTIVE"
    stage={"A":"3","B":"3","C":"4","D":"5"}[kind]
    event=c.get("acks",{}).get(stage)
    if not event or event["lead_seconds"]<=0:return None,"MP_STAGE_NOT_PRIOR"
    if kind=="C" and c.get("ce_rise") is not True:return None,"ACK4_CE_RISE_REQUIRED"
    if not pcr_ok:return None,"PCR"
    if not num(net) or not flow or not num(flow[0]) or flow[0]>=0:return None,"FLOW"
    if kind in ("A","D") and (signal or {}).get("direction")!="BEARISH":return None,"CRICKET"
    if not all(num(x) for x in (spot,body.get("open"),body.get("close"))) or body["close"]>=body["open"]:return None,"BODY_DIRECTION"
    if kind in ("A","B"):
        if cross is not None:return None,"WALL_ALREADY_CROSSED"
        trigger=("CANDLE_BREAK",previous.get("low"))
    elif kind=="C":
        # Prior ACK4 CE rise + fresh bearish continuation; current real wall crossing has priority.
        trigger=("FARSH_TOOTA",cross) if num(cross) and body["close"]<cross else ("CANDLE_BREAK",previous.get("low"))
    else:
        # After prior ACK5, price must still close below its retested wall.
        trigger=("ACK5_RETEST_WALL",event["wall"])
    label,level=trigger
    if not num(level) or not body["close"]<level or not spot<level:return None,"TRIGGER_NOT_MET"
    if level-spot>DISTANCE:return None,"TRIGGER_DISTANCE"
    return trigger,"eligible"

def quadrant_ok(kind,ev):
    q=ev.get("quadrant")
    # A/D retain traded ITM short covering; B explicitly also requires it.
    # C relaxes ITM direction but still needs a valid measured quadrant.
    return q in ("SHORT_COVERING","LONG_BUILDUP","SHORT_BUILDUP","LONG_UNWINDING","FLAT") if kind=="C" else q=="SHORT_COVERING"

def model_names():
    return [BASE]+[f"{p}-{k}{suffix}" for p in POLICIES for k in VARIANTS for suffix in ("","-OR-BASE")]

def outcome(entries,unresolved=0):
    pts=[t["spot_points"] for t in entries]
    opt=[t["option_points"] for t in entries if t["option_points"] is not None]
    def dd(xs):
        eq=peak=draw=0
        for x in xs:eq+=x;peak=max(peak,eq);draw=max(draw,peak-eq)
        return round(draw,4)
    complete=len(opt)==len(pts)
    return dict(closed=len(pts),unresolved=unresolved,spot_wins=sum(x>0 for x in pts),spot_losses=sum(x<0 for x in pts),
                spot_net=round(sum(pts),4),spot_dd=dd(pts),option_priced=len(opt),
                option_net=round(sum(opt),4) if opt else None,option_complete=complete,
                option_dd=dd(opt) if complete and opt else None,
                option_net_sensitivity={str(k):round(sum(opt)-k*len(opt),4) if opt and complete else None for k in (1,2,4)},
                stop_losses=sum(t["exit_reason"]=="STOP_LOSS" for t in entries),
                median_mfe=med([t["mfe"] for t in entries]),median_mae=med([t["mae"] for t in entries]))

def first_pair(base,other):
    """First modeled entry each side per day, not claim of identical signal."""
    if not base or not other:return None
    b,a=base[0],other[0]
    lead=(stamp(b["entry_time"])-stamp(a["entry_time"])).total_seconds()
    same=a["contract_key"]==b["contract_key"] and a["expiry"]==b["expiry"]
    return dict(lead_seconds=round(lead,3),earlier=lead>0,spot_entry_difference=round(a["entry_spot"]-b["entry_spot"],4),
                same_contract=same,option_price_difference=round(b["entry_ltp"]-a["entry_ltp"],4) if same else None)

def summarize(days):
    out={}
    for name in model_names():
        closed=[];opened=0;counts=Counter();pairs=[];only=0;missed=0;earlier_dates=[];paired=[]
        for d in days:
            r=d["models"][name];b=d["models"][BASE]
            closed.extend(r["trades"]);opened+=r["position"] is not None;counts.update(r["counts"])
            ae=r["trades"]+([r["position"]] if r["position"] else [])
            be=b["trades"]+([b["position"]] if b["position"] else [])
            only+=bool(ae and not be);missed+=bool(be and not ae)
            x=first_pair(be,ae)
            if x:
                pairs.append(x)
                if x["earlier"]:earlier_dates.append(d["day"])
            # Exact same observation and contract (matched trade, not equal exit necessarily).
            bi={(t["observation_id"],t["contract_key"]):t for t in b["trades"]}
            for t in r["trades"]:
                old=bi.get((t["observation_id"],t["contract_key"]))
                if old is not None:paired.append((t,old))
        earlier=[x for x in pairs if x["earlier"]]
        out[name]=dict(outcome(closed,opened),counts=dict(counts),sessions=len(days),
            baseline_paired_sessions=len(pairs),earlier_sessions=len(earlier),earlier_dates=earlier_dates,
            median_earlier_seconds=med([p["lead_seconds"] for p in earlier]),
            median_earlier_spot_difference=med([p["spot_entry_difference"] for p in earlier]),
            same_contract_earlier_sessions=sum(p["same_contract"] for p in earlier),
            median_earlier_option_saving=med([p["option_price_difference"] for p in earlier if p["option_price_difference"] is not None]),
            matched_exact_closed=len(paired),additional_entry_sessions=only,missed_baseline_sessions=missed)
    return out
