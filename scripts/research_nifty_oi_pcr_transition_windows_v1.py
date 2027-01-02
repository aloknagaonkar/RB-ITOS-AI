"""Read-only 3-minute PCR/price transition forensics; no strategy mutation."""
import argparse
from contextlib import closing
from datetime import timedelta
import hashlib
import json
import math
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
import research_nifty_oi_mrpe_three_strike_pcr_v1 as pcr
from research_nifty_oi_mrpe_three_strike_pcr_v1 import (
    audit, core, candidate, dependencies, need, safe_out, write_atomic,
)

# Named windows are retrospective selections, never live trade signals.
MODEL = "PCR_TRANSITION_WINDOWS_V1"
PIN = "0facb5cf91500941e038a3ae5b92f57999301a262c0b01fb6a2ca14daf5e02d5"
WINDOWS = {
 "2026-12-31": (("MIDDAY_TRANSITION","11:45","13:30",25100), 
                ("MORNING_FALSE_BREAK_CONTROL","09:30","11:00",25100)),
 "2027-01-01": (("MORNING_TRANSITION","09:18","10:45",25200),
                ("AFTERNOON_BREAK_CONTROL","13:24","14:12",25300)),
}
VARIANTS = ("LADDER_500", "OPEN_FIXED_3", "ATM_MOVING_3", "PRIOR_RESISTANCE_3",
            "PRIOR_SUPPORT_3", "TARGET_WALL_3_FORENSIC")


def same(rows, strikes):
    return bool(strikes) and pcr.contiguous(rows) and all(core.same_keys(rows,k) for k in strikes)


def totals(row, strikes):
    ratio = pcr.ratio(row,strikes)
    if ratio is None: return None
    call=sum(row["legs"][k]["call_oi"] for k in strikes)
    put=sum(row["legs"][k]["put_oi"] for k in strikes)
    return call,put,ratio


def change(a,b):
    return None if a is None or b is None else b-a


def measure(history,strikes,prior_strikes=None):
    row=history[-1]
    z=totals(row,strikes)
    vals=dict(strikes=list(strikes),ratio=z[2] if z else None,
              call_oi_lakh=audit.lakh(z[0]) if z else None,
              put_oi_lakh=audit.lakh(z[1]) if z else None,delta3_matched=None,
              delta9_matched=None,delta3_raw=None,basket_shift_effect=None,
              call_delta3_lakh=None,put_delta3_lakh=None,call_delta9_lakh=None,put_delta9_lakh=None,
              momentum="UNAVAILABLE",basket_changed=None)
    if z is None:return vals
    vals["strict_bullish"]=z[2]>1
    vals["legacy_bullish_gate"]=z[2]>=.90
    vals["legacy_bearish_gate"]=z[2]<=1.15
    if len(history)>=2 and pcr.contiguous(history[-2:]):
        prior=history[-2]
        if prior_strikes is not None:
            vals["basket_changed"]=tuple(strikes)!=tuple(prior_strikes)
            old=totals(prior,prior_strikes)
            if old: vals["delta3_raw"]=z[2]-old[2]
        if same(history[-2:],strikes):
            a=totals(prior,strikes)
            if a:
                vals["delta3_matched"]=z[2]-a[2]
                vals["call_delta3_lakh"]=audit.lakh(z[0]-a[0])
                vals["put_delta3_lakh"]=audit.lakh(z[1]-a[1])
                if vals["delta3_raw"] is not None and same(history[-2:],prior_strikes):
                    vals["basket_shift_effect"]=vals["delta3_raw"]-vals["delta3_matched"]
    if len(history)>=4 and same(history[-4:],strikes):
        a=[totals(r,strikes) for r in history[-4:]]
        if all(x is not None for x in a):
            deltas=[b[2]-c[2] for c,b in zip(a,a[1:])]
            vals["delta9_matched"]=z[2]-a[0][2]
            vals["call_delta9_lakh"]=audit.lakh(z[0]-a[0][0])
            vals["put_delta9_lakh"]=audit.lakh(z[1]-a[0][1])
            up=pcr.directional_flow(deltas,1);down=pcr.directional_flow(deltas,-1)
            vals["momentum"]="BULLISH" if up=="PASS" else "BEARISH" if down=="PASS" else "MIXED"
    return vals


def wall_of_previous(prev,role):
    if prev is None:return None
    levels=[w["wall"] for w in prev.get("wall_levels",[]) if w["role"]==role]
    if role=="CHHAT":
        levels=[k for k in levels if k>=prev["spot"]]
        return min(levels) if levels else None
    levels=[k for k in levels if k<=prev["spot"]]
    return max(levels) if levels else None


def basket_at(k):
    return pcr.basket(k) if k is not None else ()


