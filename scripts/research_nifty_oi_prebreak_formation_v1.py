"""Independent pre-Chhat/Pre-Farsh discovery from authenticated full-session boundaries.
All prewall opportunities, including never-crossed walls. Fixed strike and expiry.
Future quotes/candles are labels only; no trading, simulated fills or broker interfaces.
"""
import argparse
from collections import Counter
from contextlib import closing
from datetime import date, datetime, time, timedelta
import hashlib
import json
import math
from pathlib import Path
import sqlite3
from statistics import median
import sys

sys.path.insert(0,str(Path(__file__).resolve().parent))
import research_nifty_oi_fec_cec_independent_v1 as common
import research_nifty_oi_wall_fingerprints_v1 as f
from qualify_nifty_oi_confirmation_timing_v1 import journal_samples, read_observations, delays

MODEL="NIFTY_OI_PREBREAK_FORMATION_V1"
PINS={"research_nifty_oi_fec_cec_independent_v1.py":"208be9c6b278726080807a097a15917bc2af00e0776d25f910130d1a2c1957ff",
      "research_nifty_oi_wall_fingerprints_v1.py":"ca43c7f76ae3973359a10fb15e381e7cb9063a4f878ac6e292b34bf1ae486975",
      "replay_nifty_row_g8_research_v1.py":"9150f9328742ca1b8c1b17fdd24f4d8bf044d0fb8260e495cc642306e0ddc298",
      "qualify_nifty_oi_confirmation_timing_v1.py":"d064c75c0ae07c6c1e0fe1c60bc8ed6b3ee37e803020d714b222eeda002fa9e2"}
COHORTS=("DEVELOPMENT","LATER_RETROSPECTIVE","KNOWN_EXAMPLES")
HORIZONS=(5,15,30,60)
FOCUS={"2026-12-07","2026-12-11","2026-12-18"}
WIDTHS=(20,30,40,50,100,150)
QUIET_MIN=15
MAX_GAP=45

def prewall(row,prev,body,prior,level,sign):
    """Current and preceding completed candle and quote are still on approach side.
    Intrabar wick contact is permitted, but no completed close beyond the reference.
    """
    if not all(f.num(x) for x in (row["spot"],prev["spot"],body["close"],prior["close"],level)):return False
    return (0<sign*(level-row["spot"])<=150 and
            all(sign*(level-x)>0 for x in (prev["spot"],body["close"],prior["close"])))

def fixed_trace(level,side,rows,snapshots,svc,q):
    """Fixed expiry and unchanged option key across all points; no moving-strike subtraction."""
    now=rows[-1];at=svc.stamp(now["time"]);sign=1 if side=="CE" else -1
    idx={svc.stamp(x["time"]):x for x in rows if x["expiry"]==now["expiry"]}
    output=[]
    keys={}
    for off in (0,-3,-6,-9,-12,-15):
        x=idx.get(at+timedelta(minutes=off))
        if not x:continue
        snap=snapshots[x["observation_id"]]
        if svc.stamp(x["observed_at"])>svc.stamp(now["observed_at"]):continue
        legs={}
        for name in ("CE","PE"):
            leg=q.leg(snap,level,name)
            if off==0 and leg:keys[name]=leg[0]
            legs[name]=dict(key=leg[0],ltp=leg[1],oi=leg[2]) if leg and leg[0]==keys.get(name) else None
        wall=svc.wall_at(x,"resistance" if sign==1 else "support")
        output.append(dict(offset=off,time=x["time"],observed_at=x["observed_at"],spot=x["spot"],
                           pcr=x["pcr"],dynamic_wall=wall["strike"] if wall else None,legs=legs))
    return sorted(output,key=lambda x:x["offset"])

def persistence(trace,side):
    p={x["offset"]:x for x in trace}
    def delta(a,b,field):
        u=(p.get(a,{}).get("legs",{}).get(side) or {}).get(field)
        v=(p.get(b,{}).get("legs",{}).get(side) or {}).get(field)
        return v-u if f.num(u) and f.num(v) else None
    intervals=[]
    for a,b in ((-15,-12),(-12,-9),(-9,-6),(-6,-3),(-3,0)):
        oi=delta(a,b,"oi");premium=delta(a,b,"ltp")
        intervals.append(dict(start=a,end=b,oi_delta=oi,premium_delta=premium))
    vals=[x["oi_delta"] for x in intervals[-3:]]
    return dict(intervals=intervals,oi_fall_2of3=None if not all(f.num(v) for v in vals) else sum(v<0 for v in vals)>=2,
                oi_rise_2of3=None if not all(f.num(v) for v in vals) else sum(v>0 for v in vals)>=2,
                total_9m=delta(-9,0,"oi"),total_15m=delta(-15,0,"oi"))

