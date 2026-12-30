"""Fixed-strike OI wall strength and pattern association. Read-only research."""
import argparse
import hashlib
import json
import math
import sqlite3
import sys
from collections import Counter, defaultdict
from contextlib import closing
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from pathlib import Path
from statistics import median

sys.path.insert(0,str(Path(__file__).resolve().parent))
from research_nifty_oi_wall_qualification_v1 import Wall as ContactWall, finite, STEP
from nifty_oi_fcw_lifecycle_v1 import Wall as PatternWall, Basket, quadrant
from nifty_oi_four_pattern_replay_core_v1 import PATTERNS, gating

WINDOWS=(3,6,9,15)
AGES=(6,9,15)
THRESHOLD=1_000_000
HORIZON=5
SIDES=("FARSH","CHHAT")

def usable(leg):
    return bool(leg and all(finite(leg.get(k)) and leg[k]>=0 for k in
                            ("call_oi","put_oi")))

def flow(history,side,minutes):
    """At one timestamp only; history already contiguous and same fixed strike/expiry."""
    n=minutes//3
    if len(history)<n+1: return dict(state="UNAVAILABLE")
    h=history[-n-1:]
    if any(b[0]-a[0]!=STEP for a,b in zip(h,h[1:])): return dict(state="UNAVAILABLE")
    leg="put" if side=="FARSH" else "call"
    oi=[x[1][leg+"_oi"] for x in h]
    if not all(finite(v) and v>=0 for v in oi) or oi[0]<=0: return dict(state="UNAVAILABLE")
    ds=[b-a for a,b in zip(oi,oi[1:])]
    r=sum(d>0 for d in ds); f=sum(d<0 for d in ds)
    change=oi[-1]-oi[0]; pct=100*change/oi[0]
    state=("RISING" if change>0 and r>n/2 else
           "FALLING" if change<0 and f>n/2 else
           "FLAT" if not any(ds) else "MIXED")
    quad=quadrant(h[0][1],h[-1][1],leg)
    return dict(state=state,delta=change,pct=round(pct,6),rising=r,falling=f,
                quadrant=quad,intervals=n,asof=h[-1][0].isoformat())

def features(history,side):
    return {str(m):flow(history,side,m) for m in WINDOWS}

@dataclass
class StrengthWall(ContactWall):
    history:list=field(default_factory=list)
    def update(self,cut,spot,body,leg):
        if not usable(leg) or not body or not finite(spot) or (self.last is not None and cut-self.last!=STEP):
            self.history=[]
        old=self.side
        before=features(self.history,old) if old else {}
        es=super().update(cut,spot,body,leg if usable(leg) else None)
        tag=lambda x: x.update(precontact_flow=before) if x.get("contact_at")==cut.isoformat() else None
        for e in es: tag(e)
        if self.pending: tag(self.pending)
        if usable(leg) and body and finite(spot):
            self.history=(self.history+[(cut,dict(leg))])[-6:]
        return es

def record_pattern(event,cut,spot,body,expiry,obs,flows,contexts,quad):
    side="CE" if event["side"]=="FARSH" else "PE"
    original="FARSH" if event["kind"] in ("FARSH_BOUNCE","FARSH_TOOTA","FARSH_TOOTA_RETEST") else "CHHAT"
    return dict(kind=event["kind"],wall=event["wall"],persistence=event["persistence"],
        prior_age=event["prior_age"],original_wall=original,trade_side=side,time=cut.isoformat(),
        spot=spot,close=body["close"],expiry=expiry,observation_id=obs,
        before_flow=flows[original]["before"],decision_flow=flows[original]["current"],
        contexts=contexts,quadrant=quad)

def pattern_outcome(e, boundaries):
    """First future verified close at +/-20 from signal quote, max five bars."""
    t=datetime.fromisoformat(e["time"]); sign=1 if e["trade_side"]=="CE" else -1
    last=None
    for i in range(1,HORIZON+1):
        b=boundaries.get(t+i*STEP)
        if b is None or b["expiry"]!=e["expiry"]: return dict(outcome="UNRESOLVED",points=None)
        last=sign*(b["close"]-e["spot"])
        if last>=20: return dict(outcome="FAVORABLE20",points=round(last,4))
        if last<=-20: return dict(outcome="ADVERSE20",points=round(last,4))
    return dict(outcome="TIMEOUT",points=round(last,4))

