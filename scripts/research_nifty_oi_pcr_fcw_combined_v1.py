"""COMB-01: causal matched PCR/basket/fixed-wall factorial replay. Read-only."""
import argparse
import hashlib
import json
import math
import sys
from collections import Counter
from contextlib import closing
from datetime import date, datetime, time, timedelta
from pathlib import Path

HERE=Path(__file__).resolve().parent
DEPENDENCIES={
    "research_nifty_oi_fec_cec_independent_v1.py":"208be9c6b278726080807a097a15917bc2af00e0776d25f910130d1a2c1957ff",
    "research_nifty_oi_recent_filter_retention_v1.py":"7c759a853f83d7bfd000bfa12be6dced73a8629867349a150b1b662d9ee725d0",
    "qualify_nifty_oi_confirmation_timing_v1.py":"d064c75c0ae07c6c1e0fe1c60bc8ed6b3ee37e803020d714b222eeda002fa9e2",
    "replay_nifty_row_g8_research_v1.py":"9150f9328742ca1b8c1b17fdd24f4d8bf044d0fb8260e495cc642306e0ddc298",
    "nifty_oi_fcw_lifecycle_v1.py":"303bc14b4758986783dbec4d4a938df10a1d1b9f0d5907b311652209a7b553a4",
}
def need(ok,reason):
    if not ok:raise ValueError(reason)
def sha(path):
    need(path.is_file() and not path.is_symlink(),"REGULAR_FILE_REQUIRED:"+str(path))
    return hashlib.sha256(path.read_bytes()).hexdigest()
for filename,expected in DEPENDENCIES.items():
    need(sha(HERE/filename)==expected,"PACKAGE_PIN_MISMATCH:"+filename)
sys.path.insert(0,str(HERE))
import research_nifty_oi_fec_cec_independent_v1 as common
import research_nifty_oi_recent_filter_retention_v1 as recent
from qualify_nifty_oi_confirmation_timing_v1 import read_observations,journal_samples,delays
from nifty_oi_fcw_lifecycle_v1 import Basket,Wall,CONFIGS

MODEL="NIFTY_OI_PCR_FCW_COMBINED_RESEARCH_V1"
PCR_MODES=("LADDER","THREE_STRIKE")
WALL_MODES=("NONE","FIXED_HOLD_10L_9M")
VARIANTS=("E","F","BE30")
MODELS=tuple((b,p,w) for b in CONFIGS for p in PCR_MODES for w in WALL_MODES)
BASE=("FCW_L","LADDER","NONE")
LOT=65
COST_POINTS=(0,1,2,4)
EXACT_DATES="""2026-09-28 2026-09-29 2026-09-30 2026-10-01 2026-10-05 2026-10-08 2026-10-09 2026-10-12 2026-10-13 2026-10-14 2026-10-15 2026-10-16 2026-10-19 2026-10-21 2026-10-22 2026-10-23 2026-10-26 2026-10-27 2026-10-28 2026-10-29 2026-10-30 2026-11-02 2026-11-03 2026-11-04 2026-11-05 2026-11-06 2026-11-09 2026-11-11 2026-11-12 2026-11-20 2026-11-23 2026-11-25 2026-11-26 2026-11-30 2026-12-02 2026-12-04 2026-12-07 2026-12-08 2026-12-09 2026-12-10 2026-12-11 2026-12-14 2026-12-15 2026-12-16 2026-12-17 2026-12-18 2026-12-21 2026-12-22 2026-12-23 2026-12-29""".split()
# Exact cohort from prior report (explicit list below is verified before use).
REFERENCE_TOTALS={
"FCW_L":{"E":(53,7884.5,9548.5,0),"F":(42,3900.0,9548.5,0)},
"FCW_D0":{"E":(59,17910.75,6311.5,641),"F":(49,9464.0,10796.5,641)},
"FCW_D15_1":{"E":(74,28463.5,7146.75,265),"F":(64,19425.25,8164.0,265)},
"FCW_D15_2":{"E":(85,33933.25,7146.75,206),"F":(74,23728.25,7185.75,206)},
"FCW_D20_1":{"E":(84,30322.5,7146.75,224),"F":(75,19818.5,9740.25,224)},
"FCW_D20_2":{"E":(90,29142.75,7146.75,180),"F":(78,20026.5,9561.5,180)}}
def label(m):return "|".join(m)
def valid(x):return type(x) in (int,float) and math.isfinite(x)
def nonnegative(x):return valid(x) and x>=0

