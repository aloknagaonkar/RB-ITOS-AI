"""MP-WNC-01: retrospective sequence qualification; no trading or live writes.

Reuse pinned historical PCR and wall qualification reports. Read only the exact
saved observation IDs to recover the frozen opening-basket net at each stage.
"""
import argparse
from collections import Counter, defaultdict
from contextlib import closing
from datetime import date
import hashlib
import json
from pathlib import Path
from statistics import mean, median
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
import research_nifty_oi_mrpe_three_strike_pcr_v1 as pcr
from research_nifty_oi_mrpe_three_strike_pcr_v1 import (
    audit, candidate, core, dependencies, need, safe_out, write_atomic,
)

MODEL = "MP_WNC_01_DIVERGENCE_SEQUENCE_RESEARCH_V1"
PIN = "0facb5cf91500941e038a3ae5b92f57999301a262c0b01fb6a2ca14daf5e02d5"
STAGES = ("BREAK", "RETEST", "ROLE_FLIP")
VARIANTS = ("V0_OPPOSED_BASELINE", "V1_WALL_LEVEL", "V2_WALL_MOMENTUM",
            "V3_FULL_LOCAL_DIVERGENCE", "V4_EXACT_SEQUENCE",
            "V5_FULL_LEVEL", "V6_FIXED_LEVEL", "V7_ATM_LEVEL")
FIXED = "V2_OPEN_FIXED_LEVEL"
WALL = "V4_ACK_WALL_LEVEL"
MOMENTUM = "V5_WALL_MOMENTUM"
HORIZONS = (3, 9, 15, 30)


def combine(*tests):
    if "UNAVAILABLE" in tests:
        return "UNAVAILABLE"
    return "PASS" if all(x == "PASS" for x in tests) else "FAIL"


def check(value, predicate):
    return "UNAVAILABLE" if not core.num(value) else "PASS" if predicate(value) else "FAIL"


def move(a, b, direction):
    return "UNAVAILABLE" if not all(core.num(x) for x in (a, b)) else check(b-a, lambda x: direction*x > 0)


def stage_labels(current, previous, direction, prior_exact, identity):
    # Tests use only the current and already-observed preceding stage.
    full = check(current["full"], lambda x: direction*(x-1) < 0)
    wall = check(current["wall_pcr"], lambda x: direction*(x-1) > 0)
    diverge = combine(full, wall)
    if previous is None:
        exact = combine(diverge, check(current["net"], lambda x: direction*x < 0), identity)
    else:
        exact = combine(prior_exact, diverge, identity,
                        move(previous["wall_pcr"], current["wall_pcr"], direction),
                        move(previous["net"], current["net"], direction))
        if current["stage"] == "ROLE_FLIP":
            # Retest and flip may share one source observation. No invented extra delta.
            if current["observation_id"] == previous["observation_id"]:
                exact = combine(prior_exact, diverge, identity)
            exact = combine(exact, check(current["net"], lambda x: direction*x > 0))
    return dict(zip(VARIANTS, ("PASS", wall, current["momentum"], diverge, exact,
        check(current["full"], lambda x: direction*(x-1)>0),
        check(current.get("fixed_pcr"),lambda x:direction*(x-1)>0),
        check(current.get("atm_pcr"),lambda x:direction*(x-1)>0))))


def stats(records):
    out = {"stage_events": len(records), "event_sessions": len({r["day"] for r in records}),
           "attempt_end_status": dict(Counter(r["terminal_status"] for r in records)), "horizons": {}}
    for h in HORIZONS:
        good = [(r["day"], r["forward"][str(h)]) for r in records
                if r["forward"][str(h)]["status"] == "COMPLETE"]
        by = defaultdict(list)
        for d, f in good: by[d].append(f["terminal"])
        out["horizons"][str(h)] = dict(complete=len(good), incomplete=len(records)-len(good),
            sessions=len(by), positive=sum(f["terminal"] > 0 for _, f in good),
            median_daily_mean=round(median(mean(v) for v in by.values()), 4) if by else None,
            **{"median_"+k: round(median(f[k] for _, f in good), 4) if good else None
               for k in ("terminal", "mfe", "mae")})
    return out


