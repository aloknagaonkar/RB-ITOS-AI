"""WALL-04: causal primary wall selection vs independent price tests. Research only."""
import argparse
from collections import Counter, defaultdict
from contextlib import closing
from datetime import date,timedelta
import hashlib
import json
import math
from pathlib import Path
from statistics import median,mean
import sys

sys.path.insert(0,str(Path(__file__).resolve().parent))
import research_nifty_oi_mrpe_three_strike_pcr_v1 as pcr
import research_nifty_oi_pcr_market_transitions_v1 as transitions
from research_nifty_oi_mrpe_three_strike_pcr_v1 import audit,candidate,core,dependencies,need,safe_out,write_atomic

MODEL="WALL04_PRIMARY_SELECTION_RESEARCH_V1"
TRANSITION_PIN="b6da52cf55ac3372fa534b201d55fbc528cd9d04c760b74c81786bf27fafa9a8"
PCR_PIN="0facb5cf91500941e038a3ae5b92f57999301a262c0b01fb6a2ca14daf5e02d5"
STEP=timedelta(minutes=3)
SIDES=("FARSH","CHHAT")
VARIANTS=("LEGACY_TACTICAL","EST_10L_6M_NEAREST","EST_10L_9M_NEAREST",
          "EST_10L_12M_NEAREST","EST_20L_9M_NEAREST","EST_30L_9M_NEAREST",
          "EST_10L_9M_STRONGEST","EST_10L_9M_DOMINANT","EST_10L_9M_TESTED",
          "EST_10L_9M_PIVOT","PRICE_PIVOT_ONLY")
# Primary thresholds are predeclared; contact sensitivities are reported separately.
TOLS=(10,20)
HORIZON=5

def load(p):return json.loads(p.read_text())
def stamp(r):return candidate.stamp(r["time"])
def cont(a,b):return stamp(b)-stamp(a)==STEP and a["expiry"]==b["expiry"]
def valid(x):return core.num(x) and x>=0
def sense(side):return 1 if side=="FARSH" else -1
def leg(side):return "put" if side=="FARSH" else "call"
def close(r):return r["body"]["close"]
def dist(r,k,side):return sense(side)*(close(r)-k)
def near_distance(r,k,side):return sense(side)*(r["body"]["low" if side=="FARSH" else "high"]-k)
def sided(r,k,side):return dist(r,k,side)>0 and sense(side)*(r["quote_spot"]-k)>0
def oi(r,k,side):return r["legs"][k].get(leg(side)+"_oi") if k in r["legs"] else None

def streak(hist,k,side,threshold):
    """Age in elapsed minutes, 4 consecutive samples = 9 minutes."""
    n=0;first=None
    for i in range(len(hist)-1,-1,-1):
        r=hist[i]
        if (k not in core.near(r) or not core.same_keys([r,hist[-1]],k) or
            not sided(r,k,side) or not valid(oi(r,k,side)) or oi(r,k,side)<threshold):break
        if i<len(hist)-1 and not cont(r,hist[i+1]):break
        first=r["time"];n+=1
    return ((n-1)*3 if n else None),first

def pressure(hist,k,side):
    if len(hist)<4 or not all(cont(a,b) for a,b in zip(hist[-4:],hist[-3:])) or not core.same_keys(hist[-4:],k):return None
    xs=[oi(r,k,side) for r in hist[-4:]]
    if not all(valid(x) for x in xs):return None
    ds=[b-a for a,b in zip(xs,xs[1:])]
    return dict(change_lakh=audit.lakh(xs[-1]-xs[0]),falling=sum(d<0 for d in ds)>=2 and xs[-1]<xs[0],
                rising=sum(d>0 for d in ds)>=2 and xs[-1]>xs[0])

