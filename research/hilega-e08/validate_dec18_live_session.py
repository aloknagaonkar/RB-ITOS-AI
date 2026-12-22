#!/usr/bin/env python3
"""Read-only verification of the Dec 18 E08 live-shadow qualification session."""
from collections import Counter
from contextlib import closing
from datetime import date, datetime
from pathlib import Path
import hashlib
import importlib
import importlib.util
import json
import os
import sqlite3
import subprocess
import sys
from urllib.request import urlopen
from urllib.parse import urlencode

DAY="2026-12-18"
REPORT="e08-20-20-live-validation.thfmolrj"
CAPTURE="e08-independent-feed-cutover.w5ptfwkh/capture"
TARGET="cb276e62194e846a0c0245abda439b89c4c9094f"
TREE="01226c8d912f17295f26ca0f79679da90806cd26"
PROFILES=(("legacy",False,"40/20"),("combined-40-20",True,"40/20"),("combined-20-20",True,"20/20"))
MODULES=("market_lab.hilega_e08_spot_trailing_v1",
         "market_lab.hilega_e08_native_exit_candidate_v1",
         "market_lab.hilega_three_minute_v1.hilega_combined_policy_v1",
         "market_lab.hilega_e08_native_observation_v1",
         "market_lab.hilega_e08_native_shadow_ledger_v1",
         "market_lab.hilega_e08_independent_combined_v1",
         "e08_independent_feed_tap","live_profile_validation")
PINNED_HASHES = {'hilega_e08_independent_combined_v1.py': '13cfab85c0c1f9a152a4adeac1067782a561e7285835f8dde6488eefd1848988', 'hilega_e08_native_shadow_ledger_v1.py': 'e58f8fce3613133c7b51d5ffc7d142e8ddb889c7e149bbf557a4c74bff23951c', 'hilega_e08_native_observation_v1.py': 'fce82c02b6e3ceab4bbe5a83c0ad753541557be7f78b0fc49505ee4b18815693', 'hilega_e08_spot_trailing_v1.py': '75e5a3a7319ec9a7f3d4e911f2aada1cfa2e0e7d4ad2c06a9bd7ff4f2dd3cddd', 'hilega_e08_native_exit_candidate_v1.py': '53d80e3b6b504b26fc9ee4055a991b350c919e62bafae187909aa0168f741b50', 'hilega_combined_policy_v1.py': 'c81515bc78ebc5d21d60c90611da2cb83e8e68f72eef8f060b9fb5487a8a0f48', 'e08_independent_feed_tap.py': 'd3ade1644999a46dd0bfc0e1c89d07ed2b585ce3eb8ee7f7d91b027741296a23', 'live_profile_validation.py': '6a930fbd323c008017fc4531aa896ee6285f5ac80dc25e951c03808c42a2f66e'}

def need(ok, reason):
    if not ok:raise ValueError(reason)

def sha(raw):return hashlib.sha256(raw).hexdigest()

def safe_file(path, limit):
    path=Path(path)
    need(path.is_absolute() and not any(p.is_symlink() for p in (path,*path.parents))
         and path.is_file() and path.stat().st_size<=limit,"MISSING_UNSAFE_OR_OVERSIZED_FILE:"+path.name)
    return path

def read(path,limit=8*1024*1024):
    return json.loads(safe_file(path,limit).read_bytes())

def git(qual,*cmd):
    return subprocess.check_output(["git","-C",str(qual),*cmd],text=True,timeout=30).strip()

def load_pins(report,qual):
    need(git(qual,"rev-parse","HEAD")==TARGET and git(qual,"rev-parse","HEAD^{tree}")==TREE,
         "QUALIFICATION_TREE_CHANGED")
    need(not git(qual,"diff","HEAD","--name-only","--","backend","hilega_policy_live"),
         "QUALIFICATION_SOURCE_CHANGED")
    sys.path[:0]=[str(qual/"backend"),str(qual),str(report)]
    # Verify all used private modules before importing any of them.
    for name in MODULES:
        path=safe_file(report/(name.rsplit(".",1)[-1]+".py"),2*1024*1024)
        need(sha(path.read_bytes())==PINNED_HASHES[path.name],"PRIVATE_SOURCE_HASH_CHANGED:"+path.name)
    for name in MODULES:
        parent,_,leaf=name.rpartition(".")
        path=report/(leaf+".py")
        spec=importlib.util.spec_from_file_location(name,path)
        module=importlib.util.module_from_spec(spec)
        sys.modules[name]=module;spec.loader.exec_module(module)
        if parent:setattr(importlib.import_module(parent),leaf,module)