def basket_pcr(row):
    """Only the selected current three strikes, no missing values treated as zero."""
    selected=row.get("selected",[])
    if sorted(x.get("strike",-1) for x in selected)!=[row["base"],row["base"]+50,row["base"]+100]:return None
    if not all(nonnegative(r.get(k)) for r in selected for k in ("call_oi","put_oi")):return None
    call=sum(r["call_oi"] for r in selected)
    return sum(r["put_oi"] for r in selected)/call if call>0 else None

def row_for(svc,snapshot,ident,cut,base,history,mode):
    row=svc.make_row(snapshot,ident,cut,base,history)
    if mode=="THREE_STRIKE":
        row["pcr"]=basket_pcr(row)
        row=svc.enrich(row,history)
    return row

def contract_keys(snapshot):
    keys={}
    for c in snapshot.get("catalog",[]):
        level,side,key=c.get("strike"),c.get("side"),c.get("key")
        if not valid(level) or side not in ("CE","PE") or not isinstance(key,str) or not key:continue
        keys.setdefault((level,side),[]).append(key)
    return {k:v[0] for k,v in keys.items() if len(v)==1}

def fixed_events(walls,cut,expiry,spot,full,strikes,snapshot):
    """Same-expiry, same-contract lifecycle; missing boundaries reset by Wall.update."""
    if not full:return {}
    keys=contract_keys(snapshot)
    result={}
    for level,leg in strikes.items():
        if abs(level-spot)>500:continue
        ce,pe=keys.get((level,"CE")),keys.get((level,"PE"))
        if not ce or not pe or ce==pe:continue
        if not all(nonnegative(leg.get(k)) for k in ("call_oi","put_oi")):continue
        w=walls.setdefault((expiry,level,ce,pe),Wall(level,1_000_000,9))
        for event in w.update(cut,expiry,spot,full,leg):
            kind=event["kind"]
            side="CE" if kind in ("FARSH_BOUNCE","FLIPPED_FARSH_HOLD") else "PE" if kind in ("CHHAT_REJECTION","FLIPPED_CHHAT_HOLD") else None
            if side and event["prior_age"]>=9 and leg["put_oi" if side=="CE" else "call_oi"]>=1_000_000:
                result[(side,level)]=dict(event,expiry=expiry,contract_keys=[ce,pe])
    return result

def wall_gate(row,svc,wall_events,eligible_reason):
    if eligible_reason is not None:return None
    side=row["recommendations"]["ITM"]["side"]
    wall=svc.wall_at(row,"support" if side=="CE" else "resistance")
    ev=wall_events.get((side,wall["strike"])) if wall else None
    return ev if ev and ev["expiry"]==row["expiry"] else None

def load_json(p):
    return json.loads(p.read_text())

def check_reports(fcw,role):
    f=load_json(fcw/"summary.json");r=load_json(role/"summary.json")
    need(f.get("model")=="NIFTY_FCW_LIFECYCLE_RESEARCH_V1" and f.get("baseline_verified") is True and f.get("observation_only") is True and f.get("broker_execution_enabled") is False,"WRONG_FCW_REPORT")
    need(r.get("model")=="NIFTY_OI_WALL_ROLE_RETEST_RESEARCH_V1" and r.get("prior_report_baseline_verified") is True and r.get("observation_only") is True and r.get("broker_execution_enabled") is False,"WRONG_ROLE_REPORT")
    need(f["dates"]==r["accepted_dates"]==EXACT_DATES and len(EXACT_DATES)==50,"EXACT_50_SESSION_COHORT_MISMATCH")
    for b,variants in REFERENCE_TOTALS.items():
        for v,expected in variants.items():
            d=f["baskets"]["ALL"][b][v]
            need(tuple(d[k] for k in ("closed","priced_net","max_closed_drawdown","shifts"))==expected,"REFERENCE_AGGREGATE_MISMATCH:"+b+":"+v)
    for d in EXACT_DATES:
        need((fcw/(d+".json")).is_file() and (role/(d+".json")).is_file(),"REFERENCE_DAY_MISSING:"+d)
    return f["dates"]

