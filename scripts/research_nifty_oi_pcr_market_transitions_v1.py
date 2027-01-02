"""Price-only regime transitions and PCR selection: retrospective research only."""
import argparse
from collections import Counter, defaultdict
from contextlib import closing
from datetime import date, timedelta
import hashlib
import json
import math
from pathlib import Path
from statistics import median, mean
import sys

sys.path.insert(0,str(Path(__file__).resolve().parent))
import research_nifty_oi_mrpe_three_strike_pcr_v1 as pcr
import research_nifty_oi_pcr_transition_windows_v1 as windows
from research_nifty_oi_mrpe_three_strike_pcr_v1 import (
    audit, candidate, core, day_rows, dependencies, need, safe_out, write_atomic,
)
MODEL="PCR_MARKET_TRANSITIONS_RESEARCH_V1"
WINDOW_PIN="fbdd19c0ecc6ce3bb9e7e192fbbcd88facd876e3efa9b9d4a35461929fe64337"
PCR_PIN="0facb5cf91500941e038a3ae5b92f57999301a262c0b01fb6a2ca14daf5e02d5"
STEP=timedelta(minutes=3)
UP,DOWN,FLAT,MIXED,UNKNOWN,CONFLICT="BULLISH","BEARISH","SIDEWAYS","MIXED","UNAVAILABLE","CONFLICT"
DIRECTIONS=(UP,DOWN)
REGIMES=(UP,DOWN,FLAT)
VARIANTS=("LADDER_LEVEL_STRICT","LADDER_RAW_MOMENTUM","LADDER_MATCHED_MOMENTUM",
          "OPEN_FIXED_LEVEL","OPEN_FIXED_MATCHED_MOMENTUM",
          "ATM_LEVEL","ATM_RAW_MOMENTUM","ATM_MATCHED_MOMENTUM",
          "PRIOR_WALL_MATCHED_MOMENTUM","LOCKED_WALL_MATCHED_MOMENTUM",
          "LOCKED_WALL_LEVEL","LOCKED_WALL_LEVEL_AND_MOMENTUM")
PRICE_PROFILES={"PRIMARY":{"trend":25,"efficiency":.60,"sideways":15,"chop":.35},
                "SENSITIVITY_20":{"trend":20,"efficiency":.55,"sideways":12,"chop":.30},
                "SENSITIVITY_30":{"trend":30,"efficiency":.65,"sideways":18,"chop":.40}}

def load(p):return json.loads(p.read_text())
def time(r):return candidate.stamp(r["time"])
def connected(a,b):return time(b)-time(a)==STEP and a["expiry"]==b["expiry"]
def continuous(rs):return bool(rs) and all(connected(a,b) for a,b in zip(rs,rs[1:]))
def sign_level(x):return UNKNOWN if x is None else UP if x>1 else DOWN if x<1 else MIXED

def momentum(xs):
    if len(xs)!=4 or any(x is None for x in xs):return UNKNOWN
    ds=[b-a for a,b in zip(xs,xs[1:])]
    return UP if pcr.directional_flow(ds,1)=="PASS" else DOWN if pcr.directional_flow(ds,-1)=="PASS" else MIXED

def pair_direction(bull,bear):
    if UNKNOWN in (bull,bear):return UNKNOWN
    a,b=bull==UP,bear==DOWN
    return CONFLICT if a and b else UP if a else DOWN if b else MIXED

def level_momentum(v):
    a,b=sign_level(v["ratio"]),v["momentum"]
    return UNKNOWN if UNKNOWN in (a,b) else a if a==b and a in DIRECTIONS else MIXED

def raw_regime(history,profile):
    if len(history)<6:return UNKNOWN,None,None
    close=[r["body"]["close"] for r in history[-6:]]
    net=close[-1]-close[0]
    path=sum(abs(b-a) for a,b in zip(close,close[1:]))
    eff=abs(net)/path if path else 0
    if abs(net)>=profile["trend"] and eff>=profile["efficiency"]:
        state=UP if net>0 else DOWN
    elif abs(net)<=profile["sideways"] or eff<=profile["chop"]:state=FLAT
    else:state=MIXED
    return state,net,eff