def tracker_state(model):
    p=model.tracker.position
    if p is None:return None,None
    return p["trade_id"],model.tracker.store.get(p["trade_id"])

def replay_ledger(path,enabled,profile,seed,model_module):
    M=model_module
    safe_file(path,1024**3)
    info={"profile":profile,"ledger_verified":False}
    spots={};boundaries=[];entries={};observations={};events=Counter();blocks=Counter()
    with closing(sqlite3.connect(path.as_uri()+"?mode=ro",uri=True,timeout=3)) as db:
        db.execute("PRAGMA query_only=ON");db.execute("BEGIN")
        need(db.execute("PRAGMA application_id").fetchone()[0]==M.APPLICATION_ID,"LEDGER_APPLICATION_ID_MISMATCH")
        meta=json.loads(db.execute("SELECT value FROM review_meta WHERE id=1").fetchone()[0])
        need(meta["model"]==M.MODEL and meta["version"]==M.VERSION and meta["session"]==DAY and
             meta["trailing_enabled"] is enabled and meta.get("e08_profile","40/20")==profile and meta["warmup"]==seed,
             "LEDGER_IDENTITY_OR_SEED_MISMATCH")
        previous=M.digest(meta);seq=0;total=0
        model=M.CombinedModel(DAY,meta["warmup"],trailing_enabled=enabled,profile=profile)
        try:
            for expected,(n,body,h) in enumerate(db.execute("SELECT seq,body,hash FROM review_events ORDER BY seq"),1):
                total+=len(body)
                need(expected<=200000 and total<=512*1024*1024,"LEDGER_RESOURCE_LIMIT")
                row=json.loads(body)
                need(n==expected and row["seq"]==n and row["previous_hash"]==previous and M.digest(row)==h,"LEDGER_CHAIN_INVALID")
                e=row["input"];out=row["output"];kind=e["kind"];events[kind]+=1
                pid,before=tracker_state(model)
                prior_block=model.tracker.block_reason
                actual=model.apply(e)
                need(M.encode(actual)==M.encode(out),"LEDGER_DECISION_REPLAY_DIVERGENCE:"+str(n))
                after_id,after=tracker_state(model)
                if pid and model.tracker.block_reason and model.tracker.block_reason!=prior_block:
                    blocks[model.tracker.block_reason]+=1
                    observations.setdefault(pid,Counter())["blocked"]+=1
                if after_id and after:
                    counts=observations.setdefault(after_id,Counter())
                    if not before or pid!=after_id:counts["reference_captured"]+=1
                    if after.get("active") and (not before or pid!=after_id or not before.get("active")):counts["armed"]+=1
                    if before and pid==after_id and before.get("trail")!=after.get("trail") and before.get("active"):counts["trail_moves"]+=1
                if kind=="BOUNDARY":
                    boundaries.append(e)
                    for decision in out["decision"]["events"]:
                        if decision["event"]=="ENTRY":
                            tid=decision["trade_id"]
                            need(tid not in entries,"DUPLICATE_TRADE_ID")
                            entries[tid]=dict(side=decision["side"],entry_time=e["boundary"],feed_ready=e["feed_ready"])
                            if enabled and not e["feed_ready"]:blocks["FEED_NOT_READY_AT_ENTRY"]+=1
                elif kind=="SPOT":
                    key=e["capture_record_hash"]
                    proof={k:e[k] for k in ("instrument","spot","exchange_at","received_at")}
                    if key in spots:need(spots[key]==proof,"INCONSISTENT_SPOT_REFERENCE")
                    spots[key]=proof
                if out.get("decision")=="E08_MODELED_EXIT":
                    observations.setdefault(out["trade"]["trade_id"],Counter())["e08_exits"]+=1
                previous=h;seq=n
            status=model.status()
            status.update(ledger_sequence=seq,ledger_hash=previous,
                          closed_trades=len(status["trades"]),
                          net_modeled_nifty_points=round(sum(t["points"] for t in status["trades"]),2),
                          e08_exits=sum("E08_SPOT_TRAILING" in t["exit_reasons"] for t in status["trades"]))
        finally:model.close()
    need(status["execution_enabled"] is False and status["broker_orders_sent"] is False,"MODEL_EXECUTION_SAFETY_MISMATCH")
    rows=[]
    for t in status["trades"]:
        tid=t["trade_id"]
        rows.append(dict(trade_id=tid,side=t["side"],entry_time=t["entry_time"],entry_price=t["entry_price"],
            exit_time=t["exit_time"],exit_price=t["exit_price"],nifty_points=t["points"],exit_reasons=t["exit_reasons"],
            entry_feed_ready=entries[tid]["feed_ready"],lifecycle=dict(observations.get(tid,{})),e08=t.get("e08")))
    info.update(ledger_verified=True,ledger_sequence=seq,ledger_hash=previous,boundaries=len(boundaries),
                last_boundary=status["last_boundary"],owner=status["owner"],entries=len(entries),
                closed_trades=len(rows),unpriced_exits=len(status["unpriced_exits"]),e08_exits=status["e08_exits"],
                net_modeled_nifty_points=status["net_modeled_nifty_points"],event_counts=dict(events),
                lifecycle_totals=dict(sum(observations.values(),Counter())),block_reasons=dict(blocks),trades=rows)
    return info,status,boundaries,spots

