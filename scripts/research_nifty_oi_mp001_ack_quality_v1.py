"""Run the three MP-001 quality experiments together on all frozen qualified sessions."""
import argparse,json,sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parent))
from research_nifty_oi_mp001_v1 import dependencies,safe_out,write_atomic
from research_nifty_oi_mp001_ack_qualified_v1 import day_rows
from nifty_oi_mp001_ack_quality_core_v1 import replay,assess,summarize,FILTERS

MODEL="MP001_ACK_QUALITY_RESEARCH_V1"
DISCOVERY={"2026-12-29","2026-12-30"}

def main():
    p=argparse.ArgumentParser(description=__doc__)
    for arg in ("repo","qualified","report"):p.add_argument("--"+arg,type=Path,required=True)
    a=p.parse_args();repo=a.repo.resolve();out=a.report.resolve();safe_out(repo,out)
    ref=json.loads((a.qualified/"summary.json").read_text())
    if ref.get("model")!="MP001_ACK_QUALIFIED_RESEARCH_V1" or ref.get("broker_execution_enabled") is not False:raise ValueError("WRONG_REFERENCE")
    days=ref["qualified"]
    if not days or days!=sorted(set(days)) or not DISCOVERY.issubset(days):raise ValueError("INVALID_REFERENCE_DATES")
    deps=dependencies(repo);svc=deps[1];out.mkdir(parents=True,exist_ok=False)
    print("RUNTIME_PINS_PASS",flush=True)
    result=[]
    for day in days:
        saved=json.loads((a.qualified/f"{day}.json").read_text())
        if saved["day"]!=day:raise ValueError("REFERENCE_DAY_MISMATCH")
        base,rows,coverage=day_rows(repo,day,deps);prior=saved["coverage"]
        if base!=saved["base"] or {k:v for k,v in coverage.items() if k!="journal_records"}!={k:v for k,v in prior.items() if k!="journal_records"} or coverage["journal_records"]<prior["journal_records"]:
            raise ValueError("FROZEN_COVERAGE_MISMATCH:"+day)
        row=dict(day=day,coverage=coverage,runs={})
        for policy in ("V2D","V2C"):
            originals=[r for r in saved["runs"] if r["policy"]==policy and r["mode"]=="PURE_OI"]
            baseline=replay(rows,base,svc.cricket,policy)
            if originals!=[baseline]:raise ValueError("FROZEN_REPLAY_MISMATCH:"+day+":"+policy)
            row["runs"][policy]={}
            for strict in (False,True):
                run=replay(rows,base,svc.cricket,policy,strict) if strict else baseline
                row["runs"][policy]["NET_NEGATIVE" if strict else "BASE"]=dict(detector=run,attempts=assess(rows,base,svc.cricket,run))
        write_atomic(out/f"{day}.json",row);result.append(row)
        print("MP001_QUALITY_SESSION",day, len(rows),json.dumps({p:{k:r["detector"]["max_stage"] for k,r in v.items()} for p,v in row["runs"].items()}),flush=True)
    groups={}
    for label,subset in (("ALL",result),("HISTORICAL_EXCLUDING_DISCOVERY",[d for d in result if d["day"] not in DISCOVERY]),("DISCOVERY",[d for d in result if d["day"] in DISCOVERY])):
        groups[label]={}
        for policy in ("V2D","V2C"):
            for strict in (False,True):
                for flag in FILTERS:
                    name=policy+"/"+("NET_NEGATIVE" if strict else "BASE")+"/"+flag
                    s=summarize(subset,policy,strict,flag);groups[label][name]=s
                    print("MP001_QUALITY",label,name,json.dumps(dict(ack4=s["4"]["sessions"],ack5=s["5"]["sessions"],
                         ack4_30m=s["4"]["horizons"]["30"],ack5_30m=s["5"]["horizons"]["30"],
                         strong_retained=s["strong_reference_retained"],strong_lost=s["strong_reference_lost"])),flush=True)
    write_atomic(out/"summary.json",dict(model=MODEL,observation_only=True,broker_execution_enabled=False,live_rules_changed=False,
       frozen_replay_verified=True,qualified=days,groups=groups,notes=[
       "ACK3 strict requires original 2/3 negative intervals AND negative 9-minute sum, with all other transitions unchanged.",
       "ACK4 overlays are research classifications, not detector state changes; ACK5 qualifies only if its own attempt passed ACK4.",
       "PE/CE deltas are matched fixed ACK4 wall contract OI changes over preceding three minutes; missing fails dependent filters.",
       "First qualifying ACK4 and ACK5 per session independently; may be different attempts. Strong retention is exact original first ACK5 identity, not a substitute attempt.",
       "15/30/60-minute horizons from evidence availability, sampled spot only, exclude invalidation row and subsequent rows; complete requires uninterrupted evidence through horizon.",
       "All observed and complete-only results separately; no realized P&L, costs, fills or intrabar evidence. Retrospective research, discovery dates separated, not prospective validation."]))
    print("READ_ONLY_MP001_ACK_QUALITY_COMPLETE",out,flush=True)
if __name__=="__main__":main()