def price_reference(rows,profile):
    """Independent causal OHLC state; no OI fields. Two consecutive raw states."""
    hist=[];stable=None;last_raw=None;streak=0;events=[];states=[]
    pending=None;breakouts=[]
    for i,row in enumerate(rows):
        if i and not connected(rows[i-1],row):
            if pending:
                pending["outcome"]="INCOMPLETE_GAP";breakouts.append(pending);pending=None
            hist=[];stable=None;last_raw=None;streak=0
        # Breakout reference uses prior five complete candles and previously confirmed range.
        if pending:
            c=row["body"]["close"]
            inside=c<=pending["boundary"] if pending["direction"]==UP else c>=pending["boundary"]
            if inside or i-pending["index"]==3:
                pending.update(outcome="FAILED_RETURN" if inside else "HELD_9M",
                               resolution_time=row["time"],resolution_index=i)
                breakouts.append(pending);pending=None
        if pending is None and len(hist)>=5 and stable==FLAT:
            prior=hist[-5:]
            hi=max(r["body"]["high"] for r in prior);lo=min(r["body"]["low"] for r in prior)
            c=row["body"]["close"];pc=prior[-1]["body"]["close"]
            direction=UP if c>hi+2 and pc<=hi else DOWN if c<lo-2 and pc>=lo else None
            if direction:
                pending=dict(index=i,time=row["time"],available_at=row["available_at"],direction=direction,
                             boundary=hi if direction==UP else lo,prior_high=hi,prior_low=lo)
        hist=(hist+[row])[-6:]
        raw,net,eff=raw_regime(hist,profile)
        streak=streak+1 if raw==last_raw else 1;last_raw=raw
        if raw in REGIMES and streak>=2 and raw!=stable:
            if stable is not None:
                events.append(dict(old=stable,new=raw,type=stable+"_TO_"+raw,onset_index=i-1,
                    onset_time=rows[i-1]["time"],confirm_index=i,confirm_time=row["time"],
                    available_at=row["available_at"],net=net,efficiency=eff))
            stable=raw
        states.append(dict(raw=raw,stable=stable,net=net,efficiency=eff))
    if pending:
        pending["outcome"]="INCOMPLETE_END";breakouts.append(pending)
    return states,events,breakouts

