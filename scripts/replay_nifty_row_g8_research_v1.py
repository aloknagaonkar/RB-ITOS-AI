"""Read-only G8 research: contextual wall quadrants on candle breaks and true OI wall breaks."""
import argparse
from collections import Counter, defaultdict
from contextlib import closing
from datetime import date, datetime, time, timedelta
import hashlib
import json
import math
from pathlib import Path
import sqlite3
import sys

# Reuse the qualified causal data-readiness and journal authentication implementation.
sys.path.insert(0, str(Path(__file__).resolve().parent))
from qualify_nifty_oi_confirmation_timing_v1 import journal_samples, read_observations, delays, source_ok

MODEL="NIFTY_ROW_G8_CONTEXT_QUADRANT_RESEARCH_V1"
WINDOW=60
VARIANTS={
    "G6_PURE_OI":dict(gate="NONE",exit="TRAIL40_20"),
    "G7_WALL_CONTROL":dict(gate="WALL",exit="TRAIL40_20"),
    "G7_DUAL":dict(gate="DUAL",exit="TRAIL40_20"),
    "G7_TRIPLE":dict(gate="TRIPLE",exit="TRAIL40_20"),
    "G8_DUAL":dict(gate="CONTEXT_DUAL",exit="TRAIL40_20"),
    "G8_TRIPLE":dict(gate="CONTEXT_TRIPLE",exit="TRAIL40_20"),
}
ALLOWED_QUADRANTS={"SHORT_COVERING","LONG_BUILDUP"}
DISTANCE=20

def strict_quadrant_gate(candidate,gate,evidence):
    """Nested controls; genuine wall break only, never invent a crossed wall."""
    if gate=="NONE":return None
    if candidate["continuation_setup"] not in ("CHHAT_TOOTI","FARSH_TOOTA"):
        return "no_verified_wall_crossing"
    level=candidate.get("wall")
    if level is None or level!=candidate["trigger_level"] or level!=evidence.get("wall_crossed"):
        return "wall_identity_mismatch"
    if gate=="WALL":return None
    wall=evidence["previous_wall"]
    if wall.get("strike")!=level or wall.get("side")!=candidate["side"]:
        return "wall_identity_mismatch"
    if wall["quadrant"]!="SHORT_COVERING":
        return "wall_quadrant_"+wall["quadrant"]
    if gate=="DUAL":return None
    # Opposite option at the SAME broken strike, not a moving wall or mixed expiry.
    opposite=evidence["opposing_at_wall"]
    other="PE" if candidate["side"]=="CE" else "CE"
    if opposite.get("strike")!=level or opposite.get("side")!=other:
        return "opposing_identity_mismatch"
    if opposite["quadrant"]!="SHORT_BUILDUP":
        return "opposing_quadrant_"+opposite["quadrant"]
    return None

def quadrant_gate(candidate,gate,evidence):
    """G8 uses the prior OI wall as context; G7 requires a true crossing."""
    if gate not in ("CONTEXT_DUAL","CONTEXT_TRIPLE"):
        return strict_quadrant_gate(candidate,gate,evidence)
    strict="DUAL" if gate=="CONTEXT_DUAL" else "TRIPLE"
    kind=candidate["continuation_setup"]
    if kind in ("CHHAT_TOOTI","FARSH_TOOTA"):
        return strict_quadrant_gate(candidate,strict,evidence)
    if kind!="CANDLE_BREAK" or candidate.get("wall") is not None:
        return "unsupported_context_setup"
    level=evidence.get("previous_wall_strike")
    if level is None:return "context_wall_unavailable"
    wall=evidence["previous_wall"]
    if wall.get("strike")!=level or wall.get("side")!=candidate["side"]:
        return "wall_identity_mismatch"
    if wall["quadrant"]!="SHORT_COVERING":
        return "wall_quadrant_"+wall["quadrant"]
    if gate=="CONTEXT_DUAL":return None
    opposite=evidence["opposing_at_wall"]
    other="PE" if candidate["side"]=="CE" else "CE"
    if opposite.get("strike")!=level or opposite.get("side")!=other:
        return "opposing_identity_mismatch"
    if opposite["quadrant"]!="SHORT_BUILDUP":
        return "opposing_quadrant_"+opposite["quadrant"]
    return None