def check_runtime(repo):
    for file,h in common.PINS.items():need(sha(repo/"backend/market_lab"/file)==h,"RUNTIME_PIN_MISMATCH:"+file)
    sys.path.insert(0,str(repo/"backend"))
    from market_lab import nifty_three_strike_oi_service_v1 as svc,nifty_oi_row_f_shadow_v1 as sh,nifty_oi_quadrant_v1 as q
    for mod in (svc,sh,q):
        expected=repo/"backend/market_lab"/Path(mod.__file__).name
        need(Path(mod.__file__).resolve()==expected.resolve(),"RUNTIME_IMPORT_MISMATCH")
    return svc,sh,q

def reconcile(day,trades,positions,shifts,ref,role):
    need(ref.get("baseline_verified") is True and ref.get("day")==day and role.get("reference_baseline_match") is True and role.get("day")==day,"REFERENCE_DAY_INVALID:"+day)
    for b in CONFIGS:
        m=label((b,"LADDER","NONE"))
        need(shifts[b]==ref["shifts"][b],"SHIFT_COUNT_MISMATCH:"+day+":"+b)
        for v in ("E","F"):
            a=trades[m][v];z=ref["trades"][b][v]
            need([recent.closed_identity(t) for t in a]==[recent.closed_identity(t) for t in z],"FCW_CLOSED_IDENTITY_MISMATCH:"+day+":"+b+":"+v)
            x,y=positions[m][v],ref["positions"][b][v]
            need((recent.identity(x) if x else None)==(recent.identity(y) if y else None),"FCW_OPEN_IDENTITY_MISMATCH:"+day+":"+b+":"+v)
            if b=="FCW_L":
                need([recent.closed_identity(t) for t in a]==[recent.closed_identity(t) for t in role["trades"]["BASE_"+v]],"ROLE_CLOSED_IDENTITY_MISMATCH:"+day+":"+v)
                y=role["open_positions"]["BASE_"+v]
                need((recent.identity(x) if x else None)==(recent.identity(y) if y else None),"ROLE_OPEN_IDENTITY_MISMATCH:"+day+":"+v)

