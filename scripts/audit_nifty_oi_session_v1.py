"""Read-only three-session market discovery audit; no live worker replay or order operations."""
import argparse
from collections import Counter
from contextlib import closing
from datetime import date, datetime, time, timedelta
import json
import math
from pathlib import Path
import sqlite3
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from research_nifty_oi_mp001_v1 import dependencies, safe_out, write_atomic
from research_nifty_oi_mp001_ack_qualified_v1 import legs
from nifty_oi_mp001_ack_qualified_core_v1 import features, near, same_keys, identity, num, run
from nifty_oi_fcw_lifecycle_v1 import Wall, quadrant

STEP = timedelta(minutes=3)
DAYS = ("2026-12-29", "2026-12-30", "2026-12-31")

def emit(tag, day, obj):
    print(tag, day, json.dumps(obj, separators=(",", ":"), default=str), flush=True)

def paired_rows(repo, day, deps):
    common, svc, sh, q, read_observations, journal_samples, delays = deps
    start = datetime.combine(date.fromisoformat(day), time(9,15), svc.IST)
    end = start + STEP*125
    if datetime.now(svc.IST) < end + timedelta(seconds=65):
        raise ValueError("SESSION_NOT_COMPLETE")
    meta = [o for o in read_observations(repo/"data/lab.db", day, svc.stamp)
            if o["recorded"] <= end+timedelta(seconds=60)]
    source = [o for o in common.source_rows(meta,day,svc)
              if start<=o["received"]<=o["recorded"]<=end+timedelta(seconds=30)]
    ids = {o["id"] for o in source}
    by = common.anchors(source,start,svc)
    journal = repo/"data/live-observation/hilega-directional-market-evidence-v1"/f"{day}.jsonl"
    seq,samples = journal_samples(journal,svc.stamp,sh.canonical)
    evidence = sh.Evidence(journal); evidence.caught_up=True
    rows=[]; candles=[]; missing=[]; counts=Counter(expected=125)
    with closing(common.connect(repo/"data/lab.db")) as db:
        db.execute("BEGIN")
        def snap(i):
            record=db.execute("SELECT snapshot FROM observations WHERE session_date=? AND id=?",(day,i)).fetchone()
            if not record: raise ValueError("SNAPSHOT_MISSING")
            return json.loads(record[0])
        if start in by:
            opening,_=svc.unpack(snap(by[start]["id"])); base=math.floor(opening/100)*100
        else: base=None
        schema=[r[1] for r in db.execute("PRAGMA table_info(pcr_history_snapshots)")]
        if "panel_pcr" in schema and "received_at" in schema:
            # UTC date and session time: IST 09:15–15:30 = UTC 03:45–10:00.
            total,populated=db.execute("""SELECT COUNT(*),COUNT(panel_pcr)
                  FROM pcr_history_snapshots WHERE julianday(received_at)>=julianday(?)
                  AND julianday(received_at)<=julianday(?) AND underlying_spot IS NOT NULL AND strike IS NOT NULL""",
                  (start.isoformat(),end.isoformat())).fetchone()
            panel=dict(source="pcr_history_snapshots.panel_pcr",total=total,non_null=populated,reconstructed_for_audit=True)
        else:
            panel=dict(source="pcr_history_snapshots.panel_pcr",available=False,reconstructed_for_audit=True)
        for i in range(1,126):
            cut=start+STEP*i
            # Independently verify the exchange 1m candle by its 60s deadline, even without a paired quote.
            body=common.g.verified_ohlc(cut,cut+timedelta(seconds=60),evidence,samples,svc,q)
            if body:
                candles.append(dict(time=cut.isoformat(),**{k:body[k] for k in ("open","high","low","close")},acquired_at=body.get("acquired_at")))
            else: counts["missing_candle"]+=1
            anchor=by.get(cut); prev=by.get(cut-STEP)
            why=None
            if not anchor or not prev or anchor["expiry"]!=prev["expiry"]:
                why="missing_anchor_or_expiry"
            else:
                _,_,pair=delays(cut,samples,meta,anchor["expiry"],day,svc.UNDERLYING,evidence,max_window=60)
                if not pair or pair["id"] not in ids or pair["recorded"]<anchor["recorded"]:
                    why="missing_pair"
                else:
                    b=common.g.verified_ohlc(cut,pair["received"],evidence,samples,svc,q)
                    if not b or b["open"]!=pair["body"]["open"] or b["close"]!=pair["body"]["close"]:
                        why="missing_verified_ohlc"
                    else:
                        snapshot=snap(pair["id"]); spot,strikes=svc.unpack(snapshot)
                        if not num(spot) or snapshot["expiry"]!=anchor["expiry"]: raise ValueError("PAIR_IDENTITY_ERROR")
                        rows.append(dict(time=cut.isoformat(),available_at=pair["recorded"].astimezone(svc.IST).isoformat(),
                            quote_received_at=pair["received"].isoformat(),observation_id=pair["id"],expiry=snapshot["expiry"],
                            quote_spot=spot,body={k:b[k] for k in ("open","high","low","close")},legs=legs(snapshot,strikes)))
                        counts["verified"]+=1
            if why: counts[why]+=1
            if why or not body: missing.append(dict(time=cut.isoformat(),reason=why,candle_available=bool(body)))
    # Never manufacture a session OHLC: partial values are visibly marked.
    ohlc=None
    if candles:
        hi=max(candles,key=lambda c:c["high"]);lo=min(candles,key=lambda c:c["low"])
        ohlc=dict(open=candles[0]["open"],high=hi["high"],high_boundary=hi["time"],low=lo["low"],low_boundary=lo["time"],
                  close=candles[-1]["close"],first_boundary=candles[0]["time"],last_boundary=candles[-1]["time"],
                  complete=len(candles)==125)
    return base,rows,candles,dict(counts,journal_records=seq,observations=len(source),verified_candles=len(candles),panel_pcr=panel,ohlc=ohlc,missing=missing)

