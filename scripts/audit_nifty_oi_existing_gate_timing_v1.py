#!/usr/bin/env python3
"""Read-only two-session audit of the existing deployed OI gates, including dot balls.
Replays the same boundary/nearest-expiry/fixed-base selection as native ledger V2.
No new signal rules, simulation, broker calls, or service changes.
"""
import argparse
import hashlib
import importlib.util
import json
import math
import sqlite3
import sys
from collections import Counter
from contextlib import closing
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path

SERVICE="backend/market_lab/nifty_three_strike_oi_service_v1.py"
LEDGER="scripts/generate_nifty_three_strike_backtest_ledger_v2.py"
PINS={SERVICE:"e64989dda0cf658d444e5877dc88076e1d6f9df5",LEDGER:"8162ec8a8236cf8b8b59d82fb7801a5da54ce822"}
DAYS={"2026-12-31":("11:45","13:30"),"2027-01-01":("09:15","10:45")}
GATES=("gate_1_level","gate_2_signal","gate_3_oi_reaction")
BUY=("BUY CALL (CE)","BUY PUT (PE)")

def need(ok,msg):
    if not ok:raise RuntimeError(msg)

def blob(p):
    b=p.read_bytes()
    return hashlib.sha1(("blob %d\0"%len(b)).encode()+b).hexdigest()

def tiny(w):
    if not w:return None
    return {k:w.get(k) for k in ("strike","oi","change","distance","role")}

def directional(svc,row,prev,d):
    """Counterfactual directional CONDITIONS only, never a fabricated Cricket hit."""
    bull=d=="BULLISH"
    s,r=svc.wall_at(row,"support"),svc.wall_at(row,"resistance")
    setup,ref,dist=svc.level_context(row,prev,d)
    opp=ref if setup in ("Chhat Tooti","Farsh Toota") else r if bull else s
    leg=next((x for x in row["ladder"] if opp and x["strike"]==opp["strike"]),None)
    chg=leg.get("call_chg" if bull else "put_chg") if leg else None
    net=row.get("difference")
    unwind=chg is not None and chg<0
    net_confirm=net is not None and (net if bull else -net)>=svc.NET_CONFIRMATION
    both_strong=bool(s and r and s["change"] is not None and r["change"] is not None and s["change"]>=0 and r["change"]>=0)
    reaction=(unwind or net_confirm) and not (both_strong and not ref)
    sig=row.get("signal");signal_ok=bool(sig and sig["direction"]==d)
    pcr_reason=svc.row_e_pcr_reason(row.get("pcr"),bull)
    in_window=svc.row_e_entry_window(svc.stamp(row["time"]))
    candidate=svc.candidate(row,bull,"ITM",ref) if ref else None
    ltp=candidate.get("ltp") if candidate else None
    fail=[]
    if not (s and r):fail.append("WALL_MISSING")
    if not setup:fail.append("NO_PRICE_SETUP")
    if not signal_ok:fail.append("NO_DIRECTIONAL_CRICKET")
    if not reaction:fail.append("OI_REACTION")
    if dist is None or dist>svc.ROW_E_MAX_WALL_DISTANCE:fail.append("DISTANCE")
    if pcr_reason:fail.append(pcr_reason)
    if not in_window:fail.append("ENTRY_WINDOW")
    if not (ltp is not None and ltp>0):fail.append("CONTRACT_OR_NO_SETUP")
    return dict(setup=setup,reference=tiny(ref),distance=dist,opposing=tiny(opp),opposing_change=chg,
                unwind=unwind,net_confirm=net_confirm,reaction=reaction,signal_ok=signal_ok,
                pcr_reason=pcr_reason,in_window=in_window,contract=candidate,blockers=fail)

def wall_cross(svc,row,prev,d):
    if not prev:return None
    bull=d=="BULLISH";w=svc.wall_at(prev,"resistance" if bull else "support")
    if not w:return None
    k=w["strike"]
    if (row["spot"]>k>=prev["spot"] if bull else row["spot"]<k<=prev["spot"]):
        return dict(strike=k,time=row["time"],previous_spot=prev["spot"],cross_spot=row["spot"])
    return None

