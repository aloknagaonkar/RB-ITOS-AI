"""Independent Farsh/Chhat reaction discovery and exact-entry role audit. Read only."""
import argparse
from collections import Counter,defaultdict
from contextlib import closing
from datetime import date,datetime,time,timedelta
import hashlib,json,math,sqlite3,sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parent))
import research_nifty_oi_wall_reactions_v1 as wall
import research_nifty_oi_wall_formation_v1 as formation
import research_nifty_oi_fec_cec_independent_v1 as common
from qualify_nifty_oi_confirmation_timing_v1 import read_observations,journal_samples
from nifty_oi_wall_reversal_context_v1 import inspect
from nifty_oi_wall_role_classifier_v1 import role

def anchors(repo,day,svc,asof=None,base=None):
    dbpath=repo/"data/lab.db"
    start=datetime.combine(date.fromisoformat(day),time(9,15),svc.IST)
    end=asof or start+timedelta(hours=6,minutes=15,seconds=30)
    meta=read_observations(dbpath,day,svc.stamp)
    events=[o for o in common.source_rows([o for o in meta if o["recorded"]<=end],day,svc)
            if start<=o["received"]<=o["recorded"]<=end]
    by=common.anchors(events,start,svc);rows=[]
    with closing(common.connect(dbpath)) as db:
        def snap(i):
            r=db.execute("SELECT snapshot FROM observations WHERE session_date=? AND id=?",(day,i)).fetchone()
            if not r:raise ValueError("MISSING_SNAPSHOT")
            return json.loads(r[0])
        if base is None:
            if start not in by:raise ValueError("MISSING_OPENING_ANCHOR")
            spot,_=svc.unpack(snap(by[start]["id"]));base=math.floor(spot/100)*100
        for cut,o in sorted(by.items()):
            r=svc.make_row(snap(o["id"]),o["id"],cut,base,rows)
            r["research_recorded_at"]=o["recorded"].isoformat();rows.append(r)
    return rows,base

def prior_at(rows,cut,asof,svc):
    return [r for r in rows if svc.stamp(r["time"])<cut and svc.stamp(r["research_recorded_at"])<=asof]

def context(repo,day,svc,sh,q):
    from market_lab import nifty_oi_trade_attribution_v1 as attr
    if hashlib.sha256(Path(attr.__file__).read_bytes()).hexdigest()!="18a67d7769258b3e9bb8604db3ec90f80d341783c404b4402f37a38555d6f81a":raise ValueError("ATTRIBUTION_SOURCE_PIN_MISMATCH")
    entries=attr.view(repo,day)["entries"]
    state_rows=attr.read_rows(repo,day)
    journal=repo/"data/live-observation/hilega-directional-market-evidence-v1"/f"{day}.jsonl"
    _,samples=journal_samples(journal,svc.stamp,sh.canonical)
    e=sh.Evidence(journal);e.caught_up=True
    results=[]
    for x in sorted(entries.values(),key=lambda x:x["entry_time"]):
        if not x["trade_id"].startswith(day+"-F-"):continue
        cut,asof=svc.stamp(x["signal_time"]),svc.stamp(x["entry_time"])
        out={k:x.get(k) for k in ("trade_id","pattern","source","side","wall_level","signal_time","entry_time","entry_spot","observation_id","expiry")}
        try:
            if x.get("source") not in ("MATCHED_ENTRY_SNAPSHOT","RECONSTRUCTED_EXACT_RETRY"):
                raise ValueError("EXACT_ENTRY_NOT_VERIFIED")
            slots=[r for r in state_rows if svc.stamp(r["time"])==cut]
            base=slots[0]["base"] if len(slots)==1 else None
            rows,base=anchors(repo,day,svc,asof,base)
            rows=prior_at(rows,cut,asof,svc)
            b=common.g.verified_ohlc(cut,asof,e,samples,svc,q)
            p=common.g.verified_ohlc(cut-timedelta(minutes=3),asof,e,samples,svc,q)
            out.update(context=inspect(x["side"],x["wall_level"],x["expiry"],cut,asof,rows,b,p,x["entry_spot"]),
                       body=b,previous_body=p,reconstruction="RAW_CAUSAL_ANCHORS_NOT_ORIGINAL_WORKER_HISTORY",
                       base=base,stored_prior_rows=[dict(time=r.get("time"),observed_at=r.get("observed_at"),
                         expiry=r.get("expiry"),role=role(r,x["wall_level"],x["side"])) for r in state_rows
                         if cut-timedelta(minutes=30)<=svc.stamp(r["time"])<cut])
        except (ValueError,KeyError,TypeError,OSError,sqlite3.Error) as exc:
            out["unavailable"]=str(exc)
        results.append(out)
    return results