def entry_common(row,prev,body,previous,signal,net,svc,quadrant_of):
    """Same base gates for both variants; directional cricket replaces absolute net sign."""
    if not signal or signal["direction"] not in ("BULLISH","BEARISH"):return None,"cricket"
    bull=signal["direction"]=="BULLISH"
    if net is None:return None,"net_oi_unavailable"
    if svc.row_e_pcr_reason(row.get("pcr"),bull):return None,"pcr"
    beyond=lambda x,y:x>y if bull else x<y
    if not beyond(body["close"],body["open"]):return None,"body_direction"
    # Actual OI wall crossing has priority; a prior candle high/low break
    # is distinct and does not claim that an OI wall was crossed.
    choices=[]
    wall=break_setup(row,prev,bull,svc)
    if wall is not None and beyond(body["close"],wall):
        choices.append(("CHHAT_TOOTI" if bull else "FARSH_TOOTA",wall))
    if previous:
        ref=previous["high" if bull else "low"]
        if beyond(body["close"],ref):choices.append(("CANDLE_BREAK",ref))
    if not choices:return None,"continuation_pattern_not_met" if previous else "prior_candle_unavailable"
    fresh=[(kind,ref) for kind,ref in choices if beyond(row["spot"],ref)]
    if not fresh:return None,"spot_reversed_trigger"
    fresh=[(kind,ref) for kind,ref in fresh if abs(row["spot"]-ref)<=DISTANCE]
    if not fresh:return None,"trigger_distance"
    kind,ref=fresh[0]
    ri=svc.candidate(row,bull,"ITM",{"strike":ref})
    if not ri.get("ltp") or ri.get("stop") is None or ri.get("target") is None:
        return None,"contract_unavailable"
    ev=quadrant_of(ri["strike"],ri["side"])
    if ev["quadrant"] not in ALLOWED_QUADRANTS:return None,"quadrant_"+ev["quadrant"]
    return dict(ri,signal=signal,quadrant=ev["quadrant"],quadrant_evidence=ev,
                continuation_setup=kind,trigger_level=ref,trigger_distance=abs(row["spot"]-ref),
                wall=ref if kind!="CANDLE_BREAK" else None,prior_candle=previous,net_oi=net),"eligible"

def verified_ohlc(cut,asof,e,samples,svc,q):
    """Use only authenticated, complete 1m OHLC already received at asof."""
    visible=[x for x in samples if cut<=x[1]<=x[0]<=asof]
    # The current feed may carry the full session or a short rolling tail.
    # Find the latest valid complete candle, never use a future acquisition.
    saved=e.recent
    try:
        for sample in reversed(visible):
            e.recent=[sample]
            body=e.body(cut,asof)
            if not body:continue
            periods={cut-timedelta(minutes=i) for i in (3,2,1)}
            bars=[r for r in sample[2] if q.stamp(r["timestamp"]) in periods]
            # Evidence.body has checked completeness, duplicate timestamps
            # and OHLC ordering for all three constituent bars.
            return dict(body,high=max(r["high"] for r in bars),low=min(r["low"] for r in bars))
        return None
    finally:e.recent=saved

def basket_net(row,base):
    ladder={x["strike"]:x for x in row["ladder"]}
    vals=[]
    for strike in (base,base+50,base+100):
        r=ladder.get(strike,{})
        c,p=r.get("call_chg"),r.get("put_chg")
        if c is None or p is None:return None
        vals.append(p-c)
    return sum(vals)

def same_basket_signal(rows,base,svc,locked=False,include_changes=False):
    # Current basket is recomputed in *every* comparison, never subtract
    # an old basket's net from the new basket's net.
    if not rows:return (None,None,[]) if include_changes else (None,None)
    now=rows[-1]
    chain=[now]
    for prev in reversed(rows[:-1]):
        if len(chain)==4:break
        newer=chain[-1]
        if (svc.stamp(newer["time"])-svc.stamp(prev["time"])!=timedelta(minutes=3)
            or prev["expiry"]!=now["expiry"] or (locked and prev["base"]!=base)):
            break
        chain.append(prev)
    nets=[basket_net(r,base) for r in chain]
    changes=[svc.diff(a,b) for a,b in zip(nets,nets[1:])]
    result=(svc.cricket(changes),nets[0])
    return (*result,changes) if include_changes else result