def analyze(timeline,events,base,rows,target):
    tmap,grouped=candidate.joined(timeline,events)
    output=[]; previous_sets={}; prev=None; hist=[]
    need(len(timeline)==len(rows),"ROW_COUNT_MISMATCH")
    for tl,row in zip(timeline,rows):
        at=pcr.stamp(row)
        need(all(tl[k]==row[k] for k in ("time","observation_id","expiry","available_at"))
             and tl["spot"]==row["quote_spot"],"OBSERVATION_IDENTITY")
        if prev is not None and not pcr.contiguous([hist[-1],row]):
            prev=None;previous_sets={};hist=[]
        history=(hist+[row])[-4:]
        atm=math.floor(row["quote_spot"]/50+.5)*50
        support=wall_of_previous(prev,"FARSH");resistance=wall_of_previous(prev,"CHHAT")
        baskets=dict(zip(VARIANTS,(tuple(sorted(core.near(row))),
          (base,base+50,base+100),basket_at(atm),basket_at(resistance),basket_at(support),basket_at(target))))
        features={k:measure(history,v,previous_sets.get(k)) for k,v in baskets.items()}
        # Existing ladder is reconciled before comparisons are accepted.
        need(features["LADDER_500"]["ratio"]==tl["pcr"],"LADDER_PCR_REFERENCE_MISMATCH")
        net=audit.basket_net([row],base)
        computed=audit.lakh(net[0]) if net else None
        need(computed==tl["net_oi_lakh"],"NET_IDENTITY")
        item=dict(time=tl["time"],available_at=tl["available_at"],observation_id=tl["observation_id"],
          expiry=tl["expiry"],spot=row["quote_spot"],candle=tl["body"],
          opening_net_lakh=computed,opening_net_delta3_lakh=tl["net_3m_delta_lakh"],
          prior_resistance=resistance,prior_support=support,atm=atm,anchor_wall=target,
          events=[dict(kind=e["kind"],wall=e["wall"]) for e in grouped.get(at,[])
                  if e["kind"] in (*candidate.BREAKS,*candidate.RETESTS,"ROLE_FLIP_ESTABLISHED",
                     "FAILED_ROLE_REVERSAL","RETEST_EXPIRED","WALL_ESTABLISHED","WALL_WEAKENING",
                     "FARSH_BOUNCE","CHHAT_REJECTION") and (e["wall"]==target or
                         e["kind"] in (*candidate.BREAKS,*candidate.RETESTS,"ROLE_FLIP_ESTABLISHED"))],
          features=features,forward={str(h):candidate.forward(tmap,at,row["expiry"],row["quote_spot"],1,h)
                                    for h in (3,9,15,30)})
        output.append(item)
        prev=tl;hist=history;previous_sets=baskets
    return output


def self_test():
    from datetime import datetime
    t=datetime.fromisoformat("2026-12-31T10:00:00+05:30")
    rows=[]
    for i in range(4):
        rows.append(dict(time=(t+i*timedelta(minutes=3)).isoformat(),
            available_at=(t+i*timedelta(minutes=3,seconds=30)).isoformat(),expiry="x",
            legs={100:dict(keys=["c100","p100"],call_oi=100,put_oi=100+10*i),
                  150:dict(keys=["c150","p150"],call_oi=100,put_oi=200)}))
    m=measure(rows,(150,),(100,))
    assert m["ratio"]==2 and m["delta3_matched"]==0 and m["basket_changed"]
    assert abs(m["basket_shift_effect"]-.8)<1e-8
    m=measure(rows,(100,),(100,))
    assert m["momentum"]=="BULLISH" and abs(m["delta9_matched"]-.3)<1e-8
    assert measure([rows[0],rows[3]],(100,),(100,))["delta3_matched"] is None
    rows[-1]["legs"][100]["keys"]=["new","p100"]
    assert measure(rows,(100,),(100,))["delta9_matched"] is None
    assert measure(rows,(999,))["ratio"] is None
    assert wall_of_previous(dict(spot=120,wall_levels=[dict(role="CHHAT",wall=150),dict(role="CHHAT",wall=200)]),"CHHAT")==150
    print("PCR_TRANSITION_WINDOWS_SELF_TEST_PASS",flush=True)


def load(p):return json.loads(p.read_text())


def compact(r):
    def rnd(v): return round(v,4) if v is not None else None
    return dict(time=r["time"][11:16],spot=r["spot"],ohlc=[r["candle"][k] for k in ("open","high","low","close")],
       net=r["opening_net_lakh"],net_delta3=r["opening_net_delta3_lakh"],resistance=r["prior_resistance"],
       support=r["prior_support"],atm=r["atm"],events=r["events"],
       pcr={k:dict(strikes=v["strikes"],level=rnd(v["ratio"]),d3=rnd(v["delta3_matched"]),
                   d9=rnd(v["delta9_matched"]),mom=v["momentum"],shift=rnd(v["basket_shift_effect"]),
                   ce=v["call_oi_lakh"],pe=v["put_oi_lakh"],dce=v["call_delta3_lakh"],dpe=v["put_delta3_lakh"])
            for k,v in r["features"].items()},
       fwd15=r["forward"]["15"].get("terminal"),fwd30=r["forward"]["30"].get("terminal"))


