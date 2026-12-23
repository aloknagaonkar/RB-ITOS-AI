"""Offline qualification of V2 on a finalized production observation report.
Processing-clock simulation is NOT a reconstruction of all original poll times.
The separate ledger replay uses the exact recorded inputs and outputs.
"""
import argparse
from collections import Counter
from datetime import datetime, timezone, timedelta
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import shutil
import sqlite3
import sys
import tempfile
from types import SimpleNamespace

BASELINE_SHA="3dfc7558e8bdc276d641acdfb3811feee7dc4d29cef8b41d3a85dcad2a1dfa72"
HERE=Path(__file__).resolve().parent
def need(ok,reason):
    if not ok:raise RuntimeError(reason)
def sha(p):
    with p.open("rb") as f:return hashlib.file_digest(f,"sha256").hexdigest()
def load(name,path):
    spec=importlib.util.spec_from_file_location(name,path)
    mod=importlib.util.module_from_spec(spec);spec.loader.exec_module(mod);return mod
def read(p):return json.loads(p.read_text())
def regular(p):
    need(p.is_file() and not any(x.is_symlink() for x in (p,*p.parents)),"UNSAFE_PATH:"+str(p))
    return p
class FlatLedger:
    def __init__(self,*a,**kw):
        self.model=SimpleNamespace(tracker=SimpleNamespace(position=None,block_reason=None))
        self.count=Counter()
    def append(self,e):self.count[e["kind"]]+=1

