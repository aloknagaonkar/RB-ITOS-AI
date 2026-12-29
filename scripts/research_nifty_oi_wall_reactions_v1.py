"""Descriptive Farsh/Chhat discovery: all wall contacts, no entry rules or trade simulation."""
import argparse
from collections import Counter, defaultdict
from contextlib import closing
from datetime import date, datetime, time, timedelta
import hashlib
import json
import math
from pathlib import Path
import sqlite3
import statistics
import sys

sys.path.insert(0,str(Path(__file__).resolve().parent))
import research_nifty_oi_fec_cec_independent_v1 as common
from qualify_nifty_oi_confirmation_timing_v1 import journal_samples, read_observations, delays

MODEL="NIFTY_OI_WALL_REACTION_DISCOVERY_V1"
TOUCH_BAND=20
QUIET_MIN=15
HORIZONS=(5,15,30,60)

def contact(body,level,kind):
    """Inclusive zone contact, including penetration; no gate on candle color or OI."""
    if not body or not all(k in body for k in ("open","high","low","close")):return None
    lo,hi,close=body["low"],body["high"],body["close"]
    if lo>level+TOUCH_BAND or hi<level-TOUCH_BAND:return None
    sign=1 if kind=="FARSH" else -1
    extreme=lo if sign==1 else hi
    return dict(close_side="HELD_SIDE" if sign*(close-level)>0 else "THROUGH" if sign*(close-level)<0 else "AT_WALL",
                wick_penetration=max(0,sign*(level-extreme)),extreme_distance=abs(extreme-level),
                range_distance=0 if lo<=level<=hi else min(abs(lo-level),abs(hi-level)),close_signed_distance=sign*(close-level),color="GREEN" if close>body["open"] else "RED" if close<body["open"] else "DOJI")

def mark_episodes(events,svc):
    last={}
    for r in sorted(events,key=lambda x:(x["time"],x["kind"],x["wall_strike"])):
        k=(r["kind"],r["wall_strike"],r["expiry"])
        at=svc.stamp(r["time"])
        r["episode_first"]=k not in last or at-last[k]>=timedelta(minutes=QUIET_MIN)
        last[k]=at

def point(row,level,svc):
    """Fixed strike OI/premium, not the changing selected wall's OI."""
    r=next((x for x in row["ladder"] if x["strike"]==level),{})
    def wall(k):
        w=svc.wall_at(row,k)
        return {key:w.get(key) for key in ("strike","oi","change","distance","status")} if w else None
    return dict(time=row["time"],observed_at=row["observed_at"],spot=row["spot"],pcr=row["pcr"],
                base=row["base"],expiry=row["expiry"],support=wall("support"),resistance=wall("resistance"),
                fixed_strike=level,fixed_leg={k:r.get(k) for k in ("call_oi","put_oi","call_ltp","put_ltp","call_chg","put_chg","call_volume","put_volume")})

