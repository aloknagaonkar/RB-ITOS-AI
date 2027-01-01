"""Sequential PCR gate qualification in private research namespaces. No live modifications."""
import argparse
from collections import Counter, defaultdict
import hashlib
import inspect
import json
from pathlib import Path
import sys
import sqlite3

sys.path.insert(0,str(Path(__file__).resolve().parent))
import research_nifty_oi_mrpe_three_strike_pcr_v1 as pcr
from research_nifty_oi_mrpe_three_strike_pcr_v1 import core, mirror, candidate, audit, day_rows, dependencies, safe_out, write_atomic, need

MODEL="MRPE_PCR_SEQUENTIAL_RESEARCH_V1"
PIN="0facb5cf91500941e038a3ae5b92f57999301a262c0b01fb6a2ca14daf5e02d5"
FIXED="V2_OPEN_FIXED_LEVEL"
MOMENTUM="V5_WALL_MOMENTUM"

def verify():
    need(hashlib.sha256(Path(pcr.__file__).read_bytes()).hexdigest()==PIN,"PCR_ABLATION_SOURCE_PIN")
    pcr.verify()

def replace_once(source,a,b):
    need(source.count(a)==1,"SOURCE_PATCH_CONTEXT_CHANGED:"+a)
    return source.replace(a,b,1)

def private_function(fn,replacements,extra):
    # The entire source is pinned; the changes are literal, guarded and evaluated
    # only in a fresh research namespace. No module or filesystem mutation.
    source=inspect.getsource(fn)
    for a,b in replacements:source=replace_once(source,a,b)
    ns=dict(fn.__globals__,**extra)
    exec(compile(source,"<pinned_research_"+fn.__name__+">","exec"),ns)
    return ns[fn.__name__]

def evaluator(rows,base,cricket):
    idx={r["time"]:i for i,r in enumerate(rows)}
    need(len(idx)==len(rows),"DUPLICATE_ROW")
    def check(t,anchor_t,wall,direction,variant):
        i=idx[t];j=idx[anchor_t]
        need(j<=i,"FUTURE_ANCHOR")
        anchor=rows[j];h=rows[max(0,i-3):i+1]
        return pcr.features(h,anchor,pcr.freeze(anchor,base,wall),direction,base,cricket)["states"][variant]
    return check

def ack_replay(rows,base,cricket,bull,gated):
    check=evaluator(rows,base,cricket)
    anchor={}; decisions=[]
    def remember(row,wall):
        anchor.update(time=row["time"],wall=100000-wall if bull else wall)
    def allow(st,row):
        active=gated and st==(3 if bull else 5)
        if not active:return True
        state=check(row["time"],anchor["time"],anchor["wall"],1 if bull else -1,FIXED)
        decisions.append(dict(stage=st,time=row["time"],anchor=anchor["time"],state=state))
        return state=="PASS"
    patched=private_function(core.run,[
        ("        stage=st\n        e=dict(","        stage=st\n        if st==1:remember(row,wall)\n        e=dict("),
        ('            reasons=gate(f,mode,3)\n','            reasons=gate(f,mode,3)\n            if not allow(3,row):reasons.append("LOCAL_PCR_BLOCK")\n'),
        ("            if hits:ack(5,row,max(hits))","            if hits and allow(5,row):ack(5,row,max(hits))"),
    ],dict(remember=remember,allow=allow,POLICIES=mirror.POLICIES if bull else core.POLICIES))
    rr,b=(audit.mirrored(rows,base) if bull else (rows,base))
    run=patched(rr,b,cricket,"V2E_MAX3" if bull else "V2D","PURE_OI")
    if bull:
        for e in run["events"]+run["excursions"]:
            for k in ("wall","spot"):
                if k in e:e[k]=100000-e[k]
    return run,decisions

