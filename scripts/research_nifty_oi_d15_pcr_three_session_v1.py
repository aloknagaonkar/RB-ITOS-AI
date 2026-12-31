"""Three-session matched D15 PCR comparator based on the frozen COMB-01 replay.
Research-only: SQLite mode=ro, no worker/API/order writes, no deployment.
"""
import argparse
from collections import Counter
from contextlib import closing
from datetime import date,datetime,time,timedelta
import hashlib,json,math,sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parent))
import research_nifty_oi_pcr_fcw_combined_v1 as c
from research_nifty_oi_pcr_fcw_combined_v1 import (
    common, recent, read_observations, journal_samples, delays, Basket,
    need, label, row_for, fixed_events, wall_gate, valid, LOT, COST_POINTS,
    PCR_MODES, VARIANTS, metrics, basket_pcr)
from nifty_oi_fcw_lifecycle_v1 import CONFIGS as ORIGINAL_CONFIGS

DAYS=("2026-12-29","2026-12-30","2026-12-31")
CONFIGS={"FCW_D15_2":ORIGINAL_CONFIGS["FCW_D15_2"]}
WALL_MODES=("NONE",)
MODELS=tuple((b,p,w) for b in CONFIGS for p in PCR_MODES for w in WALL_MODES)
LADDER,THREE=map(label,MODELS)
MODEL="NIFTY_OI_D15_PCR_THREE_SESSION_V1"
EXPECTED_COMB="9a6ecef2645e57912879051dde513da77aaa2597c769694d974c0a90d1051ec1"

def verify_source():
    need(c.sha(Path(c.__file__))==EXPECTED_COMB,"COMB01_SOURCE_MISMATCH")

def exact_oi_pcr(svc,snapshot,ident,cut,base):
    row=svc.make_row(snapshot,ident,cut,base,[])
    return row["pcr"],basket_pcr(row)

def cec_gate(gates,alternative_pcr,svc):
    needed=("prewall","bullish_cricket","bullish_flow","pcr_pass","fixed_wall_oi_fall_2of3","candle_break")
    if not all(type(gates.get(k)) is bool for k in needed):return None
    if not valid(alternative_pcr):return None
    new=dict(gates,pcr_pass=not svc.row_e_pcr_reason(alternative_pcr,True))
    return dict(original_all=all(gates[k] for k in needed),three_all=all(new[k] for k in needed),
                three_pass=new["pcr_pass"],original_fail=[k for k in needed if not gates[k]],
                three_fail=[k for k in needed if not new[k]])

