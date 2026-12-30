"""Independent MP-001 confirmation experiments; no execution or live changes."""
from collections import Counter
from datetime import datetime,timedelta
from statistics import median
from types import FunctionType
import nifty_oi_mp001_ack_qualified_core_v1 as frozen
from nifty_oi_mp001_ack_forensics_core_v1 import contiguous,delta_wall

HORIZONS=(15,30,60)
FILTERS=("BASE","CRICKET","PE_FALL","PE_FALL_2L","PE_FALL_5L","PE_FALL_10L",
         "CE_RISE","CE_RISE_2L","CE_RISE_5L","PE_FALL_CE_RISE",
         "CRICKET_PE_FALL","CRICKET_PE_FALL_CE_RISE")

def strict_gate(f,mode,stage):
    reasons=frozen.gate(f,mode,stage)
    if stage==3 and (f["deltas"] is None or sum(f["deltas"])>=0):
        reasons.append("NET_9M_NOT_NEGATIVE")
    return reasons

def replay(rows,base,cricket,policy,strict=False):
    # Reuse exact frozen transition bytecode with a private globals mapping.
    fn=frozen.run
    if strict:
        fn=FunctionType(fn.__code__,dict(fn.__globals__,gate=strict_gate),fn.__name__,fn.__defaults__,fn.__closure__)
    return fn(rows,base,cricket,policy,"PURE_OI")

def flags(cricket,pe,ce):
    bear=cricket=="BEARISH"
    p=frozen.num(pe) and pe<0
    c=frozen.num(ce) and ce>0
    z=dict(BASE=True,CRICKET=bear,PE_FALL=p,CE_RISE=c,
           PE_FALL_CE_RISE=p and c,CRICKET_PE_FALL=bear and p,
           CRICKET_PE_FALL_CE_RISE=bear and p and c)
    for n in (2,5,10):z[f"PE_FALL_{n}L"]=p and pe<=-n*100000
    for n in (2,5):z[f"CE_RISE_{n}L"]=c and ce>=n*100000
    return z

def horizon(rows,i,event,stop,minutes):
    start=datetime.fromisoformat(event["available_at"]);deadline=start+timedelta(minutes=minutes)
    changes=[];status="SESSION_OR_DATA_END";hits={}
    for j in range(i+1,len(rows)):
        r=rows[j];prev=rows[j-1]
        if stop is not None and r["time"]==stop["time"]:
            status=stop["event"];break
        if r["expiry"]!=prev["expiry"] or datetime.fromisoformat(r["time"])-datetime.fromisoformat(prev["time"])!=frozen.STEP:
            status="EVIDENCE_GAP";break
        at=datetime.fromisoformat(r["available_at"])
        if at<=datetime.fromisoformat(prev["available_at"]):raise ValueError("AVAILABILITY_ORDER")
        if at>deadline:status="COMPLETE";break
        v=event["spot"]-r["quote_spot"];changes.append(v)
        for n in (20,50):
            for label,hit in ((f"favorable_{n}",v>=n),(f"adverse_{n}",v<=-n)):
                if hit and label not in hits:hits[label]=round((at-start).total_seconds(),3)
        if at==deadline:status="COMPLETE";break
    return dict(status=status,samples=len(changes),mfe=max(0,*changes) if changes else None,
                mae=max(0,*(-v for v in changes)) if changes else None,first_hit_seconds=hits)

def assess(rows,base,cricket,run):
    lookup={r["observation_id"]:i for i,r in enumerate(rows)}
    if len(lookup)!=len(rows):raise ValueError("DUPLICATE_OBSERVATION_ID")
    out=[]
    for x in run["excursions"]:
        if x["stage"]!=4:continue
        attempt=x["attempt"]
        i=lookup[x["observation_id"]];r=rows[i]
        if any(r[k]!=x[k] for k in ("time","available_at")) or r["quote_spot"]!=x["spot"]:raise ValueError("EVENT_EVIDENCE_MISMATCH")
        h=contiguous(rows,i,4);f=frozen.features(h,base,cricket)
        cr=(f["signal"] or {}).get("direction")
        pe=delta_wall(h,x["wall"],"put",1)["oi"];ce=delta_wall(h,x["wall"],"call",1)["oi"]
        stop=next((e for e in run["events"] if e["attempt"]==attempt and e["event"]!="ACK" and e["time"]>x["time"]),None)
        y=next((e for e in run["excursions"] if e["attempt"]==attempt and e["stage"]==5),None)
        def record(e):
            j=lookup[e["observation_id"]];rr=rows[j]
            if any(e[k]!=rr[k] for k in ("time","available_at")) or e["spot"]!=rr["quote_spot"]:raise ValueError("EVENT_EVIDENCE_MISMATCH")
            return dict(event=e,horizons={str(n):horizon(rows,j,e,stop,n) for n in HORIZONS})
        out.append(dict(attempt=attempt,cricket=cr,pe_delta=pe,ce_delta=ce,flags=flags(cr,pe,ce),
             ack4=record(x),ack5=record(y) if y else None))
    return out

def event_key(e):
    return tuple(e[k] for k in ("attempt","time","observation_id"))

def summarize(days,policy,strict,flag):
    counts=Counter();samples={4:[],5:[]};retained=[];lost=[];new=[]
    for day in days:
        baseline=day["runs"][policy]["BASE"]
        ref=next((a["ack5"]["event"] for a in baseline["attempts"] if a["ack5"]),None)
        items=day["runs"][policy]["NET_NEGATIVE" if strict else "BASE"]["attempts"]
        ok=[a for a in items if a["flags"][flag]]
        counts["ack4_attempts"]+=len(ok);counts["ack5_attempts"]+=sum(a["ack5"] is not None for a in ok)
        for st in (4,5):
            first=next((a[f"ack{st}"] for a in ok if a[f"ack{st}"]),None)
            if first:samples[st].append(first)
        if ref and frozen.num(ref["mfe"]) and ref["mfe"]>=100:
            target=retained if any(a["ack5"] and event_key(a["ack5"]["event"])==event_key(ref) for a in ok) else lost
            target.append(day["day"])
        if any(a["ack5"] and frozen.num(a["ack5"]["event"]["mfe"]) and a["ack5"]["event"]["mfe"]>=100 and
               (not ref or event_key(a["ack5"]["event"])!=event_key(ref)) for a in ok):new.append(day["day"])
    def med(xs):return round(median(xs),2) if xs else None
    def stats(xs):
        priced=[v for v in xs if v["mfe"] is not None]
        return dict(n=len(xs),priced=len(priced),median_mfe=med([v["mfe"] for v in priced]),median_mae=med([v["mae"] for v in priced]))
    result=dict(sessions=len(days),counts=dict(counts),strong_reference_retained=retained,strong_reference_lost=lost,
                other_strong_attempt_dates=new)
    for st,records in samples.items():
        result[str(st)]=dict(sessions=len(records),active_attempt=stats([r["event"] for r in records]),horizons={})
        for n in HORIZONS:
            xs=[r["horizons"][str(n)] for r in records]
            result[str(st)]["horizons"][str(n)]=dict(observed=stats(xs),complete=stats([v for v in xs if v["status"]=="COMPLETE"]),
                                                     statuses=dict(Counter(v["status"] for v in xs)),
                                                     threshold_hits={k:dict(n=sum(k in v["first_hit_seconds"] for v in xs),
                                                         median_seconds=med([v["first_hit_seconds"][k] for v in xs if k in v["first_hit_seconds"]]))
                                                         for k in ("favorable_20","favorable_50","adverse_20","adverse_50")})
    return result
