"""Read-only FCW lifecycle discovery plus isolated matched Row E/F basket replay."""
import argparse,hashlib,json,math,sqlite3,sys
from collections import Counter,defaultdict
from contextlib import closing
from datetime import date,datetime,time,timedelta
from pathlib import Path
from statistics import median
sys.path.insert(0,str(Path(__file__).resolve().parent))
import research_nifty_oi_fec_cec_independent_v1 as common
import research_nifty_oi_recent_filter_retention_v1 as recent
from qualify_nifty_oi_confirmation_timing_v1 import read_observations,journal_samples,delays
from nifty_oi_fcw_lifecycle_v1 import Basket,Wall,CONFIGS,WALL_CONFIGS

def day_run(repo,day,svc,sh,q,reference):
    dbpath=repo/"data/lab.db";start=datetime.combine(date.fromisoformat(day),time(9,15),svc.IST)
    end=start+timedelta(hours=6,minutes=15)
    meta=read_observations(dbpath,day,svc.stamp)
    events=[o for o in common.source_rows(meta,day,svc) if start<=o["received"]<=o["recorded"]<=end+timedelta(seconds=30)]
    if len(events)<1300:raise ValueError("INSUFFICIENT_FRESH_OBSERVATIONS")
    by=common.anchors(events,start,svc);ids={o["id"] for o in events}
    if start not in by or max(o["received"] for o in events)<end-timedelta(minutes=1):raise ValueError("OPEN_OR_CLOSE_COVERAGE_MISSING")
    journal=repo/"data/live-observation/hilega-directional-market-evidence-v1"/f"{day}.jsonl"
    _,samples=journal_samples(journal,svc.stamp,sh.canonical)
    evidence=sh.Evidence(journal);evidence.caught_up=True
    counts=Counter();states={m:sh.new(day) for m in CONFIGS};transitions=[];audit=[];scheduled={};walls={};quotes=[]
    with closing(common.connect(dbpath)) as db:
        db.execute("BEGIN")
        def snap(i):
            r=db.execute("SELECT snapshot FROM observations WHERE session_date=? AND id=?",(day,i)).fetchone()
            if not r:raise ValueError("MISSING_SNAPSHOT")
            return json.loads(r[0])
        opening,_=svc.unpack(snap(by[start]["id"]));base=math.floor(opening/100)*100
        baskets={m:Basket(base,*settings) for m,settings in CONFIGS.items()}
        raw_history=[];cache={}
        def past(b):
            h=cache.setdefault(b,[])
            for cut,o,s in raw_history[len(h):]:
                h.append(svc.make_row(s,o["id"],cut,b,h))
            return h
        def unavailable():
            for b in baskets.values():b.reset()
        for i in range(126):
            cut=start+timedelta(minutes=3*i);entry=svc.row_e_entry_window(cut)
            if entry:counts["expected_entry_boundaries"]+=1
            o=by.get(cut)
            if not o:
                unavailable();continue
            anchor=snap(o["id"]);prev=past(base)[-1] if raw_history else None
            # Append only after processing; retries never become scheduled anchor history.
            locked=svc.make_row(anchor,o["id"],cut,base,past(base))
            if not prev or svc.stamp(prev["time"])+timedelta(minutes=3)!=cut or prev["expiry"]!=locked["expiry"]:
                raw_history.append((cut,o,anchor));unavailable();continue
            _,_,pair=delays(cut,samples,meta,locked["expiry"],day,svc.UNDERLYING,evidence,max_window=60)
            if not pair or pair["id"] not in ids or pair["recorded"]<o["recorded"]:
                raw_history.append((cut,o,anchor));unavailable();continue
            previous=common.g.verified_ohlc(cut-timedelta(minutes=3),pair["received"],evidence,samples,svc,q)
            if not previous:
                raw_history.append((cut,o,anchor));unavailable();continue
            if entry:counts["verified_entry_pairs"]+=1
            s=snap(pair["id"]);spot,strikes=svc.unpack(s)
            full=common.g.verified_ohlc(cut,pair["received"],evidence,samples,svc,q)
            if full and (full["open"]!=pair["body"]["open"] or full["close"]!=pair["body"]["close"]):full=None
            if not full:counts["missing_full_ohlc"]+=1
            decisions={};row_by_base={};ev_by_base={}
            for m,b in baskets.items():
                shifted=b.update(cut,locked["expiry"],full["close"] if full else None)
                if b.base not in row_by_base:row_by_base[b.base]=svc.make_row(s,pair["id"],cut,b.base,past(b.base))
                row=row_by_base[b.base]
                sig=row.get("signal")
                available=row.get("change") is not None
                decisions[m]=dict(base=b.base,shifted=shifted,signal=sig,available=available,entry_reason=sh.eligibility_reason(row,pair["body"]) if entry else "OUTSIDE_WINDOW")
            if entry:
                if pair["id"] in scheduled:raise ValueError("DUPLICATE_ENTRY_PAIR")
                scheduled[pair["id"]]=(pair["received"],pair["body"],[(m,row_by_base[b.base]) for m,b in baskets.items()])
                # Resolve quadrant evidence only when the original gate is eligible.
                resolved=[]
                for m,row in scheduled[pair["id"]][2]:
                    b=row["base"]
                    if b not in ev_by_base:
                        ev_by_base[b]=q.evidence(q.records(db.execute,row,pair["recorded"].astimezone(svc.IST)),row,pair["recorded"].astimezone(svc.IST))
                    resolved.append((m,row,ev_by_base[b]))
                    decisions[m]["traded_quadrant"]=ev_by_base[b]["traded"]["quadrant"]
                scheduled[pair["id"]]=(pair["received"],pair["body"],resolved)
            raw_history.append((cut,o,anchor))
            audit.append(dict(time=cut.isoformat(),id=pair["id"],spot=spot,expiry=locked["expiry"],decisions=decisions))
            if not full:continue
            for level,leg in strikes.items():
                if abs(level-spot)>500:continue
                for threshold,persist in WALL_CONFIGS:
                    key=(locked["expiry"],level,threshold,persist)
                    w=walls.setdefault(key,Wall(level,threshold,persist))
                    for e in w.update(cut,locked["expiry"],spot,full,leg):
                        side="CE" if e["side"]=="FARSH" else "PE"
                        e.update(time=cut.isoformat(),recorded_at=pair["recorded"].isoformat(),spot=spot,expiry=locked["expiry"],side=side,
                                 observation_id=pair["id"],signals={m:v["signal"] for m,v in decisions.items()})
                        transitions.append(e)
        for o in events:
            s=snap(o["id"]);spot,_=svc.unpack(s);quotes.append((o["recorded"],spot,o["expiry"]))
            for state in states.values():sh.consume(state,o["id"],o["recorded"],s)
            if o["id"] in scheduled:
                at,body,items=scheduled[o["id"]]
                for m,row,ev in items:sh.enter(states[m],row,body,ev,at,o["id"])
    if counts["verified_entry_pairs"]/max(1,counts["expected_entry_boundaries"])<.8:raise ValueError("PAIR_COVERAGE_BELOW_80_PERCENT")
    trades={m:{v:[t for t in st["trades"] if t["variant"]==v] for v in ("E","F")} for m,st in states.items()}
    positions={m:st["positions"] for m,st in states.items()}
    for v in ("E","F"):
        ref=reference["trades"]["BASE_"+v]
        if [recent.closed_identity(t) for t in ref]!=[recent.closed_identity(t) for t in trades["FCW_L"][v]]:raise RuntimeError("BASELINE_TRADE_MISMATCH:"+day+":"+v)
        orig=reference["open_positions"]["BASE_"+v];new=positions["FCW_L"][v]
        if (recent.identity(orig) if orig else None)!=(recent.identity(new) if new else None):raise RuntimeError("BASELINE_OPEN_MISMATCH:"+day+":"+v)
    for e in transitions:
        e["outcomes"]={str(h):common.excursion(e,quotes,svc,h) for h in (5,15,30)} if e["kind"] not in ("RETEST_EXPIRED","FAILED_ROLE_REVERSAL","WALL_ESTABLISHED","WALL_WEAKENING") else {}
    return dict(day=day,coverage=dict(counts),trades=trades,positions=positions,audit=audit,transitions=transitions,
                shifts={m:b.shifts for m,b in baskets.items()},baseline_verified=True)

