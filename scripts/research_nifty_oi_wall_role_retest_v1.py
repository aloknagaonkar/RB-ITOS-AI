"""Historical matched causal wall-role/retest research of Row F; no live ledger changes."""
import argparse
from collections import Counter
from contextlib import closing
from datetime import date,datetime,time,timedelta
import hashlib,json,math,sqlite3,sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parent))
import research_nifty_oi_fec_cec_independent_v1 as common
import research_nifty_oi_recent_filter_retention_v1 as recent
from qualify_nifty_oi_confirmation_timing_v1 import journal_samples,read_observations,delays

from nifty_oi_wall_role_classifier_v1 import classify,admit,TOLERANCES,PERSISTENCE,MAX_RETEST_AGE
GRID=tuple((f"F_R{tol}_P{persist}",tol,persist) for tol in TOLERANCES for persist in PERSISTENCE)
MODELS=("BASE_E","BASE_F")+tuple(m for m,_,_ in GRID)
DISCOVERY={"2026-12-28","2026-12-29","2026-12-30"}
EXCLUDED=common.EXCLUDED
MIN_PAIR_FRACTION=.80

def cohort(day,dates):
    if day in DISCOVERY:return "DISCOVERY"
    clean=[d for d in dates if d not in DISCOVERY]
    return "DEVELOPMENT" if day in clean[:max(1,int(len(clean)*.70))] else "CHRONOLOGICAL_CHECK"

def context_for(side,wall,expiry,cut,received,earlier,evidence,samples,svc,q):
    # Full candles must already have arrived by the actual retry quote timestamp.
    candles={}
    for offset in range(0,MAX_RETEST_AGE+1,3):
        boundary=cut-timedelta(minutes=offset)
        b=common.g.verified_ohlc(boundary,received,evidence,samples,svc,q)
        if b:candles[boundary]=b
    return classify(side,wall,expiry,cut,received,earlier,candles)

def model_gates(side,strike,wall,spot,body,ev,context):
    g,a=recent.gates(side,wall,strike,spot,body,None,ev)
    f=g["BASE_F"]
    return dict(BASE_E=True,BASE_F=f,**{m:f and admit(context,t,p) for m,t,p in GRID}),a

def classification_summary(trades,audit):
    by={a["id"]:a["wall_context"] for a in audit}
    result={}
    for tol in TOLERANCES:
        groups={}
        for t in trades:
            ctx=by.get(t["observation_id"])
            category=ctx["tolerances"][str(tol)]["category"] if ctx else "MISSING"
            groups.setdefault(t["side"]+"|"+category,[]).append(t)
        result[str(tol)]={k:recent.summarize(v,None) for k,v in sorted(groups.items())}
    return result

