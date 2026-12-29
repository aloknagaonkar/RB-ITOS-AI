"""Four named OI patterns with independently admitted sampled trades; research only."""
import argparse
from collections import Counter
from contextlib import closing
from datetime import date,datetime,time,timedelta
import hashlib
import json
import math
from pathlib import Path
import sqlite3
from statistics import median
import sys

sys.path.insert(0,str(Path(__file__).resolve().parent))
import replay_nifty_row_g8_research_v1 as g
from qualify_nifty_oi_confirmation_timing_v1 import journal_samples,read_observations,source_ok,source_matches,delays

EXCLUDED={"2026-11-27","2026-12-01","2026-12-28"}
DISCOVERY={"2026-12-07","2026-12-11","2026-12-18","2026-12-23","2026-12-28","2026-12-29"}
CONTINUATIONS=("OIP-001_FEC","OIP-002_CEC","FEC_CEC","FEC_CEC_EARLY","G8_TRIPLE")
REVERSALS=("OIP-003_FRR","OIP-004_CRR")
MODELS=CONTINUATIONS+REVERSALS
REVERSAL_DISTANCE=20
BASELINES=("ROW_E","ROW_F","ROW_F_BE30")
ALL_MODELS=MODELS+BASELINES
PINS={
 "nifty_three_strike_oi_service_v1.py":"7477ebda2343cda61d333012599f45d7ae98b754cb32c2e69c7dfd856ac1e720",
 "nifty_oi_row_f_shadow_v1.py":"9e0e55b07ee954cee0e9fe3f41d406dfe582a8aa775c1a5b3dc60cf49934fc9a",
 "nifty_oi_quadrant_v1.py":"7e322f1b3c14d8bac0d61aa5f3a0ff93937b061d45429daef6422e6ca875932a",
}
def connect(path):
    db=sqlite3.connect(path.resolve().as_uri()+"?mode=ro",uri=True,timeout=20)
    db.execute("PRAGMA query_only=ON")
    return db

def pattern(candidate,ctx,net,flow):
    """Strict fingerprint; no future candles, no indicators, no retrospective trend label."""
    if not candidate or not flow or flow[0] is None or net is None:return None
    bull=candidate["side"]=="CE"; sign=1 if bull else -1
    if sign*flow[0]<=0:return None
    if candidate.get("continuation_setup")!="CANDLE_BREAK" or ctx.get("wall_crossed") is not None:return None
    if candidate.get("quadrant")!="SHORT_COVERING":return None
    if g.quadrant_gate(candidate,"CONTEXT_TRIPLE",ctx):return None
    return dict(name="CEC" if bull else "FEC",early=sign*net<0,net_oi=net,flow_change=flow[0])

def allowed(model,candidate,ctx,fingerprint):
    if model=="OIP-001_FEC":return bool(fingerprint and fingerprint["name"]=="FEC")
    if model=="OIP-002_CEC":return bool(fingerprint and fingerprint["name"]=="CEC")
    if model.startswith("FEC_CEC"):return bool(fingerprint and (model!="FEC_CEC_EARLY" or fingerprint["early"]))
    return g.quadrant_gate(candidate,g.VARIANTS[model]["gate"],ctx) is None

