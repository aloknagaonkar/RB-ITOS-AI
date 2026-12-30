"""Two-session, causal four-pattern and continuation-retest replay. Research only."""
import argparse,hashlib,json,math,sys
from collections import Counter,defaultdict
from contextlib import closing
from datetime import date,datetime,time,timedelta
from pathlib import Path
from statistics import median
sys.path.insert(0,str(Path(__file__).resolve().parent))
import research_nifty_oi_fec_cec_independent_v1 as common
from qualify_nifty_oi_confirmation_timing_v1 import read_observations,journal_samples,delays
from nifty_oi_fcw_lifecycle_v1 import Wall
from nifty_oi_four_pattern_replay_core_v1 import PATTERNS,PERSISTENCE,GATES,EXITS,LOT,gating,choice,update,finite

DAYS=("2026-12-29","2026-12-30")
MODELS=tuple((k,p,g,e) for k in PATTERNS for p in PERSISTENCE for g in GATES for e in EXITS)
def label(m):return "|".join(map(str,m))
def serial(x):
    if isinstance(x,datetime):return x.isoformat()
    raise TypeError(type(x).__name__)
def stats(ts,unresolved):
    pts=[x["spot_points"] for x in ts];pnls=[x["modeled_pnl"] for x in ts if x["modeled_pnl"] is not None]
    def calc(vals):
        gross=sum(v for v in vals if v>0);loss=-sum(v for v in vals if v<0)
        equity=peak=dd=0
        for v in vals:equity+=v;peak=max(peak,equity);dd=max(dd,peak-equity)
        return dict(n=len(vals),wins=sum(x>0 for x in vals),losses=sum(x<0 for x in vals),flat=sum(x==0 for x in vals),
                    net=round(sum(vals),2) if vals else None,pf=round(gross/loss,3) if loss else None,drawdown=round(dd,2) if vals else None)
    return dict(closed=len(ts),unresolved=len(unresolved),unpriced=len(ts)-len(pnls),spot=calc(pts),pnl=calc(pnls),
                median_mfe=round(median(x["mfe"] for x in ts),2) if ts else None,median_mae=round(median(x["mae"] for x in ts),2) if ts else None,
                reasons=dict(Counter(x["exit_reason"] for x in ts)))

