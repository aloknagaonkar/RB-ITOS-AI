"""Review frozen ACK horizons and replay independent FEC with causal MP context."""
import argparse,json,sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parent))
from research_nifty_oi_mp001_v1 import dependencies,safe_out,write_atomic
from research_nifty_oi_mp001_ack_qualified_v1 import day_rows
from nifty_oi_mp001_ack_quality_core_v1 import replay,assess
from nifty_oi_mp001_fec_overlap_core_v1 import MODEL,POLICIES,day_overlap,summarize

DISCOVERY={"2026-12-29","2026-12-30"}
def read(path):return json.loads(path.read_text())
def main():
    p=argparse.ArgumentParser(description=__doc__)
    for k in ("repo","qualified","quality","report"):p.add_argument("--"+k,type=Path,required=True)
    a=p.parse_args();repo=a.repo.resolve();out=a.report.resolve();safe_out(repo,out)
    ref=read(a.qualified/"summary.json");quality=read(a.quality/"summary.json")
    if ref.get("model")!="MP001_ACK_QUALIFIED_RESEARCH_V1" or quality.get("model")!="MP001_ACK_QUALITY_RESEARCH_V1" or quality.get("frozen_replay_verified") is not True or any(x.get("broker_execution_enabled") is not False for x in (ref,quality)):raise ValueError("INVALID_REFERENCE")
    dates=ref["qualified"]
    if dates!=quality["qualified"] or dates!=sorted(set(dates)) or not DISCOVERY.issubset(dates):raise ValueError("REFERENCE_DATES_DIFFER")
    deps=dependencies(repo);common,svc,sh,q=deps[:4];out.mkdir(parents=True,exist_ok=False)
    print("RUNTIME_PINS_PASS",flush=True)
    # Print exact existing horizon results without reinterpreting censored samples.
    for group,variants in quality["groups"].items():
        for name,s in variants.items():
            if "/NET_NEGATIVE/" in name:continue
            if name.split("/")[-1] not in ("BASE","CE_RISE","CE_RISE_2L","CRICKET","PE_FALL","CRICKET_PE_FALL_CE_RISE"):continue
            print("MP001_HORIZONS",group,name,json.dumps({k:s[k]["horizons"] for k in ("4","5")},separators=(",",":")),flush=True)
    results=[];differences={p:[] for p in POLICIES}
    for day in dates:
        old=read(a.qualified/f"{day}.json");saved=read(a.quality/f"{day}.json")
        if old["day"]!=day or saved["day"]!=day:raise ValueError("DAY_IDENTITY")
        base,rows,cov=day_rows(repo,day,deps)
        if base!=old["base"]:raise ValueError("BASE_CHANGED:"+day)
        for prior in (old["coverage"],saved["coverage"]):
            if {k:v for k,v in cov.items() if k!="journal_records"}!={k:v for k,v in prior.items() if k!="journal_records"} or cov["journal_records"]<prior["journal_records"]:raise ValueError("COVERAGE_CHANGED:"+day)
        for policy in POLICIES:
            for strict,label in ((False,"BASE"),(True,"NET_NEGATIVE")):
                r=replay(rows,base,svc.cricket,policy,strict)
                v=saved["runs"][policy][label]
                if r!=v["detector"] or assess(rows,base,svc.cricket,r)!=v["attempts"]:raise ValueError("QUALITY_REFERENCE_CHANGED:"+day+":"+policy+":"+label)
                if not strict and [x for x in old["runs"] if x["policy"]==policy and x["mode"]=="PURE_OI"]!=[r]:raise ValueError("BASE_REFERENCE_CHANGED")
            b=saved["runs"][policy]["BASE"]["detector"];n=saved["runs"][policy]["NET_NEGATIVE"]["detector"]
            # Count differences in actual event identity/timing, separate from diagnostic counters.
            if b["events"]!=n["events"] or b["excursions"]!=n["excursions"]:differences[policy].append(day)
        f=common.day_run(repo,repo/"data/lab.db",day,svc,sh,q)
        if f["base"]!=base or f["qualified_source_observations"]!=cov["observations"] or not f["coverage"].get("verified_pairs"):raise ValueError("FEC_SOURCE_MISMATCH:"+day)
        x=day_overlap(day,rows,saved,f);write_atomic(out/f"{day}.json",x);results.append(x)
        print("MP001_FEC_SESSION",day,json.dumps(summarize([x]),separators=(",",":")),flush=True)
    groups={"ALL":results,"HISTORICAL_EXCLUDING_DISCOVERY":[x for x in results if x["day"] not in DISCOVERY],"DISCOVERY":[x for x in results if x["day"] in DISCOVERY]}
    grouped={k:summarize(v) for k,v in groups.items()}
    print("ACK3_EVENT_DIFFERENCES",json.dumps(differences),flush=True)
    for k,v in grouped.items():print("MP001_FEC_COMPARE",k,json.dumps(v,separators=(",",":")),flush=True)
    write_atomic(out/"summary.json",dict(model=MODEL,observation_only=True,broker_execution_enabled=False,
        qualified=dates,ack3_event_differences=differences,groups=grouped,quality_horizons=quality["groups"],
        notes=["FEC is independently reconstructed with the existing frozen FEC/CEC research replay; not actual live ledger or executable orders.",
               "FEC opportunities include eligible candidates including those blocked by its own active position. Entries/closed trades are preserved exactly; no re-admission or simulated filter.",
               "MP context is prior verified active attempt at FEC sample record time; same-time ACK is not advance warning; stale or expiry mismatch cannot qualify.",
               "Closed FEC outcome subgroup comparison is descriptive, not a strategy backtest with changed entries; no fees or slippage.",
               "Discovery 29/30 separately; other historical dates are retrospective, not untouched holdout. Future forward comparison still required."]))
    print("READ_ONLY_MP001_FEC_OVERLAP_COMPLETE",out,flush=True)
if __name__=="__main__":main()