def metrics(es,success,fail):
    c=Counter(x["outcome"] for x in es)
    unresolved=sum(v for k,v in c.items() if "UNRESOLVED" in k)
    complete=len(es)-unresolved
    vals=[x["points"] for x in es if finite(x.get("points"))]
    return dict(n=len(es),complete=complete,success=c[success],failure=c[fail],
        inconclusive=complete-c[success]-c[fail],unresolved=unresolved,
        success_pct=round(100*c[success]/complete,2) if complete else None,
        sessions=len({(x.get("contact_at") or x["time"])[:10] for x in es}),
        median_points=round(median(vals),2) if vals else None)

def group_metrics(es,key, success, fail):
    groups=defaultdict(list)
    for e in es: groups[key(e)].append(e)
    return {str(k):metrics(v,success,fail) for k,v in sorted(groups.items())}

def summaries(contacts,patterns):
    cs={}; ps={}
    for age in AGES:
        for side in SIDES:
            es=[e for e in contacts if e["persistence"]==age and e["side"]==side]
            k=f"{side}|{age}m"; c={"ALL":metrics(es,"DEFENDED","BROKEN")}
            for m in WINDOWS:
                def f(e): return e.get("precontact_flow",{}).get(str(m),{})
                c[f"FLOW_{m}"]=group_metrics(es,lambda e:f(e).get("state","UNAVAILABLE"),"DEFENDED","BROKEN")
                c[f"QUADRANT_{m}"]=group_metrics(es,lambda e:f(e).get("quadrant","UNAVAILABLE"),"DEFENDED","BROKEN")
            cs[k]=c
        for kind in PATTERNS:
            es=[e for e in patterns if e["persistence"]==age and e["kind"]==kind]
            k=f"{kind}|{age}m"; p={"ALL":metrics(es,"FAVORABLE20","ADVERSE20")}
            for m in WINDOWS:
                for phase in ("before_flow","decision_flow"):
                    def f(e): return e[phase].get(str(m),{})
                    p[f"{phase}_{m}"]=group_metrics(es,lambda e:f(e).get("state","UNAVAILABLE"),"FAVORABLE20","ADVERSE20")
                    p[f"{phase}_quadrant_{m}"]=group_metrics(es,lambda e:f(e).get("quadrant","UNAVAILABLE"),"FAVORABLE20","ADVERSE20")
            for basket in ("LOCKED","D15_2"):
                p[basket]={}
                for gate in ("STRUCTURE","OI_CONFIRM","OI_ROW_F_QUADRANT","OI_MOMENTUM_QUADRANT","CRICKET_PCR","CRICKET_PCR_NET_SLOPE","CRICKET_PCR_PCR_SLOPE"):
                    xs=[e for e in es if e["contexts"][basket]["gates"].get(gate) is True]
                    p[basket][gate]=metrics(xs,"FAVORABLE20","ADVERSE20")
                    for state in ("RISING","FALLING"):
                        ys=[e for e in xs if e["decision_flow"]["9"].get("state")==state]
                        p[basket][gate+"_"+state+"9"]=metrics(ys,"FAVORABLE20","ADVERSE20")
            ps[k]=p
    return dict(contacts=cs,patterns=ps)

def context(row,previous,side,quad):
    sig,net,pcr=row.get("signal"),row.get("difference"),row.get("pcr")
    g=gating(side,sig,pcr,net,quad)
    g["CRICKET_PCR"]=g["cricket"] and g["pcr_pass"]
    sign=1 if side=="CE" else -1
    pn=previous.get("difference") if previous else None; pp=previous.get("pcr") if previous else None
    nd=net-pn if finite(net) and finite(pn) else None
    pd=pcr-pp if finite(pcr) and finite(pp) else None
    g["CRICKET_PCR_NET_SLOPE"]=g["CRICKET_PCR"] and nd is not None and sign*nd>0
    g["CRICKET_PCR_PCR_SLOPE"]=g["CRICKET_PCR"] and pd is not None and sign*pd>0
    return dict(signal=sig,net=net,pcr=pcr,net_delta=nd,pcr_delta=pd,gates=g)