def features(r):
    s=formation.sequence(r)
    sign=1 if r["kind"]=="FARSH" else -1
    p=r.get("pcr");net=r.get("net_oi")
    return dict(wall_oi_rise=s["wall_oi_rise_2of3"],wall_oi_fall=s["wall_oi_fall_2of3"],
        flow_aligned=s["flow_aligned_2of3"],opposite_oi_rise=s["opposite_oi_rise_2of3"],
        cricket="ALIGNED" if (r.get("signal") or {}).get("direction")==("BULLISH" if sign==1 else "BEARISH") else "NOT_ALIGNED_OR_MISSING",
        pcr="PASS" if isinstance(p,(int,float)) and (p>=.9 if sign==1 else p<=1.15) else "FAIL_OR_MISSING",
        net_oi="ALIGNED" if isinstance(net,(int,float)) and sign*net>=600000 else "NOT_ALIGNED_OR_MISSING",
        itm=r["quadrants"]["candidate_itm"].get("quadrant","UNAVAILABLE"),
        wall_quadrant=r["quadrants"]["put_at_wall" if sign==1 else "call_at_wall"].get("quadrant","UNAVAILABLE"),
        opposite_quadrant=r["quadrants"]["call_at_wall" if sign==1 else "put_at_wall"].get("quadrant","UNAVAILABLE"))

