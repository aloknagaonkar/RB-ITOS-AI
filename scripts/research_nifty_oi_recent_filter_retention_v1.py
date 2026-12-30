"""Replay recorded Row E/F decisions, compare retained winners. No live state writes."""
import argparse
from collections import Counter
from contextlib import closing
from datetime import date,datetime,timedelta,time
import json,math
from pathlib import Path
import sqlite3,sys
from qualify_nifty_oi_confirmation_timing_v1 import journal_samples

FILTERS=("A_RETEST","B_QUADRANT","C_OPPOSING","D_COMBINED","E_LAG5","E_LAG10","E_LAG15")
MODELS=("BASE_E","BASE_F")+FILTERS+tuple("F_"+x for x in FILTERS if x not in ("B_QUADRANT","D_COMBINED"))
def finite(x):return type(x) in (int,float) and math.isfinite(x)
def gates(side,wall,strike,entry,body,ohlc,ev):
    bull=side=="CE"
    traded=ev.get("traded") or {};opp=ev.get("opposing_wall") or {}
    tq=traded.get("quadrant") if traded.get("strike")==strike and traded.get("side")==side else None
    oq=opp.get("quadrant") if opp.get("strike")==wall and opp.get("side")==("PE" if bull else "CE") else None
    retest=None if ohlc is None else (
        body["open"]>=wall and abs(ohlc["low"]-wall)<=5 and body["close"]>wall if bull else
        body["open"]<=wall and abs(ohlc["high"]-wall)<=5 and body["close"]<wall)
    b=tq in ("LONG_BUILDUP","SHORT_COVERING")
    c=oq in ("SHORT_BUILDUP","LONG_UNWINDING","SHORT_COVERING","FLAT")
    f=tq in ("SHORT_COVERING","LONG_UNWINDING")
    lag=max(0,(1 if bull else -1)*(body["close"]-entry))
    out=dict(BASE_E=True,BASE_F=f,A_RETEST=retest is True,B_QUADRANT=b,C_OPPOSING=c,
        D_COMBINED=retest is True and b and c,E_LAG5=lag<=5,E_LAG10=lag<=10,E_LAG15=lag<=15)
    out.update({"F_"+k:f and out[k] for k in FILTERS if k not in ("B_QUADRANT","D_COMBINED")})
    return out,dict(retest=retest,traded=tq,opposing=oq,lag=round(lag,4))
def exact_body(body,cut,received,samples,sh,q):
    try:
        at=q.stamp(body["acquired_at"])
        if at>received:return None
        periods={cut-timedelta(minutes=i) for i in (3,2,1)}
        e=sh.Evidence(Path("."));e.caught_up=True
        for sample in reversed(samples.get(at,[])):
            e.recent=[sample]
            b=e.body(cut,received)
            if not b or any(b[k]!=body[k] for k in ("open","close","candle_start","candle_end")):continue
            bars=[r for r in sample[2] if q.stamp(r["timestamp"]) in periods]
            return dict(low=min(r["low"] for r in bars),high=max(r["high"] for r in bars))
    except (KeyError,ValueError,TypeError):pass
    return None
def identity(t):
    return (t["observation_id"],t["side"],t["strike"],t["expiry"],t["entry_at"],t["entry_spot"],t["entry_ltp"],t["stop"],t["target"])
def closed_identity(t):
    return identity(t)+(t.get("exit_at"),t.get("exit_spot"),t.get("exit_ltp"),t.get("exit_reason"),t.get("itm_pnl"))
def retention(base,alternative,open_pos):
    by={identity(t):t for t in alternative}
    open_id=identity(open_pos) if open_pos else None
    base_ids={identity(t) for t in base}
    wins=[t for t in base if finite(t.get("itm_pnl")) and t["itm_pnl"]>0]
    losses=[t for t in base if finite(t.get("itm_pnl")) and t["itm_pnl"]<0]
    def same(t):
        a=by.get(identity(t))
        return a is not None and closed_identity(a)==closed_identity(t)
    retained=[t for t in wins if same(t)]
    omitted=[t for t in wins if identity(t) not in by and identity(t)!=open_id]
    avoided=[t for t in losses if identity(t) not in by and identity(t)!=open_id]
    extra=[t for t in alternative if identity(t) not in base_ids]
    return dict(original_wins=len(wins),wins_unchanged=len(retained),
        original_profit=round(sum(t["itm_pnl"] for t in wins),2),
        original_profit_unchanged=round(sum(t["itm_pnl"] for t in retained),2),
        wins_not_reentered=len(omitted),original_profit_not_reentered=round(sum(t["itm_pnl"] for t in omitted),2),
        losses_not_reentered=len(avoided),original_loss_not_reentered=round(-sum(t["itm_pnl"] for t in avoided),2),
        original_wins_changed_or_open=len(wins)-len(retained)-len(omitted),
        new_closed_trades=len(extra),new_unpriced=sum(not finite(t.get("itm_pnl")) for t in extra),
        new_priced_net=round(sum(t["itm_pnl"] for t in extra if finite(t.get("itm_pnl"))),2))