def trend_state(closes):
    """Independent research EMA(close)10/30 and Wilder RSI9/WMA21(RSI9)."""
    if len(closes)<40:return None
    e10=e30=closes[0]
    gain=loss=0.0;rsis=[]
    for i,c in enumerate(closes[1:],1):
        e10+=(c-e10)*2/11;e30+=(c-e30)*2/31
        d=c-closes[i-1]
        if i<=9:
            gain+=max(d,0);loss+=max(-d,0)
            if i<9:continue
            gain/=9;loss/=9
        else:
            gain=(8*gain+max(d,0))/9;loss=(8*loss+max(-d,0))/9
        rsis.append(50.0 if gain==loss==0 else 100.0 if loss==0 else 100-100/(1+gain/loss))
    if len(rsis)<21:return None
    wma=sum(i*r for i,r in enumerate(rsis[-21:],1))/231
    return dict(ema10=e10,ema30=e30,rsi9=rsis[-1],wma21=wma,
                bull=closes[-1]>e10>e30 and rsis[-1]>=wma and rsis[-1]>50,
                bear=closes[-1]<e10<e30 and rsis[-1]<=wma and rsis[-1]<50)

def break_setup(row,prev,bull,svc):
    wall=svc.wall_at(prev,"resistance" if bull else "support")
    if not wall or not svc.wall_at(row,"support") or not svc.wall_at(row,"resistance"):
        return None
    level=wall["strike"]
    crossed=(row["spot"]>level>=prev["spot"]) if bull else (row["spot"]<level<=prev["spot"])
    return level if crossed else None

def new_position(ri,row,body,pair,model,snapshot,svc,q):
    keys=[c["key"] for c in snapshot["catalog"] if c["strike"]==ri["strike"] and c["side"]==ri["side"]]
    if len(keys)!=1:return None
    out=dict(model=model,entry_time=pair["recorded"].astimezone(svc.IST).isoformat(),
                contract_key=keys[0],last_spot_at=pair["received"].isoformat(),
                quote_received_at=pair["received"].astimezone(svc.IST).isoformat(),signal_time=row["time"],
                observation_id=row["observation_id"],side=ri["side"],strike=ri["strike"],
                expiry=row["expiry"],entry_spot=row["spot"],entry_ltp=ri["ltp"],
                stop=ri["stop"],target=ri["target"],wall=ri.get("wall"),
                signal=ri.get("signal"),quadrant=ri.get("quadrant"),trend=ri.get("trend"),
                candle_open=body["open"],candle_close=body["close"],mfe=0.0,mae=0.0)
    for key in ("continuation_setup","trigger_level","trigger_distance","prior_candle","prior_trend","net_oi","oi_rule","trend_rule","flow_changes","quadrant_evidence","wall_evidence","opposing_evidence","gate_rule","context_wall_strike","context_wall_distance"):
        if key in ri:out[key]=ri[key]
    return out

def exit_update(p,spot,price,at,policy):
    bull=p["side"]=="CE"
    favorable=spot-p["entry_spot"] if bull else p["entry_spot"]-spot
    p["mfe"]=max(p["mfe"],favorable);p["mae"]=max(p["mae"],-favorable)
    stop=spot<=p["stop"] if bull else spot>=p["stop"]
    target=spot>=p["target"] if bull else spot<=p["target"]
    reason=None
    if policy in ("TARGET","BE30") and target:reason="TARGET"
    elif policy=="BE30" and p["mfe"]>=30 and favorable<=0:reason="BREAKEVEN_30PT"
    elif policy.startswith("TRAIL"):
        arm,gap=map(int,policy.removeprefix("TRAIL").split("_"))
        if p["mfe"]>=arm and favorable<=p["mfe"]-gap:reason="TRAIL"
    if reason is None:
        reason="STOP_LOSS" if stop else "EOD_1515" if at.time()>=time(15,15) else None
    if reason:
        return dict(p,exit_time=at.isoformat(),exit_spot=spot,exit_ltp=price,
                    exit_reason=reason,spot_points=round(favorable,4),
                    option_points=round(price-p["entry_ltp"],4) if price is not None else None)