def cec_audit(repo,day,db,svc):
    """Use archived worker's exact sample and unchanged opening basket.
    Counterfactual gate-only diagnostic, NOT a simulated entry or priced trade."""
    path=repo/"data/live-observation/nifty-oi-cec-forward-v1"/f"session_{day}.json"
    try:
        s=json.loads(path.read_text())
        need((s.get("session"),s.get("observation_only"),s.get("broker_execution_enabled"))==(day,True,False),
             "CEC_WRONG_SESSION_OR_UNSAFE")
    except (OSError,ValueError,TypeError) as exc:
        return dict(available=False,reason=str(exc))
    ds=s.get("decisions",{});rows=[];excluded=[]
    for d in ds.values() if isinstance(ds,dict) else ds:
        if d.get("status")!="EVALUATED" or not d.get("gates"):continue
        try:
            ident=d["observation_id"];cut=svc.stamp(d["time"]);base=d["opening_basket"]
            need(type(ident) is int and valid(base),"CEC_BAD_ID_OR_BASKET")
            got=db.execute("SELECT recorded_at,snapshot FROM observations WHERE session_date=? AND id=?",(day,ident)).fetchone()
            need(got is not None,"CEC_SNAPSHOT_MISSING")
            snap=json.loads(got[1])
            need(snap.get("provider")=="upstox" and snap.get("underlying")==svc.UNDERLYING,"CEC_SOURCE_MISMATCH")
            need(svc.stamp(got[0])==svc.stamp(d["quote_recorded_at"]) and svc.stamp(snap["received_at"])==svc.stamp(d["quote_received_at"]),"CEC_SAMPLE_TIME_MISMATCH")
            need(cut<=svc.stamp(snap["received_at"])<=svc.stamp(got[0])<=cut+timedelta(seconds=60),"CEC_SAMPLE_NOT_CAUSAL")
            ladder,three=exact_oi_pcr(svc,snap,ident,cut,base)
            need(valid(ladder) and valid(d.get("pcr")) and math.isclose(ladder,d["pcr"],rel_tol=1e-10,abs_tol=1e-10),"CEC_LADDER_IDENTITY_MISMATCH")
            need((not svc.row_e_pcr_reason(ladder,True))==d["gates"]["pcr_pass"],"CEC_GATE_IDENTITY_MISMATCH")
            cmp=cec_gate(d["gates"],three,svc)
            need(cmp is not None,"CEC_THREE_STRIKE_OR_GATES_UNAVAILABLE")
            rows.append(dict(time=d["time"],observation_id=ident,decision_at=d.get("decision_at"),
                             expiry=snap["expiry"],opening_basket=base,spot=d.get("spot"),
                             wall=d.get("wall"),ladder_pcr=ladder,three_pcr=three,
                             gates=d["gates"],**cmp))
        except (ValueError,KeyError,TypeError,AttributeError) as exc:
            excluded.append(dict(time=d.get("time"),reason=str(exc)))
    return dict(available=True,matched=len(rows),excluded=excluded,rows=rows,
                new_gate_eligible=sum(not r["original_all"] and r["three_all"] for r in rows),
                lost_gate_eligible=sum(r["original_all"] and not r["three_all"] for r in rows),
                note="Fixed opening CEC basket, only PCR replaced; no contract admission, quiet episode, position, exit or fill simulation.")