def replay(db,day,svc,ohlc):
    # Same eligible nearest expiry as ledger V2, but stream only one day.
    exp=db.execute("""SELECT MIN(json_extract(snapshot,'$.expiry')) FROM observations
        WHERE session_date=? AND json_extract(snapshot,'$.provider')='upstox'
        AND json_extract(snapshot,'$.underlying')=? AND json_extract(snapshot,'$.expiry')>=?""",
        (day,svc.UNDERLYING,day)).fetchone()[0]
    need(exp is not None,"NO_ELIGIBLE_EXPIRY "+day)
    cur=db.execute("""SELECT id,recorded_at,snapshot FROM observations WHERE session_date=?
        AND json_extract(snapshot,'$.provider')='upstox'
        AND json_extract(snapshot,'$.underlying')=? AND json_extract(snapshot,'$.expiry')=?
        ORDER BY id ASC""",(day,svc.UNDERLYING,exp))
    def nxt():
        x=cur.fetchone()
        return (x[0],svc.stamp(x[1]),x[2]) if x else None
    slot=datetime.combine(date.fromisoformat(day),time(9,15),svc.IST)
    end=datetime.combine(date.fromisoformat(day),time(15,27),svc.IST)
    item=nxt();rows=[];out=[];base=None;crosses={};gaps=[]
    while slot<=end:
        cut=slot.astimezone(timezone.utc);best=None
        while item and item[1]<=cut:
            best=item;item=nxt()
        if not best:
            gaps.append(slot.isoformat());slot+=timedelta(minutes=3);continue
        snap=json.loads(best[2]);age=(cut-svc.stamp(snap["received_at"])).total_seconds()
        if age>svc.MAX_AGE:
            gaps.append(slot.isoformat());slot+=timedelta(minutes=3);continue
        if base is None:base=int(math.floor(svc.unpack(snap)[0]/100)*100)
        row=svc.make_row(snap,best[0],cut,base,rows)
        prev=rows[-1] if rows and svc.consecutive(row,rows[-1]) else None
        if not prev:crosses={}
        r=row["recommendations"]["ITM"];comm=row["market_commentary"]
        # Every recorded row includes both independent directional conditions,
        # while actual gates/action remain exactly the service output.
        directions={}
        for d in ("BULLISH","BEARISH"):
            cross=wall_cross(svc,row,prev,d)
            if cross:crosses[d]=cross
            old=crosses.get(d)
            if old and (row["spot"]<=old["strike"] if d=="BULLISH" else row["spot"]>=old["strike"]):
                crosses.pop(d,None);old=None
            dr=directional(svc,row,prev,d);dr["fresh_cross"]=cross
            if old:
                dist=abs(row["spot"]-old["strike"])
                minutes=(svc.stamp(row["time"])-svc.stamp(old["time"])).total_seconds()/60
                dr["last_cross"]=dict(old,age_minutes=minutes,distance=dist,
                   cricket_arrived_after_20pt=bool(dr["signal_ok"] and minutes>0 and minutes<=9 and dist>20))
            else:dr["last_cross"]=None
            directions[d]=dr
        signal=row.get("signal");actual_dir=signal["direction"] if signal else None
        if actual_dir:
            q=directions[actual_dir]
            need(q["signal_ok"],"DIRECTIONAL_SIGNAL_IDENTITY")
            need((comm["gate_3_oi_reaction"]["status"]=="PASS")==q["reaction"],"GATE3_IDENTITY")
            need((r["action"] in BUY)==(not q["blockers"]),"BUY_ELIGIBILITY_IDENTITY")
        prior_changes=[row["change"]]
        if prev:
            prior_changes.append(prev["change"])
            if len(rows)>1 and svc.consecutive(prev,rows[-2]):prior_changes.append(rows[-2]["change"])
        else:prior_changes=[None]
        hit=svc.cricket_hit(prior_changes)
        need(svc.cricket(prior_changes)==signal,"CRICKET_IDENTITY")
        body=ohlc.get(day,{}).get((slot-timedelta(minutes=3)).strftime("%H:%M"))
        # Historical candle map is retrospective; not proof of live availability.
        row_e_reason=[]
        if r["action"] not in BUY:row_e_reason.append("NATIVE_WAIT")
        setup=directions[actual_dir]["setup"] if actual_dir else None
        if setup not in ("Farsh Bounce","Chhat Rejection"):row_e_reason.append("ROW_E_SETUP_NOT_ALLOWED")
        if not body:row_e_reason.append("RETROSPECTIVE_BODY_UNAVAILABLE")
        elif actual_dir and not (body["close"]>body["open"] if actual_dir=="BULLISH" else body["close"]<body["open"]):
            row_e_reason.append("BODY_DIRECTION")
        info=dict(day=day,time=row["time"],observation_id=row["observation_id"],received_at=row["observed_at"],
                  recorded_at=best[1].isoformat(),quote_age_seconds=age,expiry=exp,base=base,
                  strikes=[x["strike"] for x in row["selected"]],spot=row["spot"],
                  spot_delta=(row["spot"]-prev["spot"]) if prev else None,
                  base_outside=max(base-row["spot"],row["spot"]-(base+100),0),
                  call_change=row["call_change"],put_change=row["put_change"],net=row["difference"],delta=row["change"],
                  selected=[{k:x.get(k) for k in ("strike","call_oi","put_oi","call_chg","put_chg","call_ltp","put_ltp")} for x in row["selected"]],
                  cricket=signal,cricket_hit=hit,changes=prior_changes,pcr=row["pcr"],support=tiny(svc.wall_at(row,"support")),
                  resistance=tiny(svc.wall_at(row,"resistance")),previous_support=tiny(svc.wall_at(prev,"support")),
                  previous_resistance=tiny(svc.wall_at(prev,"resistance")),break_context=row.get("break_context"),
                  gates={k:comm[k] for k in GATES},recommendation=r,conditions=directions,
                  historical_body=body,body_provenance="RETROSPECTIVE_NATIVE_OHLC_MAP" if body else "UNAVAILABLE_NO_SYNTHETIC_BODY",
                  row_e_body_and_setup_blockers=row_e_reason)
        out.append(info);rows.append(row);slot+=timedelta(minutes=3)
    return out,gaps

