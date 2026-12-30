"""Pre-ACK evidence features for frozen V2-D detector. No trading or threshold fitting."""
from collections import Counter
from datetime import datetime
from math import ceil
from statistics import median
from nifty_oi_mp001_ack_qualified_core_v1 import STEP,num,near,same_keys,features
from nifty_oi_fcw_lifecycle_v1 import quadrant

def cohort(mfe):
    if not num(mfe):return "UNPRICED"
    return "STRONG_100_PLUS" if mfe>=100 else "WEAK_BELOW_50" if mfe<50 else "MODERATE_50_99"

def contiguous(rows,i,n):
    """Prefix ending at i only; never bridge a gap or expiry change."""
    out=[rows[i]]
    for j in range(i-1,max(-1,i-n),-1):
        a,b=rows[j],out[0]
        if a["expiry"]!=b["expiry"] or datetime.fromisoformat(b["time"])-datetime.fromisoformat(a["time"])!=STEP:break
        if datetime.fromisoformat(a["available_at"])>=datetime.fromisoformat(b["available_at"]):raise ValueError("AVAILABILITY_ORDER")
        out.insert(0,a)
    return out

def delta_wall(h,k,leg,n):
    if len(h)<n+1:return dict(oi=None,ltp=None,quadrant="UNAVAILABLE")
    a,b=h[-n-1],h[-1]
    if not same_keys(h[-n-1:],k):return dict(oi=None,ltp=None,quadrant="UNAVAILABLE")
    x,y=a["legs"][k],b["legs"][k]
    def d(field):
        key=leg+"_"+field;u,v=x.get(key),y.get(key)
        return v-u if num(u) and num(v) and u>=0 and v>=0 else None
    oi,ltp=d("oi"),d("ltp")
    return dict(oi=oi,ltp=ltp,quadrant=quadrant(x,y,leg) if oi is not None and ltp is not None else "UNAVAILABLE")

def matched_pcr_delta(h,n):
    if len(h)<n+1:return None
    block=h[-n-1:];ks=set(near(block[-1]))
    if not ks or not all(same_keys(block,k) for k in ks):return None
    def value(r):
        vs=[r["legs"][k] for k in ks]
        if not all(num(v.get(f)) and v[f]>=0 for v in vs for f in ("call_oi","put_oi")):return None
        c=sum(v["call_oi"] for v in vs)
        return sum(v["put_oi"] for v in vs)/c if c>0 else None
    a,b=value(block[0]),value(block[-1])
    return b-a if a is not None and b is not None else None

def event_features(rows,i,base,cricket,wall,trap):
    r=rows[i];h=contiguous(rows,i,6);f=features(h[-4:],base,cricket)
    b=r["body"];signal=f["signal"] or {};deltas=f["deltas"]
    # Match existing PE ITM selection convention (not a trade proposal).
    itm=ceil((r["quote_spot"]+25)/50)*50
    v=r["legs"].get(wall,{})
    recent=[]
    for j in range(max(0,i-2),i+1):
        if rows[j] not in h[-3:]:continue
        x=features(contiguous(rows,j,4),base,cricket)["signal"] or {}
        recent.append(x.get("direction") or "NO_HIT_OR_UNAVAILABLE")
    out=dict(pcr=f["pcr"],pcr_delta_3m=matched_pcr_delta(h,1),pcr_delta_9m=matched_pcr_delta(h,3),
        cricket=signal.get("direction") or "NO_HIT_OR_UNAVAILABLE",cricket_score=signal.get("score"),
        recent_bearish_hits=recent.count("BEARISH"),recent_bullish_hits=recent.count("BULLISH"),
        net_oi_delta_9m_lakh=sum(deltas)/100000 if deltas is not None else None,
        net_oi_negative_intervals=sum(x<0 for x in deltas) if deltas is not None else None,
        erosion_comparable_strikes=f["matched_strikes"],opening_basket_distance=r["quote_spot"]-(base+50),
        candle_body=b["close"]-b["open"],candle_range=b["high"]-b["low"],
        upper_wick=b["high"]-max(b["open"],b["close"]),wall_distance=r["quote_spot"]-wall,
        trap_distance=r["quote_spot"]-trap,wall_call_oi_lakh=v["call_oi"]/100000 if num(v.get("call_oi")) else None,
        wall_put_oi_lakh=v["put_oi"]/100000 if num(v.get("put_oi")) else None,
        retest_rejection_points=wall-b["close"],itm_pe_strike=itm,
        available_delay_seconds=(datetime.fromisoformat(r["available_at"])-datetime.fromisoformat(r["time"])).total_seconds())
    for label,k,leg in (("wall_ce",wall,"call"),("wall_pe",wall,"put"),("trap_ce",trap,"call"),("trap_pe",trap,"put"),("itm_pe",itm,"put")):
        for n in (1,3):
            x=delta_wall(h,k,leg,n);suffix=f"_{n*3}m"
            out[label+"_oi_delta_lakh"+suffix]=x["oi"]/100000 if x["oi"] is not None else None
            out[label+"_premium_delta"+suffix]=x["ltp"]
            out[label+"_quadrant"+suffix]=x["quadrant"]
    return out

