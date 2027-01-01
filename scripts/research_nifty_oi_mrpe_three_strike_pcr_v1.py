"""Frozen ACK / wall-event PCR feature ablation; read-only retrospective research."""
import argparse
from collections import Counter, defaultdict
from datetime import date, timedelta
import hashlib
import json
import math
from pathlib import Path
import sqlite3
from statistics import mean, median
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
import nifty_oi_mp001_ack_qualified_core_v1 as core
import research_nifty_oi_mp002_qualification_v1 as mirror
import research_nifty_oi_wall_net_conflict_qualification_v1 as qualification
import research_nifty_oi_wall_net_conflict_v1 as candidate
import audit_nifty_oi_session_v1 as audit
import audit_nifty_oi_jan01_recovered_v1 as recovered
from research_nifty_oi_mp001_ack_qualified_v1 import day_rows
from research_nifty_oi_mp001_v1 import dependencies, safe_out, write_atomic

MODEL = "MRPE_THREE_STRIKE_PCR_ABLATION_V1"
VARIANTS = ("V0_BASELINE", "V1_FULL_LEVEL", "V2_OPEN_FIXED_LEVEL",
            "V3_ACK_ATM_LEVEL", "V4_ACK_WALL_LEVEL", "V5_WALL_MOMENTUM",
            "V6_WALL_MOMENTUM_FULL_MATCHED_FLOW")
STEP = core.STEP
HORIZONS = candidate.HORIZONS
PINS = {
    "research_nifty_oi_mp001_v1.py": "8869e4ccf728def9259cda683aa8279f4639c0b8737521b1ff8ee61f96ae777f",
    "research_nifty_oi_wall_net_conflict_qualification_v1.py": "a1011204480334dec0cd5987ff965832b79688d7f8171e7a9febb443f1c538b3",
    "audit_nifty_oi_jan01_recovered_v1.py": "ee415b9c1a7e77c11c3ac255291dcc8a963c7739677f985180baf7c98eba6df0",
}
def need(ok, reason):
    if not ok:
        raise ValueError(reason)

def verify():
    for name, h in PINS.items():
        need(hashlib.sha256((Path(__file__).resolve().parent / name).read_bytes()).hexdigest() == h, "SOURCE_PIN:" + name)
    qualification.verify()
    recovered.pins()

def stamp(r):
    return candidate.stamp(r["time"])

def contiguous(rows):
    return bool(rows) and all(
        stamp(b)-stamp(a)==STEP and a["expiry"]==b["expiry"]
        and candidate.stamp(a["available_at"])<candidate.stamp(b["available_at"])
        for a,b in zip(rows,rows[1:]))

def basket(center):
    return (center-50,center,center+50)

def freeze(row, base, wall):
    # Nearest 50 with deterministic half-up ties. Anchor at initial ACK/break only.
    atm=math.floor(row["quote_spot"]/50+0.5)*50
    return {"OPEN_FIXED":(base,base+50,base+100), "ACK_ATM":basket(atm),
            "ACK_WALL":basket(wall)}

def ratio(row, strikes):
    # Aggregate put OI / aggregate call OI, NOT mean of strike PCRs.
    if not strikes or not all(k in row["legs"] for k in strikes):
        return None
    vals=[row["legs"][k] for k in strikes]
    if not all(core.identity(v) and all(core.num(v.get(x)) and v[x]>=0
               for x in ("put_oi","call_oi")) for v in vals):
        return None
    c=sum(v["call_oi"] for v in vals)
    p=sum(v["put_oi"] for v in vals)
    return p/c if c>0 and core.num(p) and core.num(c) and core.num(p/c) else None