def summarize(ts,p):
    vals=[t["itm_pnl"] for t in ts if finite(t.get("itm_pnl"))]
    return dict(closed=len(ts),wins=sum(x>0 for x in vals),losses=sum(x<0 for x in vals),flat=sum(x==0 for x in vals),
        gross_profit=round(sum(x for x in vals if x>0),2),gross_loss=round(-sum(x for x in vals if x<0),2),
        priced_net=round(sum(vals),2),unpriced=len(ts)-len(vals),open=bool(p))
def replay(repo,day,svc,sh,q,a):
    state=sh.read_state(day,root=repo/"data/live-observation/nifty-three-strike-oi")
    if not state or state.get("observation_only") is not True or state.get("broker_execution_enabled") is not False:raise ValueError("STATE_UNAVAILABLE_OR_UNSAFE")
    cursor=state["cursor"];rows=a.read_rows(repo,day)
    if not rows:raise ValueError("HISTORY_UNAVAILABLE")
    slots={q.stamp(r["time"]):r for r in rows}
    if len(slots)!=len(rows):raise ValueError("DUPLICATE_SLOTS")
    seq,samples=journal_samples(repo/"data/live-observation/hilega-directional-market-evidence-v1"/f"{day}.jsonl",svc.stamp,sh.canonical)
    by_at={}
    for s in samples:by_at.setdefault(s[0],[]).append(s)
    decisions={};missing=[];unknown_ohlc=0;missing_quadrants=0
    decision_times=[]
    for d in state["decisions"]:
        decision_times.append(q.stamp(d["time"]).astimezone(svc.IST))
        if "eligibility_reason" not in d:
            missing.append(("decision",d["time"],"MISSING_ELIGIBILITY"));continue
        if d["eligibility_reason"] is not None:continue
        i=d.get("observation_id")
        if type(i) is not int or i>cursor or i in decisions or not d.get("body"):
            missing.append(("decision",d["time"],"INVALID_ELIGIBLE_ID_OR_BODY"));continue
        decisions[i]=d
    sim=sh.new(day);sim["positions"]={m:None for m in MODELS};count=Counter();seen=set()
    first=last=None
    with closing(sqlite3.connect((repo/"data/lab.db").resolve().as_uri()+"?mode=ro",uri=True,timeout=20)) as db:
        db.execute("PRAGMA query_only=ON")
        for i,recorded,raw in db.execute("SELECT id,recorded_at,snapshot FROM observations WHERE session_date=? AND id<=? ORDER BY id",(day,cursor)):
            snap=json.loads(raw);at=svc.stamp(recorded)
            if snap.get("provider")!="upstox" or snap.get("underlying")!=svc.UNDERLYING:continue
            first=first or at;last=at
            sh.consume(sim,i,at,snap)
            d=decisions.get(i)
            if not d:continue
            seen.add(i)
            try:
                cut=q.stamp(d["time"]);received=q.stamp(snap["received_at"]);old=slots[cut]
                if not cut<=received<=at<=cut+timedelta(seconds=60):raise ValueError("QUOTE_OUTSIDE_WINDOW")
                if old["expiry"]!=snap["expiry"]:raise ValueError("EXPIRY_MISMATCH")
                prior=[r for r in rows if q.stamp(r["time"])<cut]
                if any(q.stamp(r["observed_at"])>received for r in prior):raise ValueError("FUTURE_PRIOR_ROW")
                row=old if old["observation_id"]==i else svc.make_row(snap,i,cut,old["base"],prior)
                if q.stamp(row["time"])!=cut or q.stamp(row["observed_at"])!=received or row["observation_id"]!=i:raise ValueError("ROW_IDENTITY_MISMATCH")
                b=d["body"]
                if sh.eligibility_reason(row,b) is not None:raise ValueError("ELIGIBILITY_MISMATCH")
                ri=row["recommendations"]["ITM"];side=ri["side"]
                wall=svc.wall_at(row,"support" if side=="CE" else "resistance")["strike"]
                ev=d.get("quadrants") or {}
                ohlc=exact_body(b,cut,received,by_at,sh,q)
                gs,audit=gates(side,wall,ri["strike"],row["spot"],b,ohlc,ev)
                unknown_ohlc+=ohlc is None
                missing_quadrants+=audit["traded"] is None or audit["opposing"] is None or audit["traded"]=="UNAVAILABLE" or audit["opposing"]=="UNAVAILABLE"
                print("DECISION",json.dumps(dict(day=day,time=d["time"],id=i,side=side,wall=wall,spot=row["spot"],**audit,gates=gs)),flush=True)
                for m,passed in gs.items():
                    if not passed:continue
                    count[m]+=1
                    if sim["positions"][m] is not None:continue
                    sim["positions"][m]=dict(trade_id=f"{day}-{m}-{i}",variant=m,side=side,strike=ri["strike"],expiry=row["expiry"],
                        entry_at=received.isoformat(),entry_spot=row["spot"],entry_ltp=ri["ltp"],stop=ri["stop"],target=ri["target"],observation_id=i,body=b,quadrants=ev)
            except (KeyError,ValueError,TypeError,AttributeError) as e:missing.append((i,type(e).__name__,str(e)))
    missing.extend((i,"UNSEEN_OBSERVATION") for i in sorted(set(decisions)-seen))
    ts={m:[t for t in sim["trades"] if t["variant"]==m] for m in MODELS}
    matches={}
    for v,m in (("E","BASE_E"),("F","BASE_F")):
        actual=[t for t in state["trades"] if t["variant"]==v]
        ap=state["positions"][v];mp=sim["positions"][m]
        matches[m]=[closed_identity(t) for t in actual]==[closed_identity(t) for t in ts[m]] and (
            identity(ap) if ap else None)==(identity(mp) if mp else None)
    # Coverage shows actual observation/decision span, not a claim of continuous data.
    coverage=dict(first_observation=first.isoformat() if first else None,last_observation=last.isoformat() if last else None,
        first_decision=min(decision_times).isoformat() if decision_times else None,last_decision=max(decision_times).isoformat() if decision_times else None,
        decisions=len(state["decisions"]),eligible=len(decisions),reconstruction_missing=missing,ohlc_missing=unknown_ohlc,quadrant_missing=missing_quadrants,journal_records=seq)
    core=bool(decision_times) and all(matches.values()) and not missing
    result={}
    for m in MODELS:
        qualified=core and (unknown_ohlc==0 or "RETEST" not in m and m!="D_COMBINED") and (missing_quadrants==0 or m in ("BASE_E","BASE_F","A_RETEST","E_LAG5","E_LAG10","E_LAG15"))
        result[m]=dict(**summarize(ts[m],sim["positions"][m]),qualified=qualified,eligible_candidates=count[m],
            vs_E=retention(ts["BASE_E"],ts[m],sim["positions"][m]),vs_F=retention(ts["BASE_F"],ts[m],sim["positions"][m]))
        print("RESULT",json.dumps(dict(day=day,model=m,**result[m])),flush=True)
    print("SESSION",json.dumps(dict(day=day,baseline_match=matches,coverage=coverage,qualified_core=core)),flush=True)
    return result