def day_run(repo,dbpath,day,svc,sh,q):
    start=datetime.combine(date.fromisoformat(day),time(9,15),svc.IST);end=start+timedelta(hours=6,minutes=15)
    meta=read_observations(dbpath,day,svc.stamp)
    events=[o for o in common.source_rows(meta,day,svc) if start<=o["received"]<=o["recorded"]<=end+timedelta(seconds=30)]
    if len(events)<1300:raise ValueError("INSUFFICIENT_FRESH_SOURCE_OBSERVATIONS:"+str(len(events)))
    by=common.anchors(events,start,svc);ids={o["id"] for o in events}
    if start not in by or max(o["received"] for o in events)<end-timedelta(minutes=1):raise ValueError("OPEN_OR_CLOSE_COVERAGE_MISSING")
    journal=repo/"data/live-observation/hilega-directional-market-evidence-v1"/f"{day}.jsonl"
    seq,samples=journal_samples(journal,svc.stamp,sh.canonical)
    evidence=sh.Evidence(journal);evidence.caught_up=True
    hist=[];scheduled={};audit=[];counts=Counter()
    sim=sh.new(day);sim["positions"]={m:None for m in MODELS}
    reference=sh.new(day)
    with closing(common.connect(dbpath)) as db:
        db.execute("BEGIN")
        def snap(i):
            r=db.execute("SELECT snapshot FROM observations WHERE session_date=? AND id=?",(day,i)).fetchone()
            if not r:raise ValueError("MISSING_SNAPSHOT")
            return json.loads(r[0])
        opening,strikes=svc.unpack(snap(by[start]["id"]));base=math.floor(opening/100)*100
        if not all(k in strikes for k in (base,base+50,base+100)):raise ValueError("OPENING_BASKET_MISSING")
        for i in range(126):
            cut=start+timedelta(minutes=3*i);entry=svc.row_e_entry_window(cut);o=by.get(cut)
            if entry:counts["expected_boundaries"]+=1
            if not o:
                if entry:counts["missing_anchor"]+=1
                continue
            earlier=hist[:];prev=hist[-1] if hist else None
            row=svc.make_row(snap(o["id"]),o["id"],cut,base,earlier);hist.append(row)
            if not entry:continue
            if not prev or svc.stamp(prev["time"])+timedelta(minutes=3)!=cut or prev["expiry"]!=row["expiry"]:
                counts["missing_previous_anchor"]+=1;continue
            _,_,pair=delays(cut,samples,meta,row["expiry"],day,svc.UNDERLYING,evidence,max_window=60)
            if not pair or pair["id"] not in ids or pair["recorded"]<o["recorded"]:
                counts["missing_causal_pair"]+=1;continue
            # Match earlier independent historical baseline's prior OHLC guard.
            previous=common.g.verified_ohlc(cut-timedelta(minutes=3),pair["received"],evidence,samples,svc,q)
            if not previous:counts["previous_ohlc_unavailable"]+=1;continue
            counts["verified_pairs"]+=1
            s=snap(pair["id"]);row=svc.make_row(s,pair["id"],cut,base,earlier)
            body=pair["body"];recorded=pair["recorded"].astimezone(svc.IST)
            ev=q.evidence(q.records(db.execute,row,recorded),row,recorded)
            if pair["id"] in scheduled:raise ValueError("DUPLICATE_ENTRY_PAIR")
            reason=sh.eligibility_reason(row,body);gates={};ctx={}
            if reason is None:
                ri=row["recommendations"]["ITM"];side=ri["side"]
                wall=svc.wall_at(row,"support" if side=="CE" else "resistance")["strike"]
                context=context_for(side,wall,row["expiry"],cut,pair["received"],earlier,evidence,samples,svc,q)
                gates,ctx=model_gates(side,ri["strike"],wall,row["spot"],body,ev,context)
                counts["eligible_E"]+=1
                counts["eligible_F"]+=gates["BASE_F"]
                if gates["BASE_F"] and ctx["opposing"] in (None,"UNAVAILABLE"):counts["opposing_unavailable_F"]+=1
                audit.append(dict(time=cut.isoformat(),id=pair["id"],received=pair["received"].isoformat(),
                    recorded=pair["recorded"].isoformat(),side=side,spot=row["spot"],wall=wall,
                    strike=ri["strike"],entry_ltp=ri["ltp"],body=body,quadrants=ev,gates=gates,wall_context=context,**ctx))
            scheduled[pair["id"]]=(row,body,ev,gates,pair["received"])
        frac=counts["verified_pairs"]/max(1,counts["expected_boundaries"])
        if frac<MIN_PAIR_FRACTION:raise ValueError("VERIFIED_PAIR_COVERAGE_BELOW_80_PERCENT:"+str(round(frac,4)))
        maxgap=max(((b["recorded"]-a["recorded"]).total_seconds() for a,b in zip(events,events[1:])),default=0)
        # All models share the same causal observed samples. Exit precedes admission at a sample.
        for o in events:
            at=o["recorded"];s=snap(o["id"])
            sh.consume(reference,o["id"],at,s)
            sh.consume(sim,o["id"],at,s)
            item=scheduled.get(o["id"])
            if item is None:continue
            row,body,ev,gs,received=item
            sh.enter(reference,row,body,ev,received,o["id"])
            for m,passed in gs.items():
                if not passed or sim["positions"][m] is not None:continue
                ri=row["recommendations"]["ITM"]
                sim["positions"][m]=dict(trade_id=f"{day}-{m}-{o['id']}",variant=m,side=ri["side"],strike=ri["strike"],
                    expiry=row["expiry"],entry_at=received.isoformat(),entry_spot=row["spot"],entry_ltp=ri["ltp"],
                    stop=ri["stop"],target=ri["target"],observation_id=o["id"],body=body,quadrants=ev)
    trades={m:[t for t in sim["trades"] if t["variant"]==m] for m in MODELS}
    pos=sim["positions"]
    for v,m in (("E","BASE_E"),("F","BASE_F")):
        ref=[t for t in reference["trades"] if t["variant"]==v]
        if [recent.closed_identity(t) for t in ref]!=[recent.closed_identity(t) for t in trades[m]]:raise ValueError("REFERENCE_BASELINE_MISMATCH:"+m)
        a,b=reference["positions"][v],pos[m]
        if (recent.identity(a) if a else None)!=(recent.identity(b) if b else None):raise ValueError("REFERENCE_OPEN_MISMATCH:"+m)
    result={}
    for m in MODELS:
        result[m]=dict(**recent.summarize(trades[m],pos[m]),vs_F=recent.retention(trades["BASE_F"],trades[m],pos[m]))
    return dict(day=day,opening_base=base,opening_spot=opening,qualified_source_obs=len(events),journal_records=seq,
        coverage=dict(counts),pair_coverage_pct=round(frac*100,2),max_sample_gap_seconds=maxgap,reference_baseline_match=True,
        trades=trades,open_positions=pos,summary=result,audit=audit,classification=classification_summary(trades["BASE_F"],audit))