def verify(rows,prior):
    a={(x["day"],x["time"]):x for x in prior if x["variant"]=="baseline" and x["day"] in DAYS}
    b={(x["day"],x["time"]):x for x in rows if x["cricket"]}
    need(set(a)==set(b),"CACHED_CRICKET_TIMESTAMP_PARITY")
    for k,x in b.items():
        y=a[k];r=x["recommendation"];s=x["cricket"]
        need((s["direction"],s["score"],r["action"],r["reason"],x["pcr"])==
             (y["direction"],y["score"],y["action"],y["reason"],y["pcr"]["ladder"]),"CACHED_SIGNAL_PARITY "+str(k))
        for side in ("support","resistance"):
            need(x[side]==tiny(y[side]),"CACHED_WALL_PARITY "+str(k))
    print("CACHED_NATIVE_SIGNAL_AND_WALL_PARITY_PASS",len(b),flush=True)

def fmt(v,n=1):
    return "-" if v is None else f"{v:.{n}f}"

def line(x):
    b=x["conditions"]["BULLISH"];old=b["last_cross"];sig=x["cricket"]
    g="/".join(x["gates"][k]["status"][0] for k in GATES)
    refs=(fmt(x["support"]["strike"],0) if x["support"] else "-",fmt(x["resistance"]["strike"],0) if x["resistance"] else "-")
    r=x["recommendation"];act={"BUY CALL (CE)":"BUY_CE","BUY PUT (PE)":"BUY_PE","NO TRADE / WAIT":"WAIT"}.get(r["action"],"NEAR")
    sb=("B"+str(sig["score"]) if sig["direction"]=="BULLISH" else "S"+str(sig["score"])) if sig else x["cricket_hit"]["cricket_badge_type"]
    flags=list(b["blockers"])
    if old and old["cricket_arrived_after_20pt"]:flags.append("CROSS_THEN_LATE_CRICKET")
    if b["fresh_cross"]:flags.append("FRESH_BULL_CROSS")
    return " ".join([x["time"][11:16],fmt(x["spot"],2),fmt(x["net"]/1e5 if x["net"] is not None else None,2),
        fmt(x["delta"]/1e5 if x["delta"] is not None else None,2),sb,refs[0]+"/"+refs[1],
        (b["setup"] or "-").replace(" ","_"),fmt(b["distance"],1),
        fmt(old["strike"],0)+":"+fmt(old["distance"],1) if old else "-",
        ("U" if b["unwind"] else "-")+("N" if b["net_confirm"] else "-"),
        fmt(x["pcr"],3),g,act,",".join(flags) or "NONE"])

