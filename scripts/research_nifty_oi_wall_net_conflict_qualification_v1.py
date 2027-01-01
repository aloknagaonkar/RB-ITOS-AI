"""Historical retrospective qualification of frozen MP-003 candidate. No trading or live writes."""
import argparse
from collections import Counter, defaultdict
from datetime import date
import hashlib
import json
from pathlib import Path
import sqlite3
from statistics import median, mean
import sys

sys.path.insert(0,str(Path(__file__).resolve().parent))
import research_nifty_oi_wall_net_conflict_v1 as candidate
import research_nifty_oi_mp002_qualification_v1 as mirror
import nifty_oi_mp001_ack_qualified_core_v1 as mp1_core
from research_nifty_oi_mp001_ack_qualified_v1 import day_rows
from research_nifty_oi_mp001_v1 import dependencies, safe_out, write_atomic
from audit_nifty_oi_session_v1 import timeline

MODEL="WALL_NET_SIGN_CONFLICT_HISTORICAL_QUALIFICATION_V1"
REFERENCE_DAYS=("2026-12-29","2026-12-30")
PINS={
    "research_nifty_oi_wall_net_conflict_v1.py":"305b9755d6affd48e6ad4a57ed46d086b64accc3345459dc121e8e7fa5e195d6",
    "research_nifty_oi_mp002_qualification_v1.py":"0a2ea6fbfc27968b51157ae936c94552b3a27461d45449a751b9226e2936874f",
    "nifty_oi_fcw_lifecycle_v1.py":"303bc14b4758986783dbec4d4a938df10a1d1b9f0d5907b311652209a7b553a4",
}

def verify():
    root=Path(__file__).resolve().parent
    for name,h in PINS.items():
        if hashlib.sha256((root/name).read_bytes()).hexdigest()!=h:
            raise ValueError("SOURCE_PIN_MISMATCH:"+name)
    mirror.verify_pins()

def median_or_none(xs):return round(median(xs),4) if xs else None

def sample_stats(records,h):
    """records are (date, stage) pairs; no execution or order of threshold hits inferred."""
    v=[(day,r["forward"][str(h)]) for day,r in records]
    good=[(day,r) for day,r in v if r["status"]=="COMPLETE"]
    clustered=defaultdict(list)
    for day,r in good:clustered[day].append(r["terminal"])
    return dict(complete=len(good),incomplete=len(v)-len(good),sessions=len(clustered),
        median_mfe=median_or_none([r["mfe"] for _,r in good]),
        median_mae=median_or_none([r["mae"] for _,r in good]),
        median_terminal=median_or_none([r["terminal"] for _,r in good]),
        median_daily_mean_terminal=median_or_none([mean(x) for x in clustered.values()]),
        positive_terminal=sum(r["terminal"]>0 for _,r in good),
        mfe_ge20=sum(r["mfe"]>=20 for _,r in good),
        mfe_ge40=sum(r["mfe"]>=40 for _,r in good),
        mae_ge20=sum(r["mae"]>=20 for _,r in good))

def stats(sessions):
    groups=defaultdict(list)
    counts=Counter()
    for s in sessions:
        for a in s["sequences"]:
            label=a["break_sign_state"]
            counts[label+"|BREAK"]+=1
            if a["retest"]:counts[label+"|RETEST"]+=1
            if a["role_flip"]:counts[label+"|ROLE_FLIP"]+=1
            for stage,r in a["stages"].items():
                # Direction and MP overlap are diagnostics, not tuned filters.
                groups[label+"|"+stage+"|ALL"].append((s["day"],r))
                direction="BULLISH" if a["direction"]==1 else "BEARISH"
                groups[label+"|"+stage+"|"+direction].append((s["day"],r))
                groups[label+"|"+stage+"|MP_STAGE_"+r["mp_context"]].append((s["day"],r))
                if stage=="RETEST":
                    groups[label+"|"+stage+"|RETEST_"+a["retest"]["sign_state"]].append((s["day"],r))
    return dict(session_count=len(sessions),counts=dict(counts),groups={
        k:{"events":len(xs),"event_sessions":len({d for d,_ in xs}),
           "horizons":{str(h):sample_stats(xs,h) for h in candidate.HORIZONS}}
        for k,xs in sorted(groups.items())})

def add_stages(seqs,tl,mp1,mp2):
    rows={candidate.stamp(r["time"]):r for r in tl}
    for a in seqs:
        a["stages"]={}
        for name,t in (("BREAK",a["break_time"]),("RETEST",a["retest"]["time"] if a["retest"] else None),
                       ("ROLE_FLIP",a["role_flip"]["time"] if a["role_flip"] else None)):
            if t is None:continue
            at=candidate.stamp(t);row=rows[at]
            direction=a["direction"]
            primary=mp1["V2D"] if direction==-1 else mp2["V2E_MAX3"]
            stages=candidate.active_stage({"primary":primary},at)
            stage=stages["primary"]
            context="0" if stage==0 else "1_2" if stage<=2 else "3_PLUS"
            a["stages"][name]={"time":t,"available_at":row["available_at"],"spot":row["spot"],
              "observation_id":row["observation_id"],"mp_context":context,"mp_stage":stage,
              "forward":{str(h):candidate.forward(rows,at,a["expiry"],row["spot"],direction,h) for h in candidate.HORIZONS}}
    return seqs

