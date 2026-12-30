"""Qualified ACK replay on verified 3m evidence; independent research, no execution."""
from collections import Counter, defaultdict
from datetime import datetime, timedelta
from math import isfinite
from statistics import median

STEP=timedelta(minutes=3)
MODES=("PURE_OI","PCR","CRICKET","PCR_CRICKET")
POLICIES={"V2C":(None,810),"V2D":(2,810)}
MIN_OI=1_000_000
PERSIST=3
RETEST=10.0

def num(x):return type(x) in (int,float) and isfinite(x)
def near(row):return {k:v for k,v in row["legs"].items() if abs(k-row["quote_spot"])<=500}
def identity(v):
    keys=v.get("keys",[])
    return len(keys)==2 and all(isinstance(k,str) and k for k in keys) and keys[0]!=keys[1]
def same_keys(rows,k):
    return all(k in r["legs"] and identity(r["legs"][k]) for r in rows) and len({tuple(r["legs"][k]["keys"]) for r in rows})==1

def features(history,base,cricket):
    """Current full nearby ladder PCR; fixed opening basket cricket; matched-strike 4-bar erosion."""
    row=history[-1]; ladder=near(row)
    valid=lambda v:identity(v) and all(num(v.get(x)) and v[x]>=0 for x in ("call_oi","put_oi"))
    pcr=None
    if ladder and all(valid(v) for v in ladder.values()):
        c=sum(v["call_oi"] for v in ladder.values());p=sum(v["put_oi"] for v in ladder.values())
        if c>0:pcr=p/c
    basket=(base,base+50,base+100);nets=[]
    for i,r in enumerate(reversed(history[-4:])):
        prefix=history[-i-1:]
        if not all(same_keys(prefix,k) for k in basket):break
        vals=[r["legs"][k] for k in basket]
        if not all(num(v.get(x)) for v in vals for x in ("call_chg","put_chg")):break
        nets.append(sum(v["put_chg"]-v["call_chg"] for v in vals))
    changes=[a-b for a,b in zip(nets,nets[1:])]
    signal=cricket(changes)
    deltas=None; matched=0
    if len(history)>=4:
        h=history[-4:];ks=set.intersection(*(set(near(r)) for r in h))
        ks={k for k in ks if same_keys(h,k) and all(valid(r["legs"][k]) for r in h)}
        # Require the entire current nearby ladder to be comparable, not a changing intersection.
        if ks and ks==set(ladder):
            ns=[sum(r["legs"][k]["put_oi"]-r["legs"][k]["call_oi"] for k in ks) for r in h]
            deltas=[b-a for a,b in zip(ns,ns[1:])];matched=len(ks)
    return dict(pcr=pcr,signal=signal,deltas=deltas,matched_strikes=matched)

def gate(f,mode,stage):
    bull=stage==1; reasons=[]
    if mode in ("PCR","PCR_CRICKET"):
        p=f["pcr"]
        if not num(p):reasons.append("PCR_UNAVAILABLE")
        elif (bull and p<.90) or (not bull and p>1.15):reasons.append("PCR_DIRECTION")
    if mode in ("CRICKET","PCR_CRICKET"):
        s=f["signal"]
        if not s:reasons.append("CRICKET_NO_HIT_OR_UNAVAILABLE")
        elif s.get("direction")!=("BULLISH" if bull else "BEARISH"):reasons.append("CRICKET_DIRECTION")
    return reasons

