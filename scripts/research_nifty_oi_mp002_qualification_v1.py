"""Read-only MP-002 mirrored ACK qualification; no live imports, writes or orders."""
import argparse
from collections import Counter
from datetime import date
import hashlib
import json
from pathlib import Path
import sqlite3
from statistics import median
import sys
from types import FunctionType

sys.path.insert(0, str(Path(__file__).resolve().parent))
import nifty_oi_mp001_ack_qualified_core_v1 as core
from research_nifty_oi_mp001_ack_qualified_v1 import day_rows
from research_nifty_oi_mp001_v1 import dependencies, safe_out, write_atomic
from audit_nifty_oi_session_v1 import mirrored

MODEL = "MP002_MIRROR_QUALIFICATION_V1"
DISCOVERY = "2026-12-31"
POLICIES = {"V2D_MAX2": (2, 810), "V2E_MAX3": (3, 810), "V2C_UNLIMITED": (None, 810)}
PINS = {
    "nifty_oi_mp001_ack_qualified_core_v1.py": "e637d70166cd0c1c3ea569bdd98ed7c3cfa28078704afc9007cc9e62fdaea12e",
    "research_nifty_oi_mp001_ack_qualified_v1.py": "1e90f7e840f430c66d87e93ea82c586baaebf961590753ebd4fa98c5c852c416",
    "audit_nifty_oi_session_v1.py": "c3c70a235f46c6aef6167335eaac1ffcaa163f61e443a85572634c2ae64215d8",
}

def verify_pins():
    root = Path(__file__).resolve().parent
    for name, expected in PINS.items():
        if hashlib.sha256((root / name).read_bytes()).hexdigest() != expected:
            raise ValueError("RESEARCH_SOURCE_MISMATCH:" + name)

def replay(rows, base, cricket, policy, mode="PURE_OI"):
    # Only the policy table in a private function namespace changes. The original
    # detector, module globals, thresholds, and live worker remain untouched.
    r, b = mirrored(rows, base)
    run = FunctionType(core.run.__code__, dict(core.run.__globals__, POLICIES=POLICIES))
    out = run(r, b, cricket, policy, mode)
    for event in out["events"] + out["excursions"]:
        for k in ("wall", "spot"):
            if k in event:
                event[k] = 100000 - event[k]
    return out

def signature(events):
    return [(e["attempt"], e["stage"], e["time"], e["event"], e.get("wall"),
             e.get("observation_id")) for e in events]

def compare_reference(old, new):
    # Availability and excursions are also compared, not only maximum stage.
    return all(old.get(k) == new.get(k) for k in
               ("policy", "mode", "attempts", "events", "counts", "max_stage", "excursions"))

def stats(runs):
    out = core.summarize(runs)
    out["total_attempts"] = sum(r["attempts"] for r in runs)
    out["mean_attempts"] = round(out["total_attempts"] / len(runs), 3) if runs else None
    out["invalidations"] = sum(r["counts"].get(k, 0) for r in runs for k in
                               ("INVALIDATED_REARM", "INVALIDATED_HALT"))
    out["stage_sessions"] = {str(i): sum(r["max_stage"] >= i for r in runs) for i in range(1, 6)}
    out["risk_diagnostics"] = {}
    for stage in (2, 3, 4, 5):
        first = [next((e for e in r["excursions"] if e["stage"] == stage), None) for r in runs]
        priced = [e for e in first if e is not None and e["mfe"] is not None and e["mae"] is not None]
        out["risk_diagnostics"][str(stage)] = dict(
            events=sum(e is not None for e in first), sampled=len(priced),
            median_mfe=round(median(e["mfe"] for e in priced), 2) if priced else None,
            median_mae=round(median(e["mae"] for e in priced), 2) if priced else None,
            mfe_ge40=sum(e["mfe"] >= 40 for e in priced),
            mae_ge20=sum(e["mae"] >= 20 for e in priced),
            mfe_lt20=sum(e["mfe"] < 20 for e in priced))
    return out

def recorded_mrpe(day, replay_run):
    path = Path.home()/".local/state/nifty-oi-mrpe-v1"/f"status_{day}.json"
    try:
        if path.is_symlink() or not path.is_file() or path.stat().st_size > 8*1024*1024:
            raise ValueError("RECORDED_STATUS_UNAVAILABLE")
        s = json.loads(path.read_text())
        if (s.get("model"), s.get("session"), s.get("observation_only"), s.get("broker_execution_enabled")) != (
                "NIFTY_MRPE_FORWARD_V1", day, True, False):
            raise ValueError("UNSAFE_OR_WRONG_SESSION")
        es = s["events"]
        old, new = signature(es), signature(replay_run["events"])
        return dict(available=True, status=s.get("status"), verified_boundaries=s.get("verified_boundaries"),
                    registered_patterns=[p.get("id") for p in s.get("patterns", [])],
                    full_session_verified=s.get("full_session_verified"), gaps=s.get("gaps"),
                    events=es, replay_identity=old==new,
                    recorded_only=[e for e in old if e not in new], replay_only=[e for e in new if e not in old])
    except (OSError, ValueError, KeyError, TypeError) as e:
        return dict(available=False, reason=str(e))

