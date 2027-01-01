"""Jan 1 retrospective pattern discovery from recovered, not contemporaneous, candles."""
import argparse
from collections import Counter
from contextlib import closing
from datetime import date, datetime, time, timedelta
import hashlib
import json
import math
from pathlib import Path
import sqlite3
import sys

sys.path.insert(0,str(Path(__file__).resolve().parent))
import audit_nifty_oi_session_20270101_v1 as prior
import audit_nifty_oi_session_v1 as audit
import nifty_oi_mp001_ack_qualified_core_v1 as core

DAY="2027-01-01"
MODEL="JAN01_RECOVERED_CANDLE_DISCOVERY_V1"
DELAYS=(0,30,45)
PRIMARY=30
CAL_PINS={
    "backend/market_lab/hilega_rsi_two_route_v1/calendar.py":"ea5f528d190a5f37f7b52c6133ab220e162551046067de68a510c106d83b48de",
    "backend/market_lab/hilega_three_minute_v1/warmup.py":"15c46d93c35e090a46db22345888dc415ae7730ea70adf71ccdece48cfd582ec",
}
def need(ok,reason):
    if not ok:raise ValueError(reason)
def regular(path):
    need(path.is_file() and not any(x.is_symlink() for x in (path,*path.parents)),"REGULAR_SOURCE_REQUIRED:"+str(path))
    return path.read_bytes()
def sha(raw):return hashlib.sha256(raw).hexdigest()
def pins():
    need(sha(regular(Path(prior.__file__)))=="f921f7b9c57d5ede512bb080555b2466f9595a1b84b6a09283989549ce5a4647","JAN01_AUDIT_PIN")
    prior.pins()
def aggregate(rows,day,ist):
    start=datetime.combine(day,time(9,15),ist)
    need(len(rows)==375,"FULL_1M_GRID_REQUIRED")
    need([datetime.fromisoformat(x["timestamp"]) for x in rows]==[start+timedelta(minutes=i) for i in range(375)],"1M_GRID_IDENTITY")
    out=[]
    for i in range(0,375,3):
        a,b,c=rows[i:i+3];cut=start+timedelta(minutes=i+3)
        out.append(dict(time=cut.isoformat(),open=a["open"],high=max(x["high"] for x in (a,b,c)),
                        low=min(x["low"] for x in (a,b,c)),close=c["close"],
                        acquired_at=None,evidence_mode="RECOVERED_AFTER_SESSION"))
    return out
def recovered(repo,svc):
    for f,h in CAL_PINS.items():need(sha(regular(repo/f))==h,"CALENDAR_PIN:"+f)
    from market_lab.hilega_rsi_two_route_v1 import calendar,data
    from market_lab.hilega_three_minute_v1 import warmup
    d=date.fromisoformat(DAY)
    paths=[repo/data.ROOTS[0]/(DAY+".json"),repo/warmup.FRESH_ROOT/(DAY+".json")]
    raw=[regular(p) for p in paths];bodies=[json.loads(b) for b in raw]
    end=datetime.combine(d,time(15,30),svc.IST)
    need(all(datetime.fromisoformat(b["fetched_at"])>=end for b in bodies),"RECOVERY_TIMESTAMP_REQUIRED")
    a=calendar.read_session(paths[0],d);b=warmup.read_session(paths[1],d)
    need(a==b,"RECOVERED_CACHE_DISAGREEMENT")
    need(all(regular(p)==r for p,r in zip(paths,raw)),"CACHE_CHANGED_DURING_READ")
    candles=aggregate(a,d,svc.IST)
    return candles,[dict(path=str(p),sha256=sha(r),fetched_at=x["fetched_at"]) for p,r,x in zip(paths,raw,bodies)]
def select(source,cut,anchor,prev,delay,end):
    if anchor is None or prev is None or prev["expiry"]!=anchor["expiry"]:return None
    deadline=min(cut+timedelta(seconds=60),end+timedelta(seconds=30))
    possible=[o for o in source if o["expiry"]==anchor["expiry"] and o["recorded"]>=anchor["recorded"]
              and cut+timedelta(seconds=delay)<=o["received"]<=o["recorded"]<=deadline]
    return min(possible,key=lambda r:(r["recorded"],r["id"])) if possible else None