def variants(r):
    """A priori comparisons; labels are not accessed."""
    if not r["prewall"]:return []
    out=["PREWALL_ALL"]
    for width in WIDTHS:
        if r["distance"]<=width:out.append("DIST_LE_"+str(width))
    sign=1 if r["side"]=="CE" else -1
    flow=r.get("flow_changes") or []
    latest=bool(flow and f.num(flow[0]) and sign*flow[0]>0)
    persistent=len(flow)>=3 and all(f.num(v) for v in flow[:3]) and sum(sign*v>0 for v in flow[:3])>=2
    base=latest and r["cricket_aligned"] and r["pcr_pass"]
    phase=r["candle_break"]
    wall=r["wall_leg"].get("quadrant");opp=r["opposite_leg"].get("quadrant")
    itm=r["itm_leg"].get("quadrant")
    triple=wall=="SHORT_COVERING" and opp=="SHORT_BUILDUP" and itm=="SHORT_COVERING"
    if latest:out.append("LATEST_DIRECTIONAL_FLOW")
    if persistent:out.append("PERSISTENT_DIRECTIONAL_FLOW_2OF3")
    if phase:out.append("CANDLE_BREAK_PREWALL")
    if base:out.append("FLOW_CRICKET_PCR")
    if r["original_fingerprint"]:out.append("ORIGINAL_FINGERPRINT_STRICT_PREWALL")
    if base and phase and triple:out.append("TRIPLE_SC_SB_SC")
    if base and phase and triple and persistent:out.append("TRIPLE_PLUS_PERSISTENT_FLOW")
    if base and phase and wall=="SHORT_COVERING" and opp=="SHORT_BUILDUP" and itm=="LONG_BUILDUP":
        out.append("TRIPLE_SC_SB_LB")
    if base and phase and wall in ("SHORT_COVERING","LONG_UNWINDING") and opp=="SHORT_BUILDUP" and itm in ("SHORT_COVERING","LONG_BUILDUP"):
        out.append("EROSION_ITM_EITHER")
    if r["wall_persistence"]["oi_fall_2of3"] is True:
        out.append("FIXED_WALL_OI_FALL_2OF3")
        if base:out.append("FIXED_EROSION_PLUS_FLOW_CRICKET_PCR")
        if base and phase:out.append("FIXED_EROSION_PLUS_CANDLE_BREAK")
    if base and f.num(r["net_oi"]) and sign*r["net_oi"]<0:
        out.append("EARLY_NET_OPPOSED")
    if base and f.num(r["wall_shift"]) and sign*r["wall_shift"]>0:
        out.append("DIRECTIONAL_WALL_MIGRATION")
    return out

def classify(r,quotes,candles,horizon,svc):
    """Coverage-gated sampled future endpoint; no target/stop fills or path inference."""
    at=svc.stamp(r["recorded_at"]);end=at+timedelta(minutes=horizon)
    sign=1 if r["side"]=="CE" else -1;level=r["wall"];entry=r["spot"]
    entry_recv=svc.stamp(r["quote_received_at"]);prev_recv=entry_recv
    path=[];prev=at
    for t,recv,spot,expiry in quotes:
        if t<=at:continue
        if t>end+timedelta(seconds=30):break
        if expiry!=r["expiry"]:return None
        if recv<=entry_recv:continue
        if recv<prev_recv or not f.num(spot) or (t-prev).total_seconds()>MAX_GAP:return None
        if recv==prev_recv and path and spot!=path[-1][1]:return None
        path.append((t,spot));prev=t;prev_recv=recv
        if t>=end:break
    if not path or path[-1][0]<end:return None
    p=sign*(path[-1][1]-entry)
    beyond=sign*(path[-1][1]-level)>0
    crossed=next((t for t,spot in path if sign*(spot-level)>0),None)
    verified=next((x["recorded_at"] for x in candles if x["expiry"]==r["expiry"] and
                   at<svc.stamp(x["recorded_at"])<=end and sign*(x["body"]["close"]-level)>0 and
                   sign*(x["spot"]-level)>0),None)
    label=("SUSTAINED_BREAK_20" if beyond and p>=20 else "CROSSED_WEAK_END" if beyond
           else "FALSE_BREAK_RECLAIM" if crossed else "NEVER_CROSSED")
    values=[0]+[sign*(spot-entry) for _,spot in path]
    return dict(label=label,points=round(p,4),mfe=round(max(values),4),mae=round(-min(values),4),
                first_sample_cross_at=crossed.isoformat() if crossed else None,
                first_verified_close_beyond_at=verified,sampled_at=path[-1][0].isoformat())