def basket_net(hist, base):
    if base is None or not hist: return None
    ks=(base,base+50,base+100)
    if not all(same_keys(hist,k) for k in ks): return None
    vals=[r["legs"][k] for r in hist for k in ks]
    if not all(num(v.get(z)) for v in vals for z in ("put_chg","call_chg")):return None
    return [sum(r["legs"][k]["put_chg"]-r["legs"][k]["call_chg"] for k in ks) for r in hist]

def lakh(x): return None if x is None else round(x/100000,4)

def timeline(rows,base,cricket):
    hist=[]; walls={}; established={}; result=[]; events=[]; flow=[]; pending=None
    for row in rows:
        t=datetime.fromisoformat(row["time"]); prev=hist[-1] if hist else None
        if prev and (t-datetime.fromisoformat(prev["time"])!=STEP or row["expiry"]!=prev["expiry"]):
            hist=[]; walls={}; established={}; prev=None
            if pending: flow.append(dict(pending,outcome="EVIDENCE_GAP"));pending=None
        hist=(hist+[row])[-4:]
        f=features(hist,base,cricket) if base is not None else dict(pcr=None,signal=None,deltas=None,matched_strikes=0)
        n=basket_net([row],base); n=n[0] if n else None
        n3=basket_net(hist[-2:],base) if len(hist)>=2 else None
        n9=basket_net(hist,base) if len(hist)==4 else None
        deltas=f["deltas"]
        d=dict(time=row["time"],available_at=row["available_at"],observation_id=row["observation_id"],expiry=row["expiry"],
               spot=row["quote_spot"],body=row["body"],net_oi_lakh=lakh(n),
               net_3m_delta_lakh=lakh(n3[-1]-n3[0]) if n3 else None,
               net_9m_delta_lakh=lakh(n9[-1]-n9[0]) if n9 else None,
               matched_ladder_3m_deltas_lakh=[lakh(x) for x in deltas] if deltas else None,
               matched_strikes=f["matched_strikes"],pcr=f["pcr"],cricket=f["signal"])
        current={k:v for k,v in near(row).items() if identity(v)}
        d["wall_levels"]=[]
        for k in set(walls)-set(current):
            walls.pop(k); established.pop(k,None)
        for k,v in sorted(current.items()):
            if prev and not same_keys([prev,row],k):walls.pop(k,None);established.pop(k,None)
            w=walls.setdefault(k,Wall(k,1000000,9))
            evs=w.update(t,row["expiry"],row["quote_spot"],row["body"],v)
            if w.age>=w.persistence: d["wall_levels"].append(dict(wall=k,role=w.side,age=w.age))
            for e in evs:
                evt=dict(d,**e);evt.pop("wall_levels",None)
                evt["wall_call_oi_lakh"]=lakh(v.get("call_oi"));evt["wall_put_oi_lakh"]=lakh(v.get("put_oi"))
                prior=established.get(k)
                if e["kind"]=="WALL_ESTABLISHED":
                    if prior and prior!=e["side"]:
                        events.append(dict(evt,kind="ROLE_FLIP_ESTABLISHED",from_role=prior,to_role=e["side"]))
                    established[k]=e["side"]
                events.append(evt)
        result.append(d)
        # Explicitly compare the SAME opening basket's cumulative net and changes.
        ns=basket_net(hist,base) if len(hist)==4 else None
        if pending and ns is None:
            flow.append(dict(pending,outcome="BASKET_EVIDENCE_LOST")); pending=None
        if ns:
            changes=[b-a for a,b in zip(ns,ns[1:])]
            sign=1 if sum(x>0 for x in changes)>=2 else -1 if sum(x<0 for x in changes)>=2 else 0
            if pending and pending["direction"]*n>0:
                flow.append(dict(pending,outcome="SIGN_CROSSED",cross_time=row["time"],cross_net_lakh=lakh(n),
                                 lag_minutes=(t-datetime.fromisoformat(pending["time"])).total_seconds()/60));pending=None
            if pending and sign==-pending["direction"]:
                flow.append(dict(pending,outcome="FLOW_REVERSED_BEFORE_CROSS",end_time=row["time"]));pending=None
            if pending is None and sign and sign*n<0:
                pending=dict(time=row["time"],available_at=row["available_at"],direction=sign,
                             net_lakh=lakh(n),changes_lakh=[lakh(x) for x in changes])
    if pending:flow.append(dict(pending,outcome="NO_CROSS_BY_LAST_EVIDENCE"))
    return result,events,flow