def test_count(hist,k,side,start,tol=20):
    """Prior completed approach from outside tolerance, held on correct side, close rejection."""
    n=0
    for a,b in zip(hist,hist[1:]):
        if b["time"]<start or not cont(a,b) or not core.same_keys([a,b],k):continue
        if (dist(a,k,side)>tol and sense(side)*(b["body"]["open"]-k)>=0
            and 0<=near_distance(b,k,side)<=tol and dist(b,k,side)>=tol
            and sense(side)*(close(b)-b["body"]["open"])>0):n+=1
    return n

def pivots(hist,side):
    """Price only, confirmed 2 bars either side; retained for 30m after confirmation."""
    result={}
    if len(hist)<5:return result
    field="low" if side=="FARSH" else "high"
    for i in range(2,len(hist)-2):
        h=hist[i-2:i+3];p=h[2]["body"][field]
        if not all(cont(a,b) for a,b in zip(h,h[1:])) or stamp(hist[-1])-stamp(h[-1])>timedelta(minutes=30):continue
        neighbors=[r["body"][field] for j,r in enumerate(h) if j!=2]
        if (side=="FARSH" and not all(p<x for x in neighbors)) or (side=="CHHAT" and not all(p>x for x in neighbors)):continue
        k=math.floor(p/50+.5)*50
        # Strike-level corroboration, not nearest-by-construction: maximum 15pt difference.
        if abs(k-p)>15 or not sided(hist[-1],k,side):continue
        result[k]=dict(pivot=p,pivot_time=h[2]["time"],confirmed_time=h[-1]["time"])
    return result

def selection(hist,tl,svc):
    r=hist[-1];out={};details={}
    ladder=core.near(r)
    for side in SIDES:
        z=svc.zones(list(ladder.values()),r["quote_spot"],leg(side))
        legacy=z[0]["strike"] if z else None
        pp=pivots(hist,side)
        meta={}
        for k in ladder:
            if not sided(r,k,side) or not core.identity(ladder[k]):continue
            ages={};starts={}
            for threshold in (10,20,30):
                ages[threshold],starts[threshold]=streak(hist,k,side,threshold*100000)
            relevant=oi(r,k,side);other=oi(r,k,"CHHAT" if side=="FARSH" else "FARSH")
            if not valid(relevant):continue
            tested=test_count(hist,k,side,starts[10]) if starts[10] else 0
            meta[k]=dict(wall=k,side=side,oi_lakh=audit.lakh(relevant),other_oi_lakh=audit.lakh(other) if valid(other) else None,
                ages=ages,qualified_since=starts[10],distance=abs(k-r["quote_spot"]),prior_tests=tested,
                pivot=pp.get(k),flow9=pressure(hist,k,side),keys=ladder[k]["keys"],
                dominant=valid(other) and relevant>other)
        def qualifies(m,threshold,age):
            x=m["ages"][threshold];return x is not None and x>=age
        def pick(threshold,age,extra=lambda m:True,strong=False):
            ms=[m for m in meta.values() if qualifies(m,threshold,age) and extra(m)]
            if not ms:return None
            if strong:
                local=[m for m in ms if m["distance"]<=150] or ms
                return min(local,key=lambda m:(-m["oi_lakh"],m["distance"],m["wall"]))["wall"]
            return min(ms,key=lambda m:(m["distance"],-m["oi_lakh"],m["wall"]))["wall"]
        established={m["wall"] for m in meta.values() if qualifies(m,10,9)}
        expected={x["wall"] for x in tl["wall_levels"] if x["role"]==side}
        need(established==expected,"EXISTING_10L_9M_WALL_IDENTITY")
        out[side]=dict(zip(VARIANTS,(legacy,pick(10,6),pick(10,9),pick(10,12),pick(20,9),pick(30,9),
            pick(10,9,strong=True),pick(10,9,lambda m:m["dominant"]),pick(10,9,lambda m:m["prior_tests"]>0),
            pick(10,9,lambda m:m["pivot"] is not None),
            min(pp,key=lambda k:(abs(k-r["quote_spot"]),k)) if pp else None)))
        details[side]=dict(candidates=list(meta.values()),price_pivots=pp)
    return out,details