def wall_replay(rows,base,cricket,tl,wall,mp1,mp2,mode):
    check=evaluator(rows,base,cricket); decisions=[]
    def allow_break(e,direction):
        if mode not in ("BREAK","BOTH") or candidate.sign_state(e.get("net_oi_lakh"),direction)!="OPPOSED":return True
        s=check(e["time"],e["time"],e["wall"],direction,MOMENTUM)
        decisions.append(dict(stage="BREAK",time=e["time"],anchor=e["time"],wall=e["wall"],state=s))
        return s=="PASS"
    def allow_retest(e,a):
        if mode not in ("RETEST","BOTH") or a["break_sign_state"]!="OPPOSED":return True
        s=check(e["time"],a["break_time"],a["wall"],a["direction"],MOMENTUM)
        decisions.append(dict(stage="RETEST",time=e["time"],anchor=a["break_time"],wall=a["wall"],state=s))
        return s=="PASS"
    patched=private_function(candidate.replay,[
        ('                direction, old, new = BREAKS[kind]\n','                direction, old, new = BREAKS[kind]\n                if not allow_break(e,direction):\n                    active.pop(key,None)\n                    continue\n'),
        ('                n=e.get("net_oi_lakh"); start=a["break_net_lakh"]; direction=a["direction"]\n',
         '                if not allow_retest(e,a):\n                    a["terminal_status"]="PCR_RETEST_BLOCKED"\n                    active.pop(key)\n                    continue\n                n=e.get("net_oi_lakh"); start=a["break_net_lakh"]; direction=a["direction"]\n'),
    ],dict(allow_break=allow_break,allow_retest=allow_retest))
    return patched(tl,wall,mp1,mp2),decisions

def ack_records(day,run,direction,tmap):
    groups=defaultdict(list);ends={}
    for e in run["events"]:
        if e["event"]=="ACK":groups[e["attempt"]].append(e)
        else:ends[e["attempt"]]=e["event"]
    out=[]
    for a,es in groups.items():
        need([e["stage"] for e in es]==list(range(1,len(es)+1)),"ACK_SEQUENCE")
        for i,e in enumerate(es):
            t=candidate.stamp(e["time"]);r=tmap[t]
            need(e["observation_id"]==r["observation_id"] and e["available_at"]==r["available_at"],"ACK_IDENTITY")
            out.append(dict(day=day,stage=str(e["stage"]),attempt=a,time=e["time"],wall=e["wall"],
                direction=direction,observed_later_stage=i+1<len(es),
                attempt_end_status=ends.get(a,"END_OF_EVIDENCE"),
                forward={str(h):candidate.forward(tmap,t,r["expiry"],r["spot"],direction,h) for h in candidate.HORIZONS}))
    return out

def wall_records(day,run,tmap):
    out=[]
    for a,s in enumerate(run["sequences"],1):
        if s["break_sign_state"]!="OPPOSED":continue
        es=[("BREAK",s["break_time"])]
        if s["retest"]:es.append(("RETEST",s["retest"]["time"]))
        if s["role_flip"]:es.append(("ROLE_FLIP",s["role_flip"]["time"]))
        for i,(stage,at) in enumerate(es):
            t=candidate.stamp(at);r=tmap[t]
            out.append(dict(day=day,stage=stage,attempt=a,time=at,wall=s["wall"],direction=s["direction"],
                observed_later_stage=i+1<len(es),attempt_end_status=s["terminal_status"],
                forward={str(h):candidate.forward(tmap,t,r["expiry"],r["spot"],s["direction"],h) for h in candidate.HORIZONS}))
    return out

def signature(r):
    return (r["day"],r["stage"],r["time"],r["wall"],r["direction"])

def stage_summary(records):
    group=defaultdict(list)
    for r in records:group[r["stage"]].append(r)
    return {s:pcr.describe(rs) for s,rs in sorted(group.items())}

def comparison(base,gated):
    a={signature(r) for r in base};b={signature(r) for r in gated}
    return dict(baseline_events=len(base),gated_events=len(gated),same_event=len(a&b),
                removed=len(a-b),new_or_shifted=len(b-a))