def day_run(repo,day,common,svc,sh,q,read_observations,journal_samples,delays):
    start=datetime.combine(date.fromisoformat(day),time(9,15),svc.IST); end=start+timedelta(hours=6,minutes=15)
    if datetime.now(svc.IST)<end+timedelta(seconds=30): raise ValueError("SESSION_NOT_COMPLETE")
    dbpath=repo/"data/lab.db"
    meta=[o for o in read_observations(dbpath,day,svc.stamp) if o["recorded"]<=end+timedelta(seconds=30)]
    rows=[o for o in common.source_rows(meta,day,svc) if start<=o["received"]<=o["recorded"]<=end+timedelta(seconds=30)]
    anchors=common.anchors(rows,start,svc); ids={o["id"] for o in rows}
    if len(rows)<1300: raise ValueError("INSUFFICIENT_FRESH_OBSERVATIONS:"+str(len(rows)))
    if start not in anchors or max(o["received"] for o in rows)<end-timedelta(minutes=1):
        raise ValueError("OPEN_CLOSE_COVERAGE_MISSING")
    journal=repo/"data/live-observation/hilega-directional-market-evidence-v1"/f"{day}.jsonl"
    _,samples=journal_samples(journal,svc.stamp,sh.canonical)
    samples=[s for s in samples if s[0]<=end+timedelta(seconds=30)]
    evidence=sh.Evidence(journal); evidence.caught_up=True
    contact_states={}; pattern_states={}; flow_history={}; coverage=Counter(); contacts=[]; patterns=[]; boundaries={}
    raw_history=[]; cache={}; previous_expiry=None
    with closing(common.connect(dbpath)) as db:
        db.execute("PRAGMA query_only=ON"); db.execute("BEGIN")
        def snap(i):
            r=db.execute("SELECT snapshot FROM observations WHERE session_date=? AND id=?",(day,i)).fetchone()
            if not r: raise ValueError("SNAPSHOT_MISSING")
            return json.loads(r[0])
        opening,_=svc.unpack(snap(anchors[start]["id"])); base=math.floor(opening/100)*100
        basket=Basket(base,15,2)
        def past(b):
            h=cache.setdefault(b,[])
            for cut,o,s in raw_history[len(h):]:
                h.append(svc.make_row(s,o["id"],cut,b,h))
            return h
        def add(es,expiry):
            contacts.extend(dict(e,expiry=expiry) for e in es if e["outcome"]!="ESTABLISHED")
        for i in range(126):
            cut=start+i*STEP; anchor=anchors.get(cut)
            if not anchor: continue
            s=snap(anchor["id"]); old=past(base); prev=old[-1] if old else None
            row=svc.make_row(s,anchor["id"],cut,base,old)
            pair=None
            if prev and svc.stamp(prev["time"])+STEP==cut and prev["expiry"]==row["expiry"]:
                _,_,pair=delays(cut,samples,meta,row["expiry"],day,svc.UNDERLYING,evidence,max_window=60)
            if not pair or pair["id"] not in ids or pair["recorded"]<anchor["recorded"]:
                raw_history.append((cut,anchor,s)); continue
            body=common.g.verified_ohlc(cut,pair["received"],evidence,samples,svc,q)
            if not body or body["open"]!=pair["body"]["open"] or body["close"]!=pair["body"]["close"]:
                raw_history.append((cut,anchor,s)); continue
            coverage["verified_boundaries"]+=1
            ss=snap(pair["id"]); spot,strikes=svc.unpack(ss); expiry=row["expiry"]
            boundaries[cut]=dict(close=body["close"],expiry=expiry)
            if previous_expiry is not None and previous_expiry!=expiry:
                for key,w in contact_states.items(): add(w.end(cut),key[0])
                contact_states.clear(); pattern_states.clear(); flow_history.clear()
            previous_expiry=expiry
            basket.update(cut,expiry,body["close"])
            bases={"LOCKED":base,"D15_2":basket.base}
            current={name:svc.make_row(ss,pair["id"],cut,b,past(b)) for name,b in bases.items()}
            prevs={name:(past(b)[-1] if past(b) else None) for name,b in bases.items()}
            raw_history.append((cut,anchor,s))
            active=set(); quadrant_cache={}
            for level,leg in strikes.items():
                if not finite(level) or not finite(spot) or abs(level-spot)>500: continue
                identity=(expiry,level); active.add(identity)
                h=flow_history.get(identity,[])
                if h and h[-1][0]+STEP!=cut: h=[]
                before={side:features(h,side) for side in SIDES}
                hh=(h+[(cut,dict(leg))])[-6:] if usable(leg) else []; flow_history[identity]=hh
                flows={side:dict(before=before[side],current=features(hh,side)) for side in SIDES}
                for age in AGES:
                    key=(*identity,age)
                    w=contact_states.setdefault(key,StrengthWall(level,THRESHOLD,age))
                    add(w.update(cut,spot,body,leg),expiry)
                    pw=pattern_states.setdefault(key,PatternWall(level,THRESHOLD,age))
                    if not usable(leg) or not all(finite(leg.get(k)) for k in ("call_ltp","put_ltp")):
                        pw.reset(); pw.prior_count=0; continue
                    # Same continuity guard as the earlier four-pattern replay.
                    # A reversal requires 30m history, independently of 15m flow tail.
                    if pw.last is None or cut-pw.last!=STEP: pw.prior_count=0
                    prior_count=getattr(pw,"prior_count",0)
                    evs=pw.update(cut,expiry,spot,body,leg); pw.prior_count=prior_count+1
                    for ev in evs:
                        kind=ev["kind"]
                        if kind not in PATTERNS or not svc.row_e_entry_window(cut): continue
                        if kind in ("FARSH_BOUNCE","CHHAT_REJECTION") and prior_count<10: continue
                        side="CE" if ev["side"]=="FARSH" else "PE"
                        # Resolve each basket's own traded ITM quadrant; no wall-quadrant substitution.
                        contexts={}; quadrants={}
                        for name,r in current.items():
                            strike=svc.candidate(r,side=="CE","ITM")["strike"]
                            ck=(bases[name],strike,side)
                            if ck not in quadrant_cache:
                                qq=q.compare(q.records(db.execute,r,pair["recorded"].astimezone(svc.IST)),r,strike,side,pair["recorded"])
                                quadrant_cache[ck]=qq.get("quadrant")
                            quadrants[name]=quadrant_cache[ck]
                            contexts[name]=context(r,prevs[name],side,quadrants[name])
                        patterns.append(record_pattern(ev,cut,spot,body,expiry,pair["id"],flows,contexts,quadrants))
            for key,w in contact_states.items():
                if key[:2] not in active and (w.side or w.pending):
                    add(w.update(cut,None,None,None),key[0])
            for key,w in pattern_states.items():
                if key[:2] not in active: w.reset(); w.prior_count=0
            for key in list(flow_history):
                if key not in active: del flow_history[key]
        for key,w in contact_states.items(): add(w.end(end),key[0])
    if coverage["verified_boundaries"]<119: raise ValueError("VERIFIED_COVERAGE_BELOW_95_PERCENT")
    # Deterministic nearest wall per kind, age and boundary, before outcomes or gates.
    chosen={}
    for e in patterns:
        k=(e["time"],e["kind"],e["persistence"])
        rank=(abs(e["spot"]-e["wall"]),e["wall"])
        if k not in chosen or rank<(abs(chosen[k]["spot"]-chosen[k]["wall"]),chosen[k]["wall"]): chosen[k]=e
    patterns=[dict(e,**pattern_outcome(e,boundaries)) for e in chosen.values()]
    return dict(day=day,coverage=dict(coverage),observations=len(rows),contacts=contacts,patterns=patterns,basket_shifts=basket.shifts)