def approach(a,b,k,side,tol):
    """Selection at previous observation; fresh approach from outside touch band."""
    return (cont(a,b) and dist(a,k,side)>tol and sense(side)*(a["quote_spot"]-k)>0
            and sense(side)*(b["body"]["open"]-k)>=0 and near_distance(b,k,side)<=tol)

def outcome(rows,i,k,side):
    """Close-only response; no intrabar ordering/fill inference."""
    for j in range(i,min(len(rows),i+HORIZON+1)):
        if j>i and not cont(rows[j-1],rows[j]):return dict(status="INCOMPLETE_GAP")
        d=dist(rows[j],k,side)
        if d<0:return dict(status="BROKEN",resolve_index=j,resolve_time=rows[j]["time"],distance=d)
        if d>=20:return dict(status="DEFENDED",resolve_index=j,resolve_time=rows[j]["time"],distance=d)
        if j==i+HORIZON:return dict(status="NO_DECISIVE_CLOSE",resolve_index=j,resolve_time=rows[j]["time"],distance=d)
    return dict(status="INCOMPLETE_END")

def flip_outcome(rows,j,k,side):
    """After break, same-price wall independently followed for 12m. OI flip is separate."""
    other="CHHAT" if side=="FARSH" else "FARSH"
    retest=None;established=None;invalid=None;complete=False
    anchor=rows[j]
    for n in range(j+1,min(len(rows),j+5)):
        r=rows[n]
        if not cont(rows[n-1],r):break
        # Price and OI both use the same wall strike; never silently move to next strike.
        if dist(r,k,other)<0:
            invalid=r["time"];complete=True;break
        if (retest is None and sense(other)*(r["body"]["open"]-k)>=0
            and 0<=near_distance(r,k,other)<=20 and dist(r,k,other)>0
            and sense(other)*(close(r)-r["body"]["open"])>0):retest=r["time"]
        if established is None and core.same_keys([anchor,r],k):
            age,_=streak(rows[j:n+1],k,other,1000000)
            if age is not None and age>=9:established=r["time"]
        if n==j+4:complete=True
    return dict(price_retest=retest,oi_new_role_9m=established,invalidated=invalid,
                complete=complete,status="INVALIDATED" if invalid else
                "PRICE_AND_OI_ROLE_FLIP" if retest and established else
                "PRICE_RETEST_ONLY" if retest else "OI_ROLE_ONLY" if established else
                "NO_ROLE_FLIP" if complete else "INCOMPLETE")

def evaluate(rows,sel,tol):
    contacts=[];pivref=[];pending={}
    for i in range(1,len(rows)):
        a,b=rows[i-1],rows[i]
        if not cont(a,b):pending.clear();continue
        for side in SIDES:
            choices=sel[i-1]["selected"][side]
            # Independent price-only pivot opportunity, selected before the contact candle.
            ref=choices["PRICE_PIVOT_ONLY"]
            if ref is not None and approach(a,b,ref,side,tol):
                result=outcome(rows,i,ref,side)
                pivref.append(dict(time=b["time"],side=side,wall=ref,decision_time=a["time"],
                    result=result["status"],selected={v:choices[v]==ref and (v=="PRICE_PIVOT_ONLY" or core.same_keys([a,b],ref)) for v in VARIANTS},
                    covered={v:choices[v] is not None and (v=="PRICE_PIVOT_ONLY" or core.same_keys([a,b],choices[v])) for v in VARIANTS}))
            for v,k in choices.items():
                if k is None or not approach(a,b,k,side,tol):continue
                key=(v,side,k)
                # Prevent the same fixed wall/variant from opening a second unresolved first test.
                if pending.get(key,-1)>=i:continue
                res=(outcome(rows,i,k,side) if v=="PRICE_PIVOT_ONLY" or core.same_keys([a,b],k) else dict(status="INCOMPLETE_CONTRACT_IDENTITY"))
                resolve=res.get("resolve_index",i+HORIZON)
                pending[key]=resolve
                meta=next((m for m in sel[i-1]["detail"][side]["candidates"] if m["wall"]==k),None)
                entry=dict(variant=v,side=side,wall=k,time=b["time"],decision_time=a["time"],
                    decision_spot=a["quote_spot"],contact_candle=b["body"],result=res,
                    contact_penetrated=near_distance(b,k,side)<0,meta=meta)
                if res["status"]=="BROKEN":entry["role_flip"]=flip_outcome(rows,res["resolve_index"],k,side)
                contacts.append(entry)
    return contacts,pivref

