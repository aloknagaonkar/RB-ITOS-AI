"""Research-only OI wall qualification; no strategy entries, no service writes."""
import argparse
import hashlib
import json
import math
import sqlite3
import sys
from collections import Counter, defaultdict
from contextlib import closing
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from pathlib import Path
from statistics import median

THRESHOLDS = (1_000_000, 2_000_000, 3_000_000)
PERSISTENCE = (3, 6, 9, 12, 15)
CONFIGS = tuple((t, p) for t in THRESHOLDS for p in PERSISTENCE)
SIDES = ("FARSH", "CHHAT")
CONTACT = 20
HORIZON = 15
STEP = timedelta(minutes=3)

def finite(v):
    return type(v) in (int, float) and math.isfinite(v)

@dataclass
class Wall:
    level: float
    threshold: int
    persistence: int
    side: str | None = None
    age: int = 0
    last: datetime | None = None
    used: bool = False
    pending: dict | None = None

    def update(self, cut, spot, body, leg):
        events = []
        def finish(outcome):
            events.append(dict(self.pending, outcome=outcome, resolved_at=cut.isoformat()))
            self.pending = None
        valid = (leg and finite(spot) and body and all(finite(body.get(k)) for k in ("open","high","low","close"))
                 and all(finite(leg.get(k)) and leg[k]>=0 for k in ("call_oi","put_oi")))
        if valid:
            o,h,l,c = (body[k]-self.level for k in ("open","high","low","close"))
            valid = l<=min(o,c)<=max(o,c)<=h
        if not valid or (self.last is not None and cut-self.last!=STEP):
            if self.pending: finish("GAP_UNRESOLVED")
            self.side=None; self.age=0; self.used=False
        self.last=cut
        if not valid: return events
        def resolve():
            p=self.pending
            if not p: return
            s=1 if p["side"]=="FARSH" else -1
            elapsed=(cut-datetime.fromisoformat(p["contact_at"])).total_seconds()/60
            if s*c<0: finish("BROKEN")
            elif s*c>=CONTACT: finish("DEFENDED")
            elif elapsed>=HORIZON: finish("NO_DECISIVE_CLOSE")
        # Only already qualified walls can be contacted. No same-candle
        # establishment/contact. One first test per contiguous qualification episode.
        resolve()
        if not self.used and self.pending is None and self.side and self.age>=self.persistence:
            s=1 if self.side=="FARSH" else -1
            near=l if s==1 else -h
            if s*o>=0 and near<=CONTACT:
                self.used=True
                self.pending=dict(side=self.side,wall=self.level,threshold=self.threshold,
                    persistence=self.persistence,contact_at=cut.isoformat(),prior_age=self.age,
                    contact_spot=spot,contact_oi=leg["put_oi" if s==1 else "call_oi"])
                resolve()
        new=("FARSH" if spot>self.level and c>0 and leg["put_oi"]>=self.threshold
             else "CHHAT" if spot<self.level and c<0 and leg["call_oi"]>=self.threshold else None)
        age=self.age+3 if new and new==self.side else 0
        if new!=self.side: self.used=False
        if new and age>=self.persistence and (new!=self.side or self.age<self.persistence):
            events.append(dict(side=new,wall=self.level,threshold=self.threshold,
                persistence=self.persistence,established_at=cut.isoformat(),outcome="ESTABLISHED"))
        self.side=new; self.age=age
        return events

    def end(self, cut):
        if self.pending:
            e=dict(self.pending,outcome="SESSION_END_UNRESOLVED",resolved_at=cut.isoformat())
            self.pending=None
            return [e]
        return []

def summarize(events):
    groups=defaultdict(list)
    for e in events: groups[(e["threshold"],e["persistence"],e["side"])].append(e)
    result={}
    for t,p in CONFIGS:
        for side in SIDES:
            es=groups[t,p,side]; c=Counter(e["outcome"] for e in es)
            established=c.pop("ESTABLISHED",0); contacts=sum(c.values())
            complete=c["DEFENDED"]+c["BROKEN"]+c["NO_DECISIVE_CLOSE"]
            resolved=c["DEFENDED"]+c["BROKEN"]
            result[f"{t//100000}L|{p}m|{side}"]=dict(established=established,contacts=contacts,
                complete=complete,decisive=resolved,defended=c["DEFENDED"],broken=c["BROKEN"],
                inconclusive=c["NO_DECISIVE_CLOSE"],unresolved=contacts-complete,
                defense_pct_complete=round(100*c["DEFENDED"]/complete,2) if complete else None,
                defense_pct_decisive=round(100*c["DEFENDED"]/resolved,2) if resolved else None,
                contact_sessions=len({e["contact_at"][:10] for e in es if "contact_at" in e}))
    return result

