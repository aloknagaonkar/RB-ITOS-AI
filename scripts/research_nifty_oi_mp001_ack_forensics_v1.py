"""Frozen-ACK forensic feature comparison on prior verified cohort. Research only."""
import argparse,json,sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parent))
from research_nifty_oi_mp001_v1 import dependencies,safe_out,write_atomic
from research_nifty_oi_mp001_ack_qualified_v1 import day_rows
from nifty_oi_mp001_ack_qualified_core_v1 import run
from nifty_oi_mp001_ack_forensics_core_v1 import extract,aggregate

MODEL="MP001_ACK_FORENSICS_V1"
DISCOVERY={"2026-12-29","2026-12-30"}

def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument("--repo",type=Path,required=True)
    p.add_argument("--qualified",type=Path,required=True);p.add_argument("--report",type=Path,required=True)
    a=p.parse_args();repo=a.repo.resolve();out=a.report.resolve();safe_out(repo,out)
    ref=json.loads((a.qualified/"summary.json").read_text())
    if ref.get("model")!="MP001_ACK_QUALIFIED_RESEARCH_V1" or ref.get("broker_execution_enabled") is not False:raise ValueError("WRONG_REFERENCE")
    days=ref["qualified"]
    if not days or days!=sorted(set(days)):raise ValueError("INVALID_REFERENCE_DATES")
    deps=dependencies(repo);svc=deps[1];out.mkdir(parents=True,exist_ok=False)
    print("RUNTIME_PINS_PASS",flush=True)
    result=[]
    for day in days:
        saved=json.loads((a.qualified/f"{day}.json").read_text())
        if saved["day"]!=day:raise ValueError("REFERENCE_DAY_MISMATCH")
        baseline=[r for r in saved["runs"] if r["policy"]=="V2D" and r["mode"]=="PURE_OI"]
        if len(baseline)!=1:raise ValueError("BASELINE_MISSING_OR_DUPLICATE")
        original=baseline[0]
        if original["max_stage"]<5:continue
        base,rows,coverage=day_rows(repo,day,deps)
        current=run(rows,base,svc.cricket,"V2D","PURE_OI")
        prior=saved["coverage"]
        # A later journal append is harmless only if every relevant coverage count and replay match.
        same_coverage=({k:v for k,v in coverage.items() if k!="journal_records"}==
                       {k:v for k,v in prior.items() if k!="journal_records"} and
                       coverage["journal_records"]>=prior["journal_records"])
        if current!=original or base!=saved["base"] or not same_coverage:
            raise ValueError("FROZEN_REPLAY_MISMATCH:"+day)
        r=extract(rows,base,svc.cricket,current)
        if not r:raise ValueError("ACK5_MISSING:"+day)
        r["day"]=day;r["coverage"]=coverage;r["journal_records_at_reference"]=prior["journal_records"]
        write_atomic(out/f"{day}.json",r);result.append(r)
        print("MP001_FORENSIC_SESSION",day,r["cohort"],json.dumps(dict(setup=r["setup"],outcome=r["outcome"],
             stages={k:dict(time=v["event"]["time"],wall=v["event"]["wall"],pcr=v["features"]["pcr"],
             cricket=v["features"]["cricket"],net_oi_delta_9m_lakh=v["features"]["net_oi_delta_9m_lakh"],
             wall_pe_oi_delta_3m_lakh=v["features"]["wall_pe_oi_delta_lakh_3m"],itm_pe_quadrant=v["features"]["itm_pe_quadrant_3m"]) for k,v in r["acks"].items()}),separators=(",",":")),flush=True)
    if not result:raise ValueError("NO_ACK5_RECORDS")
    groups={}
    for label,subset in (("ALL_DISCOVERY_INCLUSIVE",result),("HISTORICAL_EXCLUDING_DISCOVERY",[r for r in result if r["day"] not in DISCOVERY]),("DISCOVERY",[r for r in result if r["day"] in DISCOVERY])):
        groups[label]={k:aggregate([r for r in subset if r["cohort"]==k]) for k in ("STRONG_100_PLUS","WEAK_BELOW_50","MODERATE_50_99","UNPRICED")}
    summary=dict(model=MODEL,observation_only=True,broker_execution_enabled=False,entry_rules_changed=False,
       frozen_replay_verified=True,source_qualified_sessions=len(days),ack5_sessions=len(result),cohorts=groups,
       notes=["Retrospective outcome-labeled discovery only; not an out-of-sample rule test.",
              "Features use only verified prefix at each ACK and the original detector is unchanged.",
              "First ACK5 per session; strong >=100, weak <50 sampled MFE; 50-99 moderate retained; 29/30 December reported separately.",
              "Outcomes are sampled excursions before observed invalidation, not P&L or full intrabar extrema.",
              "Quadrants use same fixed contract at each 3/9-minute interval; PCR change uses same current ladder, not changing basket." ])
    write_atomic(out/"summary.json",summary)
    # Compact stdout: full per-stage statistics in summary.json.
    for label,cohorts in groups.items():
        for k,v in cohorts.items():
            stats={str(i):{f:v["stages"][str(i)].get(f) for f in ("pcr","pcr_delta_9m","cricket","net_oi_delta_9m_lakh","wall_pe_oi_delta_lakh_3m","wall_ce_oi_delta_lakh_3m","itm_pe_quadrant_3m")} for i in (1,3,4,5)}
            print("MP001_FORENSIC_COHORT",label,k,json.dumps(dict(n=v["n"],setup=v["setup"],outcome=v["outcome"],stages=stats),separators=(",",":")),flush=True)
    print("READ_ONLY_MP001_FORENSICS_COMPLETE",out,flush=True)
if __name__=="__main__":main()