def episodes(rows,name,svc):
    last={};out=[]
    for r in sorted(rows,key=lambda x:(svc.stamp(x["recorded_at"]),x["side"],x["wall"])):
        if name not in r["variants"]:continue
        k=(r["side"],r["wall"],r["expiry"],r["time"][:10])
        t=svc.stamp(r["recorded_at"])
        if k not in last or t-last[k]>=timedelta(minutes=QUIET_MIN):out.append(r)
        last[k]=t
    return out

def stats(rows):
    result={"episodes":len(rows),"sessions":len({r["time"][:10] for r in rows}),"horizons":{}}
    for h in HORIZONS:
        xs=[r["outcomes"][str(h)] for r in rows if r["outcomes"][str(h)] is not None]
        counts=Counter(x["label"] for x in xs)
        pct=lambda n:round(100*n/len(xs),2) if xs else None
        med=lambda k:round(median(x[k] for x in xs),2) if xs else None
        result["horizons"][str(h)]=dict(covered=len(xs),missing=len(rows)-len(xs),labels=dict(counts),
            sustained_pct=pct(counts["SUSTAINED_BREAK_20"]),cross_pct=pct(sum(x["first_sample_cross_at"] is not None for x in xs)),
            verified_close_pct=pct(sum(x["first_verified_close_beyond_at"] is not None for x in xs)),
            median_points=med("points"),median_mfe=med("mfe"),median_mae=med("mae"))
    return result