def verify_spots(capture,tap,refs,M):
    path=safe_file(capture/"spot-tape.jsonl",tap.MAX_TAPE_BYTES)
    proof=tap.verify_tape(path,DAY)
    missing=set(refs)
    with path.open("rb") as f:
        for raw in f:
            r=json.loads(raw);h=r["record_hash"]
            if h not in missing:continue
            e=refs[h];frame=r["frame"]
            need(frame["kind"]=="SPOT" and frame["connected"] is True and not r["continuity_flags"] and
                 frame["instrument"]==e["instrument"] and frame["spot"]==e["spot"] and
                 M.local(frame["exchange_at"])==M.local(e["exchange_at"]) and
                 M.local(frame["received_at"])==M.local(e["received_at"]),"SPOT_INPUT_MISMATCH")
            missing.remove(h)
    need(not missing,"SPOT_INPUT_REFERENCE_MISSING:"+str(len(missing)))
    return dict(proof,referenced_spots_verified=len(refs))

def verify_market(path,limit,boundaries,validator,M):
    safe_file(path,1024**3)
    need(0<limit<=1000000,"MARKET_PREFIX_LIMIT_INVALID")
    previous="0"*64;observed=[];n=0
    with closing(sqlite3.connect(":memory:")) as db,path.open("rb") as f:
        c=validator.Candles(DAY,db)
        for i in range(1,limit+1):
            raw=f.readline(8*1024*1024+1)
            need(raw.endswith(b"\n") and len(raw)<=8*1024*1024,"INCOMPLETE_MARKET_PREFIX")
            r=json.loads(raw);h=r.pop("record_hash")
            need(r["model"]==validator.MARKET and r["sequence"]==i and r["previous_hash"]==previous and
                 M.digest(r)==h,"MARKET_CHAIN_INVALID")
            r["record_hash"]=h
            at=M.local(r["acquired_utc"])
            observed.extend(c.ingest(r,at,False));previous=h;n=i
    def causal(e):
        return {k:v for k,v in e.items() if k not in ("processed_at","feed_ready")}
    need(len(observed)>=len(boundaries) and all(causal(a)==causal(b) for a,b in zip(observed,boundaries)),
         "MARKET_BOUNDARY_INPUT_MISMATCH")
    return dict(verified_records=n,final_record_hash=previous,verified_boundary_inputs=len(boundaries),
                additional_available_boundaries=len(observed)-len(boundaries))

