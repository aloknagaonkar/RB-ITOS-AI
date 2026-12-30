"""Read-only independent early-entry FEC replays against previously verified 50-session cohort."""
import argparse,json,sys,math
from collections import Counter
from contextlib import closing
from datetime import date,datetime,time,timedelta
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parent))
from research_nifty_oi_mp001_v1 import dependencies,safe_out,write_atomic
from research_nifty_oi_mp001_ack_qualified_v1 import day_rows
from nifty_oi_mp001_ack_quality_core_v1 import replay,assess
from nifty_oi_mp001_fec_overlap_core_v1 import day_overlap,FEC
from nifty_oi_mp001_fec_early_core_v1 import *

MODEL="MP001_FEC_EARLY_RESEARCH_V1"
DISCOVERY={"2026-12-29","2026-12-30"}

def run_day(repo,day,rows,quality,deps):
    common,svc,sh,q,read_observations,journal_samples,delays=deps;g=common.g
    dbpath=repo/"data/lab.db"
    a=datetime.combine(date.fromisoformat(day),time(9,15),svc.IST);end=a+timedelta(hours=6,minutes=15)
    meta=read_observations(dbpath,day,svc.stamp)
    events=[o for o in common.source_rows(meta,day,svc) if a<=o["received"]<=o["recorded"]<=end+timedelta(seconds=30)]
    if len(events)<1300:raise ValueError("INSUFFICIENT_FRESH_SOURCE")
    by=common.anchors(events,a,svc)
    if a not in by or max(o["received"] for o in events)<end-timedelta(minutes=1):raise ValueError("OPEN_CLOSE_COVERAGE")
    journal=repo/"data/live-observation/hilega-directional-market-evidence-v1"/f"{day}.jsonl"
    seq,samples=journal_samples(journal,svc.stamp,sh.canonical)
    e=sh.Evidence(journal);e.caught_up=True
    history=[];audit=[];scheduled={};coverage=Counter()
    models={name:dict(trades=[],position=None,counts=Counter()) for name in model_names()}
    by_id={o["id"]:o for o in events}
    with closing(common.connect(dbpath)) as db:
        db.execute("BEGIN")
        def snapshot(ident):
            raw=db.execute("SELECT snapshot FROM observations WHERE session_date=? AND id=?",(day,ident)).fetchone()
            if not raw:raise ValueError("MISSING_SNAPSHOT")
            return json.loads(raw[0])
        spot,strikes=svc.unpack(snapshot(by[a]["id"]));base=math.floor(spot/100)*100
        if not all(k in strikes for k in (base,base+50,base+100)):raise ValueError("OPENING_BASKET_MISSING")
        for i in range(126):
            cut=a+timedelta(minutes=3*i);o=by.get(cut);entry=svc.row_e_entry_window(cut)
            if entry:coverage["expected_entry_boundaries"]+=1
            if o is None:continue
            row=svc.make_row(snapshot(o["id"]),o["id"],cut,base,history)
            prev=history[-1] if history else None;earlier=history[:];history.append(row)
            if not entry:continue
            if not prev or svc.stamp(prev["time"])+timedelta(minutes=3)!=cut or prev["expiry"]!=row["expiry"]:continue
            _,_,pair=delays(cut,samples,meta,row["expiry"],day,svc.UNDERLYING,e,max_window=g.WINDOW)
            if not pair or pair["id"] not in by_id or pair["recorded"]<o["recorded"]:continue
            previous=g.verified_ohlc(cut-timedelta(minutes=3),pair["received"],e,samples,svc,q)
            if not previous:continue
            snap=snapshot(pair["id"]);row=svc.make_row(snap,pair["id"],cut,base,earlier)
            body=pair["body"];coverage["verified_pairs"]+=1
            recs=q.records(db.execute,row,pair["recorded"].astimezone(svc.IST));cache={}
            def quadrant_of(strike,side):
                k=(strike,side)
                if k not in cache:cache[k]=q.compare(recs,row,strike,side,pair["recorded"])
                return cache[k]
            sig,net,flow=g.same_basket_signal(earlier[-3:]+[row],base,svc,locked=True,include_changes=True)
            candidate,reason=g.entry_common(row,prev,body,previous,sig,net,svc,quadrant_of)
            item=dict(time=cut.isoformat(),recorded_at=pair["recorded"].isoformat(),observation_id=pair["id"],
                spot=row["spot"],expiry=row["expiry"],status="EVALUATED",eligible_models=[],early={})
            audit.append(item)
            candidates={}
            wall=svc.wall_at(prev,"support");level=wall["strike"] if wall else None
            cross=g.break_setup(row,prev,False,svc)
            # Identical existing FEC pipeline, before any assisted candidates.
            if candidate and candidate["side"]=="PE":
                ctx=dict(previous_wall_strike=level,wall_crossed=cross,previous_wall=quadrant_of(level,"PE"),
                         opposing_at_wall=quadrant_of(level,"CE"))
                fingerprint=common.pattern(candidate,ctx,net,flow)
                if common.allowed(FEC,candidate,ctx,fingerprint):
                    ri=dict(candidate,flow_changes=flow,wall_evidence=ctx["previous_wall"],
                            opposing_evidence=ctx["opposing_at_wall"],context_wall_strike=level,
                            context_wall_distance=abs(row["spot"]-level) if level is not None else None)
                    p=g.new_position(ri,row,body,pair,FEC,snap,svc,q)
                    if p:
                        p["pattern"]=fingerprint;candidates[BASE]=p
                        item.update(side="PE",pattern=fingerprint,eligible_models=[FEC])
            for policy in POLICIES:
                r=quality["runs"][policy]["BASE"]
                c=context(rows,r["detector"],r["attempts"],pair["recorded"].isoformat(),row["expiry"])
                for kind in VARIANTS:
                    name=f"{policy}-{kind}";both=name+"-OR-BASE"
                    trigger,why=early_gate(kind,c,row["spot"],body,previous,flow,net,
                         not svc.row_e_pcr_reason(row.get("pcr"),False),sig,cross)
                    p=None
                    if trigger is not None:
                        setup,ref=trigger;ri=svc.candidate(row,False,"ITM",{"strike":ref})
                        if not num(ri.get("ltp")) or ri["ltp"]<=0 or not num(ri.get("stop")) or not num(ri.get("target")):why="CONTRACT_UNAVAILABLE"
                        else:
                            ev=quadrant_of(ri["strike"],"PE")
                            if not quadrant_ok(kind,ev):why="ITM_QUADRANT"
                            else:
                                ri.update(signal=sig,quadrant=ev["quadrant"],quadrant_evidence=ev,continuation_setup=setup,
                                    trigger_level=ref,trigger_distance=ref-row["spot"],wall=ref if setup!="CANDLE_BREAK" else None,
                                    prior_candle=previous,net_oi=net,flow_changes=flow,context_wall_strike=level,
                                    context_wall_distance=abs(row["spot"]-level) if level is not None else None)
                                p=g.new_position(ri,row,body,pair,name,snap,svc,q)
                                if p:p["mp_context"]=c;p["entry_route"]="ASSISTED"
                                else:why="CONTRACT_IDENTITY"
                    models[name]["counts"]["setup_"+why]+=1
                    item["early"][name]=dict(reason=why,stage=c.get("stage"),trigger=trigger,context=c if p else None)
                    if p:candidates[name]=p
                    # Preserve baseline eligibility; union has its own position. Baseline wins on simultaneous eligibility.
                    chosen=candidates.get(BASE) or p
                    if chosen:
                        candidates[both]=dict(chosen,model=both,entry_route="BASE" if BASE in candidates else "ASSISTED")
            if candidates:
                if pair["id"] in scheduled:raise ValueError("DUPLICATE_PAIR")
                scheduled[pair["id"]]=candidates
        for o in events:
            at=o["recorded"];snap=snapshot(o["id"])
            try:spot,_=svc.unpack(snap)
            except (ValueError,KeyError,TypeError):continue
            for name,r in models.items():
                p=r["position"]
                if not p or o["id"]<=p["observation_id"] or snap["expiry"]!=p["expiry"]:continue
                if o["received"]<=svc.stamp(p["last_spot_at"]):continue
                p["last_spot_at"]=o["received"].isoformat()
                closed=g.exit_update(p,spot,sh.be30_exit_price(snap,p),at.astimezone(svc.IST),"TRAIL40_20")
                if closed:r["trades"].append(closed);r["position"]=None
            for name,p in scheduled.get(o["id"],{}).items():
                r=models[name];r["counts"]["eligible"]+=1
                if r["position"] is None:
                    r["position"]=dict(p);r["counts"]["admitted"]+=1
                    r["counts"]["route_"+p.get("entry_route","BASE")]+=1
                else:r["counts"]["active_position_block"]+=1
    reference=dict(audit=audit,trades={FEC:models[BASE]["trades"]},unresolved={FEC:models[BASE]["position"]},
                   coverage=dict(coverage),qualified_source_observations=len(events))
    baseline_overlap=day_overlap(day,rows,quality,reference)
    return dict(day=day,base=base,coverage=dict(coverage),journal_records=seq,models=models,audit=audit,
                baseline_overlap=baseline_overlap)