def cec_diagnostics(repo, day, runs):
    # Compare only actual CEC decisions from this date, never infer entries.
    path = repo/"data/live-observation/nifty-oi-cec-forward-v1"/f"session_{day}.json"
    try:
        s = json.loads(path.read_text())
        if (s.get("session"),s.get("observation_only"),s.get("broker_execution_enabled")) != (day,True,False):
            raise ValueError("UNSAFE_OR_WRONG_SESSION")
        ds = s["decisions"]
        by = {d.get("observation_id"):d for d in (ds.values() if isinstance(ds,dict) else ds)
              if d.get("observation_id") is not None}
        hits = []
        for r in runs:
            for e in r["events"]:
                if e["event"] != "ACK" or e["stage"] < 3: continue
                d=by.get(e["observation_id"])
                # Exact observation and boundary, no latest wall or false causal claim.
                if d and d.get("time") == e["time"]:
                    hits.append(dict(policy=r["policy"], mode=r["mode"], ack=e,
                                     decision_at=d.get("decision_at"), gates=d.get("gates"),
                                     status=d.get("status"), setups=d.get("setups")))
        return dict(available=True, matched_ack_decisions=hits, trades=s.get("trades"),
                    positions=s.get("positions"), note="Same-sample overlap only; not assisted entry replay.")
    except (OSError, ValueError, KeyError, TypeError) as e:
        return dict(available=False, reason=str(e))

