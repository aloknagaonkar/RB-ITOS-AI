"""Causal MP-001 historical replay and isolated live observation status."""
import argparse
import hashlib
import json
import math
import os
import sys
import time as clock
from collections import Counter,defaultdict
from contextlib import closing
from datetime import date,datetime,time,timedelta
from pathlib import Path
from statistics import median
sys.path.insert(0,str(Path(__file__).resolve().parent))
from nifty_oi_mp001_v1 import MP001,STEP,ACTIVE,num
from nifty_oi_fcw_lifecycle_v1 import Wall
from research_nifty_oi_wall_strength_v1 import usable,metrics

MODEL="NIFTY_MP001_BULL_TRAP_FARSH_CASCADE_V1"

def dependencies(repo):
    sys.path.insert(0,str(repo/"backend"))
    import research_nifty_oi_fec_cec_independent_v1 as common
    from qualify_nifty_oi_confirmation_timing_v1 import read_observations,journal_samples,delays
    from market_lab import nifty_three_strike_oi_service_v1 as svc,nifty_oi_row_f_shadow_v1 as sh,nifty_oi_quadrant_v1 as q
    for mod in (svc,sh,q):
        if hashlib.sha256(Path(mod.__file__).read_bytes()).hexdigest()!=common.PINS[Path(mod.__file__).name]:
            raise ValueError("RUNTIME_PIN_MISMATCH:"+Path(mod.__file__).name)
    return common,svc,sh,q,read_observations,journal_samples,delays

def day_run(repo,day,deps,asof=None):
    common,svc,sh,q,read_observations,journal_samples,delays=deps
    start=datetime.combine(date.fromisoformat(day),time(9,15),svc.IST);end=start+timedelta(hours=6,minutes=15)
    historical=asof is None
    if historical:
        if datetime.now(svc.IST)<end+timedelta(seconds=65):raise ValueError("SESSION_NOT_COMPLETE")
        asof=end+timedelta(seconds=65)
    cutoff=min(asof,end+timedelta(seconds=30))
    meta=[o for o in read_observations(repo/"data/lab.db",day,svc.stamp) if o["recorded"]<=cutoff]
    events=[o for o in common.source_rows(meta,day,svc) if start<=o["received"]<=o["recorded"]<=cutoff]
    by=common.anchors(events,start,svc);ids={o["id"] for o in events}
    if start not in by:raise ValueError("OPENING_ANCHOR_MISSING")
    if historical and (len(events)<1300 or max(o["received"] for o in events)<end-timedelta(minutes=1)):
        raise ValueError("INSUFFICIENT_FULL_SESSION_OBSERVATIONS")
    journal=repo/"data/live-observation/hilega-directional-market-evidence-v1"/f"{day}.jsonl"
    _,samples=journal_samples(journal,svc.stamp,sh.canonical);samples=[s for s in samples if s[0]<=cutoff]
    evidence=sh.Evidence(journal);evidence.caught_up=True
    states={};history=[];audit=[];coverage=Counter();prev_expiry=None;last_cut=None
    with closing(common.connect(repo/"data/lab.db")) as db:
        db.execute("PRAGMA query_only=ON");db.execute("BEGIN")
        def snap(i):
            r=db.execute("SELECT snapshot FROM observations WHERE session_date=? AND id=?",(day,i)).fetchone()
            if not r:raise ValueError("SNAPSHOT_MISSING")
            return json.loads(r[0])
        opening,_=svc.unpack(snap(by[start]["id"]));base=math.floor(opening/100)*100
        model=MP001(opening,day)
        for i in range(126):
            cut=start+i*STEP
            if cut+timedelta(seconds=65)>asof:break
            if i:coverage["expected_boundaries"]+=1
            anchor=by.get(cut)
            if not anchor:continue
            prev=history[-1] if history else None
            row=svc.make_row(snap(anchor["id"]),anchor["id"],cut,base,history)
            earlier=history[:];history.append(row)
            if not prev or svc.stamp(prev["time"])+STEP!=cut or prev["expiry"]!=row["expiry"]:continue
            _,_,pair=delays(cut,samples,meta,row["expiry"],day,svc.UNDERLYING,evidence,max_window=60)
            if not pair or pair["id"] not in ids or pair["recorded"]<anchor["recorded"] or pair["recorded"]>asof:continue
            if pair["recorded"]>cut+timedelta(seconds=65):continue
            body=common.g.verified_ohlc(cut,pair["received"],evidence,samples,svc,q)
            if not body or body["open"]!=pair["body"]["open"] or body["close"]!=pair["body"]["close"]:continue
            coverage["verified_boundaries"]+=1
            s=snap(pair["id"]);r=svc.make_row(s,pair["id"],cut,base,earlier);spot,strikes=svc.unpack(s)
            expiry=row["expiry"]
            if last_cut is not None and (cut-last_cut!=STEP or expiry!=prev_expiry):states.clear()
            last_cut=cut;prev_expiry=expiry
            levels=[];breaks=[]
            for level,leg in strikes.items():
                if not num(level) or not num(spot) or abs(level-spot)>500 or not usable(leg):continue
                levels.append(level)
                w=states.setdefault(level,Wall(level,1_000_000,6))
                breaks.extend(e for e in w.update(cut,expiry,spot,body,leg) if e["kind"]=="FARSH_TOOTA")
            for level,w in states.items():
                if level not in levels:w.reset()
            ev=model.update(cut,pair["recorded"].astimezone(svc.IST),expiry,body,spot,r.get("signal"),r.get("difference"),levels,breaks)
            ev.update(observation_id=pair["id"],expiry=expiry,body=body,wall_breaks=sorted({e["wall"] for e in breaks}))
            audit.append(ev)
    if historical and coverage["verified_boundaries"]<119:raise ValueError("VERIFIED_COVERAGE_BELOW_95_PERCENT")
    # Independent descriptive end-of-day shape label, not a live feature.
    early=[a["body"]["high"] for a in audit if datetime.fromisoformat(a["time"]).time()<=time(10,30)]
    early_high=max(early) if early else None
    downstream=[a["body"]["low"] for a in audit if datetime.fromisoformat(a["time"]).time()>time(10,30)]
    low=min(downstream) if downstream else None
    final=audit[-1]["close"] if audit else None
    shape=(early_high-opening>=40 and early_high-low>=100 and final<=opening-30) if historical and num(early_high) and num(low) and num(final) else None
    return dict(day=day,opening=opening,opening_base=base,coverage=dict(coverage),observations=len(events),
                transitions=model.transitions,audit=audit,retrospective_shape=shape)