def read(p):return json.loads(p.read_text())
def main():
    p=argparse.ArgumentParser(description=__doc__)
    for k in ("repo","quality","overlap","report"):p.add_argument("--"+k,type=Path,required=True)
    a=p.parse_args();repo=a.repo.resolve();out=a.report.resolve();safe_out(repo,out)
    quality=read(a.quality/"summary.json");overlap=read(a.overlap/"summary.json")
    if quality.get("model")!="MP001_ACK_QUALITY_RESEARCH_V1" or overlap.get("model")!="MP001_FEC_OVERLAP_RESEARCH_V1" or quality.get("frozen_replay_verified") is not True or any(x.get("broker_execution_enabled") is not False for x in (quality,overlap)):raise ValueError("REFERENCE_MODEL")
    days=quality["qualified"]
    if days!=overlap["qualified"] or days!=sorted(set(days)) or not DISCOVERY.issubset(days):raise ValueError("REFERENCE_DATES")
    deps=dependencies(repo);svc=deps[1];out.mkdir(parents=True,exist_ok=False);print("RUNTIME_PINS_PASS",flush=True)
    results=[]
    for day in days:
        old=read(a.quality/f"{day}.json");ov=read(a.overlap/f"{day}.json")
        if old["day"]!=day or ov["day"]!=day:raise ValueError("REFERENCE_DAY")
        base,rows,cov=day_rows(repo,day,deps);prior=old["coverage"]
        if {k:v for k,v in cov.items() if k!="journal_records"}!={k:v for k,v in prior.items() if k!="journal_records"} or cov["journal_records"]<prior["journal_records"]:raise ValueError("COVERAGE_CHANGED:"+day)
        for policy in POLICIES:
            r=replay(rows,base,svc.cricket,policy);v=old["runs"][policy]["BASE"]
            if r!=v["detector"] or assess(rows,base,svc.cricket,r)!=v["attempts"]:raise ValueError("MP_REFERENCE_CHANGED:"+day)
        d=run_day(repo,day,rows,old,deps)
        if d["base"]!=base or d["baseline_overlap"]!=ov:raise ValueError("FEC_BASELINE_MISMATCH:"+day)
        write_atomic(out/f"{day}.json",d)
        d.pop("audit");d.pop("baseline_overlap");results.append(d)
        print("MP001_EARLY_SESSION",day,json.dumps(summarize([d]),separators=(",",":")),flush=True)
    groups={k:summarize(xs) for k,xs in (("ALL",results),("HISTORICAL_EXCLUDING_DISCOVERY",[d for d in results if d["day"] not in DISCOVERY]),("DISCOVERY",[d for d in results if d["day"] in DISCOVERY]))}
    for k,v in groups.items():print("MP001_EARLY_COMPARE",k,json.dumps(v,separators=(",",":")),flush=True)
    write_atomic(out/"summary.json",dict(model=MODEL,observation_only=True,broker_execution_enabled=False,live_rules_changed=False,
       frozen_fec_overlap_verified=True,qualified=days,groups=groups,notes=[
       "All variants require current active prior MP stage, verified red body, fresh pair, PCR and negative latest comparable fixed-basket flow.",
       "A/B prior ACK3, no wall cross, prior low break; A bearish Cricket and ITM short covering, B same without mandatory Cricket; wall quadrant gates removed.",
       "C prior ACK4 with CE rise, actual wall or prior low break, measured ITM quadrant any, no Cricket gate. D prior ACK5, red candle and spot below retested wall, bearish Cricket and ITM short covering.",
       "All triggers within 20 spot points; existing candidate stop reference +20, same TRAIL40_20 and 15:15 cutoff as FEC. Model has one position, baseline priority at simultaneous signal. OR-BASE union can block baseline later if an assisted position is open, not guaranteed baseline retention.",
       "First modeled entry per day comparison is descriptive, not same trade; option saving only same exact expiry/contract; exact matching counts separate. No fill guarantee; fixed premium-point cost scenarios illustrative, incomplete pricing not treated as zero.",
       "No prospective validation; discovery dates separated. Entry-only research, no live deployment or broker actions."]))
    print("READ_ONLY_MP001_FEC_EARLY_COMPLETE",out,flush=True)
if __name__=="__main__":main()