def day_run(repo,day,svc,sh,q,allow_partial):
    dbpath=repo/"data/lab.db";start=datetime.combine(date.fromisoformat(day),time(9,15),svc.IST);end=start+timedelta(hours=6,minutes=15)
    cutoff=min(datetime.now(svc.IST),end+timedelta(seconds=30))
    meta=[o for o in read_observations(dbpath,day,svc.stamp) if o["recorded"]<=cutoff]
    events=[o for o in common.source_rows(meta,day,svc) if start<=o["received"]<=o["recorded"]<=cutoff]
    by=common.anchors(events,start,svc);ids={o["id"] for o in events}
    if not events or start not in by:raise ValueError("OPENING_ANCHOR_MISSING:"+day)
    complete=len(events)>=1300 and max(o["received"] for o in events)>=end-timedelta(minutes=1) and cutoff>=end
    if not complete and not allow_partial:raise ValueError("FULL_SESSION_NOT_AVAILABLE:"+day)
    journal=repo/"data/live-observation/hilega-directional-market-evidence-v1"/f"{day}.jsonl"
    _,samples=journal_samples(journal,svc.stamp,sh.canonical);samples=[s for s in samples if s[0]<=cutoff]
    evidence=sh.Evidence(journal);evidence.caught_up=True
    history=[];wall_states={};coverage=Counter();continuity={};candidates=[];scheduled=defaultdict(list)
    pos={};closed=defaultdict(list);unresolved=defaultdict(list);blocked=set()
    with closing(common.connect(dbpath)) as db:
        db.execute("BEGIN")
        def snap(i):
            r=db.execute("SELECT snapshot FROM observations WHERE session_date=? AND id=?",(day,i)).fetchone()
            if not r:raise ValueError("MISSING_SNAPSHOT")
            return json.loads(r[0])
        opening,ss=svc.unpack(snap(by[start]["id"]));base=math.floor(opening/100)*100
        if not all(k in ss for k in (base,base+50,base+100)):raise ValueError("OPENING_BASKET_MISSING")
        for i in range(126):
            cut=start+timedelta(minutes=3*i)
            if cut>cutoff:break
            if i:coverage["expected_boundaries_to_cutoff"]+=1
            anchor=by.get(cut)
            if not anchor:continue
            prev=history[-1] if history else None
            row=svc.make_row(snap(anchor["id"]),anchor["id"],cut,base,history)
            earlier=history[:];history.append(row)
            if not prev or svc.stamp(prev["time"])+timedelta(minutes=3)!=cut or row["expiry"]!=prev["expiry"]:continue
            _,_,pair=delays(cut,samples,meta,row["expiry"],day,svc.UNDERLYING,evidence,max_window=60)
            if not pair or pair["id"] not in ids or pair["recorded"]<anchor["recorded"]:continue
            body=common.g.verified_ohlc(cut,pair["received"],evidence,samples,svc,q)
            if not body or body["open"]!=pair["body"]["open"] or body["close"]!=pair["body"]["close"]:continue
            coverage["verified_boundaries"]+=1
            s=snap(pair["id"]);row=svc.make_row(s,pair["id"],cut,base,earlier);spot,strikes=svc.unpack(s)
            sig,net=row.get("signal"),row.get("difference")
            rows=None
            for level,leg in strikes.items():
                if abs(level-spot)>500:continue
                if not all(finite(leg.get(k)) for k in ("call_oi","put_oi","call_ltp","put_ltp")):
                    coverage["fixed_leg_evidence_missing"]+=1;continue
                identity=(row["expiry"],level);last,count=continuity.get(identity,(None,0))
                prior=count if last is not None and cut-last==timedelta(minutes=3) else 0
                continuity[identity]=(cut,prior+1)
                for persist in PERSISTENCE:
                    k=(row["expiry"],level,persist);w=wall_states.setdefault(k,Wall(level,1_000_000,persist))
                    for ev in w.update(cut,row["expiry"],spot,body,leg):
                        kind=ev["kind"]
                        if kind not in PATTERNS:continue
                        # Genuine reversal requires complete 30-minute prior fixed-strike evidence.
                        # Unknown/observed recent opposite role is not a genuine reversal.
                        if kind in ("FARSH_BOUNCE","CHHAT_REJECTION") and prior<10:
                            coverage["reversal_30m_history_unavailable"]+=1;continue
                        side="CE" if ev["side"]=="FARSH" else "PE"
                        strike=svc.candidate(row,side=="CE","ITM")["strike"]
                        opt=q.leg(s,strike,side)
                        if rows is None:rows=q.records(db.execute,row,pair["recorded"].astimezone(svc.IST))
                        quad=q.compare(rows,row,strike,side,pair["recorded"])
                        gates=gating(side,sig,row.get("pcr"),net,quad.get("quadrant"))
                        actual=svc.row_e_entry_window(cut)
                        event=dict(**ev,time=cut.isoformat(),received_at=pair["received"].isoformat(),recorded_at=pair["recorded"].isoformat(),
                                   observation_id=pair["id"],spot=spot,expiry=row["expiry"],trade_side=side,body=body,
                                   cricket=sig,pcr=row.get("pcr"),net_oi=net,base=base,strike=strike,
                                   contract_key=opt[0] if opt else None,entry_ltp=opt[1] if opt else None,
                                   traded_quadrant=quad,gates=gates,entry_window=actual,prior_anchors=prior)
                        candidates.append(event)
                        if actual:scheduled[pair["id"]].append(event)
        if coverage["verified_boundaries"]/max(1,coverage["expected_boundaries_to_cutoff"])<.8:raise ValueError("VERIFIED_CANDLE_COVERAGE_BELOW_80_PERCENT:"+day)
        for o in events:
            trigger=scheduled.get(o["id"],[])
            if not trigger and not pos:continue
            s=snap(o["id"]);spot,_=svc.unpack(s);exited=set()
            for m,p in list(pos.items()):
                leg=q.leg(s,p["strike"],p["side"])
                status,r=update(p,o["recorded"],o["received"],o["expiry"],spot,leg[1] if leg else None,leg[0] if leg else None,o["id"],svc.IST)
                if status=="ACTIVE":continue
                del pos[m];exited.add(m)
                if status=="CLOSED":closed[m].append(r)
                else:unresolved[m].append(r);blocked.add(m)
            if not trigger:continue
            groups=defaultdict(list)
            for ev in trigger:groups[ev["kind"],ev["persistence"]].append(ev)
            for (k,persist),es in groups.items():
                # Select nearest wall among admissible candidates, not by later outcome.
                for gate in GATES:
                    ev=choice(es,gate)
                    if not ev:continue
                    if abs(spot-ev["spot"])>1e-6 or ev["expiry"]!=o["expiry"]:raise ValueError("ENTRY_IDENTITY_MISMATCH")
                    for policy in EXITS:
                        m=(k,persist,gate,policy)
                        if m in pos or m in exited or m in blocked:continue
                        pos[m]=dict(pattern=k,persistence=persist,gate=gate,policy=policy,side=ev["trade_side"],
                            wall=ev["wall"],expiry=ev["expiry"],signal_time=ev["time"],entry_time=o["recorded"].isoformat(),
                            entry_received_at=o["received"].isoformat(),entry_observation_id=o["id"],entry_spot=spot,
                            entry_ltp=ev["entry_ltp"],strike=ev["strike"],contract_key=ev["contract_key"],
                            cricket=ev["cricket"],pcr=ev["pcr"],net_oi=ev["net_oi"],quadrant=ev["traded_quadrant"]["quadrant"],
                            last_id=o["id"],last_at=o["recorded"],last_recv=o["received"],mfe=0.0,mae=0.0)
        for m,p in pos.items():unresolved[m].append(dict(p,unresolved_reason="NO_QUALIFIED_EXIT_BEFORE_DATA_CUTOFF"))
    report=dict(day=day,full_session=complete,cutoff=cutoff.isoformat(),last_quote=max(o["received"] for o in events).isoformat(),
                observations=len(events),coverage=dict(coverage),opening_base=base,candidates=candidates,
                trades={label(m):closed[m] for m in MODELS},unresolved={label(m):unresolved[m] for m in MODELS},
                stats={label(m):stats(closed[m],unresolved[m]) for m in MODELS})
    return report