def summary(trades,opened):
    values=[r["spot_points"] for r in trades]
    gross=sum(x for x in values if x>0);loss=-sum(x for x in values if x<0)
    equity=peak=dd=0
    for x in values:
        equity+=x;peak=max(peak,equity);dd=max(dd,peak-equity)
    opt=[r["option_points"] for r in trades if r["option_points"] is not None]
    return dict(trades=len(values),unresolved=opened,wins=sum(x>0 for x in values),
                win_rate_pct=round(100*sum(x>0 for x in values)/len(values),2) if values else None,
                net_spot_points=round(sum(values),4),
                profit_factor=round(gross/loss,4) if loss else None,
                max_closed_trade_dd_points=round(dd,4),option_points=sum(opt) if opt else None,
                option_priced_trades=len(opt))

def read_history(repo,day):
    root=repo/"data"
    for p in (root/f"nifty_three_strike_history_{day}.json",root/"nifty_three_strike_history.json"):
        if p.is_file():
            raw=p.read_bytes();data=json.loads(raw)
            if data.get("date")==day:
                rows=sorted(data["rows"],key=lambda x:x["time"])
                return rows,hashlib.sha256(raw).hexdigest()
    raise FileNotFoundError("OI_HISTORY_NOT_AVAILABLE")

def candle_trend(cut,asof,e,samples,seed,svc,return_prior=False):
    if seed is None:return (None,None) if return_prior else None
    # A later sample may not populate an earlier audit; only journal acquisitions
    # at or before the chosen quote's received time are visible.
    visible=[x for x in samples if x[0]<=asof]
    e.recent=visible[-8:]
    closes=[]
    start=cut.replace(hour=9,minute=18,second=0,microsecond=0)
    while start<=cut:
        e.recent=visible[-8:]
        body=e.body(start,asof)
        if not body:
            # If the feed contains only a short rolling candle tail, recover
            # the completed bar from an earlier *already available* sample.
            for sample in visible:
                if start<=sample[1]<=start+timedelta(minutes=3):
                    e.recent=[sample];body=e.body(start,asof)
                    if body:break
        if not body:return (None,None) if return_prior else None
        closes.append(body["close"]);start+=timedelta(minutes=3)
    current=trend_state(seed+closes)
    return (current,trend_state(seed+closes[:-1])) if return_prior else current