def main():
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--self-test",action="store_true")
    ap.add_argument("--repo",type=Path);ap.add_argument("--dec31-audit",type=Path)
    ap.add_argument("--jan01-audit",type=Path);ap.add_argument("--report",type=Path)
    args=ap.parse_args()
    need(hashlib.sha256(Path(pcr.__file__).read_bytes()).hexdigest()==PIN,"SOURCE_PIN")
    pcr.verify();self_test()
    if args.self_test:return
    need(all((args.repo,args.dec31_audit,args.jan01_audit,args.report)),"ARGUMENTS_REQUIRED")
    repo=args.repo.resolve();out=args.report.resolve();safe_out(repo,out)
    d=load(args.dec31_audit);j=load(args.jan01_audit)
    need(d["day"]=="2026-12-31" and d["discovery_only"] is True and
         j["day"]=="2027-01-01" and j["live_candle_availability_verified"] is False,"AUDIT_PROVENANCE")
    cohorts={"2026-12-31":(d,d["opening_base"],"CONTEMPORANEOUS_VERIFIED")}
    for latency in (0,30,45):
        cohorts["2027-01-01_LATENCY_"+str(latency)]=(j["all_latency_runs"][str(latency)],j["opening_base"],
                                                        f"RECOVERED_HYPOTHETICAL_{latency}S")
    deps=dependencies(repo);common,svc=deps[:2]
    out.mkdir(parents=True,exist_ok=False)
    summary={}
    with closing(common.connect(repo/"data/lab.db")) as db:
        db.execute("PRAGMA query_only=ON")
        need(db.execute("PRAGMA query_only").fetchone()[0]==1,"READ_ONLY_REQUIRED")
        db.execute("BEGIN")
        for label,(rep,base,mode) in cohorts.items():
            day=label[:10];rows=[]
            for tl in rep["timeline"]:
                rec=db.execute("SELECT snapshot FROM observations WHERE session_date=? AND id=?",
                               (day,tl["observation_id"])).fetchone()
                need(rec is not None,"ORIGINAL_OBSERVATION_MISSING")
                snap=json.loads(rec[0]);spot,strikes=svc.unpack(snap)
                need(spot==tl["spot"] and snap["expiry"]==tl["expiry"],"SNAPSHOT_IDENTITY")
                rows.append(dict(time=tl["time"],available_at=tl["available_at"],observation_id=tl["observation_id"],
                    expiry=snap["expiry"],quote_spot=spot,legs=audit.legs(snap,strikes)))
            results={}
            for window,start,end,target in WINDOWS[day]:
                all_rows=analyze(rep["timeline"],rep["wall_events"],base,rows,target)
                focus=[r for r in all_rows if start<=r["time"][11:16]<=end]
                need(bool(focus),"WINDOW_EMPTY")
                results[window]=dict(start=start,end=end,target_wall=target,records=focus)
                # All latency scenarios retained in files; only primary case printed for reconstruction.
                if label in ("2026-12-31","2027-01-01_LATENCY_30"):
                    print("PCR_WINDOW",label,window,json.dumps(dict(base=base,target=target,
                        start=start,end=end,records=len(focus),mode=mode)),flush=True)
                    for r in focus:print("PCR_3M",label,window,json.dumps(compact(r),separators=(",",":")),flush=True)
            write_atomic(out/(label+".json"),dict(model=MODEL,mode=mode,day=day,base=base,
                full_session_comparison=[dict({k:v for k,v in r.items() if k not in ("anchor_wall","features","events")},
                    features={k:v for k,v in r["features"].items() if k!="TARGET_WALL_3_FORENSIC"}) for r in all_rows],windows=results))
            summary[label]=dict(mode=mode,paired=len(rows),windows={k:len(v["records"]) for k,v in results.items()})
    write_atomic(out/"summary.json",dict(model=MODEL,observation_only=True,broker_execution_enabled=False,
        engine_changed=False,cohorts=summary,notes=[
         "Target wall is selected retrospectively, never an ex-ante signal. Prior resistance/support use only previous established wall list.",
         "ATM/ladder memberships move; delta3 matched and raw minus matched basket-shift shown separately. 9m uses current membership at each historical sample only when contract identity and cadence match. Not an actual order or fill.",
         "Each window has its own fixed forensic anchor; full-session comparison omits retrospective target. Recovered scenarios are one session, not independent evidence."]))
    print("PCR_TRANSITION_WINDOWS_RESEARCH_COMPLETE",out,flush=True)


if __name__=="__main__":main()