def aggregate(days):
    out={}
    for m in MODELS:
        ts=[t for d in days for t in d["trades"][m]]
        vals=[t["itm_pnl"] for t in ts if recent.finite(t.get("itm_pnl"))]
        pnl=[d["summary"][m]["priced_net"] for d in days]
        acc=0;peak=0;dd=0
        for value in vals:
            acc+=value;peak=max(peak,acc);dd=max(dd,peak-acc)
        ratio=sum(x for x in vals if x>0)/-sum(x for x in vals if x<0) if any(x<0 for x in vals) else None
        retention={}
        for d in days:
            for k,v in d["summary"][m]["vs_F"].items():retention[k]=retention.get(k,0)+v
        retention={k:round(v,2) for k,v in retention.items()}
        out[m]=dict(**recent.summarize(ts,None),sessions=len(days),open_sessions=sum(bool(d["open_positions"][m]) for d in days),
            win_rate_pct=round(100*sum(x>0 for x in vals)/len(vals),2) if vals else None,
            profit_factor=round(ratio,4) if ratio is not None else None,max_closed_trade_drawdown=round(dd,2),positive_sessions=sum(x>0 for x in pnl),
            negative_sessions=sum(x<0 for x in pnl),vs_F=retention)
    return out

def class_aggregate(days):
    result={}
    for tol in TOLERANCES:
        groups={}
        for day in days:
            for k,v in day["classification"][str(tol)].items():
                g=groups.setdefault(k,dict(closed=0,wins=0,losses=0,flat=0,gross_profit=0,gross_loss=0,priced_net=0,unpriced=0))
                for field in g:g[field]=round(g[field]+v[field],2)
        result[str(tol)]=groups
    return result