def day_run(repo,dbpath,day,svc,sh,q):
    meta=read_observations(dbpath,day,svc.stamp)
    start=datetime.combine(date.fromisoformat(day),time(9,15),svc.IST)
    end=start+timedelta(hours=6,minutes=15)
    events=[o for o in common.source_rows(meta,day,svc) if start<=o["received"]<=o["recorded"]<=end+timedelta(seconds=30)]
    if len(events)<1300:raise ValueError("INSUFFICIENT_FRESH_SOURCE_OBSERVATIONS:"+str(len(events)))
    by=common.anchors(events,start,svc);ids={o["id"] for o in events}
    if start not in by or max(o["received"] for o in events)<end-timedelta(minutes=1):raise ValueError("OPEN_OR_CLOSE_COVERAGE_MISSING")
    journal=repo/"data/live-observation/hilega-directional-market-evidence-v1"/f"{day}.jsonl"
    seq,samples=journal_samples(journal,svc.stamp,sh.canonical)
    e=sh.Evidence(journal);e.caught_up=True
    rows={};history=[];contacts=[];counts=Counter();quotes=[]
    with closing(common.connect(dbpath)) as db:
        db.execute("BEGIN")
        def snap(i):
            raw=db.execute("SELECT snapshot FROM observations WHERE session_date=? AND id=?",(day,i)).fetchone()
            if not raw:raise ValueError("MISSING_SNAPSHOT")
            return json.loads(raw[0])
        opening,strikes=svc.unpack(snap(by[start]["id"]));base=math.floor(opening/100)*100
        if not all(k in strikes for k in (base,base+50,base+100)):raise ValueError("OPENING_BASKET_MISSING")
        for i in range(126):
            cut=start+timedelta(minutes=3*i)
            if cut not in by:continue
            o=by[cut];row=svc.make_row(snap(o["id"]),o["id"],cut,base,history)
            history.append(row);rows[cut]=row
        for i in range(1,126):
            cut=start+timedelta(minutes=3*i);prev=rows.get(cut-timedelta(minutes=3));anchor=rows.get(cut)
            counts["expected_boundaries"]+=1
            if not prev or not anchor or prev["expiry"]!=anchor["expiry"]:
                counts["missing_anchor_or_expiry"]+=1;continue
            _,_,pair=delays(cut,samples,meta,anchor["expiry"],day,svc.UNDERLYING,e,max_window=60)
            if not pair or pair["id"] not in ids or pair["recorded"]<by[cut]["recorded"]:
                counts["missing_causal_pair"]+=1;continue
            body=common.g.verified_ohlc(cut,pair["received"],e,samples,svc,q)
            if not body or body["open"]!=pair["body"]["open"] or body["close"]!=pair["body"]["close"]:
                counts["missing_complete_ohlc"]+=1;continue
            previous=common.g.verified_ohlc(cut-timedelta(minutes=3),pair["received"],e,samples,svc,q)
            earlier=[rows[t] for t in sorted(rows) if t<cut]
            snapshot=snap(pair["id"]);row=svc.make_row(snapshot,pair["id"],cut,base,earlier)
            counts["verified_boundaries"]+=1
            sig,net,flow=common.g.same_basket_signal(earlier[-3:]+[row],base,svc,locked=True,include_changes=True)
            for kind,wall_name,side in (("FARSH","support","CE"),("CHHAT","resistance","PE")):
                wall=svc.wall_at(prev,wall_name)
                if not wall:counts[kind+"_wall_unavailable"]+=1;continue
                level=wall["strike"];reaction=contact(body,level,kind)
                if reaction is None:continue
                records=q.records(db.execute,row,pair["recorded"].astimezone(svc.IST))
                itm=svc.candidate(row,side=="CE","ITM")
                legs=dict(call_at_wall=q.compare(records,row,level,"CE",pair["recorded"]),
                          put_at_wall=q.compare(records,row,level,"PE",pair["recorded"]),
                          candidate_itm=q.compare(records,row,itm["strike"],side,pair["recorded"]))
                direction=1 if side=="CE" else -1
                new_wall=svc.wall_at(row,wall_name)
                trace=[]
                for offset in (-9,-6,-3,0,3,6,9):
                    x=row if offset==0 else rows.get(cut+timedelta(minutes=offset))
                    if x and x["expiry"]==row["expiry"]:
                        trace.append(dict(offset_min=offset,phase="AFTER_OUTCOME_ONLY" if offset>0 else "AT_CONTACT" if offset==0 else "BEFORE",**point(x,level,svc)))
                event=dict(time=cut.isoformat(),recorded_at=pair["recorded"].isoformat(),quote_received_at=pair["received"].isoformat(),
                    observation_id=pair["id"],kind=kind,side=side,wall_strike=level,previous_wall=wall,
                    current_wall=new_wall,wall_shift=(new_wall["strike"]-level) if new_wall else None,
                    spot=row["spot"],expiry=row["expiry"],pcr=row["pcr"],base=base,body=body,previous_candle=previous,
                    spot_signed_distance=direction*(row["spot"]-level),previous_spot_signed_distance=direction*(prev["spot"]-level),
                    previous_close_signed_distance=direction*(previous["close"]-level) if previous else None,
                    reaction=reaction,signal=sig,net_oi=net,flow_changes=flow,quadrants=legs,trace=trace)
                contacts.append(event);counts[kind+"_contacts"]+=1
        for o in events:
            try:spot,_=svc.unpack(snap(o["id"]))
            except (ValueError,KeyError,TypeError):continue
            quotes.append((o["recorded"],spot,o["expiry"]))
    mark_episodes(contacts,svc)
    for event in contacts:
        event["outcomes"]={str(h):common.excursion(event,quotes,svc,h) for h in HORIZONS}
    return dict(day=day,opening_base=base,journal_records=seq,fresh_observations=len(events),coverage=dict(counts),contacts=contacts)