def reversal_candidate(row,prev,body,previous,signal,net,flow,svc,quadrant_of):
    """Frozen first-pass hypothesis: prior approach, wall test/reclaim, triple context.
    No future bars or EMA/RSI. Wall is the preceding snapshot's tactical level.
    """
    if not signal or signal.get("direction") not in ("BULLISH","BEARISH"):
        return None,"cricket",{}
    bull=signal["direction"]=="BULLISH";sign=1 if bull else -1
    model="OIP-003_FRR" if bull else "OIP-004_CRR"
    side="CE" if bull else "PE";other="PE" if bull else "CE"
    ev=dict(model=model,side=side)
    if net is None or not flow or flow[0] is None or sign*flow[0]<=0:
        return None,"directional_flow",ev
    if svc.row_e_pcr_reason(row.get("pcr"),bull):return None,"pcr",ev
    if not body or not previous:return None,"verified_ohlc_unavailable",ev
    if sign*(previous["close"]-previous["open"])>=0:return None,"prior_approach",ev
    if sign*(body["close"]-body["open"])<=0:return None,"reversal_body_direction",ev
    wall=svc.wall_at(prev,"support" if bull else "resistance")
    if not wall:return None,"previous_wall_unavailable",ev
    level=wall["strike"];extreme=body["low" if bull else "high"]
    ev.update(wall=level,touch=extreme,wick_distance=abs(extreme-level),
              spot_distance=abs(row["spot"]-level))
    if abs(extreme-level)>REVERSAL_DISTANCE:return None,"wall_not_tested",ev
    if sign*(previous["close"]-level)<0:return None,"prior_close_beyond_wall",ev
    if sign*(body["close"]-level)<=0:return None,"wall_not_reclaimed",ev
    if sign*(row["spot"]-level)<=0:return None,"spot_not_on_held_side",ev
    if abs(row["spot"]-level)>REVERSAL_DISTANCE:return None,"spot_distance",ev
    ri=svc.candidate(row,bull,"ITM",{"strike":level})
    if not ri.get("ltp") or ri.get("stop") is None or ri.get("target") is None:
        return None,"contract_unavailable",ev
    itm=quadrant_of(ri["strike"],side);same=quadrant_of(level,side);opp=quadrant_of(level,other)
    ev.update(itm=itm,wall_same_side=same,wall_opposite_side=opp,
              unique_legs=len({(ri["strike"],side),(level,side),(level,other)}))
    for leg,strike,s,want,reason in ((itm,ri["strike"],side,"SHORT_COVERING","itm_quadrant"),
                                      (same,level,side,"SHORT_COVERING","wall_same_side_quadrant"),
                                      (opp,level,other,"SHORT_BUILDUP","wall_opposite_side_quadrant")):
        if leg.get("strike")!=strike or leg.get("side")!=s:return None,reason+"_identity",ev
        if leg.get("quadrant")!=want:return None,reason+"_"+str(leg.get("quadrant","UNAVAILABLE")),ev
    return dict(ri,model=model,signal=signal,quadrant=itm["quadrant"],quadrant_evidence=itm,
                continuation_setup="FARSH_REBOUND" if bull else "CHHAT_REJECTION",trigger_level=level,
                trigger_distance=abs(row["spot"]-level),wall=level,prior_candle=previous,
                net_oi=net,flow_changes=flow,wall_evidence=same,opposing_evidence=opp,
                gate_rule="REVERSAL_CONTEXT_TRIPLE",context_wall_strike=level,
                context_wall_distance=abs(row["spot"]-level)), "eligible",ev

def holdout(day,day_list):
    if day in DISCOVERY:return "DISCOVERY"
    eligible=[d for d in day_list if d not in DISCOVERY]
    # Fixed chronological split based on candidate dates, before results.
    return "DEVELOPMENT" if day in eligible[:35] else "CHRONOLOGICAL_CHECK"

def is_fresh(o,sec=25):
    return o["received"] is not None and 0<=(o["recorded"]-o["received"]).total_seconds()<=sec

def source_rows(meta,day,svc):
    """Causal nearest expiry, latest provider id, global cursor caught up."""
    nearest=None; latest_id=None; out=[]
    prev=None
    for o in sorted(meta,key=lambda x:(x["recorded"],x["id"])):
        at=o["recorded"]
        if prev and o["id"]<=prev:raise ValueError("OBSERVATION_ID_TIME_REGRESSION")
        prev=o["id"]
        if source_matches(o,day,svc.UNDERLYING):
            if nearest is None or o["expiry"]<nearest:nearest=o["expiry"];latest_id=o["id"]
            elif o["expiry"]==nearest:latest_id=o["id"]
        if latest_id==o["id"] and source_ok(o,day,svc.UNDERLYING) and is_fresh(o):
            out.append(o)
    return out

def anchors(events,start,svc):
    """First causal quote received on/after each boundary, at most 60s later."""
    by={}
    for o in events:
        cut=svc.slot(o["recorded"])
        if cut<start or cut>start+timedelta(hours=6,minutes=15):continue
        if cut<=o["received"]<=o["recorded"]<=cut+timedelta(seconds=g.WINDOW):
            by.setdefault(cut,o)
    return by

def excursion(event,quotes,svc,minutes):
    at=svc.stamp(event["recorded_at"]);deadline=at+timedelta(minutes=minutes)
    expiry=event["expiry"]; entry=event["spot"];sign=1 if event["side"]=="CE" else -1
    sample=[(t,sign*(p-entry)) for t,p,e in quotes if at<t<=deadline+timedelta(seconds=30) and e==expiry]
    end=next(((t,v) for t,v in sample if t>=deadline),None)
    if not end:return None
    path=[(t,v) for t,v in sample if t<=end[0]]
    sequence=[at]+[t for t,_ in path]
    if any((b-a).total_seconds()>45 for a,b in zip(sequence,sequence[1:])):return None
    vals=[0]+[v for _,v in path]
    return dict(points=round(end[1],4),mfe=round(max(vals),4),mae=round(-min(vals),4),
                sampled_at=end[0].isoformat())

