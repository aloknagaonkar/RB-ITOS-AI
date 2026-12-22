"""Offline receiver-clock replay of the verified Dec 18 inputs.

The distributable embeds this source, the original verifier, and two candidate
modules. It never installs code, enables a marker or writes to live databases.
"""
from collections import Counter, defaultdict
from copy import deepcopy
from datetime import timedelta
import hashlib
import importlib
import json
import os
from pathlib import Path
import sys
import time
import types

# Embedded source is populated by the packaging step; checkout execution also
# works with explicitly identified local sources.
def module(name, source, *, registered=False):
    m=types.ModuleType(name)
    m.__package__=name.rpartition(".")[0]
    if registered:sys.modules[name]=m
    exec(compile(source,"<"+name+">","exec"),m.__dict__)
    if registered and m.__package__:setattr(importlib.import_module(m.__package__),name.rsplit(".",1)[-1],m)
    return m

def memory_factory(M,prior,*,persist=False):
    class MemoryLedger:
        def __init__(self,path,day,seed,*,trailing_enabled,profile,**policy):
            self.ledger=M.ReviewLedger(path,day,seed,trailing_enabled=trailing_enabled,profile=profile,**policy) if persist else None
            self.model=self.ledger.model if self.ledger else M.CombinedModel(day,seed,trailing_enabled=trailing_enabled,profile=profile,**policy)
            self.events=Counter()
            self.counts=defaultdict(Counter)
            self.blocks=Counter()
            self.guards=[]
            self.entries={}
            self.deferrals=[]
        def append(self,e):
            model=self.model
            kind=e["kind"];self.events[kind]+=1
            pid,before=prior.tracker_state(model)
            prev_block=model.tracker.block_reason
            pending=deepcopy(getattr(model.tracker,"boundary_deferred",None))
            result=self.ledger.append(e) if self.ledger else model.apply(e)
            new_pending=getattr(model.tracker,"boundary_deferred",None)
            decision=result.get("decision")
            if decision=="E08_BOUNDARY_DEFERRED":
                self.deferrals.append(dict(event=decision,trade_id=pid,**new_pending))
            if pending and kind=="BOUNDARY":
                self.deferrals.append(dict(event="NATIVE_BOUNDARY_PROCESSED",trade_id=pid,required_boundary=pending["required_boundary"],
                    boundary=e["boundary"],processed_at=e["processed_at"],owner_after=model.engine.active["trade_id"] if model.engine.active else None,
                    events=result["decision"]["events"]))
            if pending and (result.get("boundary_event")=="E08_BOUNDARY_RECHECK_EXIT" or decision=="E08_BOUNDARY_RECHECK_CLEARED"):
                self.deferrals.append(dict(event=result.get("boundary_event") or decision,trade_id=pid,required_boundary=pending["required_boundary"],
                    processed_at=e["processed_at"],exchange_at=e.get("exchange_at"),spot=e.get("spot"),
                    trail_before=(before or {}).get("trail")))
            if pending and model.tracker.block_reason and model.tracker.block_reason!=prev_block:
                self.deferrals.append(dict(event="DEFERRED_OWNER_BLOCKED",trade_id=pid,reason=model.tracker.block_reason,processed_at=e["processed_at"]))
            after_id,after=prior.tracker_state(model)
            block=model.tracker.block_reason
            if pid and block and block!=prev_block:
                self.blocks[block]+=1;self.counts[pid]["blocked"]+=1
                if block=="NATIVE_BOUNDARY_NOT_CURRENT_AT_TRIGGER":
                    due=model.last_boundary+timedelta(minutes=3) if model.last_boundary else None
                    self.guards.append(dict(trade_id=pid,processed_at=e["processed_at"],exchange_at=e.get("exchange_at"),
                        last_boundary_observed=model.last_boundary.isoformat() if model.last_boundary else None,
                        next_boundary_due=due.isoformat() if due else None,
                        boundary_due_at_trigger=bool(due and M.local(e["processed_at"])>=due),
                        spot=e.get("spot"),trail_before_trigger=(before or {}).get("trail")))
            if after_id and after:
                c=self.counts[after_id]
                if not before or pid!=after_id:c["references"]+=1
                if after.get("active") and (not before or pid!=after_id or not before.get("active")):c["armed"]+=1
                if before and pid==after_id and before.get("active") and before.get("trail")!=after.get("trail"):c["trail_moves"]+=1
            if kind=="BOUNDARY":
                for event in result["decision"]["events"]:
                    if event["event"]=="ENTRY":
                        tid=event["trade_id"]
                        self.entries[tid]=dict(side=event["side"],entry_time=e["boundary"],feed_ready=e["feed_ready"])
                        if model.enabled and not e["feed_ready"]:self.blocks["FEED_NOT_READY_AT_ENTRY"]+=1
            if result.get("decision")=="E08_MODELED_EXIT":
                self.counts[result["trade"]["trade_id"]]["e08_exits"]+=1
            return result
        def status(self):return self.ledger.status() if self.ledger else self.model.status()
        def close(self):
            if self.ledger:self.ledger.close()
            else:self.model.close()
        def summary(self):
            s=self.status();trades=[]
            for t in s["trades"]:
                tid=t["trade_id"]
                trades.append(dict(trade_id=tid,**self.entries[tid],exit_time=t["exit_time"],
                    entry_price=t["entry_price"],exit_price=t["exit_price"],points=round(t["points"],2),
                    exit_reasons=t["exit_reasons"],lifecycle=dict(self.counts[tid]),e08=t.get("e08")))
            return dict(boundaries=self.events["BOUNDARY"],closed_trades=len(trades),owner=s["owner"],
                execution_enabled=s["execution_enabled"],broker_orders_sent=s["broker_orders_sent"],
                event_counts=dict(self.events),block_reasons=dict(self.blocks),boundary_guard_rejections=self.guards,
                deferred_boundary_events=self.deferrals,
                lifecycle_totals=dict(sum(self.counts.values(),Counter())),
                e08_exits=sum("E08_SPOT_TRAILING" in t["exit_reasons"] for t in trades),
                net_modeled_nifty_points=round(sum(t["points"] for t in trades),2),trades=trades)
    return MemoryLedger