def qualification(repo,report,stage):
    status_path=regular(report/"STATUS.json")
    status_hash=sha(status_path);s=read(status_path)
    need(s["status"]=="SESSION_REVIEW_COMPLETE","WAIT_FOR_SESSION_REVIEW_COMPLETE")
    need(s["observation_only"] is True and s["broker_execution_enabled"] is False
         and s["native_owner_mutation"] is False,"REPORT_SAFETY_MISMATCH")
    day=s["session"]
    plan=read(regular(report/"PLAN.json"));pins=plan["stage_hashes"]
    need(pins["live_profile_validation.py"]==BASELINE_SHA,"BASELINE_PIN_MISMATCH")
    for name,expected in pins.items():
        need(Path(name).name==name,"INVALID_STAGE_FILENAME")
        source=regular(report/name)
        need(sha(source)==expected,"STAGE_PIN_MISMATCH:"+name)
        shutil.copyfile(source,stage/name)
        need(sha(stage/name)==expected,"STAGED_COPY_MISMATCH:"+name)
    tape=regular(report/"capture/spot-tape.jsonl")
    db_path=regular(report/"combined-20-20/e08-independent-review.sqlite3")
    # Private files only: reject changing evidence instead of replaying a moving snapshot.
    tape_hash=sha(tape);tape_copy=stage/"spot-tape.jsonl"
    shutil.copyfile(tape,tape_copy)
    need(sha(tape_copy)==tape_hash==sha(tape),"TAPE_CHANGED_DURING_COPY")
    # Copy finalized SQLite DB and any stable WAL/journal bytes, never open
    # the live DB (even a read-only SQLite connection can create SHM files).
    evidence={}
    for suffix in ("","-wal","-journal"):
        source=Path(str(db_path)+suffix)
        if source.exists():
            regular(source)
            evidence[suffix]=sha(source)
            dest=stage/("ledger.sqlite3"+suffix)
            shutil.copyfile(source,dest)
            need(sha(dest)==evidence[suffix],"LEDGER_COPY_MISMATCH")
    def check_ledger():
        for suffix in ("","-wal","-journal"):
            source=Path(str(db_path)+suffix)
            need(source.exists()==(suffix in evidence),"LEDGER_SIDECAR_CHANGED")
            if suffix in evidence:need(sha(regular(source))==evidence[suffix],"LEDGER_CHANGED")
    check_ledger()
    # No broker/network or subprocess access during imported replay.
    def guard(event,args):
        if event.startswith("socket.") or event in ("subprocess.Popen","os.system","os.exec","os.posix_spawn"):
            raise RuntimeError("OFFLINE_REPLAY_NETWORK_OR_PROCESS_DENIED:"+event)
    sys.addaudithook(guard)
    sys.path[:0]=[str(stage),str(repo/"backend")]
    loader=load("private_stage_loader",stage/"primary_stage_loader.py")
    loader.load_primary_modules(stage,pins)
    base=load("baseline_validator",stage/"live_profile_validation.py")
    cand=load("candidate_validator",HERE/"live_profile_validation.py")
    from market_lab.hilega_e08_independent_combined_v1 import CombinedModel, digest, encode, local, APPLICATION_ID
    from market_lab.hilega_e08_native_exit_candidate_v1 import BOUNDARY_DEFER_V2
    import e08_independent_feed_tap as tap
    with sqlite3.connect((stage/"ledger.sqlite3").as_uri()+"?mode=ro",uri=True) as db:
        need(db.execute("PRAGMA application_id").fetchone()[0]==APPLICATION_ID,"INVALID_LEDGER")
        meta=json.loads(db.execute("SELECT value FROM review_meta WHERE id=1").fetchone()[0])
        need(meta["session"]==day and meta["trailing_enabled"] is True and meta["e08_profile"]=="20/20"
             and meta["boundary_policy"]==BOUNDARY_DEFER_V2,"UNEXPECTED_LEDGER_PROFILE")
        a,b=[CombinedModel(day,meta["warmup"],trailing_enabled=True,profile="20/20",
                           boundary_policy=BOUNDARY_DEFER_V2) for _ in range(2)]
        previous=digest(meta);seq=0;skipped=0;prior=None;first_fault=None;counts=Counter()
        try:
            for number,body,h in db.execute("SELECT seq,body,hash FROM review_events ORDER BY seq"):
                r=json.loads(body);seq+=1
                need(number==seq==r["seq"] and r["previous_hash"]==previous and digest(r)==h,"LEDGER_CHAIN_INVALID")
                previous=h;e=r["input"];kind=e["kind"];counts[kind]+=1
                need(encode(a.apply(e))==encode(r["output"]),"ORIGINAL_LEDGER_REPLAY_DIVERGENCE:"+str(seq))
                at=local(e["processed_at"])
                if kind=="DISCONNECT" and first_fault is None:first_fault=at
                # Only a consecutive startup fault burst with no owner can be pruned
                # in this exact ledger replay; never prune an active/blocked trade.
                omit=(kind=="DISCONNECT" and prior is not None and prior["kind"]=="DISCONNECT"
                      and first_fault is not None and 0<=(at-first_fault).total_seconds()<=1
                      and b.engine.active is None and b.tracker.position is None)
                if omit:skipped+=1
                else:need(encode(b.apply(e))==encode(r["output"]),"RETAINED_EVENT_DIVERGENCE:"+str(seq))
                prior=e
            need(seq>0 and counts["BOUNDARY"]>0,"EMPTY_LEDGER")
            need(encode(a.status())==encode(b.status()),"FINAL_MODEL_STATE_DIVERGENCE")
            need(encode(a.engine.audits)==encode(b.engine.audits),"CANDLE_AUDIT_DIVERGENCE")
            model=a.status();published=s["models"]["combined-20-20"]
            for key in ("owner","trades","unpriced_exits","trailing_block_reason","last_boundary","last_event_at"):
                need(encode(model[key])==encode(published[key]),"PUBLISHED_STATE_DIVERGENCE:"+key)
            need(published["ledger_sequence"]==seq and published["ledger_hash"]==previous,"PUBLISHED_CHAIN_TIP_DIVERGENCE")
            print("REAL_LEDGER_PARITY_PASS",json.dumps(dict(events=seq,chain_tip=previous,
                    fault_events=counts["DISCONNECT"],flat_startup_faults_omitted=skipped,
                    exact_retained_event_outputs=True,exact_final_model=True,
                    candle_count=len(a.engine.audits),closed_trades=published["closed_trades"],
                    e08_exits=published["e08_exits"])),flush=True)
        finally:a.close();b.close()
    # Replay actual capture with a deterministic synthetic receive/poll clock.
    # This independently verifies every raw hash, capture flag, accepted sample,
    # and readiness decision; flat ledger does not simulate original trade owners.
    comparisons=[m.Compare(day,stage,[],ledger_factory=FlatLedger,
                 boundary_policy=BOUNDARY_DEFER_V2,primary=True) for m in (base,cand)]
    x,y=comparisons
    tail=base.Tail(tape_copy,tap.MODEL,"receiver_received_at",tap.MAX_TAPE_BYTES)
    last_bucket=None;last_clock=None;rows=0
    try:
        while True:
            batch=tail.read(datetime.now(timezone.utc),limit=512)
            if not batch:break
            for t,r in batch:
                clock=max(t,first_fault) if first_fault else t
                bucket=int(clock.timestamp()*4)
                if last_bucket is not None and bucket!=last_bucket:y.finish_batch(last_clock,True)
                x.frame(r,clock);y.frame(r,clock);rows+=1
                for key in ("connected","spot_at","frame_at","accepted_samples","coalesced_price_changes","fault_observations"):
                    need(getattr(x,key)==getattr(y,key),"CAPTURE_PARITY_DIVERGENCE:"+key+":"+str(rows))
                need(x.ready(clock)==y.ready(clock),"READINESS_DIVERGENCE:"+str(rows))
                last_bucket=bucket;last_clock=clock
        need(rows>0 and tail.caught_up(),"INCOMPLETE_CAPTURE_REPLAY")
        y.finish_batch(last_clock,True)
        need(x.cont.result()==y.cont.result(),"RAW_CONTINUITY_DIVERGENCE")
        need(y.faults<=x.faults,"FAULT_EVENT_REGRESSION")
        print("REAL_CAPTURE_READINESS_PARITY_PASS",json.dumps(dict(rows=rows,chain_tip=tail.previous,
                sha256=tape_hash,accepted_samples=y.accepted_samples,baseline_fault_events=x.faults,
                candidate_fault_events=y.faults,diagnostics=y.sample_summary()["continuity_diagnostics"],
                synthetic_poll_clock=True,flat_consumer=True)),flush=True)
    finally:tail.close()
    check_ledger()
    need(sha(status_path)==status_hash and sha(tape)==tape_hash,"FINALIZED_REPORT_CHANGED")
    print("QUALIFICATION_PASS — NO LIVE DEPLOYMENT OR CONTINUITY CERTIFICATION",flush=True)

def main():
    p=argparse.ArgumentParser();p.add_argument("--repo",type=Path,required=True);p.add_argument("--report",type=Path,required=True)
    a=p.parse_args()
    with tempfile.TemporaryDirectory(prefix="e08-continuity-replay-") as d:
        qualification(a.repo.resolve(),a.report.resolve(),Path(d))
if __name__=="__main__":main()