def api(path,query=None):
    url="http://127.0.0.1:8123/api/live-shadow/hilega-rsi-two-route/e08"+path
    if query:url+="?"+urlencode(query)
    with urlopen(url,timeout=15) as r:return json.load(r)

def audit_routes(trades):
    result={"combined":[],"native_matched":[]}
    try:
        s=api("/combined-live/status")
        result["combined_status"]=s.get("status")
        result["combined_session"]=s.get("session")
        need(s.get("execution_enabled") is False,"COMBINED_ROUTE_EXECUTION_SAFETY")
    except Exception as exc:result["combined_status_error"]=str(exc)
    for t in trades:
        try:
            a=api("/combined-live/trade-audit",{"trade_id":t["trade_id"]})
            need(a["status"]=="TRADE_AUDIT_AVAILABLE" and a["chain_verified"] is True and
                 a["execution_enabled"] is False and a["broker_orders_sent"] is False,"AUDIT_NOT_VERIFIED")
            result["combined"].append(dict(trade_id=t["trade_id"],phase=a["state"]["phase"],
                exit_reason=a["exit_reason"],block_reason=a["state"]["block_reason"],
                reference=a["state"]["reference_spot"],trail=a["state"]["trailing_stop"],
                favourable_excursion=a["state"]["favourable_excursion"],
                timeline_count=a["timeline_count"],events=dict(Counter(r["event"] for r in a["timeline"])),
                timeline_truncated=a["timeline_truncated"]))
        except Exception as exc:result["combined"].append(dict(trade_id=t["trade_id"],audit_error=str(exc)))
    try:
        native=api("/native-shadow/status")
        need(native.get("execution_enabled") is False,"MATCHED_ROUTE_EXECUTION_SAFETY")
        result["matched_status"]=native.get("status") # weekend connectivity is not proof of Friday health
        for p in native["positions"]:
            if p.get("session_date")!=DAY and not str(p.get("entry_at","")).startswith(DAY):continue
            a=api("/native-shadow/trade-audit",{"position_id":p["position_id"]})
            need(a["status"]=="TRADE_AUDIT_AVAILABLE" and a["chain_verified"] is True and a["execution_enabled"] is False,"MATCHED_AUDIT_NOT_VERIFIED")
            result["native_matched"].append(dict(trade_id=p["position_id"],side=p["side"],
                configuration=a["configuration"],phase=a["state"]["phase"],exit_reason=a["exit_reason"],
                baseline_exit_reason=a["baseline_exit_reason"],block_reason=a["state"]["block_reason"],
                reference=a["state"]["reference_spot"],trail=a["state"]["trailing_stop"],
                events=dict(Counter(r["event"] for r in a["timeline"]))))
    except Exception as exc:result["matched_audit_error"]=str(exc)
    return result