def replay(candidate,prior,M,tap,seed,boundaries,path,expected_hash,expected_records,*,output=None,boundary_policy=None):
    c=candidate.Compare(prior.DAY,output or Path("/not-used-in-memory"),seed,ledger_factory=memory_factory(M,prior,persist=output is not None),
                        **({} if boundary_policy is None else {"boundary_policy":boundary_policy}))
    idx=0;seq=0;previous="0"*64;last=None;heartbeat=None
    try:
        with path.open("rb") as f:
            for raw in f:
                prior.need(raw.endswith(b"\n"),"INCOMPLETE_SPOT_TAPE")
                r=json.loads(raw);h=r.pop("record_hash")
                prior.need(r["sequence"]==seq+1 and r["previous_hash"]==previous and r["model"]==tap.MODEL
                           and hashlib.sha256(tap.canonical(r)).hexdigest()==h,"TAPE_CHAIN_CHANGED_DURING_REPLAY")
                r["record_hash"]=h;seq+=1;previous=h
                at=M.local(r["receiver_received_at"])
                prior.need(last is None or at>=last,"TAPE_CLOCK_REGRESSION")
                last=at
                while idx<len(boundaries) and M.local(boundaries[idx]["processed_at"])<=at:
                    e=deepcopy(boundaries[idx]);clock=M.local(e["processed_at"])
                    e["feed_ready"]=c.ready(clock);c.emit(e);idx+=1
                c.frame(r,at)
                if c.start<=at<=c.end and (heartbeat is None or (at-heartbeat).total_seconds()>=1):
                    c.heartbeat(at);heartbeat=at
                if seq%50000==0:print("REPLAY_FRAMES:",seq,"BOUNDARIES:",idx,flush=True)
        while idx<len(boundaries):
            e=deepcopy(boundaries[idx]);e["feed_ready"]=c.ready(M.local(e["processed_at"]))
            c.emit(e);idx+=1
        prior.need(previous==expected_hash and seq==expected_records,"TAPE_CHANGED_DURING_REPLAY")
        return c.sample_summary(),{name:l.summary() for name,l in c.models.items()},c.status()["legacy"]
    finally:c.close()