def self_test():
    # Unit test private function hook and no gate baseline equivalence.
    t=candidate.stamp("2026-12-31T10:00:00+05:30")
    rows=[];tl=[]
    for i in range(8):
        at=t+i*core.STEP
        r=dict(time=at.isoformat(),available_at=at.isoformat(),expiry="2027-01-05",observation_id=i,
               quote_spot=150,body=dict(open=150,high=151,low=149,close=150),
               legs={k:dict(keys=[f"C{k}",f"P{k}"],call_oi=100,put_oi=50+10*i,call_chg=0,put_chg=0)
                     for k in (100,150,200)})
        rows.append(r)
        tl.append(dict(time=r["time"],available_at=r["available_at"],expiry=r["expiry"],observation_id=i,spot=150,net_oi_lakh=-1))
    no,_=ack_replay(rows,100,lambda _:None,False,False)
    need(no==core.run(rows,100,lambda _:None,"V2D","PURE_OI"),"ACK_DISABLED_IDENTITY")
    no,_=ack_replay(rows,100,lambda _:None,True,False)
    need(no==mirror.replay(rows,100,lambda _:None,"V2E_MAX3","PURE_OI"),"MIRROR_DISABLED_IDENTITY")
    events=[dict(tl[3],kind="CHHAT_TOOTA",wall=150),
            dict(tl[4],kind="CHHAT_TOOTA_RETEST",wall=150,break_at=tl[3]["time"]),
            dict(tl[5],kind="ROLE_FLIP_ESTABLISHED",wall=150,from_role="CHHAT",to_role="FARSH")]
    no,_=wall_replay(rows,100,lambda _:None,tl,events,None,None,"NONE")
    need(no==candidate.replay(tl,events),"WALL_DISABLED_IDENTITY")
    yes,ds=wall_replay(rows,100,lambda _:None,tl,events,None,None,"BOTH")
    need(yes==no and [x["state"] for x in ds]==["PASS","PASS"],"WALL_GATE_PASS")
    for r in rows:
        for leg in r["legs"].values():leg["put_oi"]=100
    no,ds=wall_replay(rows,100,lambda _:None,tl,events,None,None,"BREAK")
    need(not no["sequences"] and ds[0]["state"]=="NEUTRAL","WALL_BREAK_BLOCK")
    no,ds=wall_replay(rows,100,lambda _:None,tl,events,None,None,"RETEST")
    need(no["sequences"][0]["retest"] is None and no["sequences"][0]["role_flip"] is None,"WALL_RETEST_BLOCK")
    # Synthetic full ACK chain, with actual gate rejection and later qualifying retry.
    path=[140,140,140,155,145,140,95,90,89]
    def chain(strong_call=True):
        xs=[]
        for i,c in enumerate(path):
            at=t+i*core.STEP
            call=3_000_000 if strong_call else 1_200_000
            put=2_600_000-50_000*i
            xs.append(dict(time=at.isoformat(),available_at=at.isoformat(),expiry="2027-01-05",
                observation_id=i,quote_spot=c,body=dict(open=c+2,high=99 if i>=7 else c+2,low=c-2,close=c),
                legs={k:dict(keys=[f"C{k}",f"P{k}"],call_oi=call,put_oi=put,call_chg=0,put_chg=0)
                      for k in (100,150,200)}))
        return xs
    xs=chain()
    baseline,_=ack_replay(xs,100,lambda _:None,False,False)
    need(baseline["max_stage"]==5,"SYNTH_ACK_CHAIN")
    passed,ds=ack_replay(xs,100,lambda _:None,False,True)
    need(passed["max_stage"]==5 and ds[0]["state"]=="PASS","ACK5_PASS")
    for leg in xs[7]["legs"].values():leg["put_oi"]=4_000_000
    delayed,ds=ack_replay(xs,100,lambda _:None,False,True)
    need(delayed["max_stage"]==5 and [x["state"] for x in ds]==["FAIL","PASS"]
         and delayed["events"][-1]["time"]==xs[8]["time"],"ACK5_DELAY")
    xs=chain(False)
    bullish,b=audit.mirrored(xs,100)
    baseline,_=ack_replay(bullish,b,lambda _:None,True,False)
    need(baseline["max_stage"]==5,"SYNTH_MIRROR_CHAIN")
    blocked,ds=ack_replay(bullish,b,lambda _:None,True,True)
    need(blocked["max_stage"]==2 and ds and all(x["state"]=="FAIL" for x in ds),"ACK3_BLOCK")
    print("PCR_SEQUENTIAL_SELF_TEST_PASS",flush=True)