def main():
    p=argparse.ArgumentParser(description=__doc__); p.add_argument("--repo",type=Path,required=True)
    p.add_argument("--report",type=Path,required=True); p.add_argument("--qualification",type=Path,required=True)
    a=p.parse_args(); repo=a.repo.resolve(); out=a.report.resolve()
    if out.exists() or out==repo or repo in out.parents: raise ValueError("NEW_REPORT_OUTSIDE_REPO_REQUIRED")
    baseline=json.loads((a.qualification/"summary.json").read_text())
    if baseline.get("model")!="NIFTY_OI_WALL_QUALIFICATION_V1" or baseline.get("broker_execution_enabled") is not False:
        raise ValueError("WRONG_QUALIFICATION_REPORT")
    days=baseline["dates"]
    if sorted(set(days))!=days or not days: raise ValueError("INVALID_DATE_LIST")
    sys.path.insert(0,str(repo/"backend"))
    import research_nifty_oi_fec_cec_independent_v1 as common
    from qualify_nifty_oi_confirmation_timing_v1 import read_observations,journal_samples,delays
    from market_lab import nifty_three_strike_oi_service_v1 as svc,nifty_oi_row_f_shadow_v1 as sh,nifty_oi_quadrant_v1 as q
    for mod in (svc,sh,q):
        if hashlib.sha256(Path(mod.__file__).read_bytes()).hexdigest()!=common.PINS[Path(mod.__file__).name]:
            raise ValueError("RUNTIME_PIN_MISMATCH:"+mod.__file__)
    print("RUNTIME_PINS_PASS",flush=True); out.mkdir(parents=True); runs=[]
    for day in days:
        r=day_run(repo,day,common,svc,sh,q,read_observations,journal_samples,delays)
        ref=json.loads((a.qualification/f"{day}.json").read_text())
        # Ensure contact population matches earlier replay for primary ages.
        def identity(e):
            return (e["contact_at"],e["side"],e["wall"],e["persistence"],e["outcome"],e["resolved_at"])
        expected=sorted(identity(e) for e in ref["events"] if e["outcome"]!="ESTABLISHED" and e["threshold"]==THRESHOLD and e["persistence"] in AGES)
        actual=sorted(identity(e) for e in r["contacts"])
        if expected!=actual: raise RuntimeError("CONTACT_BASELINE_MISMATCH:"+day+":"+str(len(expected))+":"+str(len(actual)))
        (out/f"{day}.json").write_text(json.dumps(r,allow_nan=False,separators=(",",":")))
        runs.append(r); print("STRENGTH_SESSION",day,json.dumps(dict(contacts=len(actual),patterns=len(r["patterns"]),basket_shifts=r["basket_shifts"],coverage=r["coverage"])),flush=True)
    cohorts={"ALL":runs,"DEVELOPMENT":[r for r in runs if r["day"]<"2026-12-01"],
             "LATER":[r for r in runs if "2026-12-01"<=r["day"]<"2026-12-29"],
             "DISCOVERY_29_30":[r for r in runs if r["day"]>="2026-12-29"]}
    summary=dict(model="NIFTY_OI_WALL_STRENGTH_V1",observation_only=True,broker_execution_enabled=False,
                 contact_baseline_verified=True,dates=days,threshold=THRESHOLD,persistence=list(AGES),windows=list(WINDOWS),
                 notes=["Pre-contact flow ends at previous verified boundary. Pattern decision flow ends at signal boundary.",
                 "Defense outcomes replicate qualification. Pattern outcomes: first future close +/-20 from signal quote, five bars max, not trade P&L.",
                 "One nearest candidate per kind/age/boundary; overlapping outcomes not independent. All cohorts retrospective.",
                 "OI rising/falling describes OI, not directly writing/unwinding; quadrant is OI+premium proxy.",
                 "Dynamic basket D15_2 is research only, same fixed wall identity."],cohorts={})
    for name,rs in cohorts.items():
        s=summaries([e for r in rs for e in r["contacts"]],[e for r in rs for e in r["patterns"]])
        summary["cohorts"][name]=dict(dates=[r["day"] for r in rs],**s)
        print("STRENGTH_COHORT",name,len(rs),flush=True)
        for k,v in s["contacts"].items():
            print("STRENGTH_WALL",name,k,json.dumps({x:v[x] for x in ("ALL","FLOW_3","FLOW_6","FLOW_9","FLOW_15","QUADRANT_9")},separators=(",",":")),flush=True)
        for k,v in s["patterns"].items():
            if k.endswith("|6m") or k.endswith("|9m"):
                print("STRENGTH_PATTERN",name,k,json.dumps({**{x:v[x] for x in ("ALL","before_flow_9","decision_flow_9","decision_flow_quadrant_9")}, **{b:{g:v[b][g] for g in ("OI_CONFIRM","CRICKET_PCR","CRICKET_PCR_NET_SLOPE","CRICKET_PCR_PCR_SLOPE","OI_CONFIRM_RISING9","OI_CONFIRM_FALLING9")} for b in ("LOCKED","D15_2")}},separators=(",",":")),flush=True)
    (out/"summary.json").write_text(json.dumps(summary,indent=2,allow_nan=False))
    print("CONTACT_BASELINE_IDENTITY_PASS",len(runs),flush=True)
    print("READ_ONLY_WALL_STRENGTH_COMPLETE",out,flush=True)
if __name__=="__main__":main()