def summarize(records):
    output = {}
    for stage in STAGES:
        for direction in (0, 1, -1):
            rs = [r for r in records if r["stage"] == stage and (direction == 0 or r["direction"] == direction)]
            group = {}
            for v in VARIANTS:
                states = {s: stats([r for r in rs if r["labels"][v] == s])
                          for s in ("PASS", "FAIL", "UNAVAILABLE", "NEUTRAL")}
                group[v] = states
            output[stage+"|"+{0:"ALL",1:"BULLISH",-1:"BEARISH"}[direction]] = group
    return output


def join_report(day, report, sequences, get_snapshot, net_reference=None):
    need(report["baseline_identity"] is True and report["day"] == day, "REPORT_IDENTITY")
    base = report["base"]
    index = {}
    for r in report["events"]:
        if not r["pattern"].startswith("MP003_"): continue
        key = (r["attempt"], r["stage"])
        need(key not in index, "DUPLICATE_STAGE")
        index[key] = r
    used = set()
    output = []
    for attempt, seq in enumerate(sequences, 1):
        direction = seq["direction"]
        prior = None
        anchor = None
        prior_exact = "PASS"
        records = []
        for stage, ref in (("BREAK", dict(time=seq["break_time"], available_at=seq["break_available_at"],
                              observation_id=seq["break_id"], spot=seq["break_spot"])),
                           ("RETEST", seq["retest"]), ("ROLE_FLIP", seq["role_flip"])):
            if ref is None: continue
            key = attempt, stage
            r = index[key]
            used.add(key)
            need(r["pattern"] == "MP003_"+seq["break_sign_state"] and r["pattern_direction"] == direction
                 and r["phase_direction"] == direction and r["event_wall"] == r["anchor_wall"] == seq["wall"]
                 and r["expiry"] == seq["expiry"] and r["attempt_end_status"] == seq["terminal_status"]
                 and all(r[k] == ref[k] for k in ("time", "available_at", "observation_id")),
                 "WALL_PCR_EVENT_MISMATCH")
            if "spot" in ref: need(r["spot"] == ref["spot"], "QUOTE_IDENTITY")
            if "stages" in seq:
                need(r["forward"] == seq["stages"][stage]["forward"] and r["spot"] == seq["stages"][stage]["spot"],
                     "FORWARD_IDENTITY")
            if seq["break_sign_state"] != "OPPOSED": continue
            row = get_snapshot(r)
            fixed = (base, base+50, base+100)
            local = (seq["wall"]-50, seq["wall"], seq["wall"]+50)
            if anchor is None: anchor = row
            comparable = [anchor, row] if prior is None else [anchor, prior["_row"], row]
            identity = "PASS" if all(core.same_keys(comparable,k) for k in set(fixed+local)) else "UNAVAILABLE"
            nets = audit.basket_net([row], base)
            net = audit.lakh(nets[0]) if nets else None
            expected = (seq["break_net_lakh"] if stage == "BREAK" else seq["retest"]["net_lakh"]
                        if stage == "RETEST" else net)
            if net_reference is not None: expected = net_reference[r["time"]]
            need(net == expected, "NET_OI_REFERENCE_MISMATCH")
            f = r["features"]
            need(tuple(f["local"]["ACK_WALL"]["strikes"]) == local and
                 tuple(f["local"]["OPEN_FIXED"]["strikes"]) == fixed, "FROZEN_BASKET_MISMATCH")
            wall_value = f["local"]["ACK_WALL"]["level"]
            if all(core.same_keys([anchor,row],k) for k in local):
                need(wall_value == pcr.ratio(row,local), "LOCAL_PCR_REFERENCE_MISMATCH")
            need(f["full_level"] == pcr.ratio(row,tuple(core.near(row))), "FULL_PCR_REFERENCE_MISMATCH")
            item = dict(day=day, mode=report["mode"], attempt=attempt, stage=stage, direction=direction,
                        wall=seq["wall"], time=r["time"], available_at=r["available_at"],
                        observation_id=r["observation_id"], expiry=r["expiry"], spot=r["spot"],
                        full=f["full_level"], wall_pcr=wall_value, net=net,
                        fixed_pcr=f["local"]["OPEN_FIXED"]["level"],
                        atm_pcr=f["local"]["ACK_ATM"]["level"],
                        momentum=f["states"][MOMENTUM], wall_delta9=f["local"]["ACK_WALL"]["delta9"],
                        terminal_status=seq["terminal_status"], forward=r["forward"])
            item["labels"] = stage_labels(item,prior,direction,prior_exact,identity)
            prior_exact = item["labels"]["V4_EXACT_SEQUENCE"]
            prior = dict(item,_row=row)
            records.append(item)
        output.extend(records)
    need(used == set(index), "UNMATCHED_PCR_EVENTS")
    return output