def run_day(repo,dbpath,day,svc,sh,q,seed_loader):
    original,history_hash=read_history(repo,day)
    journal=repo/"data/live-observation/hilega-directional-market-evidence-v1"/f"{day}.jsonl"
    seq,samples=journal_samples(journal,svc.stamp,sh.canonical)
    meta=read_observations(dbpath,day,svc.stamp)
    by_id={o["id"]:o for o in meta}
    eligible_meta=[o for o in meta if source_ok(o,day,svc.UNDERLYING)]
    if not eligible_meta:raise ValueError("NO_PCR_OBSERVATIONS")
    # A session with no post-cutoff spot sample cannot be treated as complete.
    if max(o["received"].astimezone(svc.IST).time() for o in eligible_meta)<time(15,15):
        raise ValueError("SESSION_NOT_COMPLETE_THROUGH_1515")
    try:
        warm,warm_evidence=seed_loader(repo,date.fromisoformat(day),source=None)
        seed=[b["close"] for b in warm]
    except (ValueError,FileNotFoundError,KeyError,TypeError) as exc:
        seed=None;warm_evidence={"error":str(exc)}
    e=sh.Evidence(journal);e.caught_up=True
    slots=[];coverage=Counter();g4_audit={}
    skips={v:Counter() for v in VARIANTS}
    positions={v:None for v in VARIANTS};trades={v:[] for v in VARIANTS}
    with closing(sqlite3.connect(dbpath.resolve().as_uri()+"?mode=ro",uri=True,timeout=20)) as db:
        db.execute("PRAGMA query_only=ON")
        db.execute("BEGIN")
        for i,r in enumerate(original):
            cut=svc.stamp(r["time"]).astimezone(svc.IST)
            o=by_id.get(r["observation_id"])
            if not o or not source_ok(o,day,svc.UNDERLYING):raise ValueError("ORIGINAL_SOURCE_MISSING")
            if not svc.row_e_entry_window(cut):continue
            coverage["entry_boundaries"]+=1
            first,pcr,pair=delays(cut,samples,meta,o["expiry"],day,svc.UNDERLYING,e,max_window=WINDOW)
            if not pair:
                coverage["no_causal_pair"]+=1
                g4_audit[cut.isoformat()]=dict(time=cut.isoformat(),status="NO_CAUSAL_PAIR")
                continue
            if o["recorded"]>pair["recorded"]:
                coverage["original_not_yet_recorded"]+=1
                g4_audit[cut.isoformat()]=dict(time=cut.isoformat(),status="ORIGINAL_NOT_YET_RECORDED")
                continue
            if i==0 or not (svc.stamp(original[i-1]["time"])+timedelta(minutes=3)==cut and original[i-1]["expiry"]==r["expiry"]):
                coverage["missing_previous"]+=1
                g4_audit[cut.isoformat()]=dict(time=cut.isoformat(),status="MISSING_PREVIOUS")
                continue
            # History slots may have been manually replaced. Do not use any
            # original history rows unavailable at this decision time.
            earlier=original[:i]
            if any(by_id.get(x["observation_id"],{}).get("recorded",pair["recorded"]+timedelta(seconds=1))>pair["recorded"] for x in earlier[-4:]):
                coverage["prior_not_available"]+=1
                g4_audit[cut.isoformat()]=dict(time=cut.isoformat(),status="PRIOR_NOT_AVAILABLE")
                continue
            raw=db.execute("SELECT snapshot FROM observations WHERE id=? AND session_date=?",(pair["id"],day)).fetchone()
            if not raw:raise ValueError("PAIR_SNAPSHOT_MISSING")
            snap=json.loads(raw[0]);body=pair["body"]
            row=svc.make_row(snap,pair["id"],cut,r["base"],earlier)
            trend,prior_trend=candle_trend(cut,pair["received"],e,samples,seed,svc,return_prior=True)
            previous=verified_ohlc(cut-timedelta(minutes=3),pair["received"],e,samples,svc,q)
            audit=dict(time=cut.isoformat(),status="CAUSAL_PAIR",observation_id=pair["id"],
                       delay_s=round((pair["recorded"]-cut).total_seconds(),3),spot=row["spot"],
                       pcr=row.get("pcr"),body=body,previous=previous,trend=trend,prior_trend=prior_trend,
                       setups={},admission={})
            g4_audit[cut.isoformat()]=audit
            coverage["causal_pairs"]+=1
            if trend and prior_trend:coverage["trend_ready"]+=1
            # Exact 13-record source and original expiry/contract identity logic.
            recs=q.records(db.execute,row,pair["recorded"].astimezone(svc.IST))
            ev_cache={}
            def quadrant_of(strike,side):
                k=(strike,side)
                if k not in ev_cache:ev_cache[k]=q.compare(recs,row,strike,side,pair["recorded"])
                return ev_cache[k]
            sig,net,flow=same_basket_signal(earlier[-3:]+[row],r["base"],svc,locked=True,include_changes=True)
            audit.update(signal=sig,net_oi=net,flow_changes=flow)
            if previous:coverage["g4_prior_candle_ready"]+=1
            # Audit both sides even when a common setup fails or cricket is absent.
            audit["quadrants"]={}
            for bull in (True,False):
                side="CE" if bull else "PE"
                ri=svc.candidate(row,bull,"ITM")
                wall=svc.wall_at(earlier[-1],"resistance" if bull else "support")
                wall_ev=quadrant_of(wall["strike"],side) if wall else {"quadrant":"UNAVAILABLE","reason":"MISSING_PREVIOUS_WALL"}
                other="PE" if bull else "CE"
                opposing=quadrant_of(wall["strike"],other) if wall else {"quadrant":"UNAVAILABLE","reason":"MISSING_PREVIOUS_WALL"}
                audit["quadrants"][side]=dict(itm=quadrant_of(ri["strike"],side),previous_wall=wall_ev,
                                             opposing_at_wall=opposing,wall_crossed=break_setup(row,earlier[-1],bull,svc),
                                             previous_wall_strike=wall["strike"] if wall else None,
                                             context_wall_distance=abs(row["spot"]-wall["strike"]) if wall else None)
            candidate,common=entry_common(row,earlier[-1],body,previous,sig,net,svc,quadrant_of)
            candidates={}
            for v,c in VARIANTS.items():
                why=common
                if candidate:
                    why=quadrant_gate(candidate,c["gate"],audit["quadrants"][candidate["side"]]) or "eligible"
                audit["setups"][v]=dict(reason=why,common_reason=common,
                    trigger=candidate.get("trigger_level") if candidate else None,
                    selected=candidate.get("continuation_setup") if candidate else None)
                if candidate and why=="eligible":
                    ri=dict(candidate,trend=trend,prior_trend=prior_trend,flow_changes=flow,
                            trend_rule="NONE",gate_rule=c["gate"],
                            wall_evidence=audit["quadrants"][candidate["side"]]["previous_wall"],
                            opposing_evidence=audit["quadrants"][candidate["side"]]["opposing_at_wall"])
                    if c["gate"].startswith("CONTEXT_"):
                        context=audit["quadrants"][candidate["side"]]
                        ri.update(context_wall_strike=context["previous_wall_strike"],
                                  context_wall_distance=context["context_wall_distance"])
                    pos=new_position(ri,row,body,pair,v,snap,svc,q)
                    if pos:candidates[v]=pos
                    else:
                        why="contract_identity_unavailable"
                        audit["setups"][v]["reason"]=why
                skips[v][why]+=1
            if candidates:slots.append((pair["recorded"],pair["id"],candidates))
        # Event-time replay using recorded observations, no synthetic intraminute path.
        # Exit checks precede fresh entries on the same observation, as in live worker.
        scheduled={ident:c for _,ident,c in slots}
        raw_events=db.execute("SELECT id,recorded_at,snapshot FROM observations WHERE session_date=? ORDER BY id",(day,))
        previous_time=None;longest_gap=0.0
        for ident,rec,raw in raw_events:
            if ident not in by_id or not source_ok(by_id[ident],day,svc.UNDERLYING):continue
            o=by_id[ident];at=svc.stamp(rec).astimezone(svc.IST)
            if not time(9,15)<=at.time()<=time(15,30):continue
            if o["received"]>o["recorded"] or (o["recorded"]-o["received"]).total_seconds()>120:continue
            if previous_time is not None:
                if at<previous_time:raise ValueError("OBSERVATION_RECORD_TIME_REGRESSION")
                if time(9,15)<=at.time()<=time(15,15):longest_gap=max(longest_gap,(at-previous_time).total_seconds())
            previous_time=at
            if not scheduled.get(ident) and not any(positions.values()):continue
            snap=json.loads(raw)
            try:spot,_=svc.unpack(snap)
            except (KeyError,TypeError,ValueError):continue
            for v,p in positions.items():
                if not p or ident<=p["observation_id"] or p["expiry"]!=snap["expiry"]:continue
                if at<=svc.stamp(p["entry_time"]) or o["received"]<=svc.stamp(p["last_spot_at"]):continue
                p["last_spot_at"]=o["received"].isoformat()
                price=sh.be30_exit_price(snap,p)
                closed=exit_update(p,spot,price,at,VARIANTS[v]["exit"])
                if closed:trades[v].append(closed);positions[v]=None
            for v,p in scheduled.get(ident,{}).items():
                if positions[v] is None:positions[v]=p;admitted="ENTRY_MODELED"
                else:skips[v]["active_position"]+=1;admitted="ACTIVE_POSITION"
                g4_audit[p["signal_time"]]["admission"][v]=admitted
    recorded={}
    ledger=repo/"data/live-observation/nifty-three-strike-oi"/f"row_f_shadow_{day}.json"
    if ledger.is_file():
        s=json.loads(ledger.read_text())
        for name,tlist in [("E",[t for t in s.get("trades",[]) if t.get("variant")=="E"]),
                           ("F",[t for t in s.get("trades",[]) if t.get("variant")=="F"]),
                           ("BE30",s.get("row_f_be30_shadow",{}).get("trades",[]))]:
            pts=[(t["exit_spot"]-t["entry_spot"])*(1 if t["side"]=="CE" else -1) for t in tlist]
            recorded[name]=dict(trades=len(pts),net_spot_points=round(sum(pts),4))
    return dict(day=day,history_sha256=history_hash,journal_records=seq,observations=len(meta),
                warmup_evidence=warm_evidence,coverage=dict(coverage,expected_entry_boundaries=91),max_recorded_gap_seconds=longest_gap,
                recorded_reference=recorded,skips={v:dict(c) for v,c in skips.items()},
                variants={v:summary(trades[v],int(positions[v] is not None)) for v in VARIANTS},
                trades=trades,unresolved=positions,g4_audit=g4_audit)

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--repo",type=Path,required=True)
    p.add_argument("--start",required=True);p.add_argument("--end",required=True)
    p.add_argument("--db",type=Path);a=p.parse_args()
    repo=a.repo.resolve();sys.path.insert(0,str(repo/"backend"))
    from market_lab import nifty_three_strike_oi_service_v1 as svc
    from market_lab import nifty_oi_row_f_shadow_v1 as sh
    from market_lab import nifty_oi_quadrant_v1 as q
    from market_lab.hilega_rsi_two_route_v1.data import seed
    start,end=date.fromisoformat(a.start),date.fromisoformat(a.end)
    if end<start or (end-start).days>31:raise ValueError("DATE_RANGE_LIMIT_31_DAYS")
    db=a.db or repo/"data/lab.db"
    days=[];skipped={}
    print("ROW_G_RESEARCH",MODEL,"WINDOW",WINDOW,"VARIANTS",len(VARIANTS))
    print("CONFIG",json.dumps(VARIANTS,sort_keys=True))
    print("SOURCE_SHA256",json.dumps({Path(m.__file__).name:hashlib.sha256(Path(m.__file__).read_bytes()).hexdigest() for m in (svc,sh,q)}))
    for i in range((end-start).days+1):
        day=str(start+timedelta(days=i))
        try:
            r=run_day(repo,db,day,svc,sh,q,seed)
        except (FileNotFoundError,ValueError,KeyError,TypeError,sqlite3.Error) as exc:
            skipped[day]=str(exc);print("SESSION_SKIPPED",day,repr(str(exc)),flush=True);continue
        if not r["coverage"].get("causal_pairs",0):
            skipped[day]="NO_CAUSAL_PAIRS";print("SESSION_SKIPPED",day,"NO_CAUSAL_PAIRS",flush=True);continue
        days.append(r)
        print("SESSION_RESULT",json.dumps({k:v for k,v in r.items() if k not in ("trades","unresolved","g4_audit")},separators=(",",":")),flush=True)
        for audit in r["g4_audit"].values():
            print("G8_DECISION",json.dumps(audit,separators=(",",":")))
        for model,ts in r["trades"].items():
            for t in ts:print("TRADE",json.dumps(t,separators=(",",":")))
        for model,pos in r["unresolved"].items():
            if pos:print("UNRESOLVED",json.dumps(pos,separators=(",",":")))
    if not days:raise SystemExit("NO_QUALIFIED_SESSIONS")
    print("AGGREGATE ALL ACCEPTED SESSIONS (not out-of-sample)")
    for v in VARIANTS:
        trades=[t for r in days for t in r["trades"][v]]
        unresolved=sum(r["unresolved"][v] is not None for r in days)
        print(v,json.dumps(summary(trades,unresolved),separators=(",",":")))
    matched=[r for r in days if r["coverage"].get("causal_pairs",0)>0 and r["coverage"].get("trend_ready",0)==r["coverage"]["causal_pairs"] and r["coverage"].get("g4_prior_candle_ready",0)==r["coverage"]["causal_pairs"]]
    print("AGGREGATE MATCHED TREND AND PRIOR CANDLE COVERAGE",json.dumps([r["day"] for r in matched]))
    for v in VARIANTS:
        if matched:print("MATCHED",v,json.dumps(summary([t for r in matched for t in r["trades"][v]],sum(r["unresolved"][v] is not None for r in matched))))
    print("SESSIONS_SKIPPED",json.dumps(skipped))
    print("RESEARCH_ONLY: source-pair lower-bound timing; actual worker processing unmodeled; sampled exits; no costs/slippage; option points not guaranteed tradable fills. No live orders or writes.")
    print("G8_CONTEXT_WALL_QUADRANT_REPLAY_COMPLETE")
    print("ROW_G8_READ_ONLY_REPLAY_COMPLETE")
if __name__=="__main__":main()