def day_run(repo,day,svc,sh,q):
    dbpath=repo/"data/lab.db";start=datetime.combine(date.fromisoformat(day),time(9,15),svc.IST)
    end=start+timedelta(hours=6,minutes=15)
    need(datetime.now(svc.IST)>=end+timedelta(seconds=65),"SESSION_NOT_COMPLETE:"+day)
    meta=read_observations(dbpath,day,svc.stamp)
    events=[o for o in common.source_rows(meta,day,svc) if start<=o["received"]<=o["recorded"]<=end+timedelta(seconds=30)]
    need(len(events)>=1300,"INSUFFICIENT_FRESH_OBSERVATIONS:"+day)
    by=common.anchors(events,start,svc);ids={o["id"] for o in events}
    need(start in by and max(o["received"] for o in events)>=end-timedelta(minutes=1),"OPEN_OR_CLOSE_COVERAGE_MISSING:"+day)
    journal=repo/"data/live-observation/hilega-directional-market-evidence-v1"/(day+".jsonl")
    seq,samples=journal_samples(journal,svc.stamp,sh.canonical)
    evidence=sh.Evidence(journal);evidence.caught_up=True
    entry_details={};counts=Counter();states={m:sh.new(day) for m in MODELS};audit=[];scheduled={};walls={}
    with closing(common.connect(dbpath)) as db:
        db.execute("BEGIN")
        def snap(i):
            r=db.execute("SELECT snapshot FROM observations WHERE session_date=? AND id=?",(day,i)).fetchone()
            need(r is not None,"MISSING_SNAPSHOT");return json.loads(r[0])
        opening,_=svc.unpack(snap(by[start]["id"]));base=math.floor(opening/100)*100
        baskets={m:Basket(base,*settings) for m,settings in CONFIGS.items()}
        raw_history=[];cache={}
        def past(b,p):
            h=cache.setdefault((b,p),[])
            for cut,o,s in raw_history[len(h):]:h.append(row_for(svc,s,o["id"],cut,b,h,p))
            return h
        def unavailable():
            for b in baskets.values():b.reset()
        for i in range(126):
            cut=start+timedelta(minutes=3*i);entry=svc.row_e_entry_window(cut)
            if entry:counts["expected_entry_boundaries"]+=1
            o=by.get(cut)
            if not o:unavailable();continue
            anchor=snap(o["id"]);prev=past(base,"LADDER")[-1] if raw_history else None
            locked=svc.make_row(anchor,o["id"],cut,base,past(base,"LADDER"))
            if not prev or svc.stamp(prev["time"])+timedelta(minutes=3)!=cut or prev["expiry"]!=locked["expiry"]:
                raw_history.append((cut,o,anchor));unavailable();continue
            _,_,pair=delays(cut,samples,meta,locked["expiry"],day,svc.UNDERLYING,evidence,max_window=60)
            if not pair or pair["id"] not in ids or pair["recorded"]<o["recorded"]:
                raw_history.append((cut,o,anchor));unavailable();continue
            previous=common.g.verified_ohlc(cut-timedelta(minutes=3),pair["received"],evidence,samples,svc,q)
            if not previous:raw_history.append((cut,o,anchor));unavailable();continue
            if entry:counts["verified_entry_pairs"]+=1
            s=snap(pair["id"]);spot,strikes=svc.unpack(s)
            full=common.g.verified_ohlc(cut,pair["received"],evidence,samples,svc,q)
            if full and (full["open"]!=pair["body"]["open"] or full["close"]!=pair["body"]["close"]):full=None
            if not full:counts["missing_full_ohlc"]+=1
            events_at_wall=fixed_events(walls,cut,locked["expiry"],spot,full,strikes,s)
            counts["fixed_wall_events"]+=len(events_at_wall)
            decisions={};rows={};evs={};items=[]
            recs=None
            for b,tracker in baskets.items():
                shifted=tracker.update(cut,locked["expiry"],full["close"] if full else None)
                for p in PCR_MODES:
                    key=tracker.base,p
                    if key not in rows:rows[key]=row_for(svc,s,pair["id"],cut,tracker.base,past(*key),p)
                    row=rows[key]
                    reason=sh.eligibility_reason(row,pair["body"]) if entry else "OUTSIDE_WINDOW"
                    ev=wall_gate(row,svc,events_at_wall,reason)
                    if entry and key not in evs:
                        if recs is None:recs=q.records(db.execute,row,pair["recorded"].astimezone(svc.IST))
                        evs[key]=q.evidence(recs,row,pair["recorded"].astimezone(svc.IST))
                    decisions[b+"|"+p]=dict(base=tracker.base,shifted=shifted,pcr=row["pcr"],signal=row.get("signal"),change=row.get("change"),
                        entry_reason=reason,fixed_wall_pass=bool(ev),fixed_wall_event=ev,
                        traded_quadrant=evs[key]["traded"]["quadrant"] if entry else None)
                    if entry:
                        for w in WALL_MODES:
                            if w=="NONE" or ev:items.append(((b,p,w),row,evs[key]))
            # Evidence at the exact modeled entry sample; never infer a wall retrospectively.
            for (b,p,w),row,ev in items:
                ri=row["recommendations"]["ITM"];side=ri.get("side")
                wall=svc.wall_at(row,"support" if side=="CE" else "resistance") if side in ("CE","PE") else None
                entry_details.setdefault(label((b,p,w)),{})[str(pair["id"])]=dict(
                    time=cut.isoformat(),base=row["base"],pcr=row["pcr"],setup=ri.get("reason"),
                    wall=wall,body=pair["body"],quadrant=ev["traded"]["quadrant"],
                    side=side,option_strike=ri.get("strike"),spot=row["spot"])
            raw_history.append((cut,o,anchor))
            if entry:
                need(pair["id"] not in scheduled,"DUPLICATE_ENTRY_PAIR")
                scheduled[pair["id"]]=(pair["received"],pair["body"],items)
            audit.append(dict(time=cut.isoformat(),id=pair["id"],spot=spot,expiry=locked["expiry"],received_at=pair["received"].isoformat(),recorded_at=pair["recorded"].isoformat(),decisions=decisions))
        need(counts["verified_entry_pairs"]/max(1,counts["expected_entry_boundaries"])>=.8,"PAIR_COVERAGE_BELOW_80_PERCENT")
        for o in events:
            s=snap(o["id"])
            for st in states.values():sh.consume(st,o["id"],o["recorded"],s)
            if o["id"] in scheduled:
                at,body,items=scheduled[o["id"]]
                for m,row,ev in items:sh.enter(states[m],row,body,ev,at,o["id"])
        cec=cec_audit(repo,day,db,svc)
    trades={};positions={};worker_decisions={}
    for m,st in states.items():
        k=label(m);be=sh.be30_state(st)
        trades[k]={v:[t for t in st["trades"] if t["variant"]==v] for v in ("E","F")}
        trades[k]["BE30"]=be["trades"];positions[k]={**st["positions"],"BE30":be["position"]}
        worker_decisions[k]={"E_F":st["decisions"],"BE30":be["decisions"]}
    shifts={m:b.shifts for m,b in baskets.items()}
    return dict(day=day,coverage=dict(counts),journal_records=seq,qualified_source_obs=len(events),trades=trades,positions=positions,audit=audit,shifts=shifts,
                opening_base=base,entry_details=entry_details,worker_decisions=worker_decisions,cec=cec)