def live_audit(repo,day,svc,sh,q):
    from market_lab import nifty_oi_trade_attribution_v1 as a
    if hashlib.sha256(Path(a.__file__).read_bytes()).hexdigest()!="18a67d7769258b3e9bb8604db3ec90f80d341783c404b4402f37a38555d6f81a":raise ValueError("ATTRIBUTION_RUNTIME_PIN_MISMATCH")
    entries=a.view(repo,day)["entries"]
    rows=a.read_rows(repo,day)
    journal=repo/"data/live-observation/hilega-directional-market-evidence-v1"/f"{day}.jsonl"
    _,samples=journal_samples(journal,svc.stamp,sh.canonical)
    evidence=sh.Evidence(journal);evidence.caught_up=True
    result=[]
    for entry in sorted(entries.values(),key=lambda e:e["entry_time"]):
        if not entry["trade_id"].startswith(day+"-F-"):continue
        if entry.get("source") not in ("MATCHED_ENTRY_SNAPSHOT","RECONSTRUCTED_EXACT_RETRY"):
            result.append(dict(trade_id=entry["trade_id"],status="EXACT_ENTRY_UNAVAILABLE"));continue
        cut=svc.stamp(entry["signal_time"]);received=svc.stamp(entry["entry_time"])
        context=context_for(entry["side"],entry["wall_level"],entry["expiry"],cut,received,rows,evidence,samples,svc,q)
        result.append(dict(trade_id=entry["trade_id"],signal_time=entry["signal_time"],entry_time=entry["entry_time"],side=entry["side"],
                           wall=entry["wall_level"],entry_spot=entry["entry_spot"],source=entry["source"],context=context,
                           gates={m:admit(context,t,p) for m,t,p in GRID}))
    return result