def select_stats(sessions,tol):
    result={}
    for v in VARIANTS:
        for side in ("ALL",*SIDES):
            daily=[];contacts=[];piv=[];rows=0;available=0;shifts=0;comps=0;distance=[];active_by={};legacy_same=0;legacy_comp=0
            for s in sessions:
                xs=s["selection"]; ss=SIDES if side=="ALL" else (side,)
                for role in ss:
                    prev=None
                    for x in xs:
                        rows+=1;k=x["selected"][role][v]
                        baseline=x["selected"][role]["LEGACY_TACTICAL"]
                        if k is not None:
                            available+=1;distance.append(abs(x["spot"]-k))
                        if k is not None and baseline is not None:
                            legacy_comp+=1;legacy_same+=k==baseline
                        if prev is not None and x["expiry"]==prev["expiry"] and stamp(x)-stamp(prev)==STEP:
                            old=prev["selected"][role][v]
                            if old is not None and k is not None:comps+=1;shifts+=old!=k
                        prev=x
                cs=[c for c in s["evaluations"][str(tol)]["contacts"] if c["variant"]==v and c["side"] in ss]
                known=[c for c in cs if c["result"]["status"] in ("DEFENDED","BROKEN","NO_DECISIVE_CLOSE")]
                if known:daily.append(sum(c["result"]["status"]=="DEFENDED" for c in known)/len(known))
                contacts.extend(cs)
                piv.extend(x for x in s["evaluations"][str(tol)]["pivot_reference"] if x["side"] in ss)
            counts=Counter(c["result"]["status"] for c in contacts)
            complete=sum(counts[k] for k in ("DEFENDED","BROKEN","NO_DECISIVE_CLOSE"))
            flip=Counter(c["role_flip"]["status"] for c in contacts if "role_flip" in c)
            matched=[x for x in piv if x["selected"][v]]
            result[v+"|"+side]=dict(rows=rows,available=available,selection_shifts=shifts,selection_comparable=comps,
                legacy_same=legacy_same,legacy_comparable=legacy_comp,median_distance=median(distance) if distance else None,
                contacts=len(contacts),complete=complete,defended=counts["DEFENDED"],broken=counts["BROKEN"],
                no_decisive=counts["NO_DECISIVE_CLOSE"],incomplete=len(contacts)-complete,
                median_daily_defense=median(daily) if daily else None,contact_sessions=len(daily),role_flip=dict(flip),
                price_pivot_reference=dict(total=len(piv),variant_available=sum(x["covered"][v] for x in piv),
                    matched=len(matched),matched_outcomes=dict(Counter(x["result"] for x in matched)),
                    all_outcomes=dict(Counter(x["result"] for x in piv))))
    return result