def local_feature(history, anchor, strikes):
    row=history[-1]
    # The whole attempt's local contract set is locked at its first event.
    if anchor["expiry"]!=row["expiry"] or not all(core.same_keys([anchor,row],k) for k in strikes):
        return dict(strikes=list(strikes), level=None, delta3=None, delta9=None,
                    deltas=None, status="ANCHOR_IDENTITY_UNAVAILABLE")
    level=ratio(row,strikes)
    def comparable(n):
        h=history[-n:]
        if len(h)!=n or not contiguous(h) or not all(core.same_keys([anchor,*h],k) for k in strikes):
            return None
        vals=[ratio(r,strikes) for r in h]
        return vals if all(v is not None for v in vals) else None
    a=comparable(2); b=comparable(4)
    return dict(strikes=list(strikes),level=level,
                delta3=a[-1]-a[0] if a else None,
                delta9=b[-1]-b[0] if b else None,
                deltas=[y-x for x,y in zip(b,b[1:])] if b else None,
                status="AVAILABLE" if level is not None else "OI_UNAVAILABLE")

def level_state(x, direction):
    if x is None:return "UNAVAILABLE"
    v=direction*(x-1)
    return "PASS" if v>0 else "FAIL" if v<0 else "NEUTRAL"

def directional_flow(deltas, direction):
    if deltas is None or len(deltas)!=3:return "UNAVAILABLE"
    v=[direction*x for x in deltas]
    return "PASS" if sum(x>0 for x in v)>=2 and sum(v)>0 else (
        "NEUTRAL" if all(x==0 for x in v) else "FAIL")

def features(history, anchor, baskets, direction, base, cricket):
    row=history[-1]
    locals_={k:local_feature(history,anchor,v) for k,v in baskets.items()}
    full=ratio(row,tuple(core.near(row)))
    h=history[-4:]
    flow=core.features(h,base,cricket)["deltas"] if len(h)==4 and contiguous(h) else None
    momentum=directional_flow(locals_["ACK_WALL"]["deltas"],direction)
    flow_state=directional_flow(flow,direction)
    # Unknown is not a failed signal. Neither missing input can be imputed.
    combo=("UNAVAILABLE" if "UNAVAILABLE" in (momentum,flow_state) else
           "PASS" if momentum==flow_state=="PASS" else
           "NEUTRAL" if momentum==flow_state=="NEUTRAL" else "FAIL")
    states=dict(zip(VARIANTS,("PASS",level_state(full,direction),
        *(level_state(locals_[k]["level"],direction) for k in ("OPEN_FIXED","ACK_ATM","ACK_WALL")),
        momentum,combo)))
    return dict(full_level=full,local=locals_,full_matched_net_oi_deltas=flow,
                full_matched_flow_state=flow_state,states=states)