def day_run(repo,dbpath,day,svc,sh,q):
    meta=read_observations(dbpath,day,svc.stamp)
    a=datetime.combine(date.fromisoformat(day),time(9,15),svc.IST)
    end=a+timedelta(hours=6,minutes=15)
    events=[o for o in source_rows(meta,day,svc) if a<=o["received"]<=o["recorded"]<=end+timedelta(seconds=30)]
    if len(events)<1300:raise ValueError("INSUFFICIENT_FRESH_SOURCE_OBSERVATIONS:"+str(len(events)))
    by=anchors(events,a,svc)
    if a not in by or max(o["received"] for o in events)<end-timedelta(minutes=1):raise ValueError("OPEN_OR_CLOSE_COVERAGE_MISSING")
    journal=repo/"data/live-observation/hilega-directional-market-evidence-v1"/f"{day}.jsonl"
    seq,samples=journal_samples(journal,svc.stamp,sh.canonical)
    e=sh.Evidence(journal);e.caught_up=True
    days_anchors=[];audit=[];scheduled={};patterns=[];counts=Counter();pos={k:None for k in MODELS};trades={k:[] for k in MODELS}
    baseline=sh.new(day);baseline_scheduled={}
    by_id={o["id"]:o for o in events}
    quotes=[]
    with closing(connect(dbpath)) as db:
        db.execute("BEGIN")
        def snapshot(ident):
            raw=db.execute("SELECT snapshot FROM observations WHERE session_date=? AND id=?",(day,ident)).fetchone()
            if not raw:raise ValueError("MISSING_SNAPSHOT")
            return json.loads(raw[0])
        opening=snapshot(by[a]["id"]);spot,strikes=svc.unpack(opening)
        opening_spot=spot; base=math.floor(spot/100)*100
        if not all(k in strikes for k in (base,base+50,base+100)):raise ValueError("OPENING_BASKET_MISSING")
        for i in range(126):
            cut=a+timedelta(minutes=3*i);o=by.get(cut)
            entry=svc.row_e_entry_window(cut)
            if entry:counts["expected_entry_boundaries"]+=1
            if o is None:
                if entry:audit.append(dict(time=cut.isoformat(),status="MISSING_ANCHOR"))
                continue
            row=svc.make_row(snapshot(o["id"]),o["id"],cut,base,days_anchors)
            prev=days_anchors[-1] if days_anchors else None
            earlier=days_anchors[:];days_anchors.append(row)
            if not entry:continue
            if not prev or svc.stamp(prev["time"])+timedelta(minutes=3)!=cut or prev["expiry"]!=row["expiry"]:
                audit.append(dict(time=cut.isoformat(),status="MISSING_PREVIOUS_ANCHOR"));continue
            _,_,pair=delays(cut,samples,meta,row["expiry"],day,svc.UNDERLYING,e,max_window=g.WINDOW)
            if not pair or pair["id"] not in by_id or pair["recorded"]<o["recorded"]:
                audit.append(dict(time=cut.isoformat(),status="NO_CAUSAL_FRESH_PAIR"));continue
            previous=g.verified_ohlc(cut-timedelta(minutes=3),pair["received"],e,samples,svc,q)
            if not previous:
                audit.append(dict(time=cut.isoformat(),status="PREVIOUS_CANDLE_UNAVAILABLE"));continue
            snap=snapshot(pair["id"]);row=svc.make_row(snap,pair["id"],cut,base,earlier)
            body=pair["body"];counts["verified_pairs"]+=1
            recs=q.records(db.execute,row,pair["recorded"].astimezone(svc.IST))
            cache={}
            def quadrant_of(strike,side):
                k=(strike,side)
                if k not in cache:cache[k]=q.compare(recs,row,strike,side,pair["recorded"])
                return cache[k]
            baseline_scheduled[pair["id"]]=(row,body,q.evidence(recs,row,pair["recorded"].astimezone(svc.IST)))
            sig,net,flow=g.same_basket_signal(earlier[-3:]+[row],base,svc,locked=True,include_changes=True)
            candidate,reason=g.entry_common(row,prev,body,previous,sig,net,svc,quadrant_of)
            item=dict(time=cut.isoformat(),recorded_at=pair["recorded"].isoformat(),observation_id=pair["id"],
                spot=row["spot"],expiry=row["expiry"],pcr=row["pcr"],signal=sig,net_oi=net,flow_changes=flow,
                body=body,previous=previous,status="EVALUATED",reason=reason,eligible_models=[])
            audit.append(item)
            # Only complete current OHLC already known at the exact decision quote.
            current=g.verified_ohlc(cut,pair["received"],e,samples,svc,q)
            if current and (current["open"]!=body["open"] or current["close"]!=body["close"]):
                current=None
            rev,rev_reason,rev_ev=reversal_candidate(row,prev,current,previous,sig,net,flow,svc,quadrant_of)
            item["reversal"]=dict(reason=rev_reason,evidence=rev_ev,current_ohlc=current)
            counts["reversal_"+rev_reason]+=1
            if rev:
                model=rev["model"]
                p=g.new_position(rev,row,current,pair,model,snap,svc,q)
                if p:
                    p["pattern"]=dict(name="FRR" if model=="OIP-003_FRR" else "CRR")
                    p["reversal_evidence"]=rev_ev
                    item["eligible_models"].append(model)
                    scheduled.setdefault(pair["id"],{})[model]=p
                    r=dict(item,pattern=p["pattern"],side=rev["side"],setup=rev["continuation_setup"])
                    patterns.append(r)
                else:item["reversal"]["reason"]="contract_identity_unavailable"
            if not candidate:continue
            side=candidate["side"];bull=side=="CE";wall=svc.wall_at(prev,"resistance" if bull else "support")
            level=wall["strike"] if wall else None
            ctx=dict(previous_wall_strike=level,wall_crossed=g.break_setup(row,prev,bull,svc),
                     previous_wall=quadrant_of(level,side),opposing_at_wall=quadrant_of(level,"PE" if bull else "CE"))
            item.update(side=side,setup=candidate["continuation_setup"],trigger=candidate["trigger_level"],
                        itm=candidate["quadrant_evidence"],wall_context=ctx)
            fingerprint=pattern(candidate,ctx,net,flow)
            if fingerprint:
                item["pattern"]=fingerprint
                patterns.append(dict(item))
            for model in CONTINUATIONS:
                if not allowed(model,candidate,ctx,fingerprint):continue
                ri=dict(candidate,flow_changes=flow,wall_evidence=ctx["previous_wall"],
                    opposing_evidence=ctx["opposing_at_wall"],context_wall_strike=level,
                    context_wall_distance=abs(row["spot"]-level) if level is not None else None)
                p=g.new_position(ri,row,body,pair,model,snap,svc,q)
                if p:
                    p["pattern"]=fingerprint
                    item["eligible_models"].append(model)
                    scheduled.setdefault(pair["id"],{})[model]=p
        # Same source, chronological sampled exits; entry and exit from the exact contract.
        for o in events:
            at=o["recorded"];snap=snapshot(o["id"])
            try:spot,_=svc.unpack(snap)
            except (ValueError,KeyError,TypeError):continue
            quotes.append((at,spot,snap["expiry"]))
            sh.consume(baseline,o["id"],at,snap)
            if o["id"] in baseline_scheduled:
                row,body,ev=baseline_scheduled[o["id"]]
                sh.enter(baseline,row,body,ev,at,o["id"])
            for model,p in pos.items():
                if not p or o["id"]<=p["observation_id"] or snap["expiry"]!=p["expiry"]:continue
                if o["received"]<=svc.stamp(p["last_spot_at"]):continue
                p["last_spot_at"]=o["received"].isoformat()
                closed=g.exit_update(p,spot,sh.be30_exit_price(snap,p),at.astimezone(svc.IST),"TRAIL40_20")
                if closed:trades[model].append(closed);pos[model]=None
            for model,p in scheduled.get(o["id"],{}).items():
                if pos[model] is None:pos[model]=p
    def normalize(t,model):
        pts=t["exit_spot"]-t["entry_spot"] if t["side"]=="CE" else t["entry_spot"]-t["exit_spot"]
        return dict(t,model=model,entry_time=t["entry_at"],exit_time=t["exit_at"],spot_points=round(pts,4),
                    option_points=round(t["exit_ltp"]-t["entry_ltp"],4) if t["exit_ltp"] is not None else None)
    for v in ("E","F"):
        k="ROW_"+v
        trades[k]=[normalize(t,k) for t in baseline["trades"] if t["variant"]==v]
        pos[k]=baseline["positions"][v]
    be=sh.be30_state(baseline)
    trades["ROW_F_BE30"]=[normalize(t,"ROW_F_BE30") for t in be["trades"]]
    pos["ROW_F_BE30"]=be["position"]
    # Episodes are first match after 15 quiet minutes, by direction. Outcomes do not determine labels.
    last={};episodes=[]
    for p in patterns:
        name=p["pattern"]["name"];at=svc.stamp(p["recorded_at"])
        if name not in last or at-last[name]>=timedelta(minutes=15):
            p["outcomes"]={str(m):excursion(p,quotes,svc,m) for m in (15,30,60)}
            episodes.append(p)
        last[name]=at
    max_gap=max(((b[0]-a[0]).total_seconds() for a,b in zip(quotes,quotes[1:])),default=0)
    return dict(day=day,base=base,opening_spot=opening_spot,observations=len(meta),qualified_source_observations=len(events),
        anchors=len(days_anchors),journal_records=seq,coverage=dict(counts),max_sample_gap_seconds=max_gap,
        trades=trades,unresolved=pos,summary={k:g.summary(trades[k],int(pos[k] is not None)) for k in ALL_MODELS},
        pattern_matches=len(patterns),episodes=episodes,audit=audit)

