"""Independent CEC entry/exit research on the frozen prebreak report.
Read-only database, sampled spot triggers and matched option LTP; no execution.
"""
import argparse
from collections import Counter, defaultdict
from contextlib import closing
from datetime import date, datetime, time, timedelta
import hashlib
import json
import math
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parent))
import research_nifty_oi_prebreak_formation_v1 as formation
import research_nifty_oi_wall_fingerprints_v1 as f
import research_nifty_oi_fec_cec_independent_v1 as common
from qualify_nifty_oi_confirmation_timing_v1 import read_observations

MODEL="NIFTY_OI_CEC_EXITS_V1"
PINS=dict(formation.PINS, **{"research_nifty_oi_prebreak_formation_v1.py":"160d8b1804e8af3ccc9a318fc95644804bf6bc3ad03d4b259fbddcac14a3f9dd"})
SIGNALS={"CEC_ORIGINAL":"ORIGINAL_FINGERPRINT_STRICT_PREWALL",
         "CEC_PERSISTENT":"FIXED_EROSION_PLUS_CANDLE_BREAK"}
# initial stop, fixed target, trail arm, trail gap, breakeven arm
POLICIES={
    "A_SL20_T40":(20,40,None,None,None),
    "B_SL25_T50":(25,50,None,None,None),
    "C_SL30_T60":(30,60,None,None,None),
    "D_SL25_TRAIL30_20":(25,None,30,20,None),
    "E_SL30_TRAIL40_20":(30,None,40,20,None),
    "F_SL30_BE30_TRAIL40_20":(30,None,40,20,30),
}
MODELS=tuple(s+"|"+p for s in SIGNALS for p in POLICIES)
COHORTS=("ALL",)+formation.COHORTS
MAX_GAP=45

def choose(rows,day,svc):
    """Recompute variants from recorded causal fields only. Quiet episodes match formation."""
    rs=[];seen=set()
    for r in rows:
        if r["side"]!="CE":continue
        t=svc.stamp(r["time"]);at=svc.stamp(r["recorded_at"]);recv=svc.stamp(r["quote_received_at"])
        if (t.astimezone(svc.IST).date().isoformat()!=day or
            not svc.row_e_entry_window(t) or not t<=recv<=at<=t+timedelta(seconds=60)):
            raise ValueError("REPORT_CAUSAL_BOUNDARY_INVALID")
        if (not r["prewall"] or not 0<r["wall"]-r["spot"]<=150 or
            not r["body"]["close"]<r["wall"] or not r["previous_body"]["close"]<r["wall"]):
            raise ValueError("REPORT_PREWALL_INVALID")
        if r["observation_id"] in seen:raise ValueError("DUPLICATE_CE_OBSERVATION")
        seen.add(r["observation_id"])
        names=formation.variants(r)
        if names!=r["variants"]:raise ValueError("REPORT_VARIANTS_MISMATCH")
        rs.append(r)
    return {name:formation.episodes(rs,variant,svc) for name,variant in SIGNALS.items()}

def exit_reason(policy,pts,peak,at):
    stop,target,arm,gap,be=POLICIES[policy]
    # Tightest armed protective threshold takes priority when a sample gaps
    # through multiple thresholds. All exits use the observed spot, not threshold.
    if arm is not None and peak>=arm and pts<=max(-stop,peak-gap,0 if be is not None and peak>=be else -stop):
        return "TRAIL"
    if be is not None and peak>=be and pts<=0:return "BE30"
    if pts<=-stop:return "STOP_LOSS"
    if target is not None and pts>=target:return "TARGET"
    if at.time()>=time(15,15):return "EOD_1515"
    return None

def new_position(r,o,spot,snapshot,svc,q,model):
    if (o["id"]!=r["observation_id"] or o["expiry"]!=r["expiry"] or
        snapshot.get("expiry")!=r["expiry"] or svc.stamp(r["recorded_at"])!=o["recorded"] or
        svc.stamp(r["quote_received_at"])!=o["received"] or
        svc.stamp(snapshot["received_at"])!=o["received"] or not f.num(spot) or
        spot<=0 or abs(spot-r["spot"])>1e-6 or spot>=r["wall"]):return None
    strike=svc.candidate({"spot":spot,"ladder":[]},True,"ITM")["strike"]
    leg=q.leg(snapshot,strike,"CE")
    # Spot model independent of option quote completeness. Missing option
    # prices remain unpriced, never zero or inferred from underlying.
    return dict(model=model,session=r["time"][:10],side="CE",entry_time=o["recorded"].astimezone(svc.IST).isoformat(),
                signal_time=r["time"],entry_observation_id=o["id"],strike=strike,key=leg[0] if leg else None,
                expiry=o["expiry"],entry_spot=spot,entry_ltp=leg[1] if leg else None,wall=r["wall"],
                last_at=o["recorded"].isoformat(),last_quote_at=o["received"].isoformat(),
                mfe=0.0,mae=0.0,intratrade_dd=0.0)