def day_run(repo,day,svc,sh,q,ref,role):
    dbpath=repo/"data/lab.db";start=datetime.combine(date.fromisoformat(day),time(9,15),svc.IST)
    end=start+timedelta(hours=6,minutes=15)
    meta=read_observations(dbpath,day,svc.stamp)
    events=[o for o in common.source_rows(meta,day,svc) if start<=o["received"]<=o["recorded"]<=end+timedelta(seconds=30)]
    need(len(events)>=1300,"INSUFFICIENT_FRESH_OBSERVATIONS:"+day)
    by=common.anchors(events,start,svc);ids={o["id"] for o in events}
    need(start in by and max(o["received"] for o in events)>=end-timedelta(minutes=1),"OPEN_OR_CLOSE_COVERAGE_MISSING:"+day)
    journal=repo/"data/live-observation/hilega-directional-market-evidence-v1"/(day+".jsonl")
    seq,samples=journal_samples(journal,svc.stamp,sh.canonical)
    evidence=sh.Evidence(journal);evidence.caught_up=True
    counts=Counter();states={m:sh.new(day) for m in MODELS};audit=[];scheduled={};walls={}
    with closing(common.connect(dbpath)) as db:
        db.execute("BEGIN")
        def snap(i):
            r=db.execute("SELECT snapshot FROM observations WHERE session_date=? AND id=?",(day,i)).fetchone()
            need(r is not None,"MISSING_SNAPSHOT");return json.loads(r[0])
        opening,_=svc.unpack(snap(by[start]["id"]));base=math.floor(opening/100)*100
        baskets={m:Basket(base,*settings) for m,settings in CONFIGS.items()}
        raw_history=[];cache={}
        def past(b,p):
            h=cache.setdefault((b,p),[])
            for cut,o,s in raw_history[len(h):]:h.append(row_for(svc,s,o["id"],cut,b,h,p))
            return h
        def unavailable():
            for b in baskets.values():b.reset()
        for i in range(126):
            cut=start+timedelta(minutes=3*i);entry=svc.row_e_entry_window(cut)
            if entry:counts["expected_entry_boundaries"]+=1
            o=by.get(cut)
            if not o:unavailable();continue
            anchor=snap(o["id"]);prev=past(base,"LADDER")[-1] if raw_history else None
            locked=svc.make_row(anchor,o["id"],cut,base,past(base,"LADDER"))
            if not prev or svc.stamp(prev["time"])+timedelta(minutes=3)!=cut or prev["expiry"]!=locked["expiry"]:
                raw_history.append((cut,o,anchor));unavailable();continue
            _,_,pair=delays(cut,samples,meta,locked["expiry"],day,svc.UNDERLYING,evidence,max_window=60)
            if not pair or pair["id"] not in ids or pair["recorded"]<o["recorded"]:
                raw_history.append((cut,o,anchor));unavailable();continue
            previous=common.g.verified_ohlc(cut-timedelta(minutes=3),pair["received"],evidence,samples,svc,q)
            if not previous:raw_history.append((cut,o,anchor));unavailable();continue
            if entry:counts["verified_entry_pairs"]+=1
            s=snap(pair["id"]);spot,strikes=svc.unpack(s)
            full=common.g.verified_ohlc(cut,pair["received"],evidence,samples,svc,q)
            if full and (full["open"]!=pair["body"]["open"] or full["close"]!=pair["body"]["close"]):full=None
            if not full:counts["missing_full_ohlc"]+=1
            events_at_wall=fixed_events(walls,cut,locked["expiry"],spot,full,strikes,s)
            counts["fixed_wall_events"]+=len(events_at_wall)
            decisions={};rows={};evs={};items=[]
            recs=None
            for b,tracker in baskets.items():
                shifted=tracker.update(cut,locked["expiry"],full["close"] if full else None)
                for p in PCR_MODES:
                    key=tracker.base,p
                    if key not in rows:rows[key]=row_for(svc,s,pair["id"],cut,tracker.base,past(*key),p)
                    row=rows[key]
                    reason=sh.eligibility_reason(row,pair["body"]) if entry else "OUTSIDE_WINDOW"
                    ev=wall_gate(row,svc,events_at_wall,reason)
                    if entry and key not in evs:
                        if recs is None:recs=q.records(db.execute,row,pair["recorded"].astimezone(svc.IST))
                        evs[key]=q.evidence(recs,row,pair["recorded"].astimezone(svc.IST))
                    decisions[b+"|"+p]=dict(base=tracker.base,shifted=shifted,pcr=row["pcr"],signal=row.get("signal"),change=row.get("change"),
                        entry_reason=reason,fixed_wall_pass=bool(ev),fixed_wall_event=ev,
                        traded_quadrant=evs[key]["traded"]["quadrant"] if entry else None)
                    if entry:
                        for w in WALL_MODES:
                            if w=="NONE" or ev:items.append(((b,p,w),row,evs[key]))
            # Verify entire original comparison's same-slot data and chosen basket, not just P&L.
            raw_history.append((cut,o,anchor))
            if entry:
                need(pair["id"] not in scheduled,"DUPLICATE_ENTRY_PAIR")
                scheduled[pair["id"]]=(pair["received"],pair["body"],items)
            audit.append(dict(time=cut.isoformat(),id=pair["id"],spot=spot,expiry=locked["expiry"],received_at=pair["received"].isoformat(),recorded_at=pair["recorded"].isoformat(),decisions=decisions))
        old=ref["audit"]
        need(len(old)==len(audit),"REFERENCE_BOUNDARY_COUNT_MISMATCH:"+day)
        for a,z in zip(audit,old):
            need((a["time"],a["id"],a["expiry"],a["spot"])==(z["time"],z["id"],z["expiry"],z["spot"]),"REFERENCE_PAIR_MISMATCH:"+day)
            for b in CONFIGS:
                x=a["decisions"][b+"|LADDER"];y=z["decisions"][b]
                need(all(x[k]==y[k] for k in ("base","shifted","signal","entry_reason")),"REFERENCE_GATE_MISMATCH:"+day+":"+b)
        need(counts["verified_entry_pairs"]/max(1,counts["expected_entry_boundaries"])>=.8,"PAIR_COVERAGE_BELOW_80_PERCENT")
        for o in events:
            s=snap(o["id"])
            for st in states.values():sh.consume(st,o["id"],o["recorded"],s)
            if o["id"] in scheduled:
                at,body,items=scheduled[o["id"]]
                for m,row,ev in items:sh.enter(states[m],row,body,ev,at,o["id"])
    trades={};positions={}
    for m,st in states.items():
        k=label(m);be=sh.be30_state(st)
        trades[k]={v:[t for t in st["trades"] if t["variant"]==v] for v in ("E","F")}
        trades[k]["BE30"]=be["trades"];positions[k]={**st["positions"],"BE30":be["position"]}
    shifts={m:b.shifts for m,b in baskets.items()}
    reconcile(day,trades,positions,shifts,ref,role)
    return dict(day=day,coverage=dict(counts),journal_records=seq,qualified_source_obs=len(events),trades=trades,positions=positions,audit=audit,shifts=shifts,
                prior_fcw_ef_identity_verified=True,be30_baseline="NEW_MATCHED_RECONSTRUCTION_NOT_PRIOR_FCW_LEDGER")