def main(sources):
    prior=module("historical_verifier",sources["prior"])
    home=Path.home();repo=home/"RB-ITOS-AI";report=home/prior.REPORT;capture=home/prior.CAPTURE
    prior.need(Path.cwd().resolve()==repo and home.name=="aloknagaonkar46" and os.getuid()!=0,"RUN_AS_VM_REPO_USER")
    status=prior.read(report/"STATUS.json")
    prior.need(status["session"]==prior.DAY and status["status"]=="SESSION_REVIEW_COMPLETE" and status["observation_only"] is True and
          status["validation_only"] is True and status["broker_execution_enabled"] is False and status["native_owner_mutation"] is False,
          "HISTORICAL_VALIDATION_SAFETY_OR_STATUS")
    prior.load_pins(report,home/"RB-ITOS-AI-e08-qualification-cb276e6")
    M=sys.modules["market_lab.hilega_e08_independent_combined_v1"]
    V=sys.modules["live_profile_validation"];tap=sys.modules["e08_independent_feed_tap"]
    plan=prior.read(report/"PLAN.json")
    raw=prior.safe_file(report/"warmup.json",8*1024*1024).read_bytes();seed=json.loads(raw)
    prior.need(prior.sha(raw)==plan["seed_hash"] and plan["session"]==prior.DAY and len(seed)==2500 and
          Path(plan["capture"])==capture and Path(plan["repo"])==repo,"WARMUP_OR_REPORT_BINDING_MISMATCH")
    print("===== VERIFY ORIGINAL LEGACY AND 20/20 LEDGER INPUTS =====",flush=True)
    legacy,ls,boundaries,refs=prior.replay_ledger(report/"legacy"/M.LEDGER_NAME,False,"40/20",seed,M)
    old,old_status,old_boundaries,old_refs=prior.replay_ledger(report/"combined-20-20"/M.LEDGER_NAME,True,"20/20",seed,M)
    prior.need(M.encode(ls)==M.encode(status["models"]["legacy"]) and M.encode(old_status)==M.encode(status["models"]["combined-20-20"])
          and boundaries==old_boundaries and len(boundaries)==125 and legacy["owner"]=="NONE" and len(old["trades"])==6
          and legacy["ledger_hash"]=="b58b6e2d995d5f5d59a7c546bc32208b4c48a3bc3cdc3c60dc34b157469300d2"
          and old["ledger_hash"]=="d5dd4c60d5e6f28f7abe0a89dd36012789d8d815df077501bef5d908e3cefcc5",
          "ORIGINAL_LEDGER_PARITY_CHANGED")
    # Keep original tape and strict raw classification unchanged.
    print("===== VERIFY CAPTURE AND CANDLE EVIDENCE =====",flush=True)
    proof=prior.verify_spots(capture,tap,old_refs,M)
    prior.need(proof["records"]==248044 and proof["tape_hash"]=="b9fa528ca57236aaebe610e7a6d15e5967fc7cfbc095eb78f73fbeb1915e0ca3"
          and proof["capture_status_matches"] and proof["invalid_frames"]==0,"DEC18_TAPE_PROOF_CHANGED")
    market=prior.verify_market(repo/"data/live-observation/hilega-directional-market-evidence-v1"/(prior.DAY+".jsonl"),
                            5363,boundaries,V,M)
    prior.need(market["final_record_hash"]=="3bfcc818f139b0945aa8fe04bc551c92f240b9d1356f162a6fc21c39390ed91d",
          "DEC18_MARKET_PROOF_CHANGED")
    # Historical verifier remains pinned until original evidence checks finish.
    for name,source in sources.get("modules",{}).items():
        module("market_lab."+name,source,registered=True)
    M=sys.modules["market_lab.hilega_e08_independent_combined_v1"]
    candidate=module("candidate_live_profile_validation",sources["validator"])
    A=module("market_lab.candidate_e08_trade_audit",sources["audit"])
    print("===== CANDIDATE FIRST-FRESH-SAMPLE REPLAY =====",flush=True)
    samples,models,new_legacy=replay(candidate,prior,M,tap,seed,boundaries,capture/"spot-tape.jsonl",proof["tape_hash"],proof["records"])
    # Disabled strategy must have identical recorded trades and candle boundary count.
    parity=M.encode(new_legacy["trades"])==M.encode(ls["trades"]) and new_legacy["owner"]==ls["owner"] and models["legacy"]["boundaries"]==125
    prior.need(parity,"DISABLED_LEGACY_TRADE_PARITY_FAILED")
    prior.need(samples["raw_continuity"]==proof["continuity"],"RAW_CONTINUITY_CHANGED")
    prior.need(all(m["boundaries"]==125 and m["owner"]=="NONE" and not m["execution_enabled"] and not m["broker_orders_sent"]
             for m in models.values()),"CANDIDATE_MODEL_SESSION_OR_SAFETY_FAILED")
    print("===== CANDIDATE READ-ONLY AUDIT AGAINST ORIGINAL 20/20 DATABASE =====",flush=True)
    audits=[]
    for t in old["trades"]:
        started=time.monotonic();tid=t["trade_id"]
        try:
            a=A.combined_audit(report/"combined-20-20"/M.LEDGER_NAME,prior.DAY,tid)
            prior.need(a["status"]=="TRADE_AUDIT_AVAILABLE" and a["chain_verified"] and not a["execution_enabled"] and not a["broker_orders_sent"]
                       and a["modeled_exit_price"]==t["exit_price"] and M.local(a["modeled_exit_at"])==M.local(t["exit_time"]),
                       "CANDIDATE_AUDIT_PARITY_FAILED")
            x=dict(trade_id=tid,verified=True,phase=a["state"]["phase"],exit_reason=a["exit_reason"],
                   block_reason=a["state"]["block_reason"],timeline_count=a["timeline_count"])
        except Exception as exc:x=dict(trade_id=tid,verified=False,error=str(exc))
        x["seconds"]=round(time.monotonic()-started,3);audits.append(x)
        print("AUDIT:",json.dumps(x),flush=True)
    print("===== NATIVE MATCHED GUARD EVIDENCE (READ-ONLY API) =====",flush=True)
    native=[]
    for tid in ("2026-12-18-001","2026-12-18-002","2026-12-18-004"):
        try:
            a=prior.api("/native-shadow/trade-audit",{"position_id":tid})
            prior.need(a["status"]=="TRADE_AUDIT_AVAILABLE" and a["chain_verified"] and not a["execution_enabled"],"MATCHED_AUDIT_UNVERIFIED")
            native.append(dict(trade_id=tid,exit_reason=a["exit_reason"],baseline_exit_reason=a["baseline_exit_reason"],
                 state=a["state"],modeled_exit_at=a.get("modeled_exit_at"),
                 block_events=[r for r in a["timeline"] if r["event"]=="CONTINUITY_BLOCK"]))
        except Exception as exc:native.append(dict(trade_id=tid,error=str(exc)))
    result=dict(session=prior.DAY,mode="OFFLINE_COUNTERFACTUAL_RECEIVER_CLOCK_REPLAY_NOT_ACTUAL_LIVE_EXECUTION",
         original_20_20=dict(e08_exits=old["e08_exits"],ledger_sequence=old["ledger_sequence"],block_reasons=old["block_reasons"]),
         original_raw_tape_proof=proof,market_proof=market,sampling=samples,legacy_trade_parity=parity,models=models,
         combined_historical_audits=audits,all_six_candidate_audits_verified=all(x["verified"] for x in audits),
         native_matched_guard_evidence=native,native_boundary_guard_modified=False,
         raw_strict_full_session_continuity=proof["qualified_for_continuous_replay"],
         live_activation_authorized=False,broker_execution_enabled=False,existing_services_changed=False,
         live_database_mutated=False)
    print("===== E08 FEED / AUDIT REPAIR QUALIFICATION =====",flush=True)
    print(json.dumps(result,indent=2,allow_nan=False),flush=True)
    if not all(x["verified"] for x in audits):return 2
    return 0

if __name__=="__main__":
    try:
        if "SOURCES" not in globals():
            root=Path(__file__).resolve().parents[2]
            SOURCES={"prior":Path(__file__).with_name("validate_dec18_live_session.py").read_bytes(),
                     "validator":Path(__file__).with_name("live_profile_validation.py").read_bytes(),
                     "audit":(root/"backend/market_lab/hilega_e08_trade_audit_v1.py").read_bytes(),
                     "modules":{n:(root/"backend/market_lab"/(n+".py")).read_bytes() for n in
                      ("hilega_e08_spot_trailing_v1","hilega_e08_native_exit_candidate_v1","hilega_e08_native_shadow_ledger_v1",
                       "hilega_e08_independent_combined_v1")}}
        sys.exit(main(SOURCES))
    except Exception as exc:
        print("QUALIFICATION_STOPPED:",str(exc),flush=True);sys.exit(1)