def causal_pcr(rows,tl,wall_events,base):
    """Calculate raw and matched PCR from identical rows; wall lock uses observed breaks."""
    _,grouped=candidate.joined(tl,wall_events)
    hist=[];raw_history=defaultdict(list);prev_sets={};prev=None;locks={};out=[]
    for i,(r,t) in enumerate(zip(rows,tl)):
        need(all(r[k]==t[k] for k in ("time","available_at","observation_id","expiry"))
             and r["quote_spot"]==t["spot"],"ROW_IDENTITY")
        if i and not connected(rows[i-1],r):
            hist=[];raw_history.clear();prev_sets={};prev=None;locks={}
        hist=(hist+[r])[-4:]
        atm=math.floor(r["quote_spot"]/50+.5)*50
        prior={UP:windows.wall_of_previous(prev,"CHHAT"),DOWN:windows.wall_of_previous(prev,"FARSH")}
        at=time(r)
        for d,l in list(locks.items()):
            if at-l["at"]>timedelta(minutes=30) or not all(core.same_keys([l["row"],r],k) for k in pcr.basket(l["wall"])):
                locks.pop(d)
        evs=grouped.get(at,[])
        for e in evs:
            if e["kind"] in ("FAILED_ROLE_REVERSAL","RETEST_EXPIRED"):
                for d,l in list(locks.items()):
                    if l["wall"]==e["wall"] and e.get("break_at")==l["time"]:locks.pop(d)
        for d,kind in ((UP,"CHHAT_TOOTA"),(DOWN,"FARSH_TOOTA")):
            found=[e for e in evs if e["kind"]==kind]
            if found:
                e=min(found,key=lambda x:(abs(x["wall"]-t["spot"]),x["wall"]))
                other=DOWN if d==UP else UP
                if other in locks and locks[other]["wall"]==e["wall"]:locks.pop(other)
                locks[d]=dict(wall=e["wall"],at=at,time=e["time"],row=r)
        selected={d:locks[d]["wall"] if d in locks else prior[d] for d in DIRECTIONS}
        sets=dict(LADDER=tuple(sorted(core.near(r))),FIXED=(base,base+50,base+100),
                  ATM=pcr.basket(atm),PRIOR_BULL=windows.basket_at(prior[UP]),
                  PRIOR_BEAR=windows.basket_at(prior[DOWN]),LOCK_BULL=windows.basket_at(selected[UP]),
                  LOCK_BEAR=windows.basket_at(selected[DOWN]))
        f={k:windows.measure(hist,v,prev_sets.get(k)) for k,v in sets.items()}
        need(f["LADDER"]["ratio"]==t["pcr"],"LADDER_REFERENCE_IDENTITY")
        net=audit.basket_net([r],base)
        need((audit.lakh(net[0]) if net else None)==t["net_oi_lakh"],"NET_REFERENCE_IDENTITY")
        for k,v in f.items():raw_history[k]=(raw_history[k]+[v["ratio"]])[-4:]
        sig=dict(zip(VARIANTS,(
            sign_level(f["LADDER"]["ratio"]),momentum(raw_history["LADDER"]),f["LADDER"]["momentum"],
            sign_level(f["FIXED"]["ratio"]),f["FIXED"]["momentum"],
            sign_level(f["ATM"]["ratio"]),momentum(raw_history["ATM"]),f["ATM"]["momentum"],
            pair_direction(f["PRIOR_BULL"]["momentum"],f["PRIOR_BEAR"]["momentum"]),
            pair_direction(f["LOCK_BULL"]["momentum"],f["LOCK_BEAR"]["momentum"]),
            pair_direction(sign_level(f["LOCK_BULL"]["ratio"]),sign_level(f["LOCK_BEAR"]["ratio"])),
            pair_direction(level_momentum(f["LOCK_BULL"]),level_momentum(f["LOCK_BEAR"])))))
        out.append(dict(time=r["time"],available_at=r["available_at"],expiry=r["expiry"],
            observation_id=r["observation_id"],spot=r["quote_spot"],body=r["body"],opening_net_lakh=t["net_oi_lakh"],
            prior_walls=prior,selected_walls=selected,lock_origins={d:l["time"] for d,l in locks.items()},
            features=f,signals=sig,legacy_ladder_gate=dict(bull=f["LADDER"].get("legacy_bullish_gate"),
                bear=f["LADDER"].get("legacy_bearish_gate"))))
        prev=t;prev_sets=sets
    need(len(out)==len(rows)==len(tl),"ROW_COUNT")
    return out

def episode_starts(rows,variant):
    """Fresh directional or mixed episodes; never create a fresh alert after an evidence gap."""
    starts=set()
    for i,r in enumerate(rows):
        if i==0 or not connected(rows[i-1],r):continue
        a,b=rows[i-1]["signals"][variant],r["signals"][variant]
        if a!=UNKNOWN and b!=a and b in (*DIRECTIONS,MIXED):starts.add(i)
    return starts

def around(rows,i,n_before,n_after):
    start=i-n_before;end=i+n_after+1
    return list(range(start,end)) if start>=0 and end<=len(rows) and continuous(rows[start:end]) else []

def event_eval(rows,events,variant,starts):
    result=[]
    for e in events:
        i=e["onset_index"];wanted=MIXED if e["new"]==FLAT else e["new"]
        # Fixed complete windows; missing boundaries never treated as missed signals.
        ix=around(rows,i,5,5)
        before=[j for j in ix if j<=i];after=[j for j in ix if j>i]
        known=bool(ix) and all(rows[j]["signals"][variant]!=UNKNOWN for j in ix)
        hit=[j for j in before if j in starts and rows[j]["signals"][variant]==wanted]
        late=[j for j in after if j in starts and rows[j]["signals"][variant]==wanted]
        result.append(dict(**e,variant=variant,window_complete=bool(ix),known=known,
            at_onset=rows[i]["signals"][variant],at_confirmation=rows[e["confirm_index"]]["signals"][variant],
            pre_active=any(rows[j]["signals"][variant]==wanted for j in before),
            early_lead_min=3*(i-hit[0]) if hit else None,
            late_delay_min=3*(late[0]-i) if late else None,
            # Separate matched level vs legacy gate permissiveness, not an exclusive direction signal.
            legacy_gate_at_onset=rows[i]["legacy_ladder_gate"].get("bull" if e["new"]==UP else "bear") if e["new"] in DIRECTIONS else None))
    return result