def update(p,o,spot,snapshot,svc,q):
    prev=svc.stamp(p["last_at"]);prev_quote=svc.stamp(p["last_quote_at"])
    if (o["expiry"]!=p["expiry"] or not 0<(o["recorded"]-prev).total_seconds()<=MAX_GAP or
        not 0<(o["received"]-prev_quote).total_seconds()<=MAX_GAP):
        return "UNRESOLVED",dict(p,unresolved_reason="GAP_OR_EXPIRY_CHANGE",first_bad_observation=o["id"])
    if not f.num(spot) or spot<=0:return "UNRESOLVED",dict(p,unresolved_reason="INVALID_SPOT")
    if snapshot.get("expiry")!=p["expiry"] or svc.stamp(snapshot["received_at"])!=o["received"]:
        return "UNRESOLVED",dict(p,unresolved_reason="SNAPSHOT_IDENTITY_MISMATCH")
    pts=spot-p["entry_spot"]
    p["last_at"]=o["recorded"].isoformat();p["last_quote_at"]=o["received"].isoformat()
    p["mfe"]=max(p["mfe"],pts);p["mae"]=max(p["mae"],-pts)
    p["intratrade_dd"]=max(p["intratrade_dd"],p["mfe"]-pts)
    at=o["recorded"].astimezone(svc.IST)
    why=exit_reason(p["model"].split("|")[1],pts,p["mfe"],at)
    if why is None:return "ACTIVE",None
    leg=q.leg(snapshot,p["strike"],"CE")
    price=leg[1] if leg and leg[0]==p["key"] and p["entry_ltp"] is not None else None
    return "CLOSED",dict(p,exit_time=at.isoformat(),exit_observation_id=o["id"],exit_spot=spot,exit_ltp=price,
                         exit_reason=why,spot_points=round(pts,4),
                         option_points=round(price-p["entry_ltp"],4) if price is not None else None)

def stats(trades,unresolved):
    def calc(values):
        gains=sum(x for x in values if x>0);losses=-sum(x for x in values if x<0)
        equity=peak=dd=0
        for v in values:
            equity+=v;peak=max(peak,equity);dd=max(dd,peak-equity)
        n=len(values)
        return dict(n=n,wins=sum(x>0 for x in values),losses=sum(x<0 for x in values),
                    breakeven=sum(x==0 for x in values),net=round(equity,4) if n else None,
                    win_pct=round(100*sum(x>0 for x in values)/n,2) if n else None,
                    pf=round(gains/losses,4) if losses else None,
                    max_closed_dd=round(dd,4) if n else None)
    ordered=sorted(trades,key=lambda t:datetime.fromisoformat(t["exit_time"]))
    return dict(closed=len(ordered),unresolved=len(unresolved),
                option_unpriced=sum(t["option_points"] is None for t in ordered),
                sessions=len({t["session"] for t in ordered}),
                spot=calc([t["spot_points"] for t in ordered]),
                option=calc([t["option_points"] for t in ordered if t["option_points"] is not None]),
                max_sampled_intratrade_dd=round(max(t["intratrade_dd"] for t in ordered),4) if ordered else None,
                exit_reasons=dict(Counter(t["exit_reason"] for t in ordered)),
                unresolved_reasons=dict(Counter(t["unresolved_reason"] for t in unresolved)))