def stats(events):
    out=dict(contacts=len(events),sessions=len({e["time"][:10] for e in events}),horizons={})
    for h in HORIZONS:
        xs=[e["outcomes"][str(h)] for e in events if e["outcomes"][str(h)] is not None]
        def pct(pred):return round(100*sum(pred(x) for x in xs)/len(xs),2) if xs else None
        out["horizons"][str(h)]=dict(covered=len(xs),missing=len(events)-len(xs),median_points=round(statistics.median(x["points"] for x in xs),2) if xs else None,
            positive_end_pct=pct(lambda x:x["points"]>0),median_mfe=round(statistics.median(x["mfe"] for x in xs),2) if xs else None,
            median_mae=round(statistics.median(x["mae"] for x in xs),2) if xs else None,
            favorable20_pct=pct(lambda x:x["mfe"]>=20),adverse20_pct=pct(lambda x:x["mae"]>=20),
            favorable40_pct=pct(lambda x:x["mfe"]>=40),adverse40_pct=pct(lambda x:x["mae"]>=40))
    return out

def grouped(events):
    """Descriptive comparisons only; no model selection or return ranking."""
    groups=defaultdict(list)
    for r in events:
        kind=r["kind"];sign=1 if kind=="FARSH" else -1
        qu=r["quadrants"];call=qu["call_at_wall"].get("quadrant","UNAVAILABLE");put=qu["put_at_wall"].get("quadrant","UNAVAILABLE")
        signal=(r.get("signal") or {}).get("direction","NONE")
        flow=r["flow_changes"];direction="UNAVAILABLE" if not flow or flow[0] is None else "FAVORABLE" if sign*flow[0]>0 else "UNFAVORABLE" if sign*flow[0]<0 else "FLAT"
        groups[kind+"|all"].append(r)
        groups[kind+"|close="+r["reaction"]["close_side"]].append(r)
        groups[kind+"|quadrants="+call+"/"+put].append(r)
        groups[kind+"|ITM="+qu["candidate_itm"].get("quadrant","UNAVAILABLE")].append(r)
        groups[kind+"|triple="+call+"/"+put+"/"+qu["candidate_itm"].get("quadrant","UNAVAILABLE")].append(r)
        groups[kind+"|signal="+signal].append(r)
        groups[kind+"|penetration="+("NONE" if r["reaction"]["wick_penetration"]==0 else "1_TO_20" if r["reaction"]["wick_penetration"]<=20 else "GT_20")].append(r)
        groups[kind+"|contact_color="+r["reaction"]["color"]].append(r)
        prev=r.get("previous_candle")
        groups[kind+"|prior_candle="+("UNAVAILABLE" if not prev else "GREEN" if prev["close"]>prev["open"] else "RED" if prev["close"]<prev["open"] else "DOJI")].append(r)
        groups[kind+"|flow="+direction].append(r)
        groups[kind+"|wall="+("MISSING" if r["wall_shift"] is None else "SAME" if r["wall_shift"]==0 else "SHIFTED")].append(r)
        groups[kind+"|pcr="+("UNAVAILABLE" if r["pcr"] is None else "LT_0.9" if r["pcr"]<.9 else "0.9_TO_1.15" if r["pcr"]<=1.15 else "GT_1.15")].append(r)
    return {k:stats(v) for k,v in sorted(groups.items())}