def aggregates(days):
    out={}
    for v in ALL_MODELS:
        ts=[t for d in days for t in d["trades"][v]]
        out[v]=g.summary(ts,sum(d["unresolved"][v] is not None for d in days))
        priced=[t["option_points"] for t in ts if t["option_points"] is not None]
        profit=sum(x for x in priced if x>0);loss=-sum(x for x in priced if x<0)
        out[v].update(active_trade_sessions=sum(bool(d["trades"][v]) for d in days),
            option_wins=sum(x>0 for x in priced),option_win_rate_pct=round(100*sum(x>0 for x in priced)/len(priced),2) if priced else None,
            option_profit_factor=round(profit/loss,4) if loss else None,
            positive_sessions=sum(sum(t["spot_points"] for t in d["trades"][v])>0 for d in days),
            negative_sessions=sum(sum(t["spot_points"] for t in d["trades"][v])<0 for d in days))
    patterns={}
    for name in ("FEC","CEC","FRR","CRR"):
        es=[e for d in days for e in d["episodes"] if e["pattern"]["name"]==name]
        for typ in (("all","early") if name in ("FEC","CEC") else ("all",)):
            samples=[e for e in es if typ=="all" or e["pattern"].get("early",False)]
            horizons={}
            for m in ("15","30","60"):
                vals=[e["outcomes"][m] for e in samples if e["outcomes"][m] is not None]
                horizons[m]=dict(covered=len(vals),missing=len(samples)-len(vals),
                    favorable_pct=round(100*sum(v["points"]>0 for v in vals)/len(vals),2) if vals else None,
                    mean_points=round(sum(v["points"] for v in vals)/len(vals),3) if vals else None,
                    median_points=round(median(v["points"] for v in vals),3) if vals else None,
                    mean_mfe=round(sum(v["mfe"] for v in vals)/len(vals),3) if vals else None,
                    mean_mae=round(sum(v["mae"] for v in vals)/len(vals),3) if vals else None,
                    mfe20_pct=round(100*sum(v["mfe"]>=20 for v in vals)/len(vals),2) if vals else None)
            patterns[name+"_"+typ]=dict(episodes=len(samples),sessions=len({e["time"][:10] for e in samples}),horizons=horizons)
    return dict(sessions=len(days),strategies=out,patterns=patterns,
                verified_pairs=sum(d["coverage"].get("verified_pairs",0) for d in days),
                expected_boundaries=sum(d["coverage"].get("expected_entry_boundaries",0) for d in days))

