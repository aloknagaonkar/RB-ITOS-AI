"""FBR / CRR independent sampled research using previously verified wall-contact reports.
No broker calls, service changes, synthetic fills or retrospective entry selection.
"""
import argparse
from collections import Counter, defaultdict
from contextlib import closing
from datetime import date, datetime, time, timedelta
import hashlib
import json
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parent))
import research_nifty_oi_wall_fingerprints_v1 as f
import research_nifty_oi_wall_formation_v1 as formation
import research_nifty_oi_fec_cec_independent_v1 as common
from qualify_nifty_oi_confirmation_timing_v1 import read_observations

MODEL="NIFTY_OI_REVERSAL_EXITS_V1"
PINS={"research_nifty_oi_wall_fingerprints_v1.py":"ca43c7f76ae3973359a10fb15e381e7cb9063a4f878ac6e292b34bf1ae486975",
      "research_nifty_oi_wall_formation_v1.py":"f9cccfc46aab2a5473464f17967375f5c80de9dd6e7c75457a15acc5b086a8eb"}
SIGNALS={"FBR_FB1":"FB_PHASE2_FROZEN","FBR_FB3":"FB_PHASE2_PLUS_flow_aligned_2of3",
         "FBR_FB5":"FB_PHASE2_PLUS_RISE_AND_FLOW","CRR_A":"CR_PHASE2_A","CRR_B":"CR_PHASE2_B"}
POLICIES=("SL20_T20","SL20_T30","SL20_T40","BE30_T40","TRAIL20_20","TRAIL40_20")
MODELS=tuple(s+"|"+p for s in SIGNALS for p in POLICIES)
MAX_GAP=45
COHORTS=formation.COHORTS

def signal_names(r):
    if f.setup(r)!="HOLD" or not r.get("episode_first"):return []
    names=formation.variants(r,formation.sequence(r))
    return [k for k,v in SIGNALS.items() if v in names]

def exit_reason(policy,points,peak,at):
    if points<=-20:return "STOP_LOSS"
    if policy.startswith("SL"):
        if points>=int(policy.split("_T")[1]):return "TARGET"
    elif policy=="BE30_T40":
        if points>=40:return "TARGET"
        if peak>=30 and points<=0:return "BE30"
    else:
        arm,gap=map(int,policy.removeprefix("TRAIL").split("_"))
        if peak>=arm and points<=peak-gap:return "TRAIL"
    return "EOD_1515" if at.time()>=time(15,15) else None

def option_price(snapshot,q,strike,side,key):
    leg=q.leg(snapshot,strike,side)
    return leg[1] if leg and leg[0]==key else None

def new_position(r,o,spot,snapshot,svc,q,model):
    side="CE" if r["kind"]=="FARSH" else "PE"
    if (side not in ("CE","PE") or r["side"]!=side or snapshot.get("expiry")!=r["expiry"]
        or o["expiry"]!=r["expiry"] or svc.stamp(r["recorded_at"])!=o["recorded"]
        or svc.stamp(r["quote_received_at"])!=o["received"] or r["observation_id"]!=o["id"]
        or abs(spot-r["spot"])>1e-6):return None
    strike=svc.candidate({"spot":spot,"ladder":[]},side=="CE","ITM")["strike"]
    leg=q.leg(snapshot,strike,side)
    if not leg:return None
    return dict(model=model,session=r["time"][:10],side=side,entry_time=o["recorded"].astimezone(svc.IST).isoformat(),
                signal_time=r["time"],entry_observation_id=o["id"],strike=strike,key=leg[0],expiry=o["expiry"],
                entry_spot=spot,entry_ltp=leg[1],wall=r["wall_strike"],last_at=o["recorded"].isoformat(),
                last_quote_at=o["received"].isoformat(),mfe=0.0,mae=0.0)