def day_run(repo, day, common, svc, sh, q, read_observations, journal_samples, delays):
    start=datetime.combine(date.fromisoformat(day),time(9,15),svc.IST); end=start+timedelta(hours=6,minutes=15)
    if datetime.now(svc.IST)<end+timedelta(seconds=30): raise ValueError("SESSION_NOT_COMPLETE")
    dbpath=repo/"data/lab.db"
    meta=[o for o in read_observations(dbpath,day,svc.stamp) if o["recorded"]<=end+timedelta(seconds=30)]
    events=[o for o in common.source_rows(meta,day,svc) if start<=o["received"]<=o["recorded"]<=end+timedelta(seconds=30)]
    anchors=common.anchors(events,start,svc); ids={o["id"] for o in events}
    if len(events)<1300: raise ValueError("INSUFFICIENT_FRESH_OBSERVATIONS:"+str(len(events)))
    if start not in anchors or max(o["received"] for o in events)<end-timedelta(minutes=1):
        raise ValueError("OPEN_CLOSE_COVERAGE_MISSING")
    journal=repo/"data/live-observation/hilega-directional-market-evidence-v1"/f"{day}.jsonl"
    _,samples=journal_samples(journal,svc.stamp,sh.canonical)
    samples=[s for s in samples if s[0]<=end+timedelta(seconds=30)]
    evidence=sh.Evidence(journal); evidence.caught_up=True
    states={}; history=[]; output=[]; coverage=Counter(); previous_expiry=None
    with closing(common.connect(dbpath)) as db:
        db.execute("PRAGMA query_only=ON"); db.execute("BEGIN")
        def snap(i):
            r=db.execute("SELECT snapshot FROM observations WHERE session_date=? AND id=?",(day,i)).fetchone()
            if not r: raise ValueError("SNAPSHOT_MISSING")
            return json.loads(r[0])
        opening,_=svc.unpack(snap(anchors[start]["id"])); base=math.floor(opening/100)*100
        for i in range(126):
            cut=start+i*STEP; anchor=anchors.get(cut)
            if not anchor: continue
            prev=history[-1] if history else None
            row=svc.make_row(snap(anchor["id"]),anchor["id"],cut,base,history)
            history.append(row)
            if not prev or svc.stamp(prev["time"])+STEP!=cut or prev["expiry"]!=row["expiry"]: continue
            _,_,pair=delays(cut,samples,meta,row["expiry"],day,svc.UNDERLYING,evidence,max_window=60)
            if not pair or pair["id"] not in ids or pair["recorded"]<anchor["recorded"]: continue
            body=common.g.verified_ohlc(cut,pair["received"],evidence,samples,svc,q)
            if not body or body["open"]!=pair["body"]["open"] or body["close"]!=pair["body"]["close"]: continue
            coverage["verified_boundaries"]+=1
            spot,strikes=svc.unpack(snap(pair["id"]))
            if previous_expiry is not None and previous_expiry!=row["expiry"]:
                for w in states.values(): output.extend(w.end(cut))
                states.clear()
            previous_expiry=row["expiry"]
            active=set()
            for level,leg in strikes.items():
                if abs(level-spot)>500: continue
                for t,p in CONFIGS:
                    key=(row["expiry"],level,t,p); active.add(key)
                    w=states.setdefault(key,Wall(level,t,p))
                    for e in w.update(cut,spot,body,leg):
                        output.append(dict(e,expiry=row["expiry"],observation_id=pair["id"]))
            # Missing/out-of-range fixed strikes must not bridge an evidence gap.
            for key,w in states.items():
                if key not in active and (w.side or w.pending):
                    output.extend(w.update(cut,None,None,None))
        for w in states.values(): output.extend(w.end(end))
    if coverage["verified_boundaries"]<119: raise ValueError("VERIFIED_COVERAGE_BELOW_95_PERCENT")
    return dict(day=day,coverage=dict(coverage),observations=len(events),events=output)

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--repo",type=Path,required=True); p.add_argument("--report",type=Path,required=True)
    p.add_argument("--start",default="2026-09-28"); p.add_argument("--end",default="2026-12-30")
    a=p.parse_args(); repo=a.repo.resolve(); out=a.report.resolve()
    if out.exists() or repo==out or repo in out.parents: raise ValueError("NEW_REPORT_OUTSIDE_REPO_REQUIRED")
    first,last=date.fromisoformat(a.start),date.fromisoformat(a.end)
    if first>last: raise ValueError("INVALID_DATE_RANGE")
    sys.path.insert(0,str(Path(__file__).resolve().parent)); sys.path.insert(0,str(repo/"backend"))
    import research_nifty_oi_fec_cec_independent_v1 as common
    from qualify_nifty_oi_confirmation_timing_v1 import read_observations,journal_samples,delays
    from market_lab import nifty_three_strike_oi_service_v1 as svc,nifty_oi_row_f_shadow_v1 as sh,nifty_oi_quadrant_v1 as q
    for mod in (svc,sh,q):
        if hashlib.sha256(Path(mod.__file__).read_bytes()).hexdigest()!=common.PINS[Path(mod.__file__).name]:
            raise ValueError("RUNTIME_PIN_MISMATCH:"+mod.__file__)
    with closing(common.connect(repo/"data/lab.db")) as db:
        db.execute("PRAGMA query_only=ON")
        days=[r[0] for r in db.execute("SELECT DISTINCT session_date FROM observations WHERE session_date BETWEEN ? AND ? ORDER BY session_date",(a.start,a.end))]
    print("RUNTIME_PINS_PASS",flush=True); out.mkdir(parents=True)
    runs=[]; excluded={}
    for day in days:
        try: r=day_run(repo,day,common,svc,sh,q,read_observations,journal_samples,delays)
        except (ValueError,OSError,sqlite3.Error) as exc:
            # Data qualification failures only. Unexpected source/API exceptions halt.
            excluded[day]=str(exc); print("WALL_EXCLUDED",day,str(exc),flush=True); continue
        (out/f"{day}.json").write_text(json.dumps(r,allow_nan=False,separators=(",",":")))
        runs.append(r)
        print("WALL_SESSION",day,json.dumps({k:r[k] for k in ("coverage","observations")}),len(r["events"]),flush=True)
    if not runs: raise RuntimeError("NO_QUALIFIED_SESSIONS")
    # Fixed chronological split; all periods are retrospective, not prospective validation.
    cohorts={"ALL":runs,"DEVELOPMENT":[r for r in runs if r["day"]<"2026-12-01"],
             "LATER":[r for r in runs if "2026-12-01"<=r["day"]<"2026-12-29"],
             "DISCOVERY_29_30":[r for r in runs if r["day"]>="2026-12-29"]}
    summary=dict(model="NIFTY_OI_WALL_QUALIFICATION_V1",observation_only=True,broker_execution_enabled=False,
        dates=[r["day"] for r in runs],excluded=excluded,contact_points=CONTACT,horizon_minutes=HORIZON,
        definition="One first contact per contiguous qualified wall episode. Close across wall=broken; close >=20 points away on original side=defended; otherwise wait up to 15m; gaps unresolved. No trade simulation.",
        cohorts={name:dict(dates=[r["day"] for r in ds],metrics=summarize([e for r in ds for e in r["events"]])) for name,ds in cohorts.items()})
    (out/"summary.json").write_text(json.dumps(summary,indent=2,allow_nan=False))
    for name,cohort in summary["cohorts"].items():
        print("WALL_COHORT",name,len(cohort["dates"]),flush=True)
        for key,m in cohort["metrics"].items(): print("WALL_METRIC",name,key,json.dumps(m,separators=(",",":")),flush=True)
    print("READ_ONLY_WALL_QUALIFICATION_COMPLETE",out,flush=True)
if __name__=="__main__": main()