def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument("--repo",type=Path,required=True)
    p.add_argument("--start",default="2026-09-28");p.add_argument("--end",default="2026-12-29")
    p.add_argument("--report",type=Path,required=True);a=p.parse_args();repo=a.repo.resolve()
    sys.path.insert(0,str(repo/"backend"))
    from market_lab import nifty_three_strike_oi_service_v1 as svc
    from market_lab import nifty_oi_row_f_shadow_v1 as sh
    from market_lab import nifty_oi_quadrant_v1 as q
    for mod in (svc,sh,q):
        if hashlib.sha256(Path(mod.__file__).read_bytes()).hexdigest()!=PINS[Path(mod.__file__).name]:raise SystemExit("SOURCE_PIN_MISMATCH:"+mod.__file__)
    start,end=date.fromisoformat(a.start),date.fromisoformat(a.end)
    if not start<=end<svc.clock().date()+timedelta(days=1) or (end-start).days>120:raise ValueError("INVALID_DATE_RANGE")
    report=a.report.resolve()
    if report==repo or repo in report.parents:raise ValueError("REPORT_MUST_BE_OUTSIDE_LIVE_REPO")
    report.mkdir(parents=True,exist_ok=False)
    dbpath=repo/"data/lab.db"
    with closing(connect(dbpath)) as db:
        all_days=[r[0] for r in db.execute("SELECT DISTINCT session_date FROM observations WHERE session_date BETWEEN ? AND ? ORDER BY session_date",(a.start,a.end))]
    candidates=[d for d in all_days if d not in EXCLUDED]
    print("CANDIDATES",len(candidates),json.dumps(candidates),flush=True)
    days=[];skips={d:"DECLARED_LATE_BOOT" for d in all_days if d in EXCLUDED}
    for day in candidates:
        try:
            r=day_run(repo,dbpath,day,svc,sh,q)
            if not r["coverage"].get("verified_pairs"):raise ValueError("NO_VERIFIED_PAIRS")
            r["cohort"]=holdout(day,candidates)
            (report/f"{day}.json").write_text(json.dumps(r,allow_nan=False,separators=(",",":")))
            # Retain only compact per-day fields used in aggregate.
            r.pop("audit");days.append(r)
            if day in {"2026-12-07","2026-12-11","2026-12-18"}:
                print("FOCUS_DAY",day,json.dumps({k:r["summary"][k] for k in ("OIP-001_FEC","OIP-002_CEC",*REVERSALS)},separators=(",",":")),flush=True)
            print("SESSION",day,r["cohort"],"PAIRS",r["coverage"].get("verified_pairs",0),"FOUR_PATTERN_MATCHES",r["pattern_matches"],flush=True)
        except (OSError,ValueError,KeyError,TypeError,sqlite3.Error) as exc:
            skips[day]=str(exc);print("SKIP",day,repr(str(exc)),flush=True)
    result=dict(model="NIFTY_OI_FOUR_PATTERN_RESEARCH_V1",reversal_hypothesis="PRIOR_OPPOSITE_CANDLE_TOUCH_WITHIN20_CLOSE_RECLAIM_SPOT_WITHIN20_SAME_SIDE_SHORT_COVERING_OPPOSITE_SIDE_SHORT_BUILDUP",reversal_exit_policy="TRAIL40_20_SAMPLED",reversal_reasons_frozen_before_research=True,baseline_comparison="MATCHED_RECONSTRUCTED_PAIRS_EXISTING_E_F_BE30_RULES_NOT_HISTORICAL_LIVE_LEDGER",observation_only=True,broker_execution_enabled=False,
        reconstructed=True,actual_live_decisions=False,full_tick_continuity_verified=False,costs_included=False,
        opening_anchor="FIRST_FRESH_NEAREST_EXPIRY_QUOTE_WITHIN_60S",basket="OPENING_FLOOR_100_LOCKED_ALL_DAY",
        min_fresh_source_observations=1300,max_quote_record_delay_seconds=25,max_horizon_sample_gap_seconds=45,
        episode_quiet_minutes=15,entry_confirmation_window_seconds=60,discovery_dates=sorted(DISCOVERY),
        candidate_dates=candidates,skips=skips,accepted_dates=[r["day"] for r in days],
        cohorts={cohort:aggregates([r for r in days if r["cohort"]==cohort]) for cohort in ("DEVELOPMENT","CHRONOLOGICAL_CHECK","DISCOVERY")},
        all=aggregates(days))
    (report/"summary.json").write_text(json.dumps(result,indent=2,allow_nan=False))
    print("FOUR_PATTERN_SUMMARY",json.dumps(result,separators=(",",":")),flush=True)
    if not days:raise SystemExit("NO_QUALIFIED_SESSIONS")
    print("READ_ONLY_FOUR_PATTERN_RESEARCH_COMPLETE",report,flush=True)
if __name__=="__main__":main()