def mirrored(rows,base):
    # Exploratory symmetric hypothesis, not a qualified MP-002 rule.
    c=100000
    out=[]
    for r in rows:
        b=r["body"];ls={}
        for k,v in r["legs"].items():
            z={}
            for a,x in v.items():
                z["put_"+a[5:] if a.startswith("call_") else "call_"+a[4:] if a.startswith("put_") else a]=x
            z["keys"]=list(reversed(v["keys"]));ls[c-k]=z
        out.append(dict(r,quote_spot=c-r["quote_spot"],body=dict(open=c-b["open"],high=c-b["low"],low=c-b["high"],close=c-b["close"]),legs=ls))
    return out,c-base-100

def phases(candles):
    # Fixed chronological blocks; extrema are descriptive and not signals.
    out=[]
    for i in range(0,125,10):
        start=datetime.fromisoformat(candles[0]["time"]).replace(hour=9,minute=15) if candles else None
        if not start:break
        a=start+STEP*i;b=min(start+STEP*(i+10),start+STEP*125)
        xs=[x for x in candles if a<datetime.fromisoformat(x["time"])<=b]
        if xs:
            hi=max(xs,key=lambda x:x["high"]);lo=min(xs,key=lambda x:x["low"])
            out.append(dict(start=a.isoformat(),end=b.isoformat(),count=len(xs),open=xs[0]["open"],close=xs[-1]["close"],high=hi["high"],high_boundary=hi["time"],low=lo["low"],low_boundary=lo["time"]))
    return out