def atomic(path,data):
    tmp=path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data,allow_nan=False,indent=2))
    tmp.replace(path)

def reconcile_reference(run,prior):
    need(prior.get("day")==DAYS[0] and prior.get("prior_fcw_ef_identity_verified") is True,"COMB01_DAY_REFERENCE_INVALID")
    need(run["shifts"]["FCW_D15_2"]==prior["shifts"]["FCW_D15_2"],"COMB01_SHIFT_IDENTITY")
    need(len(run["audit"])==len(prior["audit"]),"COMB01_BOUNDARY_COUNT")
    for a,b in zip(run["audit"],prior["audit"]):
        need(all(a[k]==b[k] for k in ("time","id","spot","expiry","received_at","recorded_at")),"COMB01_SAMPLE_IDENTITY")
        for p in PCR_MODES:
            k="FCW_D15_2|"+p
            need(a["decisions"][k]==b["decisions"][k],"COMB01_DECISION_IDENTITY:"+k)
    for k in (LADDER,THREE):
        for v in VARIANTS:
            need(run["trades"][k][v]==prior["trades"][k][v],"COMB01_TRADE_IDENTITY:"+k+":"+v)
            need(run["positions"][k][v]==prior["positions"][k][v],"COMB01_POSITION_IDENTITY:"+k+":"+v)
    return True

def summarize(runs,k,v):
    ts=[t for r in runs for t in r["trades"][k][v]]
    vals=[t["itm_pnl"] for t in ts if valid(t.get("itm_pnl"))]
    return dict(closed=len(ts),unpriced=len(ts)-len(vals),open_sessions=sum(bool(r["positions"][k][v]) for r in runs),
                **metrics(vals),cost_sensitivity={str(n):metrics([x-n*LOT for x in vals]) for n in COST_POINTS},
                exits=dict(Counter(t["exit_reason"] for t in ts)))

def paired_retention(runs,v):
    count=Counter()
    for r in runs:
        count.update(recent.retention(r["trades"][LADDER][v],r["trades"][THREE][v],r["positions"][THREE][v]))
    return dict(count)

def worker_status(r,k,v,ident):
    rows=r["worker_decisions"][k]["BE30" if v=="BE30" else "E_F"]
    d=next((a for a in rows if a["observation_id"]==ident),{})
    return dict(status=d.get("status") if v=="BE30" else (d.get("statuses") or {}).get(v),
                eligibility_reason=d.get("eligibility_reason"))