def analyze(day, mode, base, rows, cricket, mp1, mp2, tl, wall):
    need(base is not None and rows, "MISSING_OPEN_OR_ROWS")
    # Source identity and availability verified for every event and exact timestamp.
    index={r["time"]:i for i,r in enumerate(rows)}
    need(len(index)==len(rows), "DUPLICATE_ROW")
    need(all(stamp(a)<stamp(b) and candidate.stamp(a["available_at"])<candidate.stamp(b["available_at"])
             for a,b in zip(rows,rows[1:])), "NON_MONOTONIC_EVIDENCE")
    for r in rows:
        need(stamp(r)<=candidate.stamp(r["available_at"])<=stamp(r)+timedelta(seconds=60),
             "INVALID_AVAILABILITY")
    tmap={candidate.stamp(r["time"]):r for r in tl}
    need(len(tmap)==len(rows),"TIMELINE_COUNT")
    result=[]
    def add(pattern, attempt, events, ultimate, status):
        first=events[0]; anchor=rows[index[first["time"]]]
        baskets=freeze(anchor,base,first["wall"])
        for j,e in enumerate(events):
            i=index[e["time"]]; row=rows[i]; at=stamp(row)
            need(e["observation_id"]==row["observation_id"] and e["available_at"]==row["available_at"],
                 "EVENT_SOURCE_MISMATCH")
            # ACK1 is a trap in the opposite direction to the later pattern.
            direction=-ultimate if j==0 and pattern.startswith(("MP001","MP002")) else ultimate
            f=features(rows[max(0,i-3):i+1],anchor,baskets,direction,base,cricket)
            # All later outcome fields are descriptive labels only, never input to features.
            result.append(dict(day=day,evidence_mode=mode,pattern=pattern,attempt=attempt,
                stage=e["stage"],time=e["time"],available_at=e["available_at"],
                observation_id=e["observation_id"],expiry=row["expiry"],
                spot=row["quote_spot"],event_wall=e["wall"],anchor_wall=first["wall"],
                phase_direction=direction,pattern_direction=ultimate,features=f,
                observed_later_stage=j+1<len(events),observed_final_stage=events[-1]["stage"],
                attempt_end_status=status,
                forward={str(h):candidate.forward(tmap,at,row["expiry"],row["quote_spot"],ultimate,h)
                         for h in HORIZONS}))
    for pattern,run,direction in (("MP001_V2D",mp1["V2D"],-1),
                                  ("MP002_MAX3",mp2["V2E_MAX3"],1),
                                  ("MP002_MAX2_CONTROL",mp2["V2D_MAX2"],1)):
        groups=defaultdict(list); ends={}
        for e in run["events"]:
            if e["event"]=="ACK": groups[e["attempt"]].append(e)
            else:ends[e["attempt"]]=e["event"]
        for a,es in groups.items():
            need([e["stage"] for e in es]==list(range(1,len(es)+1)), "STAGE_SEQUENCE")
            add(pattern,a,es,direction,ends.get(a,"END_OF_EVIDENCE"))
    for a,seq in enumerate(candidate.replay(tl,wall,mp1,mp2)["sequences"],1):
        es=[dict(time=seq["break_time"],available_at=seq["break_available_at"],
                 observation_id=seq["break_id"],wall=seq["wall"],stage="BREAK")]
        for key,stage in (("retest","RETEST"),("role_flip","ROLE_FLIP")):
            if seq[key]:es.append(dict(seq[key],wall=seq["wall"],stage=stage))
        add("MP003_"+seq["break_sign_state"],a,es,seq["direction"],seq["terminal_status"])
    return result

def describe(records):
    out=dict(events=len(records),sessions=len({r["day"] for r in records}),
             observed_later_stage=sum(r["observed_later_stage"] for r in records),
             terminal_status=dict(Counter(r["attempt_end_status"] for r in records)),horizons={})
    for h in HORIZONS:
        good=[(r["day"],r["forward"][str(h)]) for r in records if r["forward"][str(h)]["status"]=="COMPLETE"]
        days=defaultdict(list)
        for day,r in good:days[day].append(r["terminal"])
        out["horizons"][str(h)]=dict(complete=len(good),incomplete=len(records)-len(good),
            complete_sessions=len(days),positive_terminal=sum(v["terminal"]>0 for _,v in good),
            median_daily_mean_terminal=round(median(mean(v) for v in days.values()),4) if days else None,
            **{"median_"+k:round(median(v[k] for _,v in good),4) if good else None for k in ("mfe","mae","terminal")})
    return out

def summarize(records):
    groups=defaultdict(list)
    for r in records:
        key=r["pattern"]+"|"+str(r["stage"])
        groups[key+"|ALL"].append(r)
        groups[key+("|BULLISH" if r["phase_direction"]==1 else "|BEARISH")].append(r)
    out={}
    for key,rs in sorted(groups.items()):
        variants={}
        for v in VARIANTS:
            classified={s:[r for r in rs if r["features"]["states"][v]==s]
                        for s in ("PASS","FAIL","NEUTRAL","UNAVAILABLE")}
            known=classified["PASS"]+classified["FAIL"]+classified["NEUTRAL"]
            variants[v]=dict(coverage=len(known),pass_count=len(classified["PASS"]),
                known=describe(known),nonpass_known=describe(classified["FAIL"]+classified["NEUTRAL"]),
                **{s:describe(xs) for s,xs in classified.items()})
        out[key]=dict(events=len(rs),variants=variants)
    return out

