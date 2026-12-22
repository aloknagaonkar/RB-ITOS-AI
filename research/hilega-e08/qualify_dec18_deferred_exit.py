"""Qualification only: verified historical tape, private V2 review ledgers.
No source install, network market reads, service restarts, or orders.
"""
import hashlib
import importlib
import json
import os
from pathlib import Path
import sys
import tempfile
import time
import types

def load(name, source, registered=False):
    m=types.ModuleType(name);m.__package__=name.rpartition(".")[0]
    if registered:sys.modules[name]=m
    exec(compile(source,"<"+name+">","exec"),m.__dict__)
    if registered and m.__package__:setattr(importlib.import_module(m.__package__),name.rsplit(".",1)[-1],m)
    return m

def main(sources):
    prior=load("historical_verifier",sources["prior"])
    repair=load("repair_replay",sources["repair"])
    home=Path.home();repo=home/"RB-ITOS-AI";historical=home/prior.REPORT;capture=home/prior.CAPTURE
    prior.need(Path.cwd().resolve()==repo and home.name=="aloknagaonkar46" and os.getuid()!=0,"RUN_AS_VM_REPO_USER")
    source_status=prior.read(historical/"STATUS.json")
    prior.need(source_status["session"]==prior.DAY and source_status["status"]=="SESSION_REVIEW_COMPLETE"
         and source_status["observation_only"] is True and source_status["validation_only"] is True
         and source_status["broker_execution_enabled"] is False and source_status["native_owner_mutation"] is False,
         "HISTORICAL_VALIDATION_SAFETY_OR_STATUS")
    prior.load_pins(historical,home/"RB-ITOS-AI-e08-qualification-cb276e6")
    old_M=sys.modules["market_lab.hilega_e08_independent_combined_v1"]
    V=sys.modules["live_profile_validation"];tap=sys.modules["e08_independent_feed_tap"]
    plan=prior.read(historical/"PLAN.json")
    seed_raw=prior.safe_file(historical/"warmup.json",8*1024*1024).read_bytes();seed=json.loads(seed_raw)
    prior.need(prior.sha(seed_raw)==plan["seed_hash"] and plan["session"]==prior.DAY and len(seed)==2500
               and Path(plan["capture"])==capture and Path(plan["repo"])==repo,"WARMUP_OR_REPORT_BINDING_MISMATCH")
    print("===== VERIFY HISTORICAL LEGACY LEDGER =====",flush=True)
    old,ls,boundaries,refs=prior.replay_ledger(historical/"legacy"/old_M.LEDGER_NAME,False,"40/20",seed,old_M)
    prior.need(len(boundaries)==125 and old["ledger_hash"]=="b58b6e2d995d5f5d59a7c546bc32208b4c48a3bc3cdc3c60dc34b157469300d2"
               and old_M.encode(ls)==old_M.encode(source_status["models"]["legacy"]),"ORIGINAL_LEDGER_CHANGED")
    print("===== VERIFY EXACT MARKET AND SPOT TAPE =====",flush=True)
    proof=prior.verify_spots(capture,tap,refs,old_M)
    prior.need(proof["records"]==248044 and proof["tape_hash"]=="b9fa528ca57236aaebe610e7a6d15e5967fc7cfbc095eb78f73fbeb1915e0ca3"
               and proof["capture_status_matches"] and proof["invalid_frames"]==0,"DEC18_TAPE_PROOF_CHANGED")
    market=prior.verify_market(repo/"data/live-observation/hilega-directional-market-evidence-v1"/(prior.DAY+".jsonl"),
                               5363,boundaries,V,old_M)
    prior.need(market["final_record_hash"]=="3bfcc818f139b0945aa8fe04bc551c92f240b9d1356f162a6fc21c39390ed91d","DEC18_MARKET_PROOF_CHANGED")
    # Only after verifying the original V1 ledgers, load the new isolated
    # versions. Gate and native entry/exit strategy remain exactly pinned.
    for n in ("hilega_e08_spot_trailing_v1","hilega_e08_native_exit_candidate_v1","hilega_e08_native_shadow_ledger_v1",
              "hilega_e08_independent_combined_v1","hilega_e08_trade_audit_v1"):
        load("market_lab."+n,sources[n],True)
    M=sys.modules["market_lab.hilega_e08_independent_combined_v1"]
    N=sys.modules["market_lab.hilega_e08_native_exit_candidate_v1"]
    A=sys.modules["market_lab.hilega_e08_trade_audit_v1"]
    # The native gate imported the candidate ExitRequest class lazily. Keep
    # the exact same gate source but the isolated candidate class identity.
    candidate=load("candidate_live_profile_validation",sources["validator"],True)
    os.umask(0o077)
    output=Path(tempfile.mkdtemp(prefix="e08-deferred-exit-qualification.",dir=home))
    print("REPORT_DIRECTORY:",output,flush=True)
    print("===== DEFERRED-BOUNDARY CANDIDATE ON RECORDED RECEIVER CLOCK =====",flush=True)
    samples,models,new_legacy=repair.replay(candidate,prior,M,tap,seed,boundaries,capture/"spot-tape.jsonl",proof["tape_hash"],proof["records"],
                                           output=output,boundary_policy=N.BOUNDARY_DEFER_V2)
    parity=M.encode(new_legacy["trades"])==M.encode(ls["trades"]) and new_legacy["owner"]==ls["owner"]
    prior.need(parity and samples["raw_continuity"]==proof["continuity"],"RAW_EVIDENCE_OR_LEGACY_PARITY_CHANGED")
    prior.need(all(m["boundaries"]==125 and m["owner"]=="NONE" and m["execution_enabled"] is False and m["broker_orders_sent"] is False
              for m in models.values()),"QUALIFICATION_SESSION_OR_EXECUTION_SAFETY_FAILED")
    prior.need(all(m["event_counts"].get("DISCONNECT")==1 for m in models.values()),"UNEXPECTED_FEED_FAULT_TRANSITIONS")
    print("===== VERIFY ALL NEW 20/20 TRADE AUDITS =====",flush=True)
    audits=[]
    for trade in models["combined-20-20"]["trades"]:
        ts=time.monotonic()
        a=A.combined_audit(output/"combined-20-20"/M.LEDGER_NAME,prior.DAY,trade["trade_id"])
        prior.need(a["status"]=="TRADE_AUDIT_AVAILABLE" and a["chain_verified"] and not a["execution_enabled"]
                   and not a["broker_orders_sent"] and a["modeled_exit_price"]==trade["exit_price"]
                   and M.local(a["modeled_exit_at"])==M.local(trade["exit_time"]),"NEW_TRADE_AUDIT_MISMATCH")
        x=dict(trade_id=trade["trade_id"],exit_reason=a["exit_reason"],phase=a["state"]["phase"],
               boundary_events=[r for r in a["timeline"] if r["event"] in ("E08_BOUNDARY_DEFERRED","E08_BOUNDARY_RECHECK_CLEARED","E08_MODELED_EXIT")],
               seconds=round(time.monotonic()-ts,3),verified=True)
        audits.append(x);print("AUDIT_VERIFIED:",trade["trade_id"],a["exit_reason"],flush=True)
    result=dict(session=prior.DAY,mode="OFFLINE_COUNTERFACTUAL_RECEIVER_CLOCK_REPLAY",boundary_policy=N.BOUNDARY_DEFER_V2,
                legacy_trade_parity=parity,sampling=samples,raw_capture_tape_verified=True,raw_strict_full_session_continuity=proof["qualified_for_continuous_replay"],
                original_guard_policy_comparison={"legacy":{"trades":6,"e08_exits":0,"points":25.55},
                  "combined-40-20":{"trades":7,"e08_exits":1,"points":14.95},
                  "combined-20-20":{"trades":8,"e08_exits":2,"points":2.15}},
                candidate_models=models,new_20_20_audits=audits,
                new_audits_verified=True,live_activation_authorized=False,broker_execution_enabled=False,
                existing_services_changed=False,existing_ledgers_mutated=False,report_directory=str(output))
    (output/"RESULT.json").write_text(json.dumps(result,indent=2,allow_nan=False)+"\n")
    print("===== DEFERRED EXIT QUALIFICATION RESULT =====",flush=True)
    print(json.dumps(result,indent=2,allow_nan=False),flush=True)
    return 0

if __name__=="__main__":
    try:
        if "SOURCES" not in globals():
            raise ValueError("STANDALONE_EMBEDDED_PAYLOAD_REQUIRED")
        sys.exit(main(SOURCES))
    except Exception as exc:
        print("QUALIFICATION_STOPPED:",str(exc),flush=True);sys.exit(1)