def trade_rows(r):
    result=[]
    for v in VARIANTS:
        for k,other in ((LADDER,THREE),(THREE,LADDER)):
            other_closed={recent.identity(t):t for t in r["trades"][other][v]}
            op=r["positions"][other][v];op_id=recent.identity(op) if op else None
            for t in r["trades"][k][v]+([r["positions"][k][v]] if r["positions"][k][v] else []):
                ident=t["observation_id"];key=recent.identity(t);o=other_closed.get(key)
                e=r["entry_details"][k][str(ident)]
                if o:status="SAME_CLOSED" if "exit_at" in t and recent.closed_identity(t)==recent.closed_identity(o) else "SAME_ENTRY_DIFFERENT_OUTCOME"
                elif key==op_id:status="SAME_ENTRY_OTHER_STILL_OPEN"
                else:status="NOT_REENTERED_IN_OTHER"
                a=next(x for x in r["audit"] if x["id"]==ident)
                result.append(dict(mode=k.split("|")[1],variant=v,identity_status=status,
                    time=e["time"],observation_id=ident,base=e["base"],wall=e["wall"],
                    setup=e["setup"],side=t["side"],strike=t["strike"],expiry=t["expiry"],
                    entry=t["entry_at"],spot=t["entry_spot"],ltp=t["entry_ltp"],
                    quadrant=e["quadrant"],ladder_pcr=a["decisions"]["FCW_D15_2|LADDER"]["pcr"],
                    three_pcr=a["decisions"]["FCW_D15_2|THREE_STRIKE"]["pcr"],
                    other_decision=worker_status(r,other,v,ident),
                    stop=t["stop"],target=t["target"],exit_at=t.get("exit_at"),exit_ltp=t.get("exit_ltp"),
                    exit_reason=t.get("exit_reason"),modeled_inr=t.get("itm_pnl")))
    return result

def gate_changes(r):
    out=[]
    for a in r["audit"]:
        l=a["decisions"]["FCW_D15_2|LADDER"];t=a["decisions"]["FCW_D15_2|THREE_STRIKE"]
        need(all(l[k]==t[k] for k in ("base","shifted","signal","change")),"NON_PCR_FACTOR_CHANGED")
        if l["entry_reason"]==t["entry_reason"]:continue
        out.append(dict(time=a["time"],observation_id=a["id"],spot=a["spot"],base=l["base"],
                        ladder_pcr=l["pcr"],three_pcr=t["pcr"],ladder_reason=l["entry_reason"],
                        three_reason=t["entry_reason"],ladder_quadrant=l["traded_quadrant"],
                        three_quadrant=t["traded_quadrant"]))
    return out