def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument("--repo",type=Path,required=True);p.add_argument("--report",type=Path,required=True)
    p.add_argument("--allow-partial",action="store_true");a=p.parse_args();repo=a.repo.resolve();out=a.report.resolve()
    if out.exists() or out==repo or repo in out.parents:raise ValueError("NEW_REPORT_OUTSIDE_REPO_REQUIRED")
    sys.path.insert(0,str(repo/"backend"))
    from market_lab import nifty_three_strike_oi_service_v1 as svc,nifty_oi_row_f_shadow_v1 as sh,nifty_oi_quadrant_v1 as q
    for mod in (svc,sh,q):
        if hashlib.sha256(Path(mod.__file__).read_bytes()).hexdigest()!=common.PINS[Path(mod.__file__).name]:raise ValueError("RUNTIME_PIN_MISMATCH:"+mod.__file__)
    print("RUNTIME_PINS_PASS",flush=True);out.mkdir(parents=True);runs=[]
    for day in DAYS:
        r=day_run(repo,day,svc,sh,q,a.allow_partial);runs.append(r)
        (out/f"{day}.json").write_text(json.dumps(r,default=serial,allow_nan=False,separators=(",",":")))
        print("FOUR_SESSION",day,json.dumps({k:r[k] for k in ("full_session","last_quote","observations","coverage","opening_base")}),flush=True)
        for e in r["candidates"]:
            if e["persistence"]==6 and e["entry_window"]:
                print("FOUR_CANDIDATE",day,json.dumps({k:e[k] for k in ("kind","time","wall","spot","trade_side","prior_age","cricket","pcr","net_oi","gates","strike","entry_ltp")},separators=(",",":")),flush=True)
        for m in MODELS:
            if m[1]!=6:continue
            key=label(m);print("FOUR_RESULT",day,key,json.dumps(r["stats"][key],separators=(",",":")),flush=True)
            if m[2] in ("STRUCTURE","OI_CONFIRM") and m[3]=="SL20_T40":
                for t in r["trades"][key]:print("FOUR_TRADE",day,key,json.dumps({k:t[k] for k in ("signal_time","entry_time","side","wall","entry_spot","strike","entry_ltp","cricket","pcr","net_oi","quadrant","exit_time","exit_spot","exit_ltp","exit_reason","mfe","mae","spot_points","modeled_pnl")},default=serial,separators=(",",":")),flush=True)
    summary=dict(model="NIFTY_FOUR_PATTERN_REPLAY_V1",days=list(DAYS),observation_only=True,broker_execution_enabled=False,
        modeled_lot=LOT,costs_included=False,tick_continuity_verified=False,opening_basket="LOCKED_FLOOR_100",
        minimum_wall_oi=1000000,primary_persistence=6,sensitivity_persistence=list(PERSISTENCE),
        complete_sessions=all(r["full_session"] for r in runs),
        daily={r["day"]:{"full_session":r["full_session"],"coverage":r["coverage"],"stats":r["stats"]} for r in runs},
        combined={label(m):stats([t for r in runs for t in r["trades"][label(m)]],[t for r in runs for t in r["unresolved"][label(m)]]) for m in MODELS},
        notes=["Retrospective structural and OI-filtered models, not actual FEC/CEC entries or worker decisions.",
               "Primary six-minute prior role, sensitivity three/nine; genuine reversal needs 30m prior contiguous fixed-strike evidence and no observed role flip within 30m.",
               "Nearest wall among eligible candidates, one position per model, no same-sample re-entry; first sampled 20pt stop/40pt target or 40/20 trail; EOD 15:15.",
               "Retest variants are separate from the four primary pattern families; no lookahead or inferred premium. No cost/slippage; gaps >45s unresolved."])
    (out/"summary.json").write_text(json.dumps(summary,indent=2,allow_nan=False))
    for m in MODELS:
        if m[1]==6:print("FOUR_COMBINED",label(m),json.dumps(summary["combined"][label(m)],separators=(",",":")),flush=True)
    print("FOUR_SESSION_COMPLETENESS",summary["complete_sessions"],flush=True)
    print("READ_ONLY_FOUR_PATTERN_REPLAY_COMPLETE",out,flush=True)
if __name__=="__main__":main()