def metrics(vals):
    pnl=peak=dd=0
    for x in vals:pnl+=x;peak=max(pnl,peak);dd=max(dd,peak-pnl)
    gross=sum(x for x in vals if x>0);loss=-sum(x for x in vals if x<0)
    return dict(priced=len(vals),net=round(pnl,2),max_closed_drawdown=round(dd,2),wins=sum(x>0 for x in vals),losses=sum(x<0 for x in vals),
                flat=sum(x==0 for x in vals),profit_factor=round(gross/loss,4) if loss else None)

def aggregate(days,m,v):
    k=label(m);b=label(BASE)
    trades=[t for d in days for t in d["trades"][k][v]]
    vals=[t["itm_pnl"] for t in trades if valid(t.get("itm_pnl"))]
    cost={str(c):metrics([x-c*LOT for x in vals]) for c in COST_POINTS}
    retention=Counter()
    for d in days:retention.update(recent.retention(d["trades"][b][v],d["trades"][k][v],d["positions"][k][v]))
    daily=[sum(t["itm_pnl"] for t in d["trades"][k][v] if valid(t.get("itm_pnl"))) for d in days]
    return dict(sessions=len(days),closed=len(trades),unpriced=len(trades)-len(vals),open_sessions=sum(bool(d["positions"][k][v]) for d in days),
                **metrics(vals),gross_profit=round(sum(x for x in vals if x>0),2),gross_loss=round(-sum(x for x in vals if x<0),2),
                positive_sessions=sum(x>0 for x in daily),negative_sessions=sum(x<0 for x in daily),exit_reasons=dict(Counter(t["exit_reason"] for t in trades)),
                basket_shifts=sum(d["shifts"][m[0]] for d in days),cost_sensitivity=cost,retention_vs_locked_ladder=dict(retention))