def self_test():
    from types import SimpleNamespace
    svc=SimpleNamespace(row_e_pcr_reason=lambda p,b:None if p>=.90 else "pcr_directional_threshold")
    g=dict(prewall=True,bullish_cricket=True,bullish_flow=True,pcr_pass=False,fixed_wall_oi_fall_2of3=True,candle_break=True)
    assert cec_gate(g,.91,svc)["three_all"] is True and g["pcr_pass"] is False
    assert cec_gate(dict(g,prewall=False),.91,svc)["three_all"] is False
    assert cec_gate(g,None,svc) is None and cec_gate(dict(g,bullish_flow=None),1.0,svc) is None
    assert cec_gate(dict(g,pcr_pass=True),.8,svc)["three_all"] is False
    assert len(MODELS)==2 and ORIGINAL_CONFIGS["FCW_D15_2"]==CONFIGS["FCW_D15_2"]
    assert c.basket_pcr(dict(base=100,selected=[dict(strike=k,call_oi=2,put_oi=3) for k in (100,150,200)]))==1.5
    assert c.basket_pcr(dict(base=100,selected=[dict(strike=k,call_oi=None,put_oi=3) for k in (100,150,200)])) is None
    r=dict(audit=[dict(time="t",id=1,spot=100,decisions={
        "FCW_D15_2|LADDER":dict(base=100,shifted=False,signal=None,change=1,pcr=.8,entry_reason="pcr",traded_quadrant="Q"),
        "FCW_D15_2|THREE_STRIKE":dict(base=100,shifted=False,signal=None,change=1,pcr=1,entry_reason=None,traded_quadrant="Q")})])
    assert len(gate_changes(r))==1
    r["audit"][0]["decisions"]["FCW_D15_2|THREE_STRIKE"]["base"]=200
    try:gate_changes(r)
    except ValueError:pass
    else:raise AssertionError("NON_PCR_CHANGE_NOT_BLOCKED")
    print("D15_PCR_THREE_SESSION_SELF_TEST_PASS",flush=True)

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--repo",type=Path);p.add_argument("--reference",type=Path);p.add_argument("--report",type=Path)
    p.add_argument("--self-test",action="store_true");a=p.parse_args()
    verify_source();self_test()
    if a.self_test:return
    if not all((a.repo,a.reference,a.report)):p.error("--repo --reference --report required")
    repo=a.repo.resolve();ref=a.reference.resolve();out=a.report.resolve()
    need(not out.exists() and out!=repo and repo not in out.parents and out!=ref and ref not in out.parents,"NEW_REPORT_OUTSIDE_REPO_REQUIRED")
    old=json.loads((ref/"summary.json").read_text())
    need(old.get("model")==c.MODEL and old.get("prior_fcw_ef_identity_verified") is True and old.get("broker_execution_enabled") is False and old.get("dates")==c.EXACT_DATES,"WRONG_COMB01_REPORT")
    svc,sh,q=c.check_runtime(repo)
    out.mkdir(mode=0o700,parents=True)
    print("D15_PCR_RUNTIME_PINS_PASS",flush=True)
    runs=[]
    for day in DAYS:
        run=day_run(repo,day,svc,sh,q)
        run["reference_identity_verified"]=reconcile_reference(run,json.loads((ref/(day+".json")).read_text())) if day==DAYS[0] else None
        run["gate_changes"]=gate_changes(run);run["trade_comparison"]=trade_rows(run)
        atomic(out/(day+".json"),run)
        runs.append(run)
        print("PCR_SESSION",day,json.dumps(dict(coverage=run["coverage"],shifts=run["shifts"],
            reference_identity=run["reference_identity_verified"],changed_gates=len(run["gate_changes"]))),flush=True)
        for v in VARIANTS:
            for k in (LADDER,THREE):
                print("PCR_DAILY",day,v,k,json.dumps(summarize([run],k,v),separators=(",",":")),flush=True)
        for t in run["trade_comparison"]:
            print("PCR_TRADE",day,json.dumps(t,separators=(",",":")),flush=True)
        cec=run["cec"]
        print("CEC_PCR_GATE_AUDIT",day,json.dumps({k:v for k,v in cec.items() if k not in ("rows","excluded")}),flush=True)
        for x in cec.get("rows",[]):
            if x["original_all"]!=x["three_all"] or (day==DAYS[-1] and "T13:09:" in x["time"]):
                print("CEC_PCR_GATE_CHANGE",day,json.dumps(x,separators=(",",":")),flush=True)
    summary=dict(model=MODEL,observation_only=True,broker_execution_enabled=False,dates=list(DAYS),
                 reference_29_identity_verified=runs[0]["reference_identity_verified"],
                 daily={r["day"]:{v:{k:summarize([r],k,v) for k in (LADDER,THREE)} for v in VARIANTS} for r in runs},
                 combined={v:{k:summarize(runs,k,v) for k in (LADDER,THREE)} for v in VARIANTS},
                 retention_vs_d15_ladder={v:paired_retention(runs,v) for v in VARIANTS},
                 gate_changes={r["day"]:len(r["gate_changes"]) for r in runs},
                 cec={r["day"]:{k:v for k,v in r["cec"].items() if k!="rows"} for r in runs},
                 notes=["All 3 sessions retrospective; no live fills or portfolio addition.",
                        "Same exact COMB01 causal pair, D15 basket, entry and exit rules. Only PCR differs.",
                        "29 Dec compared to complete archived two-mode COMB01 trade/decision identities.",
                        "CEC gate comparison uses recorded fixed opening basket; does not simulate CEC admission or trade returns."])
    atomic(out/"summary.json",summary)
    print("D15_PCR_THREE_SESSION_COMPLETE",out,flush=True)

if __name__=="__main__":main()
