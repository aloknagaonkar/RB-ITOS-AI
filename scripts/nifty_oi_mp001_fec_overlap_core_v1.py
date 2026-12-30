"""Causal comparison of frozen MP-001 acknowledgements and independent FEC replay."""
from collections import Counter
from datetime import datetime
from statistics import median

MODEL="MP001_FEC_OVERLAP_RESEARCH_V1"
FEC="OIP-001_FEC"
HORIZONS=("15","30","60")
POLICIES=("V2D","V2C")
def stamp(x):
    t=datetime.fromisoformat(x)
    if t.utcoffset() is None:raise ValueError("NAIVE_TIMESTAMP")
    return t

def med(x):return round(median(x),2) if x else None

def context(rows,run,attempts,at,expiry):
    """Latest verified prefix only; same-time ACK is not advance warning."""
    at=stamp(at)
    visible=[r for r in rows if stamp(r["available_at"])<=at]
    if not visible:return dict(state="NO_OBSERVATION",stage=None)
    last=visible[-1];age=(at-stamp(last["available_at"])).total_seconds()
    # Maximum 3m boundary interval + 60s qualification allowance.
    if age>240 or last["expiry"]!=expiry:return dict(state="STALE_OR_EXPIRY",stage=None,age_seconds=age)
    events=[e for e in run["events"] if stamp(e["available_at"])<=at]
    if not events or events[-1]["event"]!="ACK":return dict(state="FLAT",stage=0,age_seconds=age)
    e=events[-1];a=e["attempt"]
    acks={str(x["stage"]):dict(time=x["available_at"],wall=x["wall"],
          lead_seconds=round((at-stamp(x["available_at"])).total_seconds(),3))
          for x in events if x["attempt"]==a and x["event"]=="ACK"}
    overlay=next((x for x in attempts if x["attempt"]==a),None) if e["stage"]>=4 else None
    if e["stage"]>=4 and overlay is None:raise ValueError("MISSING_ACK4_CONTEXT")
    return dict(state="ACTIVE",stage=e["stage"],attempt=a,age_seconds=age,acks=acks,
                ce_rise=overlay["flags"]["CE_RISE"] if overlay else None,
                ce_delta=overlay["ce_delta"] if overlay else None)

def day_overlap(day,rows,quality,fec):
    audit=[r for r in fec["audit"] if FEC in r.get("eligible_models",[])]
    opportunities={}
    for r in audit:
        if r["observation_id"] in opportunities:raise ValueError("DUPLICATE_FEC_OPPORTUNITY")
        if r.get("side")!="PE" or r.get("pattern",{}).get("name")!="FEC":raise ValueError("WRONG_FEC_PATTERN")
        opportunities[r["observation_id"]]=dict(observation_id=r["observation_id"],time=r["time"],
              recorded_at=r["recorded_at"],expiry=r["expiry"],spot=r["spot"],contexts={},
              entry=None)
    closed=fec["trades"][FEC];open_position=fec["unresolved"][FEC]
    entries=[(t,"CLOSED") for t in closed]+([(open_position,"UNRESOLVED")] if open_position else [])
    for t,status in entries:
        o=opportunities[t["observation_id"]]
        if o["entry"] is not None or t["side"]!="PE" or stamp(t["entry_time"])!=stamp(o["recorded_at"]) or t["expiry"]!=o["expiry"] or t["entry_spot"]!=o["spot"]:
            raise ValueError("FEC_ENTRY_IDENTITY")
        o["entry"]=dict(status=status,entry_time=t["entry_time"],entry_spot=t["entry_spot"],entry_ltp=t["entry_ltp"],contract_key=t["contract_key"],
                       strike=t["strike"],exit_time=t.get("exit_time") if status=="CLOSED" else None,exit_reason=t.get("exit_reason") if status=="CLOSED" else None,
                       spot_points=t.get("spot_points") if status=="CLOSED" else None,option_points=t.get("option_points") if status=="CLOSED" else None,
                       mfe=t.get("mfe"),mae=t.get("mae"))
    for o in opportunities.values():
        for p in POLICIES:
            v=quality["runs"][p]["BASE"]
            o["contexts"][p]=context(rows,v["detector"],v["attempts"],o["recorded_at"],o["expiry"])
    return dict(day=day,fec_coverage=fec["coverage"],fec_source_observations=fec["qualified_source_observations"],
                opportunities=sorted(opportunities.values(),key=lambda x:stamp(x["recorded_at"])),
                ack4_sessions={p:bool(quality["runs"][p]["BASE"]["attempts"]) for p in POLICIES})

def selected(o,p,kind):
    c=o["contexts"][p]
    if kind=="ALL":return True
    if c["state"]!="ACTIVE":return False
    stage=4 if kind=="ACK4_CE_RISE" else int(kind[-1])
    a=c["acks"].get(str(stage))
    return bool(a and a["lead_seconds"]>0 and (kind!="ACK4_CE_RISE" or c["ce_rise"] is True))

def stats(os):
    es=[o["entry"] for o in os if o["entry"]]
    cs=[e for e in es if e["status"]=="CLOSED"];pts=[e["spot_points"] for e in cs];opt=[e["option_points"] for e in cs if e["option_points"] is not None]
    return dict(opportunities=len(os),entries=len(es),closed=len(cs),unresolved=len(es)-len(cs),
                spot_net=round(sum(pts),4),spot_wins=sum(x>0 for x in pts),spot_losses=sum(x<0 for x in pts),
                option_priced=len(opt),option_net=round(sum(opt),4) if opt else None,
                median_mfe=med([e["mfe"] for e in cs if e["mfe"] is not None]),
                median_mae=med([e["mae"] for e in cs if e["mae"] is not None]))

def summarize(days):
    out={}
    os=[o for d in days for o in d["opportunities"]]
    out["sessions"]=len(days);out["fec_sessions"]=sum(bool(d["opportunities"]) for d in days)
    out["baseline"]=stats(os)
    for p in POLICIES:
        kinds=("ACK1","ACK2","ACK3","ACK4","ACK5","ACK4_CE_RISE")
        dct={};out[p]=dct
        dct["context_counts"]=dict(Counter(str(o["contexts"][p]["stage"]) if o["contexts"][p]["stage"] is not None else o["contexts"][p]["state"] for o in os))
        dct["ack4_without_fec_entry_sessions"]=[d["day"] for d in days if d["ack4_sessions"][p] and not any(o["entry"] for o in d["opportunities"])]
        dct["same_time_ack_counts"]={str(s):sum(o["contexts"][p].get("acks",{}).get(str(s),{}).get("lead_seconds")==0 for o in os) for s in range(1,6)}
        for kind in kinds:
            yes=[o for o in os if selected(o,p,kind)];no=[o for o in os if not selected(o,p,kind)]
            stage="4" if kind=="ACK4_CE_RISE" else kind[-1]
            dct[kind]=dict(with_context=stats(yes),without_context=stats(no),
                           median_lead_seconds=med([o["contexts"][p]["acks"][stage]["lead_seconds"] for o in yes if o["entry"]]))
    return out