def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument("--repo",required=True,type=Path)
    p.add_argument("--fcw-report",required=True,type=Path);p.add_argument("--role-report",required=True,type=Path);p.add_argument("--report",required=True,type=Path)
    a=p.parse_args();repo=a.repo.resolve();out=a.report.resolve();fcw=a.fcw_report.resolve();role=a.role_report.resolve()
    need(not out.exists() and out!=repo and repo not in out.parents,"NEW_REPORT_OUTSIDE_REPO_REQUIRED")
    need(all(out!=r and r not in out.parents for r in (fcw,role)),"REPORT_MUST_NOT_OVERWRITE_REFERENCE")
    dates=check_reports(fcw,role);svc,sh,q=check_runtime(repo)
    print("COMB01_EXACT_50_SESSIONS_AND_RUNTIME_PINS_PASS",len(dates),flush=True)
    out.mkdir(parents=True,mode=0o700);runs=[]
    summary_hashes={str(r.name):sha(r/"summary.json") for r in (fcw,role)}
    for day in dates:
        f=fcw/(day+".json");r=role/(day+".json")
        run=day_run(repo,day,svc,sh,q,load_json(f),load_json(r))
        run["reference_sha256"]={"fcw":sha(f),"role":sha(r)}
        (out/(day+".json")).write_text(json.dumps(run,separators=(",",":"),allow_nan=False))
        print("COMB01_SESSION",day,json.dumps(dict(coverage=run["coverage"],shifts=run["shifts"],prior_fcw_identity=True)),flush=True)
        run.pop("audit");runs.append(run)
    cohorts={"ALL":runs,"DEVELOPMENT":runs[:34],"LATER_RETROSPECTIVE":runs[34:-1],"DISCOVERY":runs[-1:],"RECENT_FIVE":runs[-5:]}
    results={name:{label(m):{v:aggregate(ds,m,v) for v in VARIANTS} for m in MODELS} for name,ds in cohorts.items()}
    for group in results.values():
        for m in MODELS:
            for v in VARIANTS:
                model=group[label(m)][v];baseline=group[label(BASE)][v]
                factors={
                    "locked_basket_same_pcr_wall":("FCW_L",m[1],m[2]),
                    "ladder_pcr_same_basket_wall":(m[0],"LADDER",m[2]),
                    "no_wall_same_basket_pcr":(m[0],m[1],"NONE"),
                    "locked_ladder_no_wall":BASE,
                }
                model["contrasts"]={name:dict(net_delta=round(model["net"]-group[label(other)][v]["net"],2),
                    cost2_net_delta=round(model["cost_sensitivity"]["2"]["net"]-group[label(other)][v]["cost_sensitivity"]["2"]["net"],2),
                    closed_delta=model["closed"]-group[label(other)][v]["closed"]) for name,other in factors.items()}
    for b,vs in REFERENCE_TOTALS.items():
        for v,z in vs.items():
            x=results["ALL"][label((b,"LADDER","NONE"))][v]
            need(tuple(x[k] for k in ("closed","net","max_closed_drawdown","basket_shifts"))==z,"RECONSTRUCTED_AGGREGATE_MISMATCH:"+b+":"+v)
    summary=dict(model=MODEL,observation_only=True,broker_execution_enabled=False,dates=dates,reference_summary_sha256=summary_hashes,prior_fcw_ef_identity_verified=True,
        configs=CONFIGS,pcr_modes=PCR_MODES,wall_modes=WALL_MODES,variants=VARIANTS,lot_size=LOT,units="MODELED_INR",cost_sensitivity_points=COST_POINTS,
        notes=["Original FCW labels are basket movement controls; ladder PCR unchanged in those original runs.",
            "THREE_STRIKE is a new PCR-ratio hypothesis using current selected OI totals; original thresholds and native exits unchanged.",
            "FIXED_HOLD_10L_9M accepts only same-strike same-expiry same-contract lifecycle bounce/rejection or established flipped-wall hold at the exact selected reference, current OI >=10L and verified full OHLC. Not a new breakout strategy.",
            "All 50 sessions retrospective, not an untouched holdout. BE30 is newly matched using unmodified runtime; E/F exact prior identities verified.",
            "Sampled exits, earliest causal pair within 60s, not actual worker timing/fills. Costs are illustrative per priced completed trade; unpriced and open excluded from net, reported separately. No tick continuity claim or portfolio summation."],results=results)
    (out/"summary.json").write_text(json.dumps(summary,indent=2,allow_nan=False))
    for k,vs in results["ALL"].items():
        for v,x in vs.items():
            print("COMB01_ALL",k,v,json.dumps({a:x[a] for a in ("closed","unpriced","open_sessions","wins","losses","net","max_closed_drawdown","basket_shifts","cost_sensitivity","retention_vs_locked_ladder","contrasts")},separators=(",",":")),flush=True)
    print("COMB01_BASELINE_IDENTITY_PASS",len(runs),flush=True)
    print("READ_ONLY_COMB01_COMPLETE",out,flush=True)
if __name__=="__main__":main()