def self_test():
    candidate.self_test()
    from datetime import datetime,timedelta
    t=datetime.fromisoformat("2026-12-31T10:00:00+05:30")
    rows=[dict(time=(t+i*timedelta(minutes=3)).isoformat(),
               available_at=(t+i*timedelta(minutes=3)+timedelta(seconds=30)).isoformat(),observation_id=i,
               expiry="2027-01-05",spot=100+i,net_oi_lakh=-1) for i in range(12)]
    e=[dict(rows[0],kind="CHHAT_TOOTA",wall=100),
       dict(rows[1],kind="CHHAT_TOOTA_RETEST",wall=100,break_at=rows[0]["time"]),
       dict(rows[2],kind="ROLE_FLIP_ESTABLISHED",wall=100,from_role="CHHAT",to_role="FARSH")]
    seq=candidate.replay(rows,e)["sequences"]
    fake={"events":[]}
    add_stages(seq,rows,{"V2D":fake},{"V2E_MAX3":fake})
    assert seq[0]["stages"]["ROLE_FLIP"]["spot"]==102
    assert seq[0]["stages"]["ROLE_FLIP"]["forward"]["3"]["terminal"]==1
    r=stats([{"day":"2026-12-31","sequences":seq}])
    assert r["groups"]["OPPOSED|RETEST|ALL"]["horizons"]["15"]["positive_terminal"]==1
    assert r["groups"]["OPPOSED|ROLE_FLIP|ALL"]["horizons"]["30"]["incomplete"]==1
    print("HISTORICAL_WALL_NET_CONFLICT_SELF_TEST_PASS",flush=True)

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--self-test",action="store_true")
    p.add_argument("--repo",type=Path)
    p.add_argument("--reference",type=Path)
    p.add_argument("--report",type=Path)
    a=p.parse_args()
    verify();self_test()
    if a.self_test:return
    if not all((a.repo,a.reference,a.report)):p.error("--repo --reference --report required")
    repo=a.repo.resolve();out=a.report.resolve();safe_out(repo,out)
    ref=json.loads((a.reference/"summary.json").read_text())
    if ref.get("model")!="MP001_ACK_QUALIFIED_RESEARCH_V1" or ref.get("broker_execution_enabled") is not False:
        raise ValueError("WRONG_REFERENCE")
    days=ref["qualified"]
    if len(days)!=50 or days!=sorted(set(days)) or any(date.fromisoformat(d).isoformat()!=d or d>REFERENCE_DAYS[-1] for d in days) or not set(REFERENCE_DAYS)<=set(days):
        raise ValueError("REFERENCE_COHORT_CHANGED")
    historical=[d for d in days if d not in REFERENCE_DAYS]
    # Frozen splits; no threshold fitting, no recovered date in historical cohort.
    splits={"HISTORICAL_48":historical,"EARLY_24":historical[:24],"LATE_24":historical[24:],"REFERENCE_29_30":list(REFERENCE_DAYS)}
    deps=dependencies(repo);svc=deps[1];out.mkdir(parents=True,exist_ok=False)
    results=[];excluded={}
    for day in days:
        try:
            base,rows,coverage=day_rows(repo,day,deps)
            mp1={p:mp1_core.run(rows,base,svc.cricket,p,"PURE_OI") for p in mp1_core.POLICIES}
            old=json.loads((a.reference/f"{day}.json").read_text())
            expected={r["policy"]:r for r in old["runs"] if r["mode"]=="PURE_OI"}
            if old["base"]!=base or any(not mirror.compare_reference(expected[p],run) for p,run in mp1.items()):
                raise ValueError("MP001_BASELINE_IDENTITY_MISMATCH")
            mp2={p:mirror.replay(rows,base,svc.cricket,p,"PURE_OI") for p in ("V2D_MAX2","V2E_MAX3")}
            tl,wall,_=timeline(rows,base,svc.cricket)
            r=candidate.replay(tl,wall,mp1,mp2)
            r["sequences"]=add_stages(r["sequences"],tl,mp1,mp2)
            r.update(day=day,coverage=coverage,baseline_identity=True)
            write_atomic(out/f"{day}.json",r)
            results.append(r)
            print("MP003_DAY",day,json.dumps({"paired_boundaries":r["paired_boundaries"],
                   "opposed":{k:r["summary"]["OPPOSED"][k] for k in ("breaks","retests","role_flips_after_retest")},
                   "aligned":{k:r["summary"]["ALIGNED"][k] for k in ("breaks","retests","role_flips_after_retest")}}),flush=True)
        except (OSError,ValueError,KeyError,TypeError,sqlite3.Error) as exc:
            excluded[day]=str(exc);print("EXCLUDED",day,str(exc),flush=True)
    cohorts={k:stats([s for s in results if s["day"] in ds]) for k,ds in splits.items()}
    summary={"model":MODEL,"observation_only":True,"broker_execution_enabled":False,
        "engine_changed":False,"auto_promotion":False,"all_reference_sessions_reproduced":len(results)==len(days),
        "qualified":[s["day"] for s in results],"excluded":excluded,"cohorts":cohorts,
        "notes":["48 retrospective historical sessions, not an unseen forward test; 29/30 separate.",
        "Frozen wall events and opening basket sign; no tuning; 31 Dec and 1 Jan discovery excluded.",
        "Each stage measured from its own recorded quote. No option P&L or within-candle fill/threshold sequencing.",
        "MP context is same-direction active stage only, not proof of identical wall or incremental trade value.",
        "Multiple events may overlap; median daily mean reported alongside event-level statistics."]}
    write_atomic(out/"summary.json",summary)
    for c,v in cohorts.items():
        print("MP003_COHORT",c,json.dumps({"session_count":v["session_count"],"counts":v["counts"],
            "groups":{k:g for k,g in v["groups"].items() if k.endswith("|ALL")}}),flush=True)
    print("MP003_HISTORICAL_RESEARCH_COMPLETE",out,flush=True)
    if excluded:raise SystemExit("INCOMPLETE_REFERENCE_REPRODUCTION_NO_PROMOTION")

if __name__=="__main__":main()