def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument("--repo",type=Path,required=True);p.add_argument("--out",type=Path,required=True)
    p.add_argument("--prior-attribution",type=Path,required=True);a=p.parse_args()
    repo=a.repo.resolve();out=a.out.resolve()
    need(not out.is_relative_to(repo) and not out.exists(),"NEW_OUTPUT_OUTSIDE_REPO_REQUIRED")
    for f,h in PINS.items():need(blob(repo/f)==h,"SOURCE_PIN_MISMATCH "+f)
    sys.path.insert(0,str(repo/"backend"))
    from market_lab import nifty_three_strike_oi_service_v1 as svc
    spec=importlib.util.spec_from_file_location("native_ledger_audit",repo/LEDGER);m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m)
    print("DEPLOYED_SOURCE_AND_LEDGER_PINS_PASS",flush=True)
    data=[];gaps={}
    with closing(sqlite3.connect((repo/"data/lab.db").resolve().as_uri()+"?mode=ro",uri=True,timeout=10)) as db:
        db.execute("PRAGMA query_only=ON");db.execute("BEGIN")
        for day in DAYS:
            rows,missing=replay(db,day,svc,m.OHLC_MAP);data.extend(rows);gaps[day]=missing
            print("SESSION_REPLAY",day,"rows",len(rows),"gaps",len(missing),flush=True)
    with a.prior_attribution.open() as f:prior=json.load(f)
    verify(data,prior)
    out.mkdir(mode=0o700)
    summary={"model":"EXISTING_GATE_TIMING_AUDIT_V1","source_pins":PINS,
             "reference_signal_parity":True,"notes":["Historical replay at native ledger boundaries, not proof of live advisories or candle availability.",
             "Directional blockers are diagnostic conditions, not new signals. Last-cross continuity is observation-only; no retrospective order or entry is inferred."],
             "gaps":gaps,"sessions":{}}
    for day,(start,end) in DAYS.items():
        allrows=[x for x in data if x["day"]==day];xs=[x for x in allrows if start<=x["time"][11:16]<=end]
        count=Counter()
        for x in xs:
            b=x["conditions"]["BULLISH"];cross=b["last_cross"]
            if b["setup"] and not b["signal_ok"]:count["bull_setup_without_bull_cricket"]+=1
            if b["signal_ok"] and not b["setup"]:count["bull_cricket_without_price_setup"]+=1
            if b["signal_ok"] and b["setup"] and b["distance"]>20:count["bull_cricket_setup_too_far"]+=1
            if b["signal_ok"] and b["setup"] and not b["reaction"]:count["bull_cricket_setup_reaction_failed"]+=1
            if b["signal_ok"] and b["setup"] and b["pcr_reason"]:count["bull_cricket_setup_pcr_failed"]+=1
            if b["fresh_cross"]:count["bull_cross"]+=1
            if cross and cross["cricket_arrived_after_20pt"]:count["bull_cricket_1_to_9m_after_cross_beyond_20pt"]+=1
            if x["recommendation"]["action"]=="BUY CALL (CE)":count["native_buy_ce"]+=1
            if x["recommendation"]["action"]=="BUY PUT (PE)":count["native_buy_pe"]+=1
        summary["sessions"][day]=dict(rows=len(allrows),focus=[start,end],focus_rows=len(xs),counts=dict(count),
            base=allrows[0]["base"] if allrows else None,expiry=allrows[0]["expiry"] if allrows else None)
        print("\n===== FOCUS",day,start,end,"IST =====")
        print("TIME SPOT NET_L DELTA_L CRICKET SUPPORT/RESIST BULL_SETUP DIST LAST_CROSS: DIST REACTION(U/N) PCR ACTUAL_G1/G2/G3 ACTUAL_ACTION BULL_BLOCKERS")
        for x in xs:print(line(x))
        print("FOCUS_COUNTS",day,json.dumps(dict(count),sort_keys=True),flush=True)
    (out/"timeline.json").write_text(json.dumps(data,indent=2))
    (out/"summary.json").write_text(json.dumps(summary,indent=2))
    print("EXISTING_GATE_TIMING_AUDIT_COMPLETE",out,flush=True)

if __name__=="__main__":main()