def day_run(repo,dbpath,day,svc,sh,q):
    meta=read_observations(dbpath,day,svc.stamp)
    start=datetime.combine(date.fromisoformat(day),time(9,15),svc.IST);end=start+timedelta(hours=6,minutes=15)
    events=[o for o in common.source_rows(meta,day,svc) if start<=o["received"]<=o["recorded"]<=end+timedelta(seconds=30)]
    if len(events)<1300:raise ValueError("INSUFFICIENT_FRESH_SOURCE_OBSERVATIONS")
    anchors=common.anchors(events,start,svc);ids={o["id"] for o in events}
    if start not in anchors or max(o["received"] for o in events)<end-timedelta(minutes=1):raise ValueError("OPEN_OR_CLOSE_COVERAGE_MISSING")
    journal=repo/"data/live-observation/hilega-directional-market-evidence-v1"/(day+".jsonl")
    seq,samples=journal_samples(journal,svc.stamp,sh.canonical);e=sh.Evidence(journal);e.caught_up=True
    counts=Counter();rows=[];history={};snapshots={};quotes=[];candles=[]
    with closing(common.connect(dbpath)) as db:
        db.execute("BEGIN")
        def snapshot(i):
            raw=db.execute("SELECT snapshot FROM observations WHERE session_date=? AND id=?",(day,i)).fetchone()
            if not raw:raise ValueError("MISSING_SNAPSHOT")
            return json.loads(raw[0])
        opening=snapshot(anchors[start]["id"]);spot,strikes=svc.unpack(opening);base=math.floor(spot/100)*100
        if not all(k in strikes for k in (base,base+50,base+100)):raise ValueError("OPENING_BASKET_MISSING")
        for i in range(126):
            cut=start+timedelta(minutes=3*i)
            if cut not in anchors:continue
            o=anchors[cut];snap=snapshot(o["id"]);snapshots[o["id"]]=snap
            history[cut]=svc.make_row(snap,o["id"],cut,base,list(history.values()))
        for i in range(1,126):
            cut=start+timedelta(minutes=3*i);entry=svc.row_e_entry_window(cut)
            if entry:counts["expected_entry_boundaries"]+=1
            prev=history.get(cut-timedelta(minutes=3));anchor=history.get(cut)
            if not prev or not anchor or prev["expiry"]!=anchor["expiry"]:
                if entry:counts["missing_anchor_or_expiry"]+=1
                continue
            _,_,pair=delays(cut,samples,meta,anchor["expiry"],day,svc.UNDERLYING,e,max_window=60)
            if not pair or pair["id"] not in ids or pair["recorded"]<anchors[cut]["recorded"]:
                if entry:counts["missing_causal_pair"]+=1
                continue
            body=common.g.verified_ohlc(cut,pair["received"],e,samples,svc,q)
            if not body or body["open"]!=pair["body"]["open"] or body["close"]!=pair["body"]["close"]:
                if entry:counts["missing_verified_ohlc"]+=1
                continue
            earlier=[x for t,x in sorted(history.items()) if t<cut]
            snap=snapshot(pair["id"]);row=svc.make_row(snap,pair["id"],cut,base,earlier)
            candles.append(dict(recorded_at=pair["recorded"].isoformat(),expiry=row["expiry"],body=body,spot=row["spot"]))
            if not entry:continue
            counts["verified_entry_boundaries"]+=1
            prior=common.g.verified_ohlc(cut-timedelta(minutes=3),pair["received"],e,samples,svc,q)
            if not prior:counts["missing_previous_verified_ohlc"]+=1;continue
            sig,net,flow=common.g.same_basket_signal(earlier[-3:]+[row],base,svc,locked=True,include_changes=True)
            recs=q.records(db.execute,row,pair["recorded"].astimezone(svc.IST));cache={}
            def quadrant_of(strike,side):
                k=(strike,side)
                if k not in cache:cache[k]=q.compare(recs,row,strike,side,pair["recorded"])
                return cache[k]
            candidate,_=common.g.entry_common(row,prev,body,prior,sig,net,svc,quadrant_of)
            for side,sign,wall_name in (("CE",1,"resistance"),("PE",-1,"support")):
                wall=svc.wall_at(prev,wall_name)
                if not wall:counts[side+"_missing_wall"]+=1;continue
                level=wall["strike"];other="PE" if side=="CE" else "CE"
                own=quadrant_of(level,side);opp=quadrant_of(level,other)
                strict=prewall(row,prev,body,prior,level,sign)
                ctx=dict(previous_wall_strike=level,wall_crossed=common.g.break_setup(row,prev,sign==1,svc),previous_wall=own,opposing_at_wall=opp)
                original=common.pattern(candidate,ctx,net,flow) if candidate and candidate["side"]==side else None
                if original:counts[side+"_original_fingerprint_total"]+=1
                if not strict:
                    if original:counts[side+"_original_outside_strict_prewall"]+=1
                    counts[side+"_not_strict_prewall"]+=1;continue
                counts[side+"_strict_prewall"]+=1
                itr=svc.candidate(row,sign==1,"ITM");itm=quadrant_of(itr["strike"],side)
                snapshots[pair["id"]]=snap
                tr=fixed_trace(level,side,earlier[-5:]+[row],snapshots,svc,q)
                current=svc.wall_at(row,wall_name)
                r=dict(time=cut.isoformat(),recorded_at=pair["recorded"].isoformat(),quote_received_at=pair["received"].isoformat(),
                    observation_id=pair["id"],expiry=row["expiry"],side=side,spot=row["spot"],wall=level,prewall=True,
                    distance=sign*(level-row["spot"]),wall_role=wall.get("role"),wall_shift=current["strike"]-level if current else None,
                    body=body,previous_body=prior,signal=sig,pcr=row["pcr"],net_oi=net,flow_changes=flow,
                    cricket_aligned=(sig or {}).get("direction")==("BULLISH" if side=="CE" else "BEARISH"),
                    pcr_pass=not svc.row_e_pcr_reason(row["pcr"],sign==1),
                    candle_break=sign*(body["close"]-body["open"])>0 and sign*(body["close"]-(prior["high"] if side=="CE" else prior["low"]))>0 and
                        0<sign*(row["spot"]-(prior["high"] if side=="CE" else prior["low"]))<=20,
                    original_fingerprint=bool(original),wall_leg=own,opposite_leg=opp,itm_leg=itm,
                    trace=tr,wall_persistence=persistence(tr,side),opposite_persistence=persistence(tr,other))
                r["variants"]=variants(r);rows.append(r)
        for o in events:
            try:spot,_=svc.unpack(snapshot(o["id"]))
            except (ValueError,KeyError,TypeError):continue
            quotes.append((o["recorded"],o["received"],spot,o["expiry"]))
    for r in rows:r["outcomes"]={str(h):classify(r,quotes,candles,h,svc) for h in HORIZONS}
    return dict(day=day,base=base,journal_records=seq,counts=dict(counts),rows=rows)