def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument("--repo",type=Path,required=True)
    p.add_argument("--start",default="2026-09-28");p.add_argument("--end",default="2026-12-29")
    p.add_argument("--report",type=Path,required=True);a=p.parse_args();repo=a.repo.resolve()
    sys.path.insert(0,str(repo/"backend"))
    from market_lab import nifty_three_strike_oi_service_v1 as svc
    from market_lab import nifty_oi_row_f_shadow_v1 as sh
    from market_lab import nifty_oi_quadrant_v1 as q
    for mod in (svc,sh,q):
        if hashlib.sha256(Path(mod.__file__).read_bytes()).hexdigest()!=common.PINS[Path(mod.__file__).name]:raise SystemExit("SOURCE_PIN_MISMATCH:"+mod.__file__)
    start,end=date.fromisoformat(a.start),date.fromisoformat(a.end)
    if not start<=end<=svc.clock().date() or (end-start).days>120:raise ValueError("INVALID_DATE_RANGE")
    report=a.report.resolve()
    if report==repo or repo in report.parents:raise ValueError("REPORT_MUST_BE_OUTSIDE_LIVE_REPO")
    report.mkdir(parents=True,exist_ok=False)
    dbpath=repo/"data/lab.db"
    with closing(common.connect(dbpath)) as db:
        days=[r[0] for r in db.execute("SELECT DISTINCT session_date FROM observations WHERE session_date BETWEEN ? AND ? ORDER BY session_date",(a.start,a.end))]
    skips={d:"DECLARED_LATE_BOOT" for d in days if d in common.EXCLUDED}
    all_events=[];accepted=[];coverage=Counter()
    for day in (d for d in days if d not in common.EXCLUDED):
        try:
            r=day_run(repo,dbpath,day,svc,sh,q)
            if not r["coverage"].get("verified_boundaries"):raise ValueError("NO_VERIFIED_BOUNDARIES")
            (report/f"{day}.json").write_text(json.dumps(r,allow_nan=False,separators=(",",":")))
            accepted.append(day);coverage.update(r["coverage"]);all_events.extend(r["contacts"])
            print("WALL_SESSION",day,json.dumps(r["coverage"],separators=(",",":")),flush=True)
        except (OSError,ValueError,KeyError,TypeError,sqlite3.Error) as exc:
            skips[day]=str(exc);print("SKIP",day,repr(str(exc)),flush=True)
    episodes=[r for r in all_events if r["episode_first"]]
    summary=dict(model=MODEL,observation_only=True,broker_execution_enabled=False,trade_simulation=False,
                 entry_rule_selection=False,full_tick_continuity_verified=False,costs_included=False,
                 wall_reference="PREVIOUS_SNAPSHOT_TACTICAL_WALL_FIXED_STRIKE",
                 detection="CANDLE_RANGE_OVERLAPS_PREVIOUS_WALL_PLUS_MINUS_20_POINTS",
                 episode_quiet_minutes=QUIET_MIN,match_filter="NONE_ON_PCR_CRICKET_COLOR_OR_QUADRANT",
                 outcomes="DESCRIPTIVE_FUTURE_SAMPLED_SPOT_MOVEMENT_FROM_CONTACT_QUOTE_NOT_ENTRY",
                 accepted_dates=accepted,skips=skips,coverage=dict(coverage),all_contacts=grouped(all_events),first_contacts=grouped(episodes))
    (report/"summary.json").write_text(json.dumps(summary,indent=2,allow_nan=False))
    # Keep examples selected by outcome explicitly exploratory; preserve full traces for every contact.
    examples={}
    for kind in ("FARSH","CHHAT"):
        xs=[r for r in episodes if r["kind"]==kind and r["outcomes"]["30"]]
        if xs:
            ranked=sorted(xs,key=lambda r:r["outcomes"]["30"]["points"])
            examples[kind]={"adverse":ranked[:5],"favorable":ranked[-5:]}
    (report/"exploratory_examples.json").write_text(json.dumps(examples,indent=2,allow_nan=False))
    print("WALL_DISCOVERY_SUMMARY",json.dumps({"accepted_sessions":len(accepted),"coverage":dict(coverage),
        "first_contacts":{k:v for k,v in summary["first_contacts"].items() if k.endswith("|all") or "|close=" in k}},separators=(",",":")),flush=True)
    for kind,groups in examples.items():
        for reaction,items in groups.items():
            for x in items:
                print("WALL_EXAMPLE",json.dumps(dict(kind=kind,outcome_selected= reaction,time=x["time"],wall=x["wall_strike"],
                    spot=x["spot"],reaction=x["reaction"],signal=x["signal"],net_oi=x["net_oi"],flow=x["flow_changes"],
                    pcr=x["pcr"],quadrants={k:v.get("quadrant") for k,v in x["quadrants"].items()},
                    outcome30=x["outcomes"]["30"]),separators=(",",":")),flush=True)
    if not accepted:raise SystemExit("NO_QUALIFIED_SESSIONS")
    print("READ_ONLY_WALL_DISCOVERY_COMPLETE",report,flush=True)
if __name__=="__main__":main()