def basket_stats(days,m,v):
    ts=[t for d in days for t in d["trades"][m][v]]
    vals=[t["itm_pnl"] for t in ts if recent.finite(t.get("itm_pnl"))]
    pnl=peak=dd=0
    for x in vals:pnl+=x;peak=max(pnl,peak);dd=max(dd,peak-pnl)
    r=Counter()
    for d in days:r.update(recent.retention(d["trades"]["FCW_L"][v],d["trades"][m][v],d["positions"][m][v]))
    samples=[a["decisions"] for d in days for a in d["audit"]]
    def sig(x):return (x.get("signal") or {}).get("direction")
    return dict(**recent.summarize(ts,None),open_sessions=sum(bool(d["positions"][m][v]) for d in days),
                max_closed_drawdown=round(dd,2),shifts=sum(d["shifts"][m] for d in days),
                comparable_samples=sum(x[m]["available"] and x["FCW_L"]["available"] for x in samples),
                signals=sum(bool(sig(x[m])) for x in samples),unavailable=sum(not x[m]["available"] for x in samples),
                changed_signal=sum(x[m]["available"] and x["FCW_L"]["available"] and sig(x[m])!=sig(x["FCW_L"]) for x in samples),
                retention=dict(r))

def wall_stats(days):
    groups=defaultdict(list)
    for d in days:
        for e in d["transitions"]:groups[(e["threshold"],e["persistence"],e["kind"])].append(e)
    result={}
    for (t,p,k),es in sorted(groups.items()):
        outcomes={}
        for h in ("5","15","30"):
            vals=[e["outcomes"].get(h) for e in es if e["outcomes"].get(h)]
            outcomes[h]=dict(covered=len(vals),median_points=round(median(x["points"] for x in vals),2) if vals else None,
                positive_pct=round(100*sum(x["points"]>0 for x in vals)/len(vals),2) if vals else None)
        alignment={m:sum((e["signals"][m] or {}).get("direction")==("BULLISH" if e["side"]=="CE" else "BEARISH") for e in es) for m in CONFIGS}
        result[f"{t}|{p}|{k}"]=dict(events=len(es),sessions=len({e["time"][:10] for e in es}),aligned_cricket=alignment,outcomes=outcomes)
    return result