def alert_eval(rows,states,events,variant,starts):
    result=[]
    tmap={time(r):r for r in rows}
    for i in sorted(starts):
        direction=rows[i]["signals"][variant]
        if direction not in DIRECTIONS:continue
        # Already established direction is continuation, not a transition forecast.
        if states[i]["stable"]==direction:
            status="ALREADY_TRENDING"
        elif states[i]["stable"] is None or not around(rows,i,0,5):
            status="INCOMPLETE"
        else:
            # Onset may have occurred on the preceding bar (confirmation not yet known):
            # match a confirmation now or within five bars; no lookahead in alert generation.
            match=[e for e in events if e["new"]==direction and i<=e["confirm_index"]<=i+5]
            status="TRANSITION_WITHIN_15M" if match else "NO_TRANSITION_WITHIN_15M"
        result.append(dict(index=i,time=rows[i]["time"],direction=direction,status=status,
                           price_regime=states[i]["stable"],forward={str(h):candidate.forward(tmap,time(rows[i]),
                            rows[i]["expiry"],rows[i]["spot"],1 if direction==UP else -1,h) for h in (15,30)}))
    return result

def break_eval(rows,breakouts,variant):
    return [dict(**e,signal_at_break=rows[e["index"]]["signals"][variant],
        aligned=rows[e["index"]]["signals"][variant]==e["direction"]) for e in breakouts]

def distortions(rows,key):
    xs=[r["features"][key] for r in rows]
    comp=[x for x in xs if x["delta3_raw"] is not None and x["delta3_matched"] is not None
          and x["basket_shift_effect"] is not None]
    changed=[x for x in comp if x["basket_changed"]]
    sign=lambda x:1 if x>0 else -1 if x<0 else 0
    return dict(comparable=len(comp),changed=len(changed),
        sign_disagreement=sum(sign(x["delta3_raw"])!=sign(x["delta3_matched"]) for x in comp),
        strict_direction_reversal=sum(x["delta3_raw"]*x["delta3_matched"]<0 for x in comp),
        changed_abs_shift=[abs(x["basket_shift_effect"]) for x in changed])