def summarize(rs):
    groups=defaultdict(list)
    for r in rs:
        c=r["role_context"];k=r["kind"]
        groups[k+"|ALL_EPISODES"].append(r)
        groups[k+"|ROLE="+c["role"]].append(r)
        groups[k+"|PATH="+c["price_path"]].append(r)
        if c["genuine_reversal_candidate"]:
            groups[k+"|GENUINE_REVERSAL_CANDIDATE"].append(r)
            for key,value in r["research_features"].items():groups[k+"|GENUINE|"+key+"="+str(value)].append(r)
    return {k:wall.stats(v) for k,v in sorted(groups.items())}

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--repo",required=True,type=Path);p.add_argument("--report",required=True,type=Path)
    p.add_argument("--baseline-report",type=Path);p.add_argument("--audit-day");p.add_argument("--audit-only",action="store_true")
    a=p.parse_args();repo=a.repo.resolve();out=a.report.resolve()
    if out==repo or repo in out.parents or out.exists():raise ValueError("NEW_REPORT_OUTSIDE_REPO_REQUIRED")
    sys.path.insert(0,str(repo/"backend"))
    from market_lab import nifty_three_strike_oi_service_v1 as svc,nifty_oi_row_f_shadow_v1 as sh,nifty_oi_quadrant_v1 as q
    for mod in (svc,sh,q):
        if hashlib.sha256(Path(mod.__file__).read_bytes()).hexdigest()!=common.PINS[Path(mod.__file__).name]:raise ValueError("RUNTIME_PIN_MISMATCH")
    print("RUNTIME_PINS_PASS",flush=True)
    if not a.audit_only and not a.baseline_report:raise ValueError("QUALIFIED_BASELINE_REPORT_REQUIRED")
    if a.audit_only and not a.audit_day:raise ValueError("AUDIT_DAY_REQUIRED")
    out.mkdir(parents=True)
    if a.audit_day:
        results=context(repo,a.audit_day,svc,sh,q)
        (out/"live_entry_audit.json").write_text(json.dumps(results,indent=2,allow_nan=False))
        for row in results:print("LIVE_ROLE_AUDIT",json.dumps(row,separators=(",",":")),flush=True)
    if a.audit_only:return
    ref=json.loads((a.baseline_report/"summary.json").read_text())
    if ref.get("model")!="NIFTY_OI_WALL_ROLE_RETEST_RESEARCH_V1" or ref.get("observation_only") is not True or ref.get("broker_execution_enabled") is not False:raise ValueError("WRONG_BASELINE_REPORT")
    days=ref["accepted_dates"]
    if len(days)!=len(set(days)) or days!=sorted(days):raise ValueError("INVALID_BASELINE_DATES")
    allrows=[];accepted=[];skips={}
    for i,day in enumerate(days):
        try:
            r=wall.day_run(repo,repo/"data/lab.db",day,svc,sh,q)
            if r["coverage"]["verified_boundaries"]/r["coverage"]["expected_boundaries"]<.8:raise ValueError("CONTACT_COVERAGE_BELOW_80_PERCENT")
            rows,base=anchors(repo,day,svc,base=r["opening_base"])
            episodes=[]
            for x in r["contacts"]:
                if not x["episode_first"]:continue
                cut=svc.stamp(x["time"]);asof=svc.stamp(x["quote_received_at"])
                x["role_context"]=inspect(x["side"],x["wall_strike"],x["expiry"],cut,asof,prior_at(rows,cut,asof,svc),x["body"],x.get("previous_candle"),x["spot"])
                x["research_features"]=features(x)
                x["cohort"]="DISCOVERY" if day in ("2026-12-29","2026-12-30") else "DEVELOPMENT" if i<34 else "LATER_RETROSPECTIVE"
                episodes.append(x)
            (out/f"{day}.json").write_text(json.dumps(dict(day=day,coverage=r["coverage"],episodes=episodes),allow_nan=False,separators=(",",":")))
            allrows.extend(episodes);accepted.append(day)
            print("ROLE_SESSION",day,len(episodes),json.dumps(dict(Counter(x["kind"]+"|"+x["role_context"]["role"] for x in episodes))),flush=True)
        except (OSError,KeyError,TypeError,ValueError,sqlite3.Error) as exc:
            skips[day]=str(exc);print("ROLE_SKIP",day,str(exc),flush=True)
    cohorts={k:summarize([r for r in allrows if r["cohort"]==k]) for k in ("DEVELOPMENT","LATER_RETROSPECTIVE","DISCOVERY")}
    agg=summarize(allrows)
    summary=dict(model="NIFTY_OI_ESTABLISHED_WALL_REVERSAL_DISCOVERY_V1",observation_only=True,broker_execution_enabled=False,
        trade_simulation=False,full_tick_continuity_verified=False,accepted_dates=accepted,expected_dates=days,skips=skips,
        all=agg,cohorts=cohorts,notes=["All historical cohorts retrospective; no untouched holdout.",
        "Strict candidate uses 30m continuous prior role evidence, >=9m same-role streak, previous candle and current body holding side, directional candle and quote still on held side.",
        "20-point wall contact, 15-minute episode quiet interval; no EMA/RSI, no entry gate or option P&L.",
        "Outcomes are sampled spot excursions after the contact, not simulated trade results. Missing evidence is not a rejection signal."])
    (out/"summary.json").write_text(json.dumps(summary,indent=2,allow_nan=False))
    for group,stats in {"ALL":agg,**cohorts}.items():
        for k,v in stats.items():
            print("ROLE_AGG",group,k,json.dumps(dict(contacts=v["contacts"],sessions=v["sessions"],h15=v["horizons"]["15"],h30=v["horizons"]["30"]),separators=(",",":")),flush=True)
    print("ROLE_DATE_COVERAGE",len(accepted),len(days),json.dumps(skips),flush=True)
    if not accepted:raise SystemExit("NO_QUALIFIED_SESSIONS")
    print("READ_ONLY_REVERSAL_DISCOVERY_COMPLETE",out,flush=True)
if __name__=="__main__":main()