def pair(repo,candles,deps):
    common,svc,sh,q,read_obs,journal_samples,_=deps
    start=datetime.combine(date.fromisoformat(DAY),time(9,15),svc.IST);end=start+audit.STEP*125
    need(datetime.now(svc.IST)>=end+timedelta(seconds=65),"SESSION_NOT_COMPLETE")
    meta=[o for o in read_obs(repo/"data/lab.db",DAY,svc.stamp) if o["recorded"]<=end+timedelta(seconds=60)]
    source=[o for o in common.source_rows(meta,DAY,svc) if start<=o["received"]<=o["recorded"]<=end+timedelta(seconds=30)]
    anchors=common.anchors(source,start,svc)
    need(start in anchors and len(source)>=1300,"OPEN_OR_FULL_OI_COVERAGE_MISSING")
    need(max(o["received"] for o in source)>=end-timedelta(minutes=1),"CLOSING_OI_COVERAGE_MISSING")
    journal=repo/"data/live-observation/hilega-directional-market-evidence-v1"/(DAY+".jsonl")
    seq,actual_samples=journal_samples(journal,svc.stamp,sh.canonical)
    variants={d:[] for d in DELAYS};gaps={d:[] for d in DELAYS}
    with closing(common.connect(repo/"data/lab.db")) as db:
        need(db.execute("PRAGMA query_only").fetchone()[0]==1,"NOT_QUERY_ONLY")
        db.execute("BEGIN")
        cache={}
        def snap(o):
            ident=o["id"]
            if ident not in cache:
                r=db.execute("SELECT snapshot FROM observations WHERE session_date=? AND id=?",(DAY,ident)).fetchone()
                need(r is not None,"MISSING_OBSERVATION")
                s=json.loads(r[0]);spot,strikes=svc.unpack(s)
                need(core.num(spot) and s["expiry"]==o["expiry"],"PAIR_IDENTITY")
                cache[ident]=(spot,audit.legs(s,strikes))
            return cache[ident]
        opening,_=snap(anchors[start]);base=math.floor(opening/100)*100
        schema=[r[1] for r in db.execute("PRAGMA table_info(pcr_history_snapshots)")]
        if set(("panel_pcr","received_at","underlying_spot","strike"))<=set(schema):
            total,nonnull=db.execute("""SELECT COUNT(*),COUNT(panel_pcr) FROM pcr_history_snapshots
                WHERE julianday(received_at)>=julianday(?) AND julianday(received_at)<=julianday(?)
                AND underlying_spot IS NOT NULL AND strike IS NOT NULL""",(start.isoformat(),end.isoformat())).fetchone()
            panel=dict(total=total,non_null=nonnull,reconstructed_for_audit=True)
        else:panel=dict(available=False,reconstructed_for_audit=True)
        for b in candles:
            cut=datetime.fromisoformat(b["time"]);a=anchors.get(cut);prev=anchors.get(cut-audit.STEP)
            for d in DELAYS:
                o=select(source,cut,a,prev,d,end)
                if o is None:gaps[d].append(b["time"]);continue
                spot,legs=snap(o)
                variants[d].append(dict(time=b["time"],available_at=o["recorded"].astimezone(svc.IST).isoformat(),
                    quote_received_at=o["received"].isoformat(),observation_id=o["id"],expiry=o["expiry"],
                    quote_spot=spot,body={k:b[k] for k in ("open","high","low","close")},legs=legs,
                    availability_basis="RECORDED_OI_TIME_WITH_HYPOTHETICAL_CANDLE_LATENCY"))
    return base,variants,gaps,dict(observations=len(source),journal_records=seq,
                contemporaneous_underlying_samples=len(actual_samples),panel_pcr=panel)
def self_test():
    from zoneinfo import ZoneInfo
    ist=ZoneInfo("Asia/Kolkata");d=date.fromisoformat(DAY);s=datetime.combine(d,time(9,15),ist)
    rows=[dict(timestamp=(s+timedelta(minutes=i)).isoformat(),open=i+1,high=i+2,low=i,close=i+1.5) for i in range(375)]
    bars=aggregate(rows,d,ist)
    need(len(bars)==125 and bars[0]["open"]==1 and bars[0]["close"]==3.5 and bars[0]["high"]==4 and bars[0]["acquired_at"] is None,"AGGREGATE_TEST")
    cut=s+audit.STEP
    obs=[dict(id=i,expiry="2027-01-05",received=cut+timedelta(seconds=i),recorded=cut+timedelta(seconds=i+1)) for i in (0,15,30,45,60)]
    need(select(obs,cut,obs[0],obs[0],30,s+timedelta(hours=6))["id"]==30,"LATENCY_TEST")
    need(select(obs,cut,obs[0],None,0,s+timedelta(hours=6)) is None,"ANCHOR_TEST")
    need(select(obs,cut,obs[0],obs[0],45,cut) is None,"CLOSING_DEADLINE_TEST")
    print("RECOVERED_GRID_AND_LATENCY_TEST_PASS")