def main():
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--self-test",action="store_true")
    for k in ("repo","reference","ablation","report"):ap.add_argument("--"+k,type=Path)
    a=ap.parse_args();verify();self_test()
    if a.self_test:return
    if not all((a.repo,a.reference,a.ablation,a.report)):ap.error("all paths required")
    repo=a.repo.resolve();out=a.report.resolve();safe_out(repo,out)
    ref=json.loads((a.reference/"summary.json").read_text())
    old=json.loads((a.ablation/"summary.json").read_text())
    days=ref["qualified"]
    need(ref.get("model")=="MP001_ACK_QUALIFIED_RESEARCH_V1" and len(days)==50 and days==sorted(set(days)) and days[-2:]==["2026-12-29","2026-12-30"],"REFERENCE_COHORT")
    need(old.get("model")==pcr.MODEL and old.get("scope")=="historical" and old.get("excluded")=={} and old.get("qualified")==days and old.get("broker_execution_enabled") is False,"ABLATION_COHORT")
    deps=dependencies(repo);cricket=deps[1].cricket;out.mkdir(parents=True,exist_ok=False)
    all_results={};excluded={}
    for day in days:
        try:
            base,rows,cov=day_rows(repo,day,deps)
            tl,wall,_=audit.timeline(rows,base,cricket)
            tmap={candidate.stamp(r["time"]):r for r in tl}
            mp1={k:core.run(rows,base,cricket,k,"PURE_OI") for k in core.POLICIES}
            mp2={k:mirror.replay(rows,base,cricket,k,"PURE_OI") for k in ("V2E_MAX3","V2D_MAX2")}
            saved=json.loads((a.reference/(day+".json")).read_text())
            prior={r["policy"]:r for r in saved["runs"] if r["mode"]=="PURE_OI"}
            need(saved["base"]==base and all(mirror.compare_reference(prior[k],v) for k,v in mp1.items()),"BASELINE_REFERENCE_MISMATCH")
            original=pcr.analyze(day,"CONTEMPORANEOUS_VERIFIED",base,rows,cricket,mp1,mp2,tl,wall)
            old_day=json.loads((a.ablation/(day+".json")).read_text())
            need(old_day["base"]==base and json.loads(json.dumps(original))==old_day["events"],"ABLATION_EVENT_MISMATCH")
            runs={};decisions={}
            for bull,label,direction,baseline in ((False,"MP001",-1,mp1["V2D"]),(True,"MP002",1,mp2["V2E_MAX3"])):
                no,_=ack_replay(rows,base,cricket,bull,False)
                need(no==baseline,"PATCH_DISABLED_ACK_IDENTITY")
                yes,ds=ack_replay(rows,base,cricket,bull,True)
                runs[label+"_BASE"]=ack_records(day,no,direction,tmap)
                runs[label+"_GATED"]=ack_records(day,yes,direction,tmap)
                decisions[label+"_GATED"]=ds
            no,_=wall_replay(rows,base,cricket,tl,wall,mp1,mp2,"NONE")
            need(no==candidate.replay(tl,wall,mp1,mp2),"PATCH_DISABLED_WALL_IDENTITY")
            runs["MP003_BASE"]=wall_records(day,no,tmap)
            for mode in ("BREAK","RETEST","BOTH"):
                yes,ds=wall_replay(rows,base,cricket,tl,wall,mp1,mp2,mode)
                runs["MP003_"+mode]=wall_records(day,yes,tmap);decisions["MP003_"+mode]=ds
            # Verify outcomes and stage identities against historical ablation.
            for label,pattern in (("MP001_BASE","MP001_V2D"),("MP002_BASE","MP002_MAX3"),("MP003_BASE","MP003_OPPOSED")):
                a0=[(str(r["stage"]),r["time"],r["event_wall"],r["forward"]) for r in original if r["pattern"]==pattern]
                b0=[(r["stage"],r["time"],r["wall"],r["forward"]) for r in runs[label]]
                need(a0==b0,"BASELINE_FORWARD_MISMATCH:"+label)
            record=dict(day=day,coverage=cov,runs=runs,decisions=decisions)
            write_atomic(out/(day+".json"),record);all_results[day]=record
            print("SEQUENTIAL_DAY",day,json.dumps({k:len(v) for k,v in runs.items()}),flush=True)
        except (ValueError,OSError,KeyError,TypeError,sqlite3.Error) as e:
            excluded[day]=str(e);print("EXCLUDED",day,str(e),flush=True)
    cohorts={}
    for name,ds in dict(HISTORICAL_48=days[:-2],EARLY_24=days[:24],LATE_24=days[24:-2],REFERENCE_29_30=days[-2:]).items():
        groups=defaultdict(list);counts=defaultdict(Counter)
        for d in ds:
            if d not in all_results:continue
            for k,v in all_results[d]["runs"].items():groups[k]+=v
            for k,v in all_results[d]["decisions"].items():counts[k].update((e["stage"],e["state"]) for e in v)
        stats={k:stage_summary(v) for k,v in groups.items()}
        comparisons={}
        for k,v in groups.items():
            if k.endswith("_BASE"):continue
            b=groups[k.split("_")[0]+"_BASE"]
            comparisons[k]={s:comparison([r for r in b if r["stage"]==s],[r for r in v if r["stage"]==s])
                for s in sorted({r["stage"] for r in b+v})}
        cohorts[name]=dict(sessions=sum(d in all_results for d in ds),stats=stats,
            decisions={k:{f"{s}|{state}":n for (s,state),n in v.items()} for k,v in counts.items()},comparisons=comparisons)
        for k,stages in stats.items():
            if k.startswith("MP001"):wanted=("5",)
            elif k.startswith("MP002"):wanted=("3","4","5")
            else:wanted=("BREAK","RETEST","ROLE_FLIP")
            for s in wanted:
                r=stages.get(s, pcr.describe([]))
                compact={h:dict(n=v["complete"],positive=v["positive_terminal"],terminal=v["median_terminal"],mfe=v["median_mfe"],mae=v["median_mae"],daily=v["median_daily_mean_terminal"],sessions=v["complete_sessions"]) for h,v in r["horizons"].items()}
                print("SEQUENTIAL_RESULT",name,k,s,json.dumps(dict(events=r["events"],later=r["observed_later_stage"],horizons=compact),separators=(",",":")),flush=True)
        print("SEQUENTIAL_DECISIONS",name,json.dumps(cohorts[name]["decisions"]),flush=True)
    summary=dict(model=MODEL,observation_only=True,broker_execution_enabled=False,engine_changed=False,
        auto_promotion=False,qualified=list(all_results),excluded=excluded,cohorts=cohorts,
        notes=["All sources and baseline ablation events verified. MP001 V2 at ACK5; MP002 MAX3 V2 at ACK3. Failed or unknown gate leaves detector in prior stage until another valid original trigger or invalidation.",
               "MP003 V5 at breakout or retest or both. Opposed only; structural wall feed unchanged. Rejected break drops attempt; rejected retest terminates candidate. No late confirmation without a fresh break. Both-gate arm exploratory.",
               "All gates use the same initial ACK/break frozen strikes and causal feature calculation as ablation; missing/neutral does not pass.",
               "Earlier/later 24 are retrospective sensitivity splits; no untouched out-of-sample evidence. Overlapping events; daily mean median included.",
               "Future quote excursions, not option fills or P&L; no intrabar actions or trade execution; no live deployment."])
    write_atomic(out/"summary.json",summary)
    print("PCR_SEQUENTIAL_COMPLETE",out,flush=True)
    if excluded or len(all_results)!=50:raise SystemExit("INCOMPLETE_NO_PROMOTION")
if __name__=="__main__":main()