def session(label,mode,rows,tl,svc):
    hist=[];out=[]
    for i,(r,t) in enumerate(zip(rows,tl)):
        need(all(r[k]==t[k] for k in ("time","expiry","observation_id","available_at")) and r["quote_spot"]==t["spot"],"ROW_IDENTITY")
        if i and not cont(rows[i-1],r):hist=[]
        # Full contiguous day retained for correct age; pivot function restricts lookback.
        hist.append(r)
        selected,detail=selection(hist,t,svc)
        out.append(dict(time=r["time"],available_at=r["available_at"],expiry=r["expiry"],observation_id=r["observation_id"],
            spot=r["quote_spot"],body=r["body"],selected=selected,detail=detail,
            pcr=t["pcr"],opening_net_lakh=t["net_oi_lakh"]))
    ev={}
    for tol in TOLS:
        c,p=evaluate(rows,out,tol)
        ev[str(tol)]=dict(contacts=c,pivot_reference=p)
    return dict(label=label,mode=mode,selection=out,evaluations=ev)

def self_test():
    from datetime import datetime
    t=datetime.fromisoformat("2026-12-31T10:00:00+05:30")
    def row(i,c,o=None,h=None,l=None,put=1500000,call=2000000):
        o=c if o is None else o;h=max(o,c) if h is None else h;l=min(o,c) if l is None else l
        return dict(time=(t+i*STEP).isoformat(),available_at=(t+i*STEP+timedelta(seconds=30)).isoformat(),
            expiry="x",observation_id=i,quote_spot=c,body=dict(open=o,high=h,low=l,close=c),
            legs={100:dict(strike=100,keys=["c","p"],put_oi=put,call_oi=call)})
    rr=[row(i,130) for i in range(4)]
    need(streak(rr,100,"FARSH",1000000)[0]==9,"STREAK_TEST")
    need(streak(rr,100,"FARSH",2000000)[0] is None,"THRESHOLD_TEST")
    need(streak([rr[0],rr[3]],100,"FARSH",1000000)[0]==0,"GAP_RESET")
    touch=row(4,125,130,135,103)
    need(approach(rr[-1],touch,100,"FARSH",20),"APPROACH_TEST")
    need(not approach(rr[-1],touch,100,"CHHAT",20),"WRONG_SIDE_TEST")
    need(outcome(rr+[touch],4,100,"FARSH")["status"]=="DEFENDED","DEFENSE_TEST")
    broken=row(4,90,130,135,85)
    need(outcome(rr+[broken],4,100,"FARSH")["status"]=="BROKEN","BREAK_TEST")
    f=rr+[broken,row(5,85,90,98,80),row(6,78,85,90,75),row(7,75),row(8,74)]
    need(flip_outcome(f,4,100,"FARSH")["status"]=="PRICE_AND_OI_ROLE_FLIP","ROLE_FLIP_TEST")
    candles=[row(0,126,l=122),row(1,122,l=115),row(2,112,l=102),row(3,120,l=115),row(4,125,l=121)]
    need(100 in pivots(candles,"FARSH") and 100 not in pivots(candles[:-1],"FARSH"),"PIVOT_CAUSAL_TEST")
    # Selection end-to-end, including exact agreement with current established wall baseline.
    from types import SimpleNamespace
    fake=SimpleNamespace(zones=lambda ladder,spot,side: [
        {"strike":l["strike"]} for l in ladder if (l["strike"]<spot if side=="put" else l["strike"]>spot)])
    tl,_,_=audit.timeline(rr+[touch],100,lambda _:None)
    sess=session("2026-12-31","SYNTHETIC",rr+[touch],tl,fake)
    need(sess["selection"][2]["selected"]["FARSH"]["EST_10L_9M_NEAREST"] is None and
         sess["selection"][3]["selected"]["FARSH"]["EST_10L_9M_NEAREST"]==100,"SELECT_ESTABLISHED_TEST")
    need(any(x["variant"]=="EST_10L_9M_NEAREST" and x["result"]["status"]=="DEFENDED" for x in sess["evaluations"]["20"]["contacts"]),"QUALIFIED_CONTACT_TEST")
    short=session("2026-12-31","SYNTHETIC",rr,tl[:4],fake)
    need(short["selection"]==sess["selection"][:4],"SELECTION_PREFIX_TEST")
    rr[-1]["legs"][100]["keys"]=["new","p"]
    need(streak(rr,100,"FARSH",1000000)[0]==0,"CONTRACT_RESET")
    print("WALL04_SELECTION_SELF_TEST_PASS",flush=True)