def day_run(dbpath,day,rows,svc,q):
    selected=choose(rows,day,svc)
    pending=defaultdict(list);counts=Counter();audit=[]
    for name,rs in selected.items():
        counts[name+":EPISODES"]=len(rs)
        for r in rs:pending[r["observation_id"]].append((name,r))
    positions={};blocked=set();closed=defaultdict(list);unresolved=defaultdict(list)
    per_model=defaultdict(Counter)
    if pending:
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
                snap=json.loads(raw[0]) if raw else {}
                try:spot,_=svc.unpack(snap)
                except (ValueError,KeyError,TypeError):spot=None
                exited=set()
                for model,p in list(positions.items()):
                    status,result=update(p,o,spot,snap,svc,q)
                    if status=="ACTIVE":continue
                    del positions[model];exited.add(model)
                    if status=="CLOSED":closed[model].append(result)
                    else:unresolved[model].append(result);blocked.add(model)
                for name,r in candidates:
                    for policy in POLICIES:
                        model=name+"|"+policy
                        c=per_model[model];c["candidate"]+=1
                        if model in positions or model in blocked or model in exited:
                            c["suppressed_active_blocked_or_same_sample"]+=1;continue
                        p=new_position(r,o,spot,snap,svc,q,model) if spot is not None else None
                        if p is None:c["entry_identity_unavailable"]+=1;continue
                        positions[model]=p;c["entered"]+=1
                        if p["entry_ltp"] is None:c["option_entry_unpriced"]+=1
                        audit.append(dict(model=model,signal_time=p["signal_time"],time=p["entry_time"],observation_id=o["id"],entry_spot=spot,strike=p["strike"]))
    for model,p in positions.items():
        unresolved[model].append(dict(p,unresolved_reason="SESSION_ENDED_WITHOUT_QUALIFIED_EXIT"))
    for candidates in pending.values():
        for name,_ in candidates:
            for policy in POLICIES:
                per_model[name+"|"+policy]["candidate"]+=1
                per_model[name+"|"+policy]["missing_observation"]+=1
    return dict(closed=dict(closed),unresolved=dict(unresolved),counts=dict(counts),audit=audit,
                per_model={k:dict(v) for k,v in per_model.items()})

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
    raw=(source/"summary.json").read_bytes();meta=json.loads(raw)
    if (meta.get("model")!=formation.MODEL or meta.get("observation_only") is not True or
        meta.get("broker_execution_enabled") is not False or meta.get("trade_simulation") is not False):
        raise ValueError("SOURCE_REPORT_MISMATCH")
    dates=meta["accepted_dates"]
    if not dates or len(dates)!=len(set(dates)) or any(date.fromisoformat(d).isoformat()!=d for d in dates):raise ValueError("INVALID_DATES")
    target.mkdir(parents=True,exist_ok=False)
    closed=defaultdict(list);unresolved=defaultdict(list);counts=Counter();per_model=defaultdict(Counter)
    source_hashes={}
    for day in sorted(dates):
        raw_day=(source/(day+".json")).read_bytes();source_hashes[day]=hashlib.sha256(raw_day).hexdigest()
        data=json.loads(raw_day)
        if data["day"]!=day or not data["counts"].get("verified_entry_boundaries"):raise ValueError("SOURCE_DAY_MISMATCH")
        result=day_run(repo/"data/lab.db",day,data["rows"],svc,q)
        (target/(day+".json")).write_text(json.dumps(result,allow_nan=False))
        for k,v in result["closed"].items():closed[k].extend(v)
        for k,v in result["unresolved"].items():unresolved[k].extend(v)
        for k,v in result["per_model"].items():per_model[k].update(v)
        counts.update(result["counts"]);print("CEC_EXIT_DAY",day,json.dumps(result["counts"],separators=(",",":")),flush=True)
    results={}
    for model in MODELS:
        results[model]={c:stats([t for t in closed[model] if c=="ALL" or f.cohort(t["session"])==c],
                                [t for t in unresolved[model] if c=="ALL" or f.cohort(t["session"])==c]) for c in COHORTS}
        print("CEC_EXIT_RESULT",model,json.dumps(results[model],separators=(",",":")),flush=True)
        for t in sorted(closed[model],key=lambda t:t["entry_time"]):
            print("CEC_EXIT_TRADE",model,json.dumps({k:t[k] for k in ("session","signal_time","entry_time","entry_spot","wall","exit_time","exit_spot","spot_points","option_points","exit_reason","mfe","mae")},separators=(",",":")),flush=True)
    report=dict(model=MODEL,observation_only=True,broker_execution_enabled=False,recorded_live=False,
                source=str(source),source_summary_sha256=hashlib.sha256(raw).hexdigest(),source_day_sha256=source_hashes,
                sessions=dates,signals=SIGNALS,policies=POLICIES,counts=dict(counts),per_model={k:dict(v) for k,v in per_model.items()},results=results,
                notes=["Frozen formation report; recompute causal variants and select first qualifying 15-minute-quiet episodes without reading outcomes.",
                       "Single position per signal/exit model; no same-sample reentry; each cohort retrospective, not unseen.",
                       "Initial stop/target/trail thresholds tested at first qualified recorded spot sample; no synthetic threshold fills or intratick path claims.",
                       "Spot trigger at 15:15 IST or first qualified sample after it. Gap/expiry failure leaves unresolved, excluded from returns and blocks model for session.",
                       "Matched 1-step ITM CE snapshot LTP only, same expiry and contract key; missing LTP leaves option unpriced, not zero. Individual option tick freshness not verified.",
                       "No fees/slippage; max closed trade drawdown and maximum sampled peak-to-trough intratrade drawdown are distinct. No trading recommendation."])
    (target/"summary.json").write_text(json.dumps(report,indent=2,allow_nan=False))
    print("READ_ONLY_CEC_EXIT_BACKTEST_COMPLETE",target,flush=True)

if __name__=="__main__":main()