def workers(repo,day):
    root=repo/"data/live-observation"
    out={}
    paths={"E_F_BE30":root/"nifty-three-strike-oi"/f"row_f_shadow_{day}.json",
           "FEC":root/"nifty-oi-fec-forward-v1"/f"session_{day}.json",
           "CEC":root/"nifty-oi-cec-forward-v1"/f"session_{day}.json"}
    for name,p in paths.items():
        try:
            s=json.loads(p.read_text())
            if s.get("session")!=day or s.get("observation_only") is not True or s.get("broker_execution_enabled") is not False:
                raise ValueError("SESSION_OR_SAFETY_MISMATCH")
            out[name]={k:s[k] for k in ("session","status","updated_at","decisions","trades","positions","unresolved","gaps","row_f_be30_shadow","pending","summary") if k in s}
        except (OSError,ValueError,TypeError) as e:out[name]={"unavailable":str(e)}
    try:
        from market_lab.nifty_oi_trade_attribution_v1 import view
        out["entry_attribution"]=view(repo,day)
    except Exception as e: out["entry_attribution"]={"unavailable":type(e).__name__+":"+str(e)}
    # Independent E08 status / audit DB, not the main HILEGA directional trade.
    try:
        config=repo/"config/hilega-e08-combined-live-view.json"
        if not config.is_file():raise ValueError("E08_POINTER_MISSING")
        cfg=json.loads(config.read_text())
        if cfg.get("session")!=day:
            cfg=json.loads((repo/"config"/f"hilega-e08-combined-live-view-{day}.json").read_text())
        report=Path(cfg["report_directory"])
        if cfg.get("session")!=day or report.parent!=Path.home() or not report.name.startswith("e08-20-20-live-validation.") or any(p.is_symlink() for p in (report,*report.parents)):
            raise ValueError("E08_POINTER_SCOPE")
        status=json.loads((report/"STATUS.json").read_text())
        dbpath=report/"combined-20-20/e08-independent-review.sqlite3"
        if not dbpath.is_file():raise ValueError("E08_DB_MISSING")
        tables={}
        with closing(sqlite3.connect(dbpath.resolve().as_uri()+"?mode=ro",uri=True,timeout=2)) as db:
            db.execute("PRAGMA query_only=ON")
            for name, in db.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name").fetchall():
                if not any(x in name.lower() for x in ("trade","decision","position","event","audit","exit","checkpoint","rejection")):continue
                escaped='"'+name.replace('"','""')+'"'
                cur=db.execute("SELECT * FROM "+escaped)
                cols=[d[0] for d in cur.description];tables[name]=[dict(zip(cols,(v.hex() if isinstance(v,bytes) else v for v in r))) for r in cur.fetchall()]
        out["HILEGA_E08"]=dict(status=status,tables=tables,wall_attribution="NOT_APPLICABLE_INDEPENDENT_HILEGA")
    except (OSError,ValueError,KeyError,TypeError,sqlite3.Error) as e:out["HILEGA_E08"]={"unavailable":str(e)}
    return out

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--repo",type=Path,required=True);p.add_argument("--report",type=Path,required=True)
    a=p.parse_args(); repo=a.repo.resolve(); out=a.report.resolve();safe_out(repo,out)
    deps=dependencies(repo);svc=deps[1];out.mkdir(parents=True,exist_ok=False)
    summary={}
    for day in DAYS:
        try:
            base,rows,candles,coverage=paired_rows(repo,day,deps)
            tl,wall,flow=timeline(rows,base,svc.cricket)
            mp={};mirror={}
            if base is not None and rows:
                m,b=mirrored(rows,base)
                for policy in ("V2D","V2C"):
                    mp[policy]=run(rows,base,svc.cricket,policy,"PURE_OI")
                    mirror[policy]=run(m,b,svc.cricket,policy,"PURE_OI")
                    for e in mirror[policy]["events"]+mirror[policy]["excursions"]:
                        for k in ("wall","spot"):
                            if k in e:e[k]=100000-e[k]
            ws=workers(repo,day)
            for entry in ws.get("entry_attribution",{}).get("entries",{}).values():
                level=entry.get("wall_level"); cut=entry.get("signal_time"); body=entry.get("body") or {}
                if num(level) and cut and num(body.get("open")):
                    entry["approach_at_signal_candle_open"]="FROM_ABOVE" if body["open"]>level else "FROM_BELOW" if body["open"]<level else "AT_WALL"
                    prior=[x for x in candles if x["time"]<cut]
                    entry["prior_verified_close"]=prior[-1]["close"] if prior and datetime.fromisoformat(cut)-datetime.fromisoformat(prior[-1]["time"])==STEP else None
                    prior_close=entry["prior_verified_close"]
                    entry["approach_prior_close"]="FROM_ABOVE" if num(prior_close) and prior_close>level else "FROM_BELOW" if num(prior_close) and prior_close<level else "AT_WALL" if num(prior_close) else "UNAVAILABLE"
                    earlier=[x for x in wall if x["time"]<cut and x["wall"]==level and x["kind"]=="WALL_ESTABLISHED" and x["expiry"]==entry.get("expiry")]
                    entry["prior_establishment_evidence"]=earlier[-1]["time"] if earlier else None
            ps=phases(candles)
            res=dict(day=day,discovery_only=True,opening_base=base,coverage=coverage,candles=candles,phases=ps,
                     timeline=tl,wall_events=wall,flow_sign=flow,mp001=mp,mp002_exploratory_mirror=mirror,workers=ws)
            write_atomic(out/f"{day}.json",res)
            sm=dict(coverage={k:v for k,v in coverage.items() if k!="missing"},opening_base=base,
                    wall_counts=dict(Counter(e["kind"] for e in wall)),mp001={k:v["max_stage"] for k,v in mp.items()},
                    mp002_exploratory={k:v["max_stage"] for k,v in mirror.items()})
            summary[day]=sm
            emit("SESSION",day,sm)
            for x in ps:emit("PHASE_BLOCK",day,x)
            for name,models in (("MP001",mp),("MP002_EXPLORATORY",mirror)):
                for key,r in models.items():emit(name,day,{**r,"policy":key})
            for x in flow:emit("FLOW_SIGN",day,x)
            if day==DAYS[-1]:
                for x in wall:
                    if x["kind"]!="WALL_WEAKENING":emit("WALL_EVENT",day,x)
                for key,s in ws.items():
                    if key in ("E_F_BE30","FEC","CEC"):
                        emit("WORKER",day,dict(worker=key,**{k:v for k,v in s.items() if k not in ("decisions","row_f_be30_shadow")}))
                        ds=s.get("decisions",[])
                        for d in (ds.values() if isinstance(ds,dict) else ds):
                            emit("DECISION",day,dict(worker=key,**{k:d[k] for k in ("time","status","statuses","eligibility_reason","confirmation_timing","admission","setups","gates","observation_id") if k in d}))
                        be=s.get("row_f_be30_shadow")
                        if be:emit("BE30",day,be)
                    elif key=="entry_attribution":emit("ATTRIBUTION",day,s)
                    else:emit("E08",day,dict(status=s.get("status"),table_counts={k:len(v) for k,v in s.get("tables",{}).items()},unavailable=s.get("unavailable")))
        except (ValueError, OSError, KeyError, TypeError, sqlite3.Error) as e:
            error=type(e).__name__+":"+str(e)
            if day in summary:
                summary[day]["console_reporting_error"]=error
                emit("REPORT_SAVED_CONSOLE_ERROR",day,{"error":error})
            else:
                summary[day]={"unavailable":error}
                emit("SESSION_UNAVAILABLE",day,summary[day])
    write_atomic(out/"summary.json",dict(model="NIFTY_OI_SESSION_DISCOVERY_AUDIT_V1",discovery_only=True,
          broker_execution_enabled=False,days=summary,
          notes=["Causal pairs use 60s deadline; archived worker status is not a replay fill.",
                 "Opening basket net=PE daily OI change minus CE daily OI change; ladder PCR reconstructed on current matched identities.",
                 "MP002 is an unqualified mirrored structural experiment; PAT04 wall retest events are structural only.",
                 "Phase blocks are descriptive; no future evidence used by wall or ACK detectors."]))
    print("READ_ONLY_AUDIT_COMPLETE",out,flush=True)
if __name__=="__main__":main()