def self_test():
    def a(stage, n, p, f, ident):
        return dict(stage=stage,net=n,wall_pcr=p,full=f,observation_id=ident,momentum="PASS")
    for d in (1,-1):
        def signed(stage,n,p,f,i): return a(stage,n*d,1+d*p,1-d*f,i)
        b=signed("BREAK",-50,.18,.11,1)
        r=signed("RETEST",-35,.25,.095,2)
        s=signed("ROLE_FLIP",3,.45,.04,3)
        assert stage_labels(b,None,d,"PASS","PASS")[VARIANTS[4]]=="PASS"
        assert stage_labels(r,b,d,"PASS","PASS")[VARIANTS[4]]=="PASS"
        assert stage_labels(s,r,d,"PASS","PASS")[VARIANTS[4]]=="PASS"
        assert stage_labels(dict(s,net=-3*d),r,d,"PASS","PASS")[VARIANTS[4]]=="FAIL"
        assert stage_labels(s,r,d,"FAIL","PASS")[VARIANTS[4]]=="FAIL"
        assert stage_labels(s,r,d,"PASS","UNAVAILABLE")[VARIANTS[4]]=="UNAVAILABLE"
        same=dict(r,stage="ROLE_FLIP",net=3*d)
        assert stage_labels(same,same,d,"PASS","PASS")[VARIANTS[4]]=="PASS"
    assert stats([])["horizons"]["15"]["complete"]==0
    # End-to-end stage join with frozen strikes, read-only source adapter and exact IDs.
    from datetime import datetime,timedelta
    t=datetime.fromisoformat("2026-12-31T10:00:00+05:30")
    rows=[]; tl=[]; es=[]
    for i in range(3):
        at=t+i*timedelta(minutes=3)
        # Larger calls outside the wall basket preserve full opposition.
        legs={k:dict(keys=[f"C{k}",f"P{k}"],call_oi=100 if k<300 else 1000,
                     put_oi=120+10*i if k<300 else 10,
                     call_chg=100000,put_chg=50000+30000*i) for k in (100,150,200,250,300)}
        r=dict(time=at.isoformat(),available_at=(at+timedelta(seconds=30)).isoformat(),
               expiry="2027-01-05",observation_id=i,quote_spot=200+i,legs=legs)
        rows.append(r)
        net=audit.lakh(audit.basket_net([r],150)[0])
        tl.append(dict(time=r["time"],available_at=r["available_at"],expiry=r["expiry"],
                       observation_id=i,spot=r["quote_spot"],net_oi_lakh=net))
    es=[dict(tl[0],kind="CHHAT_TOOTA",wall=200),
        dict(tl[1],kind="CHHAT_TOOTA_RETEST",wall=200,break_at=rows[0]["time"]),
        dict(tl[2],kind="ROLE_FLIP_ESTABLISHED",wall=200,from_role="CHHAT",to_role="FARSH")]
    empty={"events":[]}
    records=pcr.analyze("2026-12-31","SYNTHETIC",150,rows,lambda _:None,
                       {"V2D":empty},{"V2E_MAX3":empty,"V2D_MAX2":empty},tl,es)
    seq=candidate.replay(tl,es)["sequences"]
    report=dict(day="2026-12-31",mode="SYNTHETIC",base=150,baseline_identity=True,events=records)
    joined=join_report("2026-12-31",report,seq,lambda r: rows[r["observation_id"]],
                       {r["time"]:r["net_oi_lakh"] for r in tl})
    assert len(joined)==3 and all(r["labels"]["V4_EXACT_SEQUENCE"]=="PASS" for r in joined), joined
    report["events"][0]["observation_id"]=999
    try: join_report("2026-12-31",report,seq,lambda r: rows[r["observation_id"]])
    except ValueError: pass
    else: raise AssertionError("MISMATCH_NOT_REJECTED")
    print("MP_WNC_01_SELF_TEST_PASS",flush=True)