def self_test():
    t=candidate.stamp("2026-12-31T10:00:00+05:30")
    rows=[]
    for i in range(4):
        at=t+i*STEP
        legs={k:dict(keys=[f"C{k}",f"P{k}"],call_oi=100,put_oi=50+10*i,
                     call_chg=0,put_chg=0) for k in (100,150,200,250,300)}
        rows.append(dict(time=at.isoformat(),available_at=(at+timedelta(seconds=30)).isoformat(),
            expiry="2027-01-05",observation_id=i,quote_spot=175,legs=legs))
    b=freeze(rows[0],100,250)
    need(b["ACK_ATM"]==(150,200,250) and b["ACK_WALL"]==(200,250,300),"BASKET_TEST")
    f=features(rows,rows[0],b,1,100,lambda _:None)
    need(f["states"]["V4_ACK_WALL_LEVEL"]=="FAIL" and f["states"]["V5_WALL_MOMENTUM"]=="PASS"
         and f["states"][VARIANTS[-1]]=="PASS","LEVEL_MOMENTUM_TEST")
    f=features(rows,rows[0],b,-1,100,lambda _:None)
    need(f["states"]["V4_ACK_WALL_LEVEL"]=="PASS" and f["states"]["V5_WALL_MOMENTUM"]=="FAIL","MIRROR_TEST")
    need(local_feature([rows[0],rows[2],rows[3]],rows[0],b["ACK_WALL"])["delta9"] is None,"GAP_TEST")
    # 3-minute change still valid despite absent 9-minute history.
    need(local_feature(rows[-2:],rows[0],b["ACK_WALL"])["delta3"] is not None,"3M_TEST")
    rows[-1]["legs"][300]["keys"]=["NEW","P300"]
    need(local_feature(rows,rows[0],b["ACK_WALL"])["level"] is None,"IDENTITY_TEST")
    rows[-1]["legs"][300]["keys"]=["C300","P300"]
    for k in b["ACK_WALL"]:rows[-1]["legs"][k]["call_oi"]=0
    need(ratio(rows[-1],b["ACK_WALL"]) is None,"ZERO_DENOMINATOR")
    need(level_state(None,1)=="UNAVAILABLE" and level_state(1,1)=="NEUTRAL","MISSING_NEUTRAL_TEST")
    need(directional_flow([1,1,-5],1)=="FAIL","NET_MOMENTUM_TEST")
    # End-to-end event attribution: first ACK uses trap direction, later ACK the intended direction.
    for k in b["ACK_WALL"]:rows[-1]["legs"][k]["call_oi"]=100
    tl=[dict(time=r["time"],available_at=r["available_at"],observation_id=r["observation_id"],
             expiry=r["expiry"],spot=r["quote_spot"],net_oi_lakh=-1) for r in rows]
    events=[dict(time=r["time"],available_at=r["available_at"],observation_id=r["observation_id"],
                 event="ACK",stage=i+1,attempt=1,wall=250) for i,r in enumerate(rows[1:3])]
    empty={"events":[]}
    output=analyze("2026-12-31","SYNTHETIC",100,rows,lambda _:None,{"V2D":{"events":events}},
                   {"V2E_MAX3":{"events":events},"V2D_MAX2":empty},tl,[])
    need(len(output)==4 and output[0]["phase_direction"]==1 and output[1]["phase_direction"]==-1
         and output[2]["phase_direction"]==-1 and output[3]["phase_direction"]==1,"PHASE_ATTRIBUTION_TEST")
    need(output[0]["observed_later_stage"] and output[0]["forward"]["3"]["terminal"]==0
         and output[1]["forward"]["15"]["status"]=="INCOMPLETE","OUTCOME_LABEL_TEST")
    need(summarize(output)["MP001_V2D|1|ALL"]["variants"]["V0_BASELINE"]["pass_count"]==1,"AGGREGATE_TEST")
    saved=output[0]["features"]
    rows[-1]["legs"][300]["put_oi"]=9999
    output2=analyze("2026-12-31","SYNTHETIC",100,rows,lambda _:None,{"V2D":{"events":events}},
                   {"V2E_MAX3":{"events":events},"V2D_MAX2":empty},tl,[])
    need(saved==output2[0]["features"],"NO_FUTURE_FEATURE_TEST")
    print("THREE_STRIKE_PCR_SELF_TEST_PASS",flush=True)

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--self-test",action="store_true");p.add_argument("--repo",type=Path)
    p.add_argument("--report",type=Path);p.add_argument("--scope",choices=("discovery","historical"))
    p.add_argument("--reference",type=Path);p.add_argument("--dec31-reference",type=Path);p.add_argument("--jan01-reference",type=Path)
    a=p.parse_args();verify();self_test()
    if a.self_test:return
    if not all((a.repo,a.report,a.scope)):p.error("--repo --report --scope required")
    if a.scope=="historical" and not a.reference:p.error("--reference required")
    if a.scope=="discovery" and not (a.dec31_reference and a.jan01_reference):p.error("both discovery references required")
    repo=a.repo.resolve();out=a.report.resolve();safe_out(repo,out)
    deps=dependencies(repo);cricket=deps[1].cricket
    out.mkdir(parents=True,exist_ok=False)
    results={};excluded={};splits={}
    def process(label,day,mode,base,rows,coverage,old=None,expected=None):
        tl,wall,_=audit.timeline(rows,base,cricket)
        if old is not None:
            need(json.loads(json.dumps(tl))==old["timeline"] and json.loads(json.dumps(wall))==old["wall_events"],
                 "DISCOVERY_TIMELINE_IDENTITY")
        mp1={k:core.run(rows,base,cricket,k,"PURE_OI") for k in core.POLICIES}
        if expected is not None:
            need(expected["base"]==base,"REFERENCE_BASE_IDENTITY")
            prior={r["policy"]:r for r in expected["runs"] if r["mode"]=="PURE_OI"}
            need(all(mirror.compare_reference(prior[k],v) for k,v in mp1.items()),"MP001_BASELINE_IDENTITY")
        mp2={k:mirror.replay(rows,base,cricket,k,"PURE_OI") for k in ("V2E_MAX3","V2D_MAX2")}
        rs=analyze(day,mode,base,rows,cricket,mp1,mp2,tl,wall)
        write_atomic(out/(label+".json"),dict(day=day,mode=mode,base=base,coverage=coverage,
            baseline_identity=True,events=rs))
        results[label]=rs
        print("PCR_SESSION",label,json.dumps(dict(paired=len(rows),events=len(rs),
            patterns=dict(Counter(r["pattern"] for r in rs)))),flush=True)
    def attempt(label,fn):
        try:fn()
        except (OSError,ValueError,KeyError,TypeError,sqlite3.Error) as exc:
            excluded[label]=str(exc);print("EXCLUDED",label,str(exc),flush=True)
    if a.scope=="historical":
        ref=json.loads((a.reference/"summary.json").read_text())
        need(ref.get("model")=="MP001_ACK_QUALIFIED_RESEARCH_V1" and ref.get("broker_execution_enabled") is False,"WRONG_REFERENCE")
        days=ref["qualified"]
        need(len(days)==50 and days==sorted(set(days)) and all(date.fromisoformat(d).isoformat()==d and d<="2026-12-30" for d in days)
             and {"2026-12-29","2026-12-30"}<=set(days),"REFERENCE_COHORT_CHANGED")
        older=[d for d in days if d<"2026-12-29"]
        splits={"HISTORICAL_48":older,"EARLY_24":older[:24],"LATE_24":older[24:],"REFERENCE_29_30":days[-2:]}
        def historical(day):
            base,rows,cov=day_rows(repo,day,deps)
            old=json.loads((a.reference/(day+".json")).read_text())
            process(day,day,"CONTEMPORANEOUS_VERIFIED",base,rows,cov,expected=old)
        for day in days:attempt(day,lambda day=day:historical(day))
    else:
        day="2026-12-31"
        def dec31():
            base,rows,_,cov=audit.paired_rows(repo,day,deps)
            need(len(rows)>=119,"VERIFIED_BOUNDARIES_BELOW_95_PERCENT")
            old=json.loads(a.dec31_reference.read_text())
            need(old["opening_base"]==base,"DISCOVERY_BASE_IDENTITY")
            process(day,day,"CONTEMPORANEOUS_VERIFIED",base,rows,cov,old=old)
        attempt(day,dec31)
        day="2027-01-01"
        def jan01():
            old=json.loads(a.jan01_reference.read_text())
            need(old.get("model")==recovered.MODEL,"WRONG_RECOVERED_REFERENCE")
            candles,provenance=recovered.recovered(repo,deps[1])
            base,variants,gaps,cov=recovered.pair(repo,candles,deps)
            need(old["opening_base"]==base and old["candles"]==candles,"RECOVERED_CANDLE_IDENTITY")
            for delay,rows in variants.items():
                label=f"{day}_LATENCY_{delay}"
                attempt(label,lambda label=label,delay=delay,rows=rows:process(label,day,
                    f"RECOVERED_HYPOTHETICAL_{delay}S",base,rows,
                    dict(cov,gaps=gaps[delay],provenance=provenance),old=old["all_latency_runs"][str(delay)]))
        attempt(day,jan01)
        splits={"DEC31_VERIFIED":["2026-12-31"],**{f"JAN01_RECOVERED_{d}S":[f"{day}_LATENCY_{d}"] for d in recovered.DELAYS}}
    cohorts={}
    for name,labels in splits.items():
        rs=[r for label in labels for r in results.get(label,[])]
        cohorts[name]=dict(session_runs=len([l for l in labels if l in results]),expected=len(labels),groups=summarize(rs))
    summary=dict(model=MODEL,scope=a.scope,observation_only=True,broker_execution_enabled=False,
        engine_changed=False,auto_promotion=False,gate_replay_performed=False,
        qualified=list(results),excluded=excluded,cohorts=cohorts,
        notes=["All variants label identical frozen events; this is a feature ablation, not a sequential gated detector or trade backtest.",
               "V1-V4 use strict ratio >1 bullish or <1 bearish; equality neutral. Existing legacy PCR tolerances are unchanged.",
               "V2 fixed opening basket, V3 nearest ATM at initial ACK/break, V4 initial wall +/-50; all local strike IDs locked to initial event.",
               "V5 requires two of three directional 3-minute PCR changes plus positive directional total 9-minute change. V6 additionally requires same matched full-ladder net-OI flow.",
               "ACK1 feature alignment is the trap direction, later ACKs align with the intended pattern. All forward outcomes use intended pattern direction.",
               "Forward spot excursions require each expected 3m quote and continuous expiry; do not stop on invalidation. Not option fills, returns or intrabar excursions.",
               "Later stages are observed progression, not proof of failure if absent at evidence end. MP003 aligned is a control, opposed is candidate.",
               "Coverage and known nonpass comparisons exclude unavailable inputs; unknown not zero. Repeated events overlap, session-level averages included.",
               "Jan 1 recovered OHLC lacks live availability; latency simulations are separate, never pooled with verified historical sessions. No unseen forward claim."])
    write_atomic(out/"summary.json",summary)
    for name,c in cohorts.items():
        for key,g in c["groups"].items():
            if not key.endswith("|ALL"):continue
            compact={}
            for v,x in g["variants"].items():
                h=x["PASS"]["horizons"]["15"];n=x["nonpass_known"]["horizons"]["15"]
                compact[v]=dict(known=x["coverage"],passed=x["pass_count"],complete=h["complete"],
                    median15=h["median_terminal"],nonpass_complete=n["complete"],nonpass_median15=n["median_terminal"])
            print("PCR_COMPARISON",name,key,json.dumps(compact,separators=(",",":")),flush=True)
    print("PCR_RESEARCH_COMPLETE",out,flush=True)
    if excluded or any(c["session_runs"]!=c["expected"] for c in cohorts.values()):
        raise SystemExit("INCOMPLETE_EVIDENCE_NO_PROMOTION")

if __name__=="__main__":main()
