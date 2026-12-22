"""Recover one missing validator-only warmup from previously qualified evidence."""
from datetime import date, datetime, time, timedelta
from pathlib import Path
import hashlib
import json

from market_lab.hilega_three_minute_v1.warmup import IST, UNDERLYING, validate_rows, read_session
from market_lab.hilega_market_evidence_v1 import verify_journal
from qualify_independent_combined import causal_boundaries

SESSION = "2026-12-17"
PROOF = dict(bytes=53841158, sha256="bdaacb006e429d2f93e640877e5154a958a59715d2d5f6d6d77cd4b7013dcc69",
             verified_records=5464, final_record_hash="5c1b316729c473510437d0bf3139eb7e8fcf8db4f4e044a4cc5ee392c7994f99")
LEDGER_HASH = "0bb463f2de46ebe298a6b2fee925e259cd91645b3ee9da76f99895bed2a58cb8"

def need(ok,reason):
    if not ok:raise ValueError(reason)

def extract_complete(records, day):
    """Re-evaluate the exact causal 3-minute grid through session close."""
    target=date.fromisoformat(day)
    start=datetime.combine(target,time(9,15),IST)
    boundaries=0
    last=None
    seen={}
    for inp in causal_boundaries(records,day):
        boundaries+=1
        b=datetime.fromisoformat(inp["boundary"])
        need(b==start+timedelta(minutes=3*boundaries),"EVIDENCE_BOUNDARY_GRID_INVALID")
        # Each completed minute must match what was already observed.
        for r in inp["minutes"]:
            key=r["timestamp"];old=seen.get(key)
            if old is not None:
                need(all(r.get(k)==v for k,v in old.items()),"RECOVERED_CANDLE_HISTORY_CHANGED")
            seen[key]=r
        last=inp
    end=start+timedelta(minutes=375)
    need(boundaries==125 and last is not None and datetime.fromisoformat(last["boundary"])==end
         and datetime.fromisoformat(last["source_as_of"])>=end and datetime.fromisoformat(last["acquired_at"])>=end,
         "EVIDENCE_FINAL_COMPLETED_SESSION_MISSING")
    rows=validate_rows(last["minutes"],target)
    need(len(rows)==375,"EVIDENCE_375_MINUTES_REQUIRED")
    return rows,last["source_evidence"]

def recover(report, qualified_report):
    src=Path(qualified_report);proof=json.loads((src/"RESULT.json").read_text())
    need(proof["status"]=="CANDLE_AND_NATIVE_DECISION_PARITY_PASS" and proof["session"]==SESSION
         and proof["independent_disabled_policy_parity"] is True and proof["native_comparison"]["exact_native_decision_parity"] is True
         and proof["native_comparison"]["compared_boundaries"]==125 and proof["native_comparison"]["differing_boundaries"]==0
         and proof["review_ledger_sequence"]==125 and proof["review_ledger_hash"]==LEDGER_HASH
         and proof["broker_execution_enabled"] is False and proof["existing_services_changed"] is False
         and proof["market_evidence"]==PROOF,"PREVIOUS_QUALIFICATION_PROOF_MISMATCH")
    source=src/"market-evidence-snapshot.jsonl"
    need(source.is_file() and not source.is_symlink() and source.stat().st_size==PROOF["bytes"],"PREVIOUS_EVIDENCE_MISSING_OR_SIZE_CHANGED")
    # Copy the exact verified input privately before processing. No existing cache writes.
    h=hashlib.sha256();snap=Path(report)/"warmup-dec17-evidence.jsonl"
    with source.open("rb") as f,snap.open("xb") as out:
        total=0
        while chunk:=f.read(1024*1024):
            total+=len(chunk);need(total<=PROOF["bytes"],"EVIDENCE_SIZE_CHANGED")
            h.update(chunk);out.write(chunk)
    need(total==PROOF["bytes"] and h.hexdigest()==PROOF["sha256"],"PREVIOUS_EVIDENCE_SHA256_MISMATCH")
    rows=verify_journal(snap)
    need(len(rows)==PROOF["verified_records"] and rows[-1]["record_hash"]==PROOF["final_record_hash"],"PREVIOUS_EVIDENCE_CHAIN_MISMATCH")
    candles,last=extract_complete(rows,SESSION)
    path=Path(report)/"warmup-private"/(SESSION+".json")
    path.parent.mkdir()
    with path.open("x") as f:
        json.dump(dict(model="HILEGA_VALIDATOR_PRIVATE_WARMUP_V1",session_date=SESSION,underlying=UNDERLYING,
                       candles=candles,source_evidence=PROOF,final_boundary_source=last),f,allow_nan=False)
    need(read_session(path,date.fromisoformat(SESSION))==candles,"RECOVERED_CACHE_VERIFY_FAILED")
    evidence=dict(status="PRIVATE_WARMUP_RECOVERY_PASS",session=SESSION,minutes=len(candles),completed_boundaries=125,
                  previous_qualification=LEDGER_HASH,source_sha256=PROOF["sha256"],source_record_hash=last["record_hash"],
                  cache_sha256=hashlib.sha256(path.read_bytes()).hexdigest(),existing_cache_modified=False)
    (Path(report)/"WARMUP_RECOVERY.json").write_text(json.dumps(evidence,indent=2)+"\n")
    print(json.dumps(evidence,indent=2),flush=True)
    return path