def summarize(sessions,profile):
    all_events=[(s,ev) for s in sessions for ev in s["profiles"][profile]["events"]]
    price_counts=dict(Counter(ev["type"] for _,ev in all_events))
    out=dict(sessions=len(sessions),price_transitions=price_counts,variants={},distortion={})
    for v in VARIANTS:
        allr=[(s["label"],x) for s in sessions for x in s["profiles"][profile]["variants"][v]["events"]]
        aa=[x for s in sessions for x in s["profiles"][profile]["variants"][v]["alerts"]]
        bb=[x for s in sessions for x in s["profiles"][profile]["variants"][v]["breakouts"]]
        # Same reference event subset across variants: complete pre/post coverage for every method.
        common={(s["label"],e["onset_index"]) for s in sessions
            for j,e in enumerate(s["profiles"][profile]["variants"][v]["events"])
            if all(s["profiles"][profile]["variants"][w]["events"][j]["known"] for w in VARIANTS)}
        def evstats(rs):
            known=[(d,x) for d,x in rs if x["known"]]
            early=[(d,x) for d,x in known if x["early_lead_min"] is not None]
            late=[(d,x) for d,x in known if x["early_lead_min"] is None and x["late_delay_min"] is not None]
            by=defaultdict(list)
            for d,x in known:by[d].append(x["early_lead_min"] is not None)
            return dict(total=len(rs),known=len(known),early=len(early),late_only=len(late),
                missed=len(known)-len(early)-len(late),active_onset=sum(x["at_onset"]==(MIXED if x["new"]==FLAT else x["new"]) for _,x in known),
                pre_active=sum(x["pre_active"] for _,x in known),
                early_and_active_onset=sum(x["early_lead_min"] is not None and x["at_onset"]==(MIXED if x["new"]==FLAT else x["new"]) for _,x in known),
                median_early_lead=median(x["early_lead_min"] for _,x in early) if early else None,
                median_late_delay=median(x["late_delay_min"] for _,x in late) if late else None,
                median_daily_early_rate=median(mean(vals) for vals in by.values()) if by else None)
        # Event coverage and false-alert rates separated from ongoing trends.
        bytype={}
        for k in sorted(price_counts):
            rs=[(d,x) for d,x in allr if x["type"]==k]
            bytype[k]=evstats(rs)
        alerts=dict(Counter(a["status"] for a in aa))
        eligible=[a for a in aa if a["status"] in ("TRANSITION_WITHIN_15M","NO_TRANSITION_WITHIN_15M")]
        breaks={}
        for status in ("HELD_9M","FAILED_RETURN","INCOMPLETE_GAP","INCOMPLETE_END"):
            rr=[x for x in bb if x["outcome"]==status]
            valid=[x for x in rr if x["signal_at_break"]!=UNKNOWN]
            breaks[status]=dict(total=len(rr),known=len(valid),aligned=sum(x["aligned"] for x in valid))
        def alert_forward(rs):
            metrics={}
            for h in (15,30):
                good=[x["forward"][str(h)] for x in rs if x["forward"][str(h)]["status"]=="COMPLETE"]
                metrics[str(h)]=dict(complete=len(good),positive=sum(x["terminal"]>0 for x in good),
                    **{"median_"+k:median(x[k] for x in good) if good else None for k in ("terminal","mfe","mae")})
            return metrics
        out["variants"][v]=dict(directional=evstats([(d,x) for d,x in allr if x["new"] in DIRECTIONS]),
            sideways=evstats([(d,x) for d,x in allr if x["new"]==FLAT]),
            common_directional=evstats([(d,x) for d,x in allr if x["new"] in DIRECTIONS and (d,x["onset_index"]) in common]),
            bytype=bytype,alerts=alerts,alert_known=len(eligible),
            alert_hits=sum(a["status"]=="TRANSITION_WITHIN_15M" for a in eligible),
            alert_forward=alert_forward(eligible),alerts_by_direction={d:dict(Counter(a["status"] for a in aa if a["direction"]==d)) for d in DIRECTIONS},
            price_range_breakouts=breaks)
    legacy=[x["legacy_gate_at_onset"] for s in sessions for x in s["profiles"][profile]["variants"][VARIANTS[0]]["events"] if x["new"] in DIRECTIONS]
    out["legacy_gate_at_directional_onset"]=dict(total=len(legacy),known=sum(x is not None for x in legacy),passed=sum(x is True for x in legacy))
    for k in ("LADDER","ATM","FIXED","LOCK_BULL","LOCK_BEAR"):
        ds=[s["distortion"][k] for s in sessions]
        shifts=[x for d in ds for x in d["changed_abs_shift"]]
        out["distortion"][k]=dict(**{k:sum(d[k] for d in ds) for k in
            ("comparable","changed","sign_disagreement","strict_direction_reversal")},
            median_abs_shift=median(shifts) if shifts else None)
    return out

def session(label,mode,base,rows,tl,events):
    comp=causal_pcr(rows,tl,events,base)
    starts={v:episode_starts(comp,v) for v in VARIANTS}
    profiles={}
    for name,profile in PRICE_PROFILES.items():
        states,trans,breaks=price_reference(rows,profile)
        variants={v:dict(events=event_eval(comp,trans,v,starts[v]),alerts=alert_eval(comp,states,trans,v,starts[v]),
                         breakouts=break_eval(comp,breaks,v)) for v in VARIANTS}
        profiles[name]=dict(states=states,events=trans,breakouts=breaks,variants=variants)
    return dict(label=label,mode=mode,base=base,rows=comp,profiles=profiles,
                distortion={k:distortions(comp,k) for k in ("LADDER","ATM","FIXED","LOCK_BULL","LOCK_BEAR")})