def run(rows,base,cricket,policy,mode):
    """ACK1 crossing, ACK2 failed reclaim, ACK3 2/3 falls, ACK4 second break, ACK5 retest.
    Changes versus raw heredoc: verified close, fixed identities, gap reset, matched net,
    and independently selected positive evidence gates. No trade execution."""
    cap,cutoff=POLICIES[policy];stage=0;attempts=0;halted=False;trap=None;broken=[];reclaims=0
    streak={};est_f=set();est_c=set();hist=[];events=[];counts=Counter();excursions=[];active=[]
    previous=None
    def clear(reason,row):
        nonlocal stage,trap,broken,reclaims,halted
        if stage:
            events.append(dict(attempt=attempts,stage=stage,time=row["time"],available_at=row["available_at"],event=reason))
            counts[reason]+=1
        stage=0;trap=None;broken=[];reclaims=0;active.clear()
        halted=cap is not None and attempts>=cap
    def ack(st,row,wall):
        nonlocal stage
        stage=st
        e=dict(attempt=attempts,stage=st,time=row["time"],available_at=row["available_at"],
               event="ACK",wall=wall,spot=row["quote_spot"],observation_id=row["observation_id"])
        events.append(e)
        x=dict(e,mfe=None,mae=None,samples=0);excursions.append(x);active.append(x)
    for row in rows:
        t=datetime.fromisoformat(row["time"]); at=datetime.fromisoformat(row["available_at"])
        if at<t or at>t+timedelta(seconds=60):raise ValueError("UNQUALIFIED_AVAILABILITY")
        gap=previous is not None and (t-datetime.fromisoformat(previous["time"])!=STEP or row["expiry"]!=previous["expiry"])
        if previous is not None and t<=datetime.fromisoformat(previous["time"]):raise ValueError("NON_MONOTONIC")
        if gap:
            counts["DATA_GAP"]+=1;clear("EVIDENCE_GAP",row);hist=[];streak={};est_f=set();est_c=set();previous=None
        c=row["body"]["close"];lad=near(row)
        valid={k:v for k,v in lad.items() if identity(v) and all(num(v.get(z)) and v[z]>=0 for z in ("call_oi","put_oi"))}
        for k in set(streak)|est_f|est_c:
            if k not in valid or (previous and not same_keys([previous,row],k)):
                streak.pop(k,None);est_f.discard(k);est_c.discard(k)
        # Wall persistence can survive a price crossing, not a missing observation or contract change.
        for k,v in valid.items():
            side="F" if c>k and v["put_oi"]>=MIN_OI else "C" if c<k and v["call_oi"]>=MIN_OI else None
            old,n=streak.get(k,(None,0));n=n+1 if old==side else 1
            streak[k]=(side,n)
            if n>=PERSIST and side=="F":est_f.add(k)
            if n>=PERSIST and side=="C":est_c.add(k)
        hist=(hist+[row])[-4:];f=features(hist,base,cricket)
        counts["boundaries"]+=1
        counts["pcr_available"]+=num(f["pcr"])
        counts["cricket_hit"]+=bool(f["signal"])
        counts["erosion_comparable"]+=f["deltas"] is not None
        prev=previous;previous=row
        if halted or not prev:continue
        # Missing original wall identity invalidates the attempt; never infer the wall.
        if stage and (trap not in valid or not same_keys([prev,row],trap)
                      or any(k not in valid or not same_keys([prev,row],k) for k in broken)):
            clear("WALL_EVIDENCE_LOST",row);continue
        if stage>=2:
            reclaims=reclaims+1 if c>trap else 0
            if reclaims>=2:
                clear("INVALIDATED_REARM" if cap is None or attempts<cap else "INVALIDATED_HALT",row);continue
        # Use only strictly later quote samples before an observed invalidation.
        for x in active:
            if at<=datetime.fromisoformat(x["available_at"]):raise ValueError("NON_MONOTONIC_AVAILABILITY")
            v=x["spot"]-row["quote_spot"]
            x["mfe"]=max(0 if x["mfe"] is None else x["mfe"],v)
            x["mae"]=max(0 if x["mae"] is None else x["mae"],-v);x["samples"]+=1
        pc=prev["body"]["close"]
        if stage==0:
            if t.hour*60+t.minute>cutoff or (cap is not None and attempts>=cap):continue
            crossed=[k for k in est_c if pc<=k<c]
            if crossed:
                reasons=gate(f,mode,1)
                for reason in reasons:counts["ACK1_"+reason]+=1
                if not reasons:attempts+=1;trap=max(crossed);broken=[];reclaims=0;ack(1,row,trap)
        elif stage==1 and c<trap:
            broken.append(trap);ack(2,row,trap)
        elif stage==2 and f["deltas"] is not None and sum(d<0 for d in f["deltas"])>=2:
            reasons=gate(f,mode,3)
            for reason in reasons:counts["ACK3_"+reason]+=1
            if not reasons:ack(3,row,trap)
        elif stage==3:
            newly=[k for k in est_f if k not in broken and pc>=k>c]
            if newly:broken.append(min(newly));ack(4,row,broken[-1])
        elif stage==4:
            b=row["body"];hits=[k for k in broken if pc<k and k-RETEST<=b["high"]<=k+2 and c<k and c<b["open"]]
            if hits:ack(5,row,max(hits))
    return dict(policy=policy,mode=mode,attempts=attempts,counts=dict(counts),events=events,
                max_stage=max((x["stage"] for x in excursions),default=0),excursions=excursions)

def summarize(rs):
    out={"sessions":len(rs)}
    for st in (4,5):
        first=[next((e for e in r["excursions"] if e["stage"]==st),None) for r in rs]
        first=[x for x in first if x is not None]
        mfe=[x["mfe"] for x in first if x["mfe"] is not None]
        mae=[x["mae"] for x in first if x["mae"] is not None]
        out[str(st)]=dict(sessions=len(first),priced=len(mfe),median_mfe=round(median(mfe),2) if mfe else None,
                          median_mae=round(median(mae),2) if mae else None,
                          attempts=dict(Counter(str(x["attempt"]) for x in first)))
    out["counts"]=dict(sum((Counter(r["counts"]) for r in rs),Counter()))
    return out