def update(p,o,spot,snapshot,svc,q):
    """First sampled exit; fail closed on missing spot continuity or expiry switch."""
    prev=svc.stamp(p["last_at"]);prev_quote=svc.stamp(p["last_quote_at"])
    if (o["expiry"]!=p["expiry"] or not 0<(o["recorded"]-prev).total_seconds()<=MAX_GAP
        or not 0<(o["received"]-prev_quote).total_seconds()<=MAX_GAP):
        return "UNRESOLVED",dict(p,unresolved_reason="GAP_OR_EXPIRY_CHANGE",first_bad_observation=o["id"])
    if not f.num(spot) or spot<=0:return "UNRESOLVED",dict(p,unresolved_reason="INVALID_SPOT")
    pts=(spot-p["entry_spot"])*(1 if p["side"]=="CE" else -1)
    p["last_at"]=o["recorded"].isoformat();p["last_quote_at"]=o["received"].isoformat()
    p["mfe"]=max(p["mfe"],pts);p["mae"]=max(p["mae"],-pts)
    at=o["recorded"].astimezone(svc.IST)
    reason=exit_reason(p["model"].split("|")[1],pts,p["mfe"],at)
    if reason is None:return "ACTIVE",None
    price=option_price(snapshot,q,p["strike"],p["side"],p["key"])
    return "CLOSED",dict(p,exit_time=at.isoformat(),exit_observation_id=o["id"],exit_spot=spot,exit_ltp=price,
                         exit_reason=reason,spot_points=round(pts,4),
                         option_points=round(price-p["entry_ltp"],4) if price is not None else None)

def stats(trades,unresolved):
    pts=[x["spot_points"] for x in trades];opts=[x["option_points"] for x in trades if x["option_points"] is not None]
    def calc(values):
        gains=sum(x for x in values if x>0); losses=-sum(x for x in values if x<0)
        equity=peak=drawdown=0
        for x in values:
            equity+=x;peak=max(peak,equity);drawdown=max(drawdown,peak-equity)
        return dict(n=len(values),wins=sum(x>0 for x in values),losses=sum(x<0 for x in values),
                    breakeven=sum(x==0 for x in values),net=round(sum(values),4) if values else None,
                    win_pct=round(100*sum(x>0 for x in values)/len(values),2) if values else None,
                    pf=round(gains/losses,4) if losses else None,max_closed_dd=round(drawdown,4) if values else None)
    return dict(closed=len(pts),unresolved=len(unresolved),option_unpriced=len(pts)-len(opts),
                spot=calc(pts),option=calc(opts),exit_reasons=dict(Counter(x["exit_reason"] for x in trades)))

def day_run(dbpath,day,rs,svc,q):
    pending=defaultdict(list);counts=Counter();audit=[]
    for r in rs:
        names=signal_names(r)
        if not names:continue
        if not svc.row_e_entry_window(svc.stamp(r["time"])):
            counts["OUTSIDE_ENTRY_WINDOW"]+=1;continue
        pending[r["observation_id"]].append((r,names))
    positions={};blocked=set();closed=defaultdict(list);unresolved=defaultdict(list)
    if not pending:return dict(closed={},unresolved={},counts=dict(counts),audit=[])
    meta=read_observations(dbpath,day,svc.stamp)
    start=datetime.combine(date.fromisoformat(day),time(9,15),svc.IST)
    end=start+timedelta(hours=6,minutes=15)
    events=[o for o in common.source_rows(meta,day,svc) if start<=o["received"]<=o["recorded"]<=end+timedelta(seconds=30)]
    with closing(common.connect(dbpath)) as db:
        db.execute("BEGIN")
        for o in events:
            candidates=pending.pop(o["id"],[])
            if not candidates and not positions:
                if not pending:break
                continue
            raw=db.execute("SELECT snapshot FROM observations WHERE session_date=? AND id=?",(day,o["id"])).fetchone()
            snapshot=json.loads(raw[0]) if raw else {}
            try:spot,_=svc.unpack(snapshot)
            except (ValueError,KeyError,TypeError):spot=None
            exited=set()
            for model,p in list(positions.items()):
                status,result=update(p,o,spot,snapshot,svc,q)
                if status=="ACTIVE":continue
                del positions[model];exited.add(model)
                if status=="CLOSED":closed[model].append(result)
                else:unresolved[model].append(result);blocked.add(model)
            for r,names in candidates:
                for signal in names:
                    for policy in POLICIES:
                        model=signal+"|"+policy
                        if model in positions or model in blocked or model in exited:
                            counts["ACTIVE_BLOCKED_OR_SAME_SAMPLE"]+=1;continue
                        if spot is None:
                            counts["ENTRY_SPOT_UNAVAILABLE"]+=1;continue
                        p=new_position(r,o,spot,snapshot,svc,q,model)
                        if p is None:
                            counts["ENTRY_IDENTITY_OR_PREMIUM_UNAVAILABLE"]+=1;continue
                        positions[model]=p;counts["ENTRY_MODELED"]+=1
                        audit.append(dict(model=model,time=p["entry_time"],observation_id=o["id"],strike=p["strike"],entry_spot=spot))
    for model,p in positions.items():
        unresolved[model].append(dict(p,unresolved_reason="SESSION_ENDED_WITHOUT_QUALIFIED_EXIT"))
    counts["CANDIDATE_OBSERVATIONS_NOT_FOUND"]=len(pending)
    return dict(closed=dict(closed),unresolved=dict(unresolved),counts=dict(counts),audit=audit)