def load(path): return json.loads(path.read_text())


def main():
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--self-test",action="store_true")
    ap.add_argument("--repo",type=Path)
    ap.add_argument("--historical-pcr",type=Path)
    ap.add_argument("--historical-wall",type=Path)
    ap.add_argument("--discovery-pcr",type=Path)
    ap.add_argument("--dec31-audit",type=Path)
    ap.add_argument("--jan01-audit",type=Path)
    ap.add_argument("--report",type=Path)
    args=ap.parse_args()
    need(hashlib.sha256(Path(pcr.__file__).read_bytes()).hexdigest()==PIN,"PCR_SOURCE_PIN")
    pcr.verify()
    self_test()
    if args.self_test: return
    need(all(vars(args)[k] for k in ("repo","historical_pcr","historical_wall","discovery_pcr",
                                    "dec31_audit","jan01_audit","report")),"REQUIRED_ARGUMENTS")
    repo=args.repo.resolve(); out=args.report.resolve(); safe_out(repo,out)
    hs=load(args.historical_pcr/"summary.json")
    ws=load(args.historical_wall/"summary.json")
    ds=load(args.discovery_pcr/"summary.json")
    for s, model in ((hs,pcr.MODEL),(ws,pcr.qualification.MODEL),(ds,pcr.MODEL)):
        need(s["model"]==model and s["broker_execution_enabled"] is False and s["engine_changed"] is False
             and not s["excluded"],"REPORT_PROVENANCE")
    days=hs["qualified"]
    need(hs["scope"]=="historical" and ds["scope"]=="discovery" and days==ws["qualified"]
         and len(days)==50 and days==sorted(set(days)) and days[-2:]==["2026-12-29","2026-12-30"]
         and all(date.fromisoformat(d).isoformat()==d for d in days),"HISTORICAL_COHORT")
    older=days[:-2]
    splits=dict(HISTORICAL_48=older,EARLY_24=older[:24],LATE_24=older[24:],REFERENCE_29_30=days[-2:])
    discovery={"2026-12-31":load(args.dec31_audit)}
    jan=load(args.jan01_audit)
    need(jan["live_candle_availability_verified"] is False,"RECOVERED_PROVENANCE")
    for delay, report in jan["all_latency_runs"].items():
        discovery["2027-01-01_LATENCY_"+delay]=report
    need(set(discovery)==set(ds["qualified"])=={"2026-12-31",*[f"2027-01-01_LATENCY_{d}" for d in (0,30,45)]},
         "DISCOVERY_COHORT")
    splits.update({"DEC31_VERIFIED":["2026-12-31"],**{f"JAN01_RECOVERED_{d}S":[f"2027-01-01_LATENCY_{d}"] for d in (0,30,45)}})
    deps=dependencies(repo); common,svc=deps[:2]
    out.mkdir(parents=True,exist_ok=False)
    results={}
    with closing(common.connect(repo/"data/lab.db")) as db:
        db.execute("PRAGMA query_only=ON")
        need(db.execute("PRAGMA query_only").fetchone()[0]==1,"READ_ONLY_REQUIRED")
        db.execute("BEGIN")
        for label in [*days,*discovery]:
            day=label[:10]
            cache={}
            def snapshot(r):
                key=r["observation_id"]
                if key not in cache:
                    rec=db.execute("SELECT snapshot FROM observations WHERE session_date=? AND id=?",(day,key)).fetchone()
                    need(rec is not None,"MISSING_ORIGINAL_SNAPSHOT")
                    s=json.loads(rec[0]);spot,strikes=svc.unpack(s)
                    cache[key]=dict(quote_spot=spot,expiry=s["expiry"],legs=audit.legs(s,strikes))
                row=cache[key]
                need(row["quote_spot"]==r["spot"] and row["expiry"]==r["expiry"],"SNAPSHOT_IDENTITY")
                return row
            if label in discovery:
                d=discovery[label]
                seq=candidate.replay(d["timeline"],d["wall_events"])["sequences"]
                ref={r["time"]:r["net_oi_lakh"] for r in d["timeline"]}
                source=load(args.discovery_pcr/(label+".json"))
            else:
                w=load(args.historical_wall/(day+".json"))
                need(w["day"]==day and w["baseline_identity"] is True,"WALL_REPORT_IDENTITY")
                seq=w["sequences"];ref=None
                source=load(args.historical_pcr/(day+".json"))
            mode=source["mode"]
            need(mode==("RECOVERED_HYPOTHETICAL_"+label.rsplit("_",1)[-1]+"S" if "LATENCY" in label else "CONTEMPORANEOUS_VERIFIED"),
                 "EVIDENCE_MODE")
            rs=join_report(day,source,seq,snapshot,ref)
            results[label]=rs
            write_atomic(out/(label+".json"),dict(day=day,mode=mode,records=rs))
            print("WNC_SESSION",label,json.dumps(dict(records=len(rs),exact={st:sum(r["stage"]==st and r["labels"][VARIANTS[4]]=="PASS" for r in rs) for st in STAGES})),flush=True)
    for label,rs in results.items():
        for r in rs:
            if r["labels"]["V4_EXACT_SEQUENCE"]=="PASS":
                print("WNC_EXACT_STAGE",label,json.dumps(r,separators=(",",":")),flush=True)
    cohorts={name:summarize([r for d in labels for r in results[d]]) for name,labels in splits.items()}
    write_atomic(out/"summary.json",dict(model=MODEL,qualified=list(results),cohorts=cohorts,
        observation_only=True,engine_changed=False,broker_execution_enabled=False,auto_promotion=False,
        notes=["Exact candidate is predeclared from discovery. At break: opening net and full PCR oppose price, wall PCR aligns. At retest: local PCR and opening net improve directionally; full remains opposed. At role flip: both further improve unless same observation, and opening net has crossed zero.",
               "All stages require frozen contract identity. Unknown is not zero. Stage selection uses no subsequent outcome. Same-observation retest/flip not independent.",
               "Historical 48, early/late 24, Dec29/30 and latency discovery cohorts separate. No forward holdout claim. Outcomes sampled spot points, not fills or returns."] ))
    for name,groups in cohorts.items():
        for key,variants in groups.items():
            compact={}
            for v,states in variants.items():
                p=states["PASS"];f=states["FAIL"]; u=states["UNAVAILABLE"]
                compact[v]=dict(events=p["stage_events"],not_pass=f["stage_events"]+states["NEUTRAL"]["stage_events"],
                    unknown=u["stage_events"],sessions=p["event_sessions"],terminal=p["attempt_end_status"],
                    **{"h"+str(h):p["horizons"][str(h)] for h in (15,30)})
            print("WNC_COHORT",name,key,json.dumps(compact,separators=(",",":")),flush=True)
    print("MP_WNC_01_HISTORICAL_RESEARCH_COMPLETE",out,flush=True)


if __name__=="__main__": main()