def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--repo",type=Path);p.add_argument("--report",type=Path);p.add_argument("--self-test",action="store_true")
    args=p.parse_args();pins();prior.mp.self_test();self_test()
    if args.self_test:return
    if not args.repo or not args.report:p.error("--repo and --report required")
    repo=args.repo.resolve();out=args.report.resolve();audit.safe_out(repo,out);out.mkdir(parents=True,exist_ok=False)
    summary=dict(model=MODEL,day=DAY,discovery_only=True,observation_only=True,broker_execution_enabled=False,
                 live_candle_availability_verified=False,qualified_rule_change=False,
                 notes=["Recovered after-session underlying OHLC; NO live decision or fill is inferred.",
                        "Original wall and ACK rules unchanged. Hypothetical latency 0/30/45s, first recorded quote thereafter within 60s.",
                        "available_at in model events denotes recorded OI quote time only, not actual candle availability.",
                        "MP002/max4 exploratory; MFE/MAE are later sampled spot excursions, not trade P&L."])
    try:
        deps=audit.dependencies(repo);svc=deps[1]
        candles,provenance=recovered(repo,svc);base,variants,gaps,coverage=pair(repo,candles,deps)
        hi=max(candles,key=lambda c:c["high"]);lo=min(candles,key=lambda c:c["low"])
        summary.update(status="RETROSPECTIVE_DISCOVERY_COMPLETE",opening_base=base,candle_provenance=provenance,
            coverage=dict(coverage,expected=125,recovered_candles=125,paired={str(d):len(variants[d]) for d in DELAYS}),
            ohlc=dict(open=candles[0]["open"],high=hi["high"],high_boundary=hi["time"],low=lo["low"],low_boundary=lo["time"],close=candles[-1]["close"]),
            phases=audit.phases(candles),latency_sensitivity={})
        results={}
        for d,rows in variants.items():
            need(bool(rows),"NO_OI_PAIR:"+str(d))
            tl,wall,flow=audit.timeline(rows,base,svc.cricket)
            m1,m2=prior.runs(rows,base,svc.cricket)
            mp1={k:prior.brief(v) for k,v in m1.items()}
            mp2={v["policy"]+"|"+v["mode"]:prior.brief(v) for v in m2}
            results[str(d)]=dict(timeline=tl,wall_events=wall,flow_sign=flow,mp001=mp1,mp002=mp2,
                gaps=gaps[d],wall_counts=dict(Counter(e["kind"] for e in wall)))
            summary["latency_sensitivity"][str(d)]=dict(pairs=len(rows),mp001={k:v["max_stage"] for k,v in mp1.items()},
                mp002={k:v["max_stage"] for k,v in mp2.items()},wall_counts=results[str(d)]["wall_counts"])
        primary=results[str(PRIMARY)]
        ws=audit.workers(repo,DAY)
        ws["ADAPTIVE_D15"]=prior.adaptive(DAY,Path.home()/".local/state/nifty-oi-d15-forward-v1")
        summary.update(primary_latency_seconds=PRIMARY,primary={k:v for k,v in primary.items() if k not in ("timeline","wall_events")},
            workers={k:prior.worker_brief(v) for k,v in ws.items() if k not in ("entry_attribution","HILEGA_E08")},
            original_entry_attribution=ws.get("entry_attribution"),e08=dict(unavailable=ws["HILEGA_E08"].get("unavailable"),
                 status=ws["HILEGA_E08"].get("status"),table_counts={k:len(v) for k,v in ws["HILEGA_E08"].get("tables",{}).items()}))
        audit.write_atomic(out/(DAY+".json"),dict(summary,candles=candles,all_latency_runs=results,full_workers=ws))
        audit.write_atomic(out/"summary.json",summary)
        for k in ("ohlc","coverage","phases","latency_sensitivity","primary","workers","e08"):
            audit.emit(k.upper(),DAY,summary[k])
        for e in primary["wall_events"]:
            if e["kind"] not in ("WALL_WEAKENING","WALL_ESTABLISHED"):audit.emit("WALL_EVENT",DAY,e)
        print("JAN01_RECOVERED_READ_ONLY_AUDIT_COMPLETE",out,flush=True)
    except (OSError,ValueError,KeyError,TypeError,sqlite3.Error) as e:
        summary.update(status="UNAVAILABLE",reason=type(e).__name__+":"+str(e))
        audit.write_atomic(out/"summary.json",summary)
        raise
if __name__=="__main__":main()