def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument("--repo",type=Path,required=True)
    p.add_argument("--start",default="2026-09-28");p.add_argument("--end",default="2026-12-29")
    p.add_argument("--report",type=Path,required=True);p.add_argument("--audit-day");p.add_argument("--baseline-report",type=Path);a=p.parse_args()
    repo=a.repo.resolve();report=a.report.resolve()
    if report==repo or repo in report.parents:raise ValueError("REPORT_MUST_BE_OUTSIDE_LIVE_REPO")
    if date.fromisoformat(a.start)>date.fromisoformat(a.end):raise ValueError("DATE_RANGE")
    if report.exists():raise ValueError("REPORT_ALREADY_EXISTS")
    sys.path.insert(0,str(repo/"backend"))
    from market_lab import nifty_three_strike_oi_service_v1 as svc,nifty_oi_row_f_shadow_v1 as sh,nifty_oi_quadrant_v1 as q
    for file,expected in common.PINS.items():
        f=repo/"backend/market_lab"/file
        if f.is_symlink() or hashlib.sha256(f.read_bytes()).hexdigest()!=expected:raise ValueError("RUNTIME_PIN_MISMATCH:"+file)
    print("RUNTIME_PINS_PASS",flush=True)
    old_report=a.baseline_report.resolve() if a.baseline_report else None
    old_summary=json.loads((old_report/"summary.json").read_text()) if old_report else None
    if old_summary is not None:
        if old_summary.get("model")!="NIFTY_OI_HISTORICAL_FILTER_RETENTION_V1" or old_summary.get("broker_execution_enabled") is not False:
            raise ValueError("WRONG_BASELINE_REPORT")
        print("REFERENCE_REPORT",old_report,flush=True)
    report.mkdir(parents=True)
    if a.audit_day:
        # Optional live ledger classification; separate from historical aggregates.
        try:
            today=live_audit(repo,a.audit_day,svc,sh,q)
            (report/"live_entry_audit.json").write_text(json.dumps(today,indent=2,allow_nan=False))
            for v in today:print("LIVE_ENTRY_AUDIT",json.dumps(v,separators=(",",":")),flush=True)
        except (OSError,ValueError,KeyError,TypeError,AttributeError,sqlite3.Error) as e:
            print("LIVE_ENTRY_AUDIT_UNAVAILABLE",repr(str(e)),flush=True)
    dbpath=repo/"data/lab.db"
    with closing(common.connect(dbpath)) as db:
        all_days=[r[0] for r in db.execute("SELECT DISTINCT session_date FROM observations WHERE session_date BETWEEN ? AND ? ORDER BY session_date",(a.start,a.end))]
    dates=[d for d in all_days if d not in EXCLUDED]
    print("CANDIDATES",len(dates),json.dumps(dates),flush=True)
    skips={d:"DECLARED_LATE_BOOT" for d in all_days if d in EXCLUDED};accepted=[]
    for day in dates:
        try:
            r=day_run(repo,dbpath,day,svc,sh,q);r["cohort"]=cohort(day,dates)
            if old_report:
                if day not in old_summary["accepted_dates"]:raise RuntimeError("REFERENCE_NEW_QUALIFIED_DAY:"+day)
                old=json.loads((old_report/f"{day}.json").read_text())
                for m in ("BASE_E","BASE_F"):
                    if [recent.closed_identity(t) for t in old["trades"][m]]!=[recent.closed_identity(t) for t in r["trades"][m]]:
                        raise RuntimeError("PRIOR_REPORT_TRADE_MISMATCH:"+day+":"+m)
                    x,y=old["open_positions"][m],r["open_positions"][m]
                    if (recent.identity(x) if x else None)!=(recent.identity(y) if y else None):
                        raise RuntimeError("PRIOR_REPORT_OPEN_MISMATCH:"+day+":"+m)
                r["prior_report_baseline_match"]=True
            (report/f"{day}.json").write_text(json.dumps(r,allow_nan=False,separators=(",",":")))
            print("SESSION",day,r["cohort"],json.dumps(dict(coverage=r["coverage"],net={m:r["summary"][m]["priced_net"] for m in MODELS})),flush=True)
            r.pop("audit");accepted.append(r)
        except (OSError,ValueError,KeyError,TypeError,AttributeError,sqlite3.Error) as e:
            skips[day]=str(e);print("SKIP",day,repr(str(e)),flush=True)
    if old_summary is not None:
        expected=[d for d in old_summary["accepted_dates"] if a.start<=d<=a.end]
        if [d["day"] for d in accepted]!=expected:raise RuntimeError("PRIOR_REPORT_DATE_COVERAGE_MISMATCH")
        print("PRIOR_REPORT_BASELINE_IDENTITY_PASS",len(accepted),flush=True)
    summary=dict(model="NIFTY_OI_WALL_ROLE_RETEST_RESEARCH_V1",reconstructed=True,actual_live_decisions=False,observation_only=True,broker_execution_enabled=False,
        costs_included=False,full_tick_continuity_verified=False,opening_basket="OPENING_FLOOR_100_LOCKED",
        confirmation="EARLIEST_CAUSAL_PAIR_WITHIN_60S_NOT_WORKER_TICK",minimum_pair_fraction=MIN_PAIR_FRACTION,
        prior_report_baseline_verified=old_summary is not None,candidate_dates=dates,accepted_dates=[d["day"] for d in accepted],skips=skips,
        cohorts={k:aggregate([d for d in accepted if d["cohort"]==k]) for k in ("DEVELOPMENT","CHRONOLOGICAL_CHECK","DISCOVERY")},all=aggregate(accepted),
        classification={k:class_aggregate([d for d in accepted if d["cohort"]==k]) for k in ("DEVELOPMENT","CHRONOLOGICAL_CHECK","DISCOVERY")},
        recent_five_dates=[d["day"] for d in accepted[-5:]],recent_five=aggregate(accepted[-5:]),recent_five_classification=class_aggregate(accepted[-5:]),
        all_classification=class_aggregate(accepted),tolerances=list(TOLERANCES),persistence=list(PERSISTENCE),max_retest_age_minutes=MAX_RETEST_AGE)
    (report/"summary.json").write_text(json.dumps(summary,indent=2,allow_nan=False))
    for k,models in {**summary["cohorts"],"RECENT_FIVE":summary["recent_five"],"ALL":summary["all"]}.items():
        for m,r in models.items():print("AGGREGATE",k,m,json.dumps(r,separators=(",",":")),flush=True)
    for k,v in {**summary["classification"],"RECENT_FIVE":summary["recent_five_classification"],"ALL":summary["all_classification"]}.items():print("CLASSIFICATION",k,json.dumps(v,separators=(",",":")),flush=True)
    print("ACCEPTED_DATES",json.dumps(summary["accepted_dates"]),flush=True)
    print("SKIPPED_DATES",json.dumps(skips),flush=True)
    if not accepted:raise SystemExit("NO_QUALIFIED_SESSIONS")
    print("READ_ONLY_WALL_ROLE_RETEST_COMPLETE",report,flush=True)
if __name__=="__main__":main()