def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument("--repo",type=Path,required=True);p.add_argument("--baseline-report",type=Path,required=True);p.add_argument("--report",type=Path,required=True)
    a=p.parse_args();repo=a.repo.resolve();out=a.report.resolve()
    if out.exists() or out==repo or repo in out.parents:raise ValueError("NEW_REPORT_OUTSIDE_REPO_REQUIRED")
    sys.path.insert(0,str(repo/"backend"))
    from market_lab import nifty_three_strike_oi_service_v1 as svc,nifty_oi_row_f_shadow_v1 as sh,nifty_oi_quadrant_v1 as q
    for mod in (svc,sh,q):
        if hashlib.sha256(Path(mod.__file__).read_bytes()).hexdigest()!=common.PINS[Path(mod.__file__).name]:raise ValueError("RUNTIME_PIN_MISMATCH")
    ref=json.loads((a.baseline_report/"summary.json").read_text())
    if ref.get("model")!="NIFTY_OI_WALL_ROLE_RETEST_RESEARCH_V1" or ref.get("broker_execution_enabled") is not False or ref.get("prior_report_baseline_verified") is not True:raise ValueError("WRONG_BASELINE_REPORT")
    days=ref["accepted_dates"]
    if sorted(set(days))!=days:raise ValueError("BAD_DATE_LIST")
    out.mkdir(parents=True);runs=[]
    for day in days:
        reference=json.loads((a.baseline_report/f"{day}.json").read_text())
        r=day_run(repo,day,svc,sh,q,reference)
        (out/f"{day}.json").write_text(json.dumps(r,allow_nan=False,separators=(",",":")))
        runs.append(r);print("FCW_SESSION",day,json.dumps(dict(coverage=r["coverage"],shifts=r["shifts"],transitions=len(r["transitions"]),baseline=True)),flush=True)
    cohorts={"ALL":runs,"DEVELOPMENT":runs[:34],"LATER_RETROSPECTIVE":runs[34:-1],"DISCOVERY":runs[-1:],"RECENT_FIVE":runs[-5:]}
    summary=dict(model="NIFTY_FCW_LIFECYCLE_RESEARCH_V1",observation_only=True,broker_execution_enabled=False,
                 baseline_verified=True,dates=days,costs_included=False,full_tick_continuity_verified=False,
                 note="Basket replay changes basket only using original Row E/F entry and sampled exits; lifecycle outcomes descriptive, not trades. All cohorts retrospective.",
                 baskets={},wall_events={})
    for name,ds in cohorts.items():
        summary["baskets"][name]={m:{v:basket_stats(ds,m,v) for v in ("E","F")} for m in CONFIGS}
        summary["wall_events"][name]=wall_stats(ds)
        for m,vs in summary["baskets"][name].items():
            for v,d in vs.items():print("FCW_BASKET",name,m,v,json.dumps(d,separators=(",",":")),flush=True)
    for k,d in summary["wall_events"]["ALL"].items():print("FCW_WALL",k,json.dumps(d,separators=(",",":")),flush=True)
    (out/"summary.json").write_text(json.dumps(summary,indent=2,allow_nan=False))
    print("FCW_BASELINE_IDENTITY_PASS",len(runs),flush=True)
    print("READ_ONLY_FCW_COMPLETE",out,flush=True)
if __name__=="__main__":main()