def self_test():
    from datetime import datetime
    t=datetime.fromisoformat("2026-12-31T10:00:00+05:30")
    prices=[100,101,100,101,100,101,100,101,112,123,134,145,156,167,165,166,165,166,165,166,165]
    rows=[dict(time=(t+i*STEP).isoformat(),available_at=(t+i*STEP+timedelta(seconds=30)).isoformat(),
               expiry="x",spot=x,body=dict(open=x,high=x+1,low=x-1,close=x)) for i,x in enumerate(prices)]
    states,ev,br=price_reference(rows,PRICE_PROFILES["PRIMARY"])
    need(any(x["type"]==FLAT+"_TO_"+UP for x in ev),"PRICE_TRANSITION_TEST")
    need(any(x["type"]==UP+"_TO_"+FLAT for x in ev),"PRICE_SIDEWAYS_TEST")
    need(all(x["confirm_index"]==x["onset_index"]+1 for x in ev),"CONFIRMATION_CAUSAL")
    for i in range(1,len(rows)+1):
        ss,ee,_=price_reference(rows[:i],PRICE_PROFILES["PRIMARY"])
        need(ss==states[:i] and ee==[x for x in ev if x["confirm_index"]<i],"PRICE_PREFIX_TEST")
    need(br and br[0]["outcome"]=="HELD_9M","RANGE_BREAK_TEST")
    for r in rows:r["signals"]={v:MIXED for v in VARIANTS};r["legacy_ladder_gate"]={"bull":True,"bear":True}
    i=ev[0]["onset_index"]-1
    for r in rows[i:i+3]:r["signals"][VARIANTS[0]]=UP
    starts=episode_starts(rows,VARIANTS[0]);need(i in starts,"FRESH_ALERT_TEST")
    e=event_eval(rows,ev,VARIANTS[0],starts)[0]
    need(e["known"] and e["early_lead_min"]==3,"LEAD_TEST")
    need(momentum([1,1.1,1.2,1.15])==UP and momentum([1,1.1,None,1.2])==UNKNOWN,"MOMENTUM_TEST")
    need(pair_direction(UP,DOWN)==CONFLICT and pair_direction(UP,UNKNOWN)==UNKNOWN,"WALL_CONFLICT_TEST")
    al=alert_eval(rows,states,ev,VARIANTS[0],starts)
    need(al and al[0]["status"]=="TRANSITION_WITHIN_15M" and al[0]["forward"]["15"]["status"]=="COMPLETE","ALERT_TEST")
    # Causal wall lock: prior known wall before break, preserve broken wall despite next resistance.
    rr=[];tl=[]
    for i in range(5):
        q=dict(time=(t+i*STEP).isoformat(),available_at=(t+i*STEP+timedelta(seconds=30)).isoformat(),
            observation_id=i,expiry="x",quote_spot=200+i,body=dict(open=200,high=205,low=199,close=200+i),
            legs={k:dict(keys=[f"C{k}",f"P{k}"],call_oi=100,put_oi=100+i*10,
                call_chg=10,put_chg=10+i) for k in (100,150,200,250,300)})
        rr.append(q)
        tl.append(dict(time=q["time"],available_at=q["available_at"],observation_id=i,expiry="x",spot=q["quote_spot"],
            net_oi_lakh=audit.lakh(audit.basket_net([q],150)[0]),pcr=pcr.ratio(q,tuple(core.near(q))),
            wall_levels=[dict(role="CHHAT",wall=250 if i<2 else 300)]))
    wall=[dict(tl[2],kind="CHHAT_TOOTA",wall=250)]
    oo=causal_pcr(rr,tl,wall,150)
    need(oo[3]["prior_walls"][UP]==300 and oo[3]["selected_walls"][UP]==250,"WALL_LOCK_TEST")
    need(oo[3]["features"]["LOCK_BULL"]["momentum"]==UP,"WALL_MOMENTUM_TEST")
    need(causal_pcr(rr[:4],tl[:4],wall,150)==oo[:4],"PCR_PREFIX_TEST")
    print("PCR_MARKET_TRANSITIONS_SELF_TEST_PASS",flush=True)