def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument("--repo",required=True,type=Path)
    p.add_argument("--source",required=True,type=Path);p.add_argument("--report",required=True,type=Path)
    a=p.parse_args();repo=a.repo.resolve();source=a.source.resolve();target=a.report.resolve()
    if target==repo or repo in target.parents or target==source or source in target.parents:raise ValueError("OUTPUT_MUST_BE_SEPARATE")
    for filename,h in PINS.items():
        if hashlib.sha256(Path(__file__).with_name(filename).read_bytes()).hexdigest()!=h:raise ValueError("SOURCE_PIN_MISMATCH:"+filename)
    sys.path.insert(0,str(repo/"backend"))
    from market_lab import nifty_three_strike_oi_service_v1 as svc
    from market_lab import nifty_oi_row_f_shadow_v1 as sh
    from market_lab import nifty_oi_quadrant_v1 as q
    for mod in (svc,sh,q):
        if hashlib.sha256(Path(mod.__file__).read_bytes()).hexdigest()!=common.PINS[Path(mod.__file__).name]:raise ValueError("LIVE_SOURCE_PIN_MISMATCH")
    meta,rs=f.read(source);by=defaultdict(list)
    for r in rs:by[r["time"][:10]].append(r)
    target.mkdir(parents=True,exist_ok=False)
    closed=defaultdict(list);unresolved=defaultdict(list);counts=Counter()
    for day in sorted(meta["accepted_dates"]):
        data=day_run(repo/"data/lab.db",day,by[day],svc,q)
        (target/(day+".json")).write_text(json.dumps(data,allow_nan=False))
        for k,v in data["closed"].items():closed[k].extend(v)
        for k,v in data["unresolved"].items():unresolved[k].extend(v)
        counts.update(data["counts"]);print("REVERSAL_DAY",day,json.dumps(data["counts"],separators=(",",":")),flush=True)
    results={}
    for model in MODELS:
        results[model]={c:stats([t for t in closed[model] if f.cohort(t["session"])==c],
                                [t for t in unresolved[model] if f.cohort(t["session"])==c]) for c in COHORTS}
        print("REVERSAL_RESULT",model,json.dumps(results[model],separators=(",",":")),flush=True)
    report=dict(model=MODEL,observation_only=True,broker_execution_enabled=False,recorded_live=False,
                source=str(source),sessions=meta["accepted_dates"],aggregate_counts=dict(counts),results=results,
                notes=["Entry at original causal report quote only; first-contact episodes; 09:30–14:00 IST; no same-sample re-entry.",
                       "Long 1-step ITM option snapshot LTP; exact contract key; modeled NIFTY spot trigger; individual option-tick freshness not verified; not executable broker prices.",
                       "Unresolved positions excluded from realized returns and block the model for the remaining session.",
                       "BE30 has 20-point initial stop and 40-point target. Trailing variants use 20-point initial stop with no fixed target.",
                       "All reports previously inspected; retrospective, not true out-of-sample. No costs or slippage."])
    (target/"summary.json").write_text(json.dumps(report,indent=2,allow_nan=False))
    print("READ_ONLY_REVERSAL_BACKTEST_COMPLETE",target)

if __name__=="__main__":main()