def self_test():
    from datetime import datetime, timedelta
    t0=datetime.fromisoformat("2026-12-31T09:18:00+05:30")
    fail=[90,90,90,110,95,105,110]
    success=[90,90,90,110,95,90,65,65,60]
    rows=[]
    for i,p in enumerate(fail+fail+success):
        t=t0+timedelta(minutes=3*i)
        b=dict(open=p, high=p, low=p, close=p)
        if i==21:b.update(open=75,high=79)
        rows.append(dict(time=t.isoformat(),available_at=(t+timedelta(seconds=40)).isoformat(),
                         observation_id=i,expiry="2027-01-05",quote_spot=p,body=b,
                         legs={k:dict(keys=[f"C{k}",f"P{k}"],call_oi=2_000_000+i*100_000,
                                      put_oi=2_000_000,call_chg=i*500_000,put_chg=0)
                               for k in (50,80,100,150)}))
    cricket=lambda _:None
    # Use a mirrored bearish synthetic fixture as bullish input.
    bull,base=mirrored(rows,50)
    before=dict(core.POLICIES)
    max2=replay(bull,base,cricket,"V2D_MAX2")
    max3=replay(bull,base,cricket,"V2E_MAX3")
    unlimited=replay(bull,base,cricket,"V2C_UNLIMITED")
    assert max2["max_stage"]<5 and max2["attempts"]==2,max2
    assert max3["max_stage"]==unlimited["max_stage"]==5 and max3["attempts"]==3,max3
    assert core.POLICIES==before
    assert signature(max3["events"])==signature(unlimited["events"])
    assert next(e for e in max3["events"] if e["stage"]==5)["wall"]==99920
    assert next(e for e in max3["excursions"] if e["stage"]==5)["mfe"]==5
    # 13:30 cutoff is applied to NEW ACK1 only.
    later=[dict(r,time=(datetime.fromisoformat(r["time"])+timedelta(hours=4)).isoformat(),
                available_at=(datetime.fromisoformat(r["available_at"])+timedelta(hours=4)).isoformat()) for r in bull]
    assert replay(later,base,cricket,"V2E_MAX3")["attempts"]<3
    assert stats([max3])["stage_sessions"]["5"]==1
    print("MP002_SYNTHETIC_REGRESSION_PASS",flush=True)

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--repo", type=Path)
    p.add_argument("--reference", type=Path)
    p.add_argument("--report",type=Path)
    p.add_argument("--discovery-reference",type=Path,help="Saved 31 Dec audit JSON")
    p.add_argument("--self-test",action="store_true")
    a=p.parse_args()
    verify_pins();self_test()
    if a.self_test:return
    if not all((a.repo,a.reference,a.report)):p.error("--repo, --reference and --report required")
    repo=a.repo.resolve();out=a.report.resolve();safe_out(repo,out)
    ref=json.loads((a.reference/"summary.json").read_text())
    if ref.get("model")!="MP001_ACK_QUALIFIED_RESEARCH_V1" or ref.get("broker_execution_enabled") is not False:
        raise ValueError("WRONG_REFERENCE")
    days=ref["qualified"]
    if not days or days!=sorted(set(days)) or any(date.fromisoformat(d).isoformat()!=d or d>=DISCOVERY for d in days):
        raise ValueError("INVALID_REFERENCE_DATES")
    deps=dependencies(repo);svc=deps[1];out.mkdir(parents=True,exist_ok=False)
    results=[];excluded={};mismatches=[]
    print("MP002_REPORT_DIRECTORY",out,"REFERENCE_SESSIONS",len(days),flush=True)
    for day in days+[DISCOVERY]:
        try:
            base,rows,coverage=day_rows(repo,day,deps)
        except (ValueError,OSError,KeyError,TypeError,sqlite3.Error) as exc:
            excluded[day]=str(exc);print("EXCLUDED",day,str(exc),flush=True);continue
        mp1={p:core.run(rows,base,svc.cricket,p,"PURE_OI") for p in core.POLICIES}
        if day!=DISCOVERY:
            old=json.loads((a.reference/f"{day}.json").read_text())
            expected={r["policy"]:r for r in old["runs"] if r["mode"]=="PURE_OI"}
            if old["base"]!=base or any(not compare_reference(expected[p],mp1[p]) for p in mp1):
                mismatches.append(day)
                print("BASELINE_IDENTITY_MISMATCH",day,flush=True)
        # Only attempt policy changes, and PURE_OI is the primary comparison.
        # Cricket is an explicitly separate experiment with mirrored direction.
        runs=[replay(rows,base,svc.cricket,p,m) for p in POLICIES for m in ("PURE_OI","CRICKET")]
        res=dict(day=day,base=base,coverage=coverage,runs=runs,
                 baseline_identity=day!=DISCOVERY and day not in mismatches)
        if day==DISCOVERY:
            res["mp001"]=mp1
            if a.discovery_reference:
                saved=json.loads(a.discovery_reference.read_text())
                if saved.get("day")!=day:raise ValueError("WRONG_DISCOVERY_REFERENCE")
                by={r["policy"]:r for r in runs if r["mode"]=="PURE_OI"}
                res["discovery_identity"] = all(
                    compare_reference(saved["mp002_exploratory_mirror"][p],dict(by[q],policy=p))
                    and compare_reference(saved["mp001"][p],mp1[p])
                    for p,q in (("V2D","V2D_MAX2"),("V2C","V2C_UNLIMITED")))
            else:
                res["discovery_identity"]=None
            res["mrpe_recorded"]=recorded_mrpe(day,mp1["V2D"])
            res["cec_recorded"]=cec_diagnostics(repo,day,[r for r in runs if r["mode"]=="PURE_OI"])
        write_atomic(out/f"{day}.json",res)
        results.append(res)
        if day==DISCOVERY:
            print("MP002_DISCOVERY_IDENTITY",res["discovery_identity"],flush=True)
            print("MRPE_LIVE_RECORD_COMPARISON",json.dumps(res["mrpe_recorded"],separators=(",",":")),flush=True)
            for r in runs:
                if r["mode"]=="PURE_OI":
                    print("DISCOVERY_ACK",r["policy"],json.dumps(r["events"],separators=(",",":")),flush=True)
        print("MP002_SESSION",day,json.dumps({r["policy"]+"|"+r["mode"]:{"stage":r["max_stage"],
                    "attempts":r["attempts"]} for r in runs},separators=(",",":")),flush=True)
    historical=[s for s in results if s["day"]!=DISCOVERY]
    cohorts={"HISTORICAL":historical,"HISTORICAL_EXCLUDING_29_30":[s for s in historical if s["day"] not in ("2026-12-29","2026-12-30")],"REFERENCE_29_30":[s for s in historical if s["day"] in ("2026-12-29","2026-12-30")],
             "DISCOVERY_31":[s for s in results if s["day"]==DISCOVERY]}
    summary=dict(model=MODEL,observation_only=True,broker_execution_enabled=False,
                 reference_sessions=len(days),qualified=[s["day"] for s in results],excluded=excluded,
                 baseline_identity_verified=bool(historical) and not mismatches and len(historical)==len(days),
                 baseline_mismatches=mismatches,
                 discovery_identity=next((s.get("discovery_identity") for s in results if s["day"]==DISCOVERY),None),
                 policies=POLICIES,
                 notes=["Retrospective hypothesis; discovery 31 excluded from primary cohort.",
                        "MFE and MAE are subsequent causal quote samples before invalidation, not fills; no P&L.",
                        "Cricket is mirrored at ACK1 and ACK3; pure OI comparison holds all non-policy rules fixed.",
                        "No mirrored PCR thresholds assumed. CEC overlap is descriptive, no Assisted CEC trade qualification."],
                 cohorts={k:{p+"|"+m:stats([r for s in xs for r in s["runs"] if r["policy"]==p and r["mode"]==m])
                             for p in POLICIES for m in ("PURE_OI","CRICKET")} for k,xs in cohorts.items()})
    write_atomic(out/"summary.json",summary)
    for k,v in summary["cohorts"].items():
        print("MP002_COHORT",k,json.dumps(v,separators=(",",":")),flush=True)
    if not summary["baseline_identity_verified"] or DISCOVERY in excluded or summary["discovery_identity"] is False:
        raise ValueError("QUALIFICATION_NOT_COMPLETE_INSPECT_REPORT")
    print("MP002_READ_ONLY_VALIDATION_COMPLETE",out,flush=True)

if __name__=="__main__":main()