def reconcile_hist(source,wall,base,rows,tl,events):
    need(source["base"]==base and wall["paired_boundaries"]==len(rows) and source["baseline_identity"] is True
         and wall["baseline_identity"] is True,"REFERENCE_BASE_COVERAGE")
    got=candidate.replay(tl,events)["sequences"]
    expected=wall["sequences"]
    def signature(s):
        return tuple(s[k] for k in ("expiry","wall","direction","break_time","break_available_at","break_id",
                                  "break_net_lakh","break_sign_state","terminal_status"))+tuple(
                     (s[k]["time"],s[k]["available_at"],s[k]["observation_id"]) if s[k] else None for k in ("retest","role_flip"))
    need([signature(s) for s in got]==[signature(s) for s in expected],"HISTORICAL_WALL_IDENTITY")
    ix={r["time"]:r for r in rows}
    for r in source["events"]:
        q=ix[r["time"]]
        need(q["observation_id"]==r["observation_id"] and q["available_at"]==r["available_at"] and q["expiry"]==r["expiry"]
             and q["quote_spot"]==r["spot"] and pcr.ratio(q,tuple(core.near(q)))==r["features"]["full_level"],
             "HISTORICAL_PCR_EVENT_IDENTITY")

def main():
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--self-test",action="store_true")
    for arg in ("repo","historical-pcr","historical-wall","dec31-audit","jan01-audit","report"):ap.add_argument("--"+arg,type=Path)
    a=ap.parse_args()
    need(hashlib.sha256(Path(pcr.__file__).read_bytes()).hexdigest()==PCR_PIN and
         hashlib.sha256(Path(windows.__file__).read_bytes()).hexdigest()==WINDOW_PIN,"SOURCE_PIN")
    pcr.verify();windows.self_test();self_test()
    if a.self_test:return
    need(all((a.repo,a.historical_pcr,a.historical_wall,a.dec31_audit,a.jan01_audit,a.report)),"ARGUMENTS")
    repo=a.repo.resolve();out=a.report.resolve();safe_out(repo,out)
    hs=load(a.historical_pcr/"summary.json");ws=load(a.historical_wall/"summary.json")
    for s,model in ((hs,pcr.MODEL),(ws,pcr.qualification.MODEL)):
        need(s["model"]==model and s["broker_execution_enabled"] is False and s["engine_changed"] is False and not s["excluded"],"REFERENCE_PROVENANCE")
    days=hs["qualified"]
    need(hs["scope"]=="historical" and days==ws["qualified"] and len(days)==50 and days==sorted(set(days))
         and days[-2:]==["2026-12-29","2026-12-30"] and all(date.fromisoformat(d).isoformat()==d for d in days),"REFERENCE_COHORT")
    d=load(a.dec31_audit);j=load(a.jan01_audit)
    need(d["day"]=="2026-12-31" and d["discovery_only"] is True and j["day"]=="2027-01-01"
         and j["live_candle_availability_verified"] is False,"DISCOVERY_PROVENANCE")
    deps=dependencies(repo);common,svc=deps[:2]
    out.mkdir(parents=True,exist_ok=False);results={}
    def record(label,mode,base,rows,tl,events):
        result=session(label,mode,base,rows,tl,events)
        write_atomic(out/(label+".json"),result)
        # Keep summary evidence only; per-boundary records are already written.
        result.pop("rows");results[label]=result
        print("TRANSITION_SESSION",label,json.dumps(dict(paired=len(rows),
            transitions=dict(Counter(e["type"] for e in result["profiles"]["PRIMARY"]["events"])),
            price_breakouts=dict(Counter(e["outcome"] for e in result["profiles"]["PRIMARY"]["breakouts"])))),flush=True)
    for day in days:
        base,rows,cov=day_rows(repo,day,deps)
        tl,events,_=audit.timeline(rows,base,svc.cricket)
        s=load(a.historical_pcr/(day+".json"));w=load(a.historical_wall/(day+".json"))
        need(s["coverage"]==cov and w["coverage"]==cov,"HISTORICAL_COVERAGE_IDENTITY")
        reconcile_hist(s,w,base,rows,tl,events)
        record(day,"CONTEMPORANEOUS_VERIFIED",base,rows,tl,events)
    cases={"2026-12-31":(d,d["opening_base"],"CONTEMPORANEOUS_VERIFIED")}
    for n in (0,30,45):cases[f"2027-01-01_LATENCY_{n}"]=(j["all_latency_runs"][str(n)],j["opening_base"],f"RECOVERED_HYPOTHETICAL_{n}S")
    with closing(common.connect(repo/"data/lab.db")) as db:
        db.execute("PRAGMA query_only=ON");need(db.execute("PRAGMA query_only").fetchone()[0]==1,"READ_ONLY_REQUIRED");db.execute("BEGIN")
        for label,(rep,base,mode) in cases.items():
            rows=[]
            for t in rep["timeline"]:
                rec=db.execute("SELECT snapshot FROM observations WHERE session_date=? AND id=?",(label[:10],t["observation_id"])).fetchone()
                need(rec is not None,"OBSERVATION_MISSING")
                snap=json.loads(rec[0]);spot,strikes=svc.unpack(snap)
                need(spot==t["spot"] and snap["expiry"]==t["expiry"],"SNAPSHOT_IDENTITY")
                rows.append(dict(time=t["time"],available_at=t["available_at"],observation_id=t["observation_id"],expiry=t["expiry"],
                    quote_spot=spot,body=t["body"],legs=audit.legs(snap,strikes)))
            record(label,mode,base,rows,rep["timeline"],rep["wall_events"])
    splits=dict(HISTORICAL_48=days[:-2],EARLY_24=days[:24],LATE_24=days[24:-2],REFERENCE_29_30=days[-2:])
    splits.update({k:[k] for k in cases})
    cohorts={k:{p:summarize([results[x] for x in ds],p) for p in PRICE_PROFILES} for k,ds in splits.items()}
    write_atomic(out/"summary.json",dict(model=MODEL,qualified=list(results),profiles=PRICE_PROFILES,cohorts=cohorts,
        observation_only=True,engine_changed=False,broker_execution_enabled=False,auto_promotion=False,
        notes=["Price-only reference: five 3m close-to-close changes, direction and path efficiency; two consecutive raw regimes confirm. First known regime is not a transition. Gaps/expiry reset. Mixed retains last confirmed state.",
               "Predeclared profile thresholds and two sensitivity profiles used without tuning. The onset is one bar before confirmation; lead is retrospective relative to onset, not price prediction proof.",
               "Fresh PCR episodes from known previous state only. Pre/-15m to onset and post/+15m require complete time grid and available signals. Sideways proxy is MIXED, not proof of range. Ongoing directional signals counted separately.",
               "False-transition alerts: new PCR direction when price stable regime is different, no matching confirmed price transition within next 15m; already trending and incomplete excluded. Actual continued moves can occur without reference transition.",
               "Price-only range breakout uses preceding five bars' high/low, previously stable sideways and close beyond by >2 points; fails if close returns within next 9m, otherwise held; no future use at breakout. Overlapping attempts prohibited until resolution.",
               "Raw momentum uses moving memberships; matched uses current exact contracts throughout preceding 9m. Wall lock starts on observed break and retained up to 30m or matching invalidation; otherwise prior established wall. Both directional wall inputs required; conflict distinct from mixed.",
               "Historical cohorts retrospective and discovery latency scenarios never pooled. No realized option P&L or live changes."]))
    for label,profiles in cohorts.items():
        for p,summary in profiles.items():
            print("TRANSITION_REFERENCE",label,p,json.dumps(dict(sessions=summary["sessions"],price_transitions=summary["price_transitions"])),flush=True)
            if p!="PRIMARY" and label not in ("HISTORICAL_48",):continue
            print("LEGACY_GATE_COVERAGE",label,p,json.dumps(summary["legacy_gate_at_directional_onset"]),flush=True)
            for v,x in summary["variants"].items():
                print("TRANSITION_VARIANT",label,p,v,json.dumps({k:x[k] for k in ("directional","sideways","common_directional","alerts","alert_known","alert_hits","alert_forward","price_range_breakouts")},separators=(",",":")),flush=True)
            if label=="HISTORICAL_48" and p=="PRIMARY":
                for v,x in summary["variants"].items():
                    print("TRANSITION_BY_TYPE",label,p,v,json.dumps(x["bytype"],separators=(",",":")),flush=True)
        print("PCR_BASKET_DISTORTION",label,json.dumps(profiles["PRIMARY"]["distortion"],separators=(",",":")),flush=True)
    for label in cases:
        for e in results[label]["profiles"]["PRIMARY"]["events"]:
            print("DISCOVERY_PRICE_TRANSITION",label,json.dumps(e,separators=(",",":")),flush=True)
    print("PCR_MARKET_TRANSITIONS_RESEARCH_COMPLETE",out,flush=True)
if __name__=="__main__":main()