def main():
    home=Path.home();repo=home/"RB-ITOS-AI";report=home/REPORT;capture=home/CAPTURE
    need(Path.cwd().resolve()==repo and home.name=="aloknagaonkar46" and os.getuid()!=0,"RUN_AS_VM_REPO_USER")
    output=dict(session=DAY,read_only=True,services_restarted=False,broker_orders_submitted_by_check=False,
                models={},errors={})
    status=read(report/"STATUS.json")
    output["validator_status"]={k:status.get(k) for k in ("status","timestamp","failure","market_records","spot_records","faults","all_boundaries_observed","spot_tape_continuity_verified",
                                      "observation_only","validation_only","broker_execution_enabled","native_owner_mutation")}
    need(status["session"]==DAY and status["observation_only"] is True and status["validation_only"] is True and status["broker_execution_enabled"] is False and
         status["native_owner_mutation"] is False,"VALIDATOR_SAFETY_MISMATCH")
    load_pins(report,home/"RB-ITOS-AI-e08-qualification-cb276e6")
    M=sys.modules["market_lab.hilega_e08_independent_combined_v1"]
    V=sys.modules["live_profile_validation"]
    tap=sys.modules["e08_independent_feed_tap"]
    plan=read(report/"PLAN.json");seed_path=safe_file(report/"warmup.json",8*1024*1024)
    raw=seed_path.read_bytes();seed=json.loads(raw)
    need(sha(raw)==plan["seed_hash"] and plan["session"]==DAY and len(seed)==2500,"SEED_PROOF_MISMATCH")
    need(Path(plan["capture"])==capture and Path(plan["repo"])==repo,"VALIDATION_REPORT_BINDING_MISMATCH")
    common=None;refs={};best=[]
    for name,enabled,profile in PROFILES:
        print("VERIFY_LEDGER:",name,flush=True)
        try:
            detail,replayed,boundaries,spots=replay_ledger(report/name/M.LEDGER_NAME,enabled,profile,seed,M)
            output["models"][name]=detail
            if status.get("models",{}).get(name) is not None:
                need(M.encode(replayed)==M.encode(status["models"][name]),"FINAL_STATUS_REPLAY_MISMATCH:"+name)
                detail["published_status_matches"]=True
            else:detail["published_status_matches"]=False
            if common is None:common=boundaries
            else:need(common==boundaries,"MODEL_BOUNDARY_INPUTS_DIFFER")
            for h,proof in spots.items():
                if h in refs:need(refs[h]==proof,"CROSS_MODEL_SPOT_MISMATCH")
                refs[h]=proof
            if name=="combined-20-20":best=detail["trades"]
        except Exception as exc:output["errors"][name]=str(exc)
    print("VERIFY_SPOT_TAPE",flush=True)
    try:
        output["capture"]=verify_spots(capture,tap,refs,M)
    except Exception as exc:
        output["errors"]["capture"]=str(exc)
        try:output["capture_status"]=read(capture/"capture-status.json")
        except Exception:pass
    print("VERIFY_MARKET_PREFIX",flush=True)
    try:
        need(common is not None and len(common)>0,"NO_RECORDED_BOUNDARIES")
        limit=max(int(status.get("market_records") or 0),max(e["source_evidence"]["sequence"] for e in common))
        output["market"]=verify_market(repo/"data/live-observation/hilega-directional-market-evidence-v1"/(DAY+".jsonl"),limit,common,V,M)
    except Exception as exc:output["errors"]["market"]=str(exc)
    print("VERIFY_READ_ONLY_TRADE_AUDIT_ROUTES",flush=True)
    output["audit_routes"]=audit_routes(best)
    full=not output["errors"] and len(output["models"])==3 and status["status"]=="SESSION_REVIEW_COMPLETE" and all(
          m["boundaries"]==125 and m["owner"]=="NONE" and m["published_status_matches"] for m in output["models"].values())
    output["full_session_ledger_parity"]=bool(full)
    output["full_session_spot_continuity"]=bool(output.get("capture",{}).get("qualified_for_continuous_replay"))
    exits=output["models"].get("combined-20-20",{}).get("e08_exits",0)
    output["e08_20_20_exit_evidence_verified"]=bool(exits and "combined-20-20" not in output["errors"] and "capture" not in output["errors"] and
         "market" not in output["errors"] and "combined-20-20" in output["models"])
    output["combined_trade_audit_routes_verified"]=bool(best and len(output["audit_routes"]["combined"])==len(best) and
            all("audit_error" not in x for x in output["audit_routes"]["combined"]))
    if full and output["full_session_spot_continuity"] and output["e08_20_20_exit_evidence_verified"] and output["combined_trade_audit_routes_verified"]:
        output["verdict"]="E08_20_20_FULL_SESSION_AND_EXIT_AUDIT_VERIFIED"
    elif output["e08_20_20_exit_evidence_verified"]:
        output["verdict"]="E08_EXIT_EVIDENCE_VERIFIED_FULL_QUALIFICATION_INCOMPLETE"
    elif full:output["verdict"]="LEDGER_PARITY_PASS_NO_VERIFIED_E08_EXIT"
    else:output["verdict"]="INCOMPLETE_OR_FAILED_VALIDATION_REVIEW_REQUIRED"
    print("===== DEC18 E08 READ-ONLY VALIDATION REPORT =====",flush=True)
    print(json.dumps(output,indent=2,allow_nan=False),flush=True)

if __name__=="__main__":
    try:main()
    except Exception as exc:
        print("VALIDATION_CHECK_STOPPED:",str(exc),flush=True);sys.exit(1)