def main():
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--self-test",action="store_true")
    ap.add_argument("--repo",type=Path);ap.add_argument("--transition-report",type=Path);ap.add_argument("--report",type=Path)
    a=ap.parse_args()
    need(hashlib.sha256(Path(transitions.__file__).read_bytes()).hexdigest()==TRANSITION_PIN and
         hashlib.sha256(Path(pcr.__file__).read_bytes()).hexdigest()==PCR_PIN,"SOURCE_PIN")
    pcr.verify();self_test()
    if a.self_test:return
    need(all((a.repo,a.transition_report,a.report)),"ARGUMENTS_REQUIRED")
    repo=a.repo.resolve();out=a.report.resolve();safe_out(repo,out)
    ref=load(a.transition_report/"summary.json")
    need(ref["model"]==transitions.MODEL and ref["engine_changed"] is False and ref["broker_execution_enabled"] is False and ref["observation_only"] is True,"REFERENCE_PROVENANCE")
    labels=ref["qualified"];days=[x for x in labels if x<="2026-12-30"]
    need(len(days)==50 and days==sorted(set(days)) and days[-2:]==["2026-12-29","2026-12-30"] and
         all(date.fromisoformat(d).isoformat()==d for d in days) and
         set(labels)==set(days)|{"2026-12-31",*[f"2027-01-01_LATENCY_{n}" for n in (0,30,45)]} and len(labels)==54,
         "COHORT_IDENTITY")
    deps=dependencies(repo);common,svc=deps[:2]
    out.mkdir(parents=True,exist_ok=False);results={}
    with closing(common.connect(repo/"data/lab.db")) as db:
        db.execute("PRAGMA query_only=ON");need(db.execute("PRAGMA query_only").fetchone()[0]==1,"READ_ONLY_REQUIRED")
        db.execute("BEGIN")
        for label in labels:
            old=load(a.transition_report/(label+".json"));day=label[:10]
            mode=old["mode"]
            need(old["label"]==label and mode==("RECOVERED_HYPOTHETICAL_"+label.rsplit("_",1)[-1]+"S" if "LATENCY" in label else "CONTEMPORANEOUS_VERIFIED"),"SESSION_PROVENANCE")
            rows=[]
            for r in old["rows"]:
                rec=db.execute("SELECT snapshot FROM observations WHERE session_date=? AND id=?",(day,r["observation_id"])).fetchone()
                need(rec is not None,"ORIGINAL_OBSERVATION_MISSING")
                snap=json.loads(rec[0]);spot,strikes=svc.unpack(snap)
                need(spot==r["spot"] and snap["expiry"]==r["expiry"],"SNAPSHOT_IDENTITY")
                q=dict(time=r["time"],available_at=r["available_at"],expiry=r["expiry"],observation_id=r["observation_id"],
                    quote_spot=spot,body=r["body"],legs=audit.legs(snap,strikes))
                need(pcr.ratio(q,tuple(core.near(q)))==r["features"]["LADDER"]["ratio"],"PCR_REFERENCE_IDENTITY")
                rows.append(q)
            tl,events,_=audit.timeline(rows,old["base"],svc.cricket)
            need(all(t["net_oi_lakh"]==r["opening_net_lakh"] for t,r in zip(tl,old["rows"])),"NET_REFERENCE_IDENTITY")
            result=session(label,mode,rows,tl,svc)
            result["wall_events"]=events
            write_atomic(out/(label+".json"),result)
            # Retain compact selection for aggregate comparison, full strike details remain on disk.
            for x in result["selection"]:x.pop("detail")
            result.pop("wall_events")
            results[label]=result
            print("WALL04_SESSION",label,json.dumps(dict(paired=len(rows),contacts=len(result["evaluations"]["20"]["contacts"]),
                pivot_reference=len(result["evaluations"]["20"]["pivot_reference"]))),flush=True)
    splits=dict(HISTORICAL_48=days[:-2],EARLY_24=days[:24],LATE_24=days[24:-2],REFERENCE_29_30=days[-2:])
    splits.update({k:[k] for k in labels if k not in days})
    cohorts={k:{str(tol):select_stats([results[x] for x in ds],tol) for tol in TOLS} for k,ds in splits.items()}
    write_atomic(out/"summary.json",dict(model=MODEL,qualified=labels,cohorts=cohorts,
        observation_only=True,engine_changed=False,broker_execution_enabled=False,auto_promotion=False,
        notes=["No new wall logic deployed. Existing tactical selection via pinned service zones, and 10L/9m wall set matched against existing lifecycle.",
               "Each candidate selected from available rows before the contact candle. Fresh approach requires prior close outside tolerance, quote on correct side, next open on original side and next extreme reaches tolerance. Contacts may penetrate; response based on close only. Same wall/variant unresolved tests are not duplicated.",
               "OI-selected contact requires matching contract identity at selection and contact; price response after contact uses price only. Defense/break measured from fixed wall: first observed close at least 20pts on original side or any close across wall, within contact candle plus five future 3m closes. Incomplete and no decisive close retained; no fill or P&L.",
               "Price-only reference is two-sided 5-bar pivot confirmed with 2 later bars before decision; round to 50 strike only if within 15pts; age <=30m since confirmation. Pivot is a proxy for independent corroboration, not ground truth.",
               "Threshold/persistence and selection rules predeclared, 10/20pt contact tolerances separate; prior tested requires earlier defended contact on same continuously qualified contracts. Role reversal tracks original wall for 12m; price retest and 9m new-role OI persistence separate.",
               "Historical 48, early/late halves and 29/30 reference separate. Jan1 latency scenarios are retrospective and not independent."] ))
    for label,bytol in cohorts.items():
        for tol,groups in bytol.items():
            if tol=="10" and label!="HISTORICAL_48":continue
            for key,x in groups.items():
                if label!="HISTORICAL_48" and not key.endswith("|ALL"):continue
                print("WALL04_COMPARISON",label,tol,key,json.dumps(x,separators=(",",":")),flush=True)
    # Print discovery windows around the important transition, with actual candidate age and OI.
    for label,start,end,targets in (("2026-12-31","12:24","13:15",(25050,25100,25150,25200)),
                                   ("2027-01-01_LATENCY_30","09:30","10:15",(25150,25200,25250,25300))):
        result=load(out/(label+".json"))
        for x in result["selection"]:
            if not start<=x["time"][11:16]<=end:continue
            meta={side:[m for m in x["detail"][side]["candidates"] if m["wall"] in targets] for side in SIDES}
            print("WALL04_FOCUS",label,json.dumps(dict(time=x["time"],spot=x["spot"],close=x["body"]["close"],
                selected=x["selected"],targets=meta),separators=(",",":")),flush=True)
        for e in result["wall_events"]:
            if start<=e["time"][11:16]<=end and e["wall"] in targets and e["kind"] in ("WALL_ESTABLISHED","WALL_WEAKENING","CHHAT_TOOTA","FARSH_TOOTA","CHHAT_TOOTA_RETEST","FARSH_TOOTA_RETEST","ROLE_FLIP_ESTABLISHED","FAILED_ROLE_REVERSAL","RETEST_EXPIRED"):
                print("WALL04_FOCUS_LIFECYCLE",label,json.dumps({k:e.get(k) for k in ("time","wall","kind","side","prior_age","from_role","to_role","wall_call_oi_lakh","wall_put_oi_lakh")},separators=(",",":")),flush=True)
    print("WALL04_PRIMARY_SELECTION_RESEARCH_COMPLETE",out,flush=True)
if __name__=="__main__":main()