def extract(rows,base,cricket,run):
    first=next((e for e in run["excursions"] if e["stage"]==5),None)
    if first is None:return None
    ack=[e for e in run["events"] if e["event"]=="ACK" and e["attempt"]==first["attempt"]]
    if [e["stage"] for e in ack]!=[1,2,3,4,5]:raise ValueError("ATTEMPT_ACK_SEQUENCE")
    lookup={r["observation_id"]:i for i,r in enumerate(rows)}
    if len(lookup)!=len(rows):raise ValueError("DUPLICATE_OBSERVATION_ID")
    acks={}
    for e in ack:
        i=lookup[e["observation_id"]];r=rows[i]
        if any(e[k]!=r[k] for k in ("time","available_at")) or e["spot"]!=r["quote_spot"]:raise ValueError("EVENT_EVIDENCE_MISMATCH")
        acks[str(e["stage"])]=dict(event=e,features=event_features(rows,i,base,cricket,e["wall"],ack[0]["wall"]))
    mins=lambda a,b:(datetime.fromisoformat(b["time"])-datetime.fromisoformat(a["time"])).total_seconds()/60
    # Only feature values known at or before ACK5; future excursion belongs to outcome.
    setup=dict(attempt=first["attempt"],ack1_to_ack5_minutes=mins(ack[0],ack[4]),ack1_to_ack3_minutes=mins(ack[0],ack[2]),
               ack3_to_ack5_minutes=mins(ack[2],ack[4]),ack4_to_ack5_minutes=mins(ack[3],ack[4]),
               trap_to_second_wall_points=ack[0]["wall"]-ack[3]["wall"],
               ack1_to_ack5_spot_drop=ack[0]["spot"]-ack[4]["spot"],
               ack5_minutes_from_open=datetime.fromisoformat(ack[4]["time"]).hour*60+datetime.fromisoformat(ack[4]["time"]).minute-555)
    return dict(cohort=cohort(first["mfe"]),setup=setup,acks=acks,
                outcome=dict(mfe=first["mfe"],mae=first["mae"],samples=first["samples"]))

def aggregate(records):
    def stats(xs):
        vals=[x for x in xs if num(x)]
        if vals or all(x is None for x in xs):return dict(n=len(vals),missing=len(xs)-len(vals),median=round(median(vals),4) if vals else None)
        return dict(n=sum(x is not None for x in xs),counts=dict(Counter(str(x) if x is not None else "MISSING" for x in xs)))
    def columns(ds):
        return {k:stats([d.get(k) for d in ds]) for k in sorted({k for d in ds for k in d})}
    return dict(n=len(records),setup=columns([r["setup"] for r in records]),
        outcome=columns([r["outcome"] for r in records]),
        stages={str(i):columns([r["acks"][str(i)]["features"] for r in records]) for i in range(1,6)})