def stage_at(audit,at):
    # Strict as-of: no later observations and no state carried across a missing deadline.
    t=datetime.fromisoformat(at) if isinstance(at,str) else at
    xs=[a for a in audit if datetime.fromisoformat(a["available_at"])<=t]
    if not xs:return "UNAVAILABLE"
    a=xs[-1];boundary=datetime.fromisoformat(a["time"])
    if t>boundary+STEP+timedelta(seconds=65):return "UNAVAILABLE"
    return a["stage"]

def compare_patterns(run,strength):
    by={a["observation_id"]:a for a in run["audit"]};result=[]
    for e in strength["patterns"]:
        if e["persistence"]!=6:continue
        a=by.get(e["observation_id"])
        if not a:continue
        if a["time"]!=e["time"]:raise ValueError("PATTERN_TIME_ID_MISMATCH")
        result.append(dict(kind=e["kind"],stage=a["stage"],time=e["time"],outcome=e["outcome"],points=e["points"],
                           confirmed=e["contexts"]["LOCKED"]["gates"]["OI_CONFIRM"]))
    return result

def compare_trades(run,fcw):
    out=[]
    for variant,ts in fcw["trades"]["FCW_L"].items():
        for t in ts:
            stage=stage_at(run["audit"],t["entry_at"])
            out.append(dict(variant=variant,side=t["side"],stage=stage,time=t["entry_at"],
                            pnl=t["itm_pnl"],observation_id=t["observation_id"]))
    return out

def stat_trades(ts):
    vals=[x["pnl"] for x in ts if num(x["pnl"])]
    return dict(n=len(ts),priced=len(vals),wins=sum(x>0 for x in vals),losses=sum(x<0 for x in vals),
                net=round(sum(vals),2) if vals else None)

def summary(runs):
    groups=defaultdict(list); trades=defaultdict(list); counts=Counter(); shape=Counter()
    for r in runs:
        stages={e["stage"] for e in r["transitions"]}
        for s in stages:counts[s]+=1
        shape[f"shape_{r['retrospective_shape']}_confirmed_{'CASCADE_CONFIRMED' in stages}"]+=1
        for e in r.get("patterns",[]):
            for gate in ("STRUCTURE","OI_CONFIRM"):
                if gate=="OI_CONFIRM" and not e["confirmed"]:continue
                groups[(e["kind"],gate,"ALL")].append(e)
                groups[(e["kind"],gate,"ACTIVE" if e["stage"] in ACTIVE else "OTHER")].append(e)
        for t in r.get("trades",[]):
            trades[(t["variant"],t["side"],"ALL")].append(t)
            trades[(t["variant"],t["side"],"ACTIVE" if t["stage"] in ACTIVE else t["stage"] if t["stage"]=="UNAVAILABLE" else "OTHER")].append(t)
    return dict(n=len(runs),stage_sessions=dict(counts),shape_comparison=dict(shape),
                patterns={"|".join(k):metrics(v,"FAVORABLE20","ADVERSE20") for k,v in groups.items()},
                trade_attribution={"|".join(k):stat_trades(v) for k,v in trades.items()},
                trade_sessions=sum("trades" in r for r in runs))

def safe_out(repo,out):
    if out==repo or repo in out.parents:raise ValueError("OUTPUT_OUTSIDE_REPO_REQUIRED")
def write_atomic(p,d):
    tmp=p.with_name(p.name+".tmp")
    with tmp.open("w") as f:json.dump(d,f,allow_nan=False,indent=2)
    os.replace(tmp,p)