def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument("--repo",required=True,type=Path)
    p.add_argument("--source",required=True,type=Path);p.add_argument("--report",required=True,type=Path)
    a=p.parse_args();repo=a.repo.resolve();source=a.source.resolve();target=a.report.resolve()
    if target==repo or repo in target.parents or target==source or source in target.parents:raise ValueError("OUTPUT_MUST_BE_SEPARATE")
    for k,h in PINS.items():
        if hashlib.sha256(Path(__file__).with_name(k).read_bytes()).hexdigest()!=h:raise ValueError("SOURCE_PIN_MISMATCH:"+k)
    sys.path.insert(0,str(repo/"backend"))
    from market_lab import nifty_three_strike_oi_service_v1 as svc
    from market_lab import nifty_oi_row_f_shadow_v1 as sh
    from market_lab import nifty_oi_quadrant_v1 as q
    for mod in (svc,sh,q):
        if hashlib.sha256(Path(mod.__file__).read_bytes()).hexdigest()!=common.PINS[Path(mod.__file__).name]:raise ValueError("LIVE_SOURCE_PIN_MISMATCH")
    meta=json.loads((source/"summary.json").read_text())
    if meta.get("model")!=f.SOURCE or meta.get("observation_only") is not True or meta.get("broker_execution_enabled") is not False:raise ValueError("SOURCE_REPORT_MISMATCH")
    dates=meta["accepted_dates"]
    if not dates or len(dates)!=len(set(dates)) or any(date.fromisoformat(d).isoformat()!=d for d in dates):raise ValueError("INVALID_DATES")
    target.mkdir(parents=True,exist_ok=False)
    rows=[];counts=Counter();skips={};accepted=[]
    for day in sorted(dates):
        try:
            result=day_run(repo,repo/"data/lab.db",day,svc,sh,q)
            if not result["counts"].get("verified_entry_boundaries"):raise ValueError("NO_VERIFIED_ENTRY_BOUNDARIES")
            (target/(day+".json")).write_text(json.dumps(result,separators=(",",":"),allow_nan=False))
            rows.extend(result["rows"]);counts.update(result["counts"]);accepted.append(day)
            print("PREBREAK_DAY",day,json.dumps(result["counts"],separators=(",",":")),flush=True)
        except (OSError,ValueError,KeyError,TypeError,sqlite3.Error) as exc:
            skips[day]=str(exc);print("PREBREAK_SKIP",day,str(exc),flush=True)
    groups={}
    for side in ("CE","PE"):
        rs=[r for r in rows if r["side"]==side]
        for name in sorted({v for r in rs for v in r["variants"]}):
            es=episodes(rs,name,svc)
            g={c:stats([r for r in es if f.cohort(r["time"][:10])==c]) for c in COHORTS}
            groups[side+"|"+name]=g
            print("PREBREAK_GROUP",side+"|"+name,json.dumps({c:g[c]["horizons"]["30"]|{"episodes":g[c]["episodes"],"sessions":g[c]["sessions"]} for c in COHORTS},separators=(",",":")),flush=True)
    for day in sorted(FOCUS):
        r=[x for x in rows if x["side"]=="CE" and x["time"][:10]==day]
        print("CEC_FOCUS",day,json.dumps({name:stats(episodes(r,name,svc))["horizons"]["30"] for name in ("PREWALL_ALL","ORIGINAL_FINGERPRINT_STRICT_PREWALL","TRIPLE_PLUS_PERSISTENT_FLOW","FIXED_EROSION_PLUS_CANDLE_BREAK")},separators=(",",":")),flush=True)
    result=dict(model=MODEL,observation_only=True,broker_execution_enabled=False,trade_simulation=False,accepted_dates=accepted,skips=skips,
                source=str(source),coverage=dict(counts),groups=groups,retrospective_not_unseen=True,
                notes=["CE pre-Chhat, PE mirrored pre-Farsh; strict prewall completed closes and quotes.",
                       "All prewall boundaries including never crossing; episodes by side/fixed strike/expiry after 15 quiet minutes.",
                       "15-minute fixed-strike trace; missing prior evidence is unavailable.",
                       "Crossing labels sampled from future eligible quotes; sustained means endpoint beyond fixed wall and >=20 favorable points from decision spot. Verified close separately; no tick continuity or trade returns.",
                       "Original fingerprint comparator restricted to strict prewall; existing deployed FEC unchanged."])
    (target/"summary.json").write_text(json.dumps(result,indent=2,allow_nan=False))
    if not accepted:raise SystemExit("NO_QUALIFIED_SESSIONS")
    print("READ_ONLY_PREBREAK_FORMATION_COMPLETE",target,flush=True)

if __name__=="__main__":main()
