"""Verified-candle, causal PCR/Cricket ACK qualification. Read-only, no trading."""
import argparse
from collections import Counter
from contextlib import closing
from datetime import date,datetime,time,timedelta
import json
import math
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parent))
from research_nifty_oi_mp001_v1 import dependencies,safe_out,write_atomic
from nifty_oi_mp001_ack_qualified_core_v1 import MODES,POLICIES,run,summarize,num

MODEL="MP001_ACK_QUALIFIED_RESEARCH_V1"

def legs(snapshot,strikes):
    ids={}
    for c in snapshot["catalog"]:
        k=c.get("strike");side=c.get("side");key=c.get("key")
        if not num(k) or side not in ("CE","PE") or not isinstance(key,str) or not key:continue
        idx=(float(k),side)
        if idx in ids and ids[idx]!=key:raise ValueError("AMBIGUOUS_CONTRACT_ID")
        ids[idx]=key
    return {k:dict(v,keys=[ids.get((k,"CE")),ids.get((k,"PE"))]) for k,v in strikes.items()}

def day_rows(repo,day,deps):
    common,svc,sh,q,read_observations,journal_samples,delays=deps
    start=datetime.combine(date.fromisoformat(day),time(9,15),svc.IST);end=start+timedelta(hours=6,minutes=15)
    if datetime.now(svc.IST)<end+timedelta(seconds=60):raise ValueError("SESSION_NOT_COMPLETE")
    meta=[o for o in read_observations(repo/"data/lab.db",day,svc.stamp) if o["recorded"]<=end+timedelta(seconds=60)]
    source=[o for o in common.source_rows(meta,day,svc) if start<=o["received"]<=o["recorded"]<=end+timedelta(seconds=30)]
    ids={o["id"] for o in source};by=common.anchors(source,start,svc)
    if start not in by or len(source)<1300 or max(o["received"] for o in source)<end-timedelta(minutes=1):
        raise ValueError("OPEN_CLOSE_OR_FRESH_OBSERVATION_COVERAGE")
    journal=repo/"data/live-observation/hilega-directional-market-evidence-v1"/f"{day}.jsonl"
    seq,samples=journal_samples(journal,svc.stamp,sh.canonical)
    evidence=sh.Evidence(journal);evidence.caught_up=True
    rows=[];counts=Counter(expected=125)
    with closing(common.connect(repo/"data/lab.db")) as db:
        db.execute("BEGIN")
        def snap(ident):
            r=db.execute("SELECT snapshot FROM observations WHERE session_date=? AND id=?",(day,ident)).fetchone()
            if not r:raise ValueError("SNAPSHOT_MISSING")
            return json.loads(r[0])
        opening,_=svc.unpack(snap(by[start]["id"]));base=math.floor(opening/100)*100
        for i in range(1,126):
            cut=start+timedelta(minutes=3*i);anchor=by.get(cut);prev=by.get(cut-timedelta(minutes=3))
            if not anchor or not prev or anchor["expiry"]!=prev["expiry"]:
                counts["missing_anchor_or_expiry"]+=1;continue
            _,_,pair=delays(cut,samples,meta,anchor["expiry"],day,svc.UNDERLYING,evidence,max_window=60)
            if not pair or pair["id"] not in ids or pair["recorded"]<anchor["recorded"]:
                counts["missing_pair"]+=1;continue
            body=common.g.verified_ohlc(cut,pair["received"],evidence,samples,svc,q)
            if not body or body["open"]!=pair["body"]["open"] or body["close"]!=pair["body"]["close"]:
                counts["missing_verified_ohlc"]+=1;continue
            snapshot=snap(pair["id"]);spot,strikes=svc.unpack(snapshot)
            if not num(spot) or snapshot["expiry"]!=anchor["expiry"]:raise ValueError("PAIR_IDENTITY_ERROR")
            if not all(num(body.get(k)) for k in ("open","high","low","close")):raise ValueError("INVALID_BODY")
            rows.append(dict(time=cut.isoformat(),available_at=pair["recorded"].astimezone(svc.IST).isoformat(),
                quote_received_at=pair["received"].isoformat(),observation_id=pair["id"],expiry=snapshot["expiry"],
                quote_spot=spot,body={k:body[k] for k in ("open","high","low","close")},legs=legs(snapshot,strikes)))
            counts["verified"]+=1
    if counts["verified"]<119:raise ValueError("VERIFIED_BOUNDARIES_BELOW_95_PERCENT:"+str(counts["verified"]))
    # Coverage intervals remain explicit; model resets at gaps rather than compressing the sequence.
    return base,rows,dict(counts,journal_records=seq,observations=len(source))

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--repo",type=Path,required=True);p.add_argument("--strength",type=Path,required=True)
    p.add_argument("--report",type=Path,required=True);a=p.parse_args()
    repo=a.repo.resolve();out=a.report.resolve();safe_out(repo,out)
    reference=json.loads((a.strength/"summary.json").read_text())
    if reference.get("model")!="NIFTY_OI_WALL_STRENGTH_V1" or reference.get("contact_baseline_verified") is not True:
        raise ValueError("WRONG_REFERENCE")
    days=reference["dates"]
    if days!=sorted(set(days)) or not days:raise ValueError("INVALID_CANDIDATE_DATES")
    deps=dependencies(repo);svc=deps[1];out.mkdir(parents=True,exist_ok=False)
    print("RUNTIME_PINS_PASS",flush=True)
    results=[];excluded={}
    for day in days:
        try:
            base,rows,coverage=day_rows(repo,day,deps)
        except (ValueError,OSError,KeyError,TypeError) as exc:
            excluded[day]=str(exc);print("EXCLUDED",day,str(exc),flush=True);continue
        runs=[run(rows,base,svc.cricket,p,m) for p in POLICIES for m in MODES]
        result=dict(day=day,base=base,coverage=coverage,runs=runs)
        results.append(result);write_atomic(out/f"{day}.json",result)
        print("ACK_QUALIFIED_SESSION",day,json.dumps(dict(coverage=coverage,variants={r["policy"]+"|"+r["mode"]:r["max_stage"] for r in runs}),separators=(",",":")),flush=True)
    if not results:raise ValueError("NO_QUALIFIED_SESSIONS")
    cohorts={"HISTORICAL_EXCLUDING_DISCOVERY":[r for r in results if r["day"] not in ("2026-12-29","2026-12-30")],
             "DISCOVERY_29_30":[r for r in results if r["day"] in ("2026-12-29","2026-12-30")]}
    summary=dict(model=MODEL,observation_only=True,broker_execution_enabled=False,entry_rules_changed=False,
       candidates=days,qualified=[r["day"] for r in results],excluded=excluded,
       notes=["Separate verified-input comparison, not identical to raw 57-session ACK results.",
              "ACK structure retained; verified body close is used for crossings, gaps and identity loss reset attempts, same-strike OI deltas replace moving sums.",
              "Pure OI has no PCR/Cricket gate. PCR gate requires CE >=0.90 at ACK1 and PE <=1.15 at ACK3. Cricket gate requires directional hits at those same stages.",
              "PCR reconstructed from current complete nearby ladder; Cricket uses opening fixed three-strike basket, existing scoring.",
              "Excursion uses strictly subsequent decision-pair quote samples before invalidation/gap, not executable fill or full intrabar excursion.",
              "The historical cohort is retrospective; no unseen-session claim."],
       cohorts={k:{p+"|"+m:summarize([r for s in xs for r in s["runs"] if r["policy"]==p and r["mode"]==m]) for p in POLICIES for m in MODES} for k,xs in cohorts.items()})
    write_atomic(out/"summary.json",summary)
    for k,v in summary["cohorts"].items():print("ACK_QUALIFIED_COHORT",k,json.dumps(v,separators=(",",":")),flush=True)
    print("READ_ONLY_ACK_QUALIFICATION_COMPLETE",out,flush=True)
if __name__=="__main__":main()