def watch(repo,out,deps,once):
    safe_out(repo,out);out.mkdir(parents=True,exist_ok=True)
    svc=deps[1];last_key=None
    while True:
        now=datetime.now(svc.IST);day=now.date().isoformat()
        status=dict(model=MODEL,session=day,updated_at=now.isoformat(),observation_only=True,
                    broker_execution_enabled=False,entry_rules_changed=False,available=False,stage=None)
        start=datetime.combine(now.date(),time(9,15),svc.IST);end=start+timedelta(hours=6,minutes=15)
        if not start+timedelta(minutes=4,seconds=5)<=now<=end+timedelta(seconds=65):
            status["status"]="OUTSIDE_SESSION";write_atomic(out/"status.json",status)
        else:
            key=(day,int((now-start-timedelta(seconds=65)).total_seconds()//180))
            if key!=last_key or once:
                try:
                    # Recheck runtime pins before each prefix replay, fail closed.
                    deps=dependencies(repo)
                    r=day_run(repo,day,deps,asof=now)
                    current=r["audit"][-1] if r["audit"] else None
                    fresh=bool(current and now<=datetime.fromisoformat(current["time"])+STEP+timedelta(seconds=65))
                    status.update(status="OBSERVING" if fresh else "WAIT_FRESH_EVIDENCE",available=fresh,
                                  stage=current["stage"] if fresh else None,current=current if fresh else None,
                                  transitions=r["transitions"],coverage=r["coverage"],reconstructed_prefix=True)
                    write_atomic(out/"status.json",status);last_key=key
                except Exception as exc:
                    status.update(status="UNAVAILABLE",error_type=type(exc).__name__)
                    write_atomic(out/"status.json",status)
        if once:return
        clock.sleep(15)

def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument("--repo",type=Path,required=True)
    p.add_argument("--report",type=Path,required=True);p.add_argument("--strength",type=Path)
    p.add_argument("--fcw",type=Path);p.add_argument("--watch",action="store_true");p.add_argument("--once",action="store_true")
    a=p.parse_args();repo=a.repo.resolve();out=a.report.resolve();safe_out(repo,out)
    deps=dependencies(repo)
    print("RUNTIME_PINS_PASS",flush=True)
    if a.watch or a.once:
        if a.watch and a.once:raise ValueError("CHOOSE_WATCH_OR_ONCE")
        watch(repo,out,deps,a.once);return
    if not a.strength or out.exists():raise ValueError("NEW_REPORT_AND_STRENGTH_REQUIRED")
    ref=json.loads((a.strength/"summary.json").read_text())
    if ref.get("model")!="NIFTY_OI_WALL_STRENGTH_V1" or ref.get("contact_baseline_verified") is not True:raise ValueError("WRONG_STRENGTH_REPORT")
    days=ref["dates"];fcw_days=[]
    if a.fcw:
        f=json.loads((a.fcw/"summary.json").read_text())
        if f.get("model")!="NIFTY_FCW_LIFECYCLE_RESEARCH_V1" or f.get("baseline_verified") is not True:raise ValueError("WRONG_FCW_REPORT")
        fcw_days=f["dates"]
    if sorted(set(days))!=days or not days:raise ValueError("INVALID_DATES")
    out.mkdir(parents=True);runs=[]
    for day in days:
        r=day_run(repo,day,deps)
        refday=json.loads((a.strength/f"{day}.json").read_text())
        r["patterns"]=compare_patterns(r,refday)
        if day in fcw_days:r["trades"]=compare_trades(r,json.loads((a.fcw/f"{day}.json").read_text()))
        write_atomic(out/f"{day}.json",r);runs.append(r)
        print("MP001_SESSION",day,json.dumps(dict(shape=r["retrospective_shape"],coverage=r["coverage"],
             transitions=r["transitions"],matched_patterns=len(r["patterns"]),matched_trades=len(r.get("trades",[]))),separators=(",",":")),flush=True)
    cohorts={"ALL":runs,"DEVELOPMENT":[r for r in runs if r["day"]<"2026-12-01"],
             "LATER":[r for r in runs if "2026-12-01"<=r["day"]<"2026-12-29"],
             "DISCOVERY_29_30":[r for r in runs if r["day"]>="2026-12-29"]}
    result=dict(model=MODEL,observation_only=True,broker_execution_enabled=False,entry_rules_changed=False,
        notes=["Retrospective shape is a descriptive label, not ground truth. No future data used in transitions.",
               "Fixed 10L, 6m walls; locked opening basket; all cohorts retrospective; parameters unqualified.",
               "Pattern comparisons matched at same observation ID. Trade attribution uses strictly available prior stage.",
               "Trade P&L is attribution of original modeled entries, not a counterfactual portfolio simulation."],
        cohorts={k:summary(v) for k,v in cohorts.items()})
    write_atomic(out/"summary.json",result)
    for k,v in result["cohorts"].items():print("MP001_COHORT",k,json.dumps(v,separators=(",",":")),flush=True)
    print("READ_ONLY_MP001_REPLAY_COMPLETE",out,flush=True)
if __name__=="__main__":main()