def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument("--repo",type=Path,required=True)
    p.add_argument("--end",required=True);p.add_argument("--days",type=int,default=5)
    opt=p.parse_args();repo=opt.repo.resolve();date.fromisoformat(opt.end)
    if not 1<=opt.days<=55:raise ValueError("days")
    sys.path.insert(0,str(repo/"backend"))
    from market_lab import nifty_three_strike_oi_service_v1 as svc,nifty_oi_row_f_shadow_v1 as sh,nifty_oi_quadrant_v1 as q,nifty_oi_trade_attribution_v1 as a
    root=repo/"data/live-observation/nifty-three-strike-oi"
    dates=[]
    for f in root.glob("row_f_shadow_*.json"):
        d=f.stem.removeprefix("row_f_shadow_")
        try:date.fromisoformat(d)
        except ValueError:continue
        if d<=opt.end:dates.append(d)
    dates=sorted(set(dates))[-opt.days:]
    print("SELECTED_RECORDED_DATES",json.dumps(dates),flush=True)
    results={};failed={}
    for d in dates:
        try:results[d]=replay(repo,d,svc,sh,q,a)
        except (ValueError,KeyError,OSError,sqlite3.Error,TypeError,AttributeError) as e:
            failed[d]=str(e);print("SESSION_FAILED",d,type(e).__name__,str(e),flush=True)
    qualified_days={m:[d for d,r in results.items() if r[m]["qualified"]] for m in MODELS}
    common=[d for d in dates if all(d in qualified_days[m] for m in MODELS)]
    print("COMMON_QUALIFIED_DATES",json.dumps(common),flush=True)
    print("PER_MODEL_QUALIFIED_DATES",json.dumps(qualified_days),flush=True)
    for m in MODELS:
        ds=common
        def totals(k):return round(sum(results[d][m][k] for d in ds),2)
        def compare(v):return {k:round(sum(results[d][m][v][k] for d in ds),2) for k in results[ds[0]][m][v]} if ds else {}
        print("AGGREGATE",json.dumps(dict(model=m,days=len(ds),closed=totals("closed"),wins=totals("wins"),losses=totals("losses"),
            gross_profit=totals("gross_profit"),gross_loss=totals("gross_loss"),priced_net=totals("priced_net"),unpriced=totals("unpriced"),open_positions=sum(results[d][m]["open"] for d in ds),
            vs_E=compare("vs_E"),vs_F=compare("vs_F"))),flush=True)
    print("FAILED_SESSIONS",json.dumps(failed),flush=True)
    print("READ_ONLY_REPLAY_COMPLETE; NO_STATE_WRITES_OR_BROKER_ORDERS",flush=True)
if __name__=="__main__":main()
