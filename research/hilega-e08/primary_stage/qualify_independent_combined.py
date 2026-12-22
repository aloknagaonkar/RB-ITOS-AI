#!/usr/bin/env python3
"""Read-only VM qualification; no installation, activation, service or broker calls.

Standalone delivery embeds review source and tests; the repository version uses
the adjacent review files. The VM's previously qualified E08 tree is mandatory.
"""
import argparse
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from datetime import date, timedelta

TREE = "01226c8d912f17295f26ca0f79679da90806cd26"
TARGET = "cb276e62194e846a0c0245abda439b89c4c9094f"
MODULE_NAME = "market_lab.hilega_e08_independent_combined_v1"
# EMBEDDED_PAYLOAD


def need(ok, reason):
    if not ok:
        raise RuntimeError(reason)


def command(*args):
    return subprocess.check_output([str(a) for a in args], text=True).strip()


def load_module(path):
    spec = importlib.util.spec_from_file_location(MODULE_NAME, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[MODULE_NAME] = module
    spec.loader.exec_module(module)
    return module


def install_review_only(report):
    if "PAYLOAD" in globals():
        import base64
        for name, data in PAYLOAD.items():
            (report/name).write_bytes(base64.b64decode(data, validate=True))
    else:
        base = Path(__file__).resolve().parents[2]
        (report/"hilega_e08_independent_combined_v1.py").write_bytes(
            (base/"backend/market_lab/hilega_e08_independent_combined_v1.py").read_bytes())
        (report/"test_independent_combined_review.py").write_bytes(
            (base/"research/hilega-e08/tests/test_independent_combined_review.py").read_bytes())


def snapshot(source, dest, *, max_bytes=1024*1024*1024):
    """Fixed previously visible byte prefix, never lock or change market writer."""
    need(source.is_file() and not source.is_symlink(), "MARKET_EVIDENCE_MISSING")
    h = hashlib.sha256()
    with source.open("rb") as src, dest.open("xb") as out:
        start = os.fstat(src.fileno())
        size = start.st_size
        need(0 < size <= max_bytes, "MARKET_EVIDENCE_SIZE_LIMIT")
        remaining = size
        while remaining:
            data = src.read(min(1024*1024,remaining))
            need(bool(data), "MARKET_EVIDENCE_TRUNCATED")
            remaining -= len(data)
            out.write(data);h.update(data)
        need(data.endswith(b"\n"), "MARKET_EVIDENCE_SNAPSHOT_INCOMPLETE_RETRY_LATER")
        end = os.fstat(src.fileno())
        current = source.stat()
        need(end.st_size >= size and (current.st_dev,current.st_ino)==(start.st_dev,start.st_ino),
             "MARKET_EVIDENCE_REPLACED")
    return dict(bytes=size,sha256=h.hexdigest())


def causal_boundaries(records, day):
    """Extract independent 3m decisions from captured candle acquisition only."""
    from market_lab.hilega_e08_independent_combined_v1 import local
    start=local(day+"T09:15:00+05:30")
    end=local(day+"T15:30:00+05:30")
    b=start+timedelta(minutes=3)
    processes=0
    for row in records:
        if row.get("kind")=="process_start":
            processes+=1
        if row.get("kind")!="underlying" or row.get("status")!="OK":
            continue
        source_clock=(row.get("args") or {}).get("now")
        if not source_clock:
            continue
        observed=local(source_clock);acquired=local(row["acquired_utc"])
        if observed.date()!=start.date():
            continue
        need(observed<=acquired and acquired.date()==start.date(),"MARKET_ACQUISITION_CLOCK_INVALID")
        rows={}
        for raw in row["response"]:
            t=local(raw["timestamp"])
            if t.date()!=start.date() or not start<=t<end or t>observed:
                continue
            need(t not in rows and t.second==0 and t.microsecond==0,"DUPLICATE_OR_UNALIGNED_MARKET_MINUTE")
            rows[t]=raw
        while b<=end and b<=observed:
            required=[start+timedelta(minutes=i) for i in range(int((b-start).total_seconds()//60))]
            if b<end:required.append(b)
            if not all(t in rows for t in required):
                break
            mins=[]
            for t in required:
                r=rows[t]
                keys=("open",) if t==b else ("open","high","low","close")
                mins.append(dict(timestamp=t.isoformat(),**{k:r[k] for k in keys}))
            # This is historical qualification, not a live tick or a live
            # activation. No E08 arm is allowed on this candle-only input.
            yield dict(kind="BOUNDARY",boundary=b.isoformat(),source_as_of=observed.isoformat(),
                       acquired_at=acquired.isoformat(),processed_at=acquired.isoformat(),
                       recovered=acquired>=b+timedelta(minutes=3),feed_ready=False,
                       source_evidence=dict(sequence=row["sequence"],record_hash=row["record_hash"],
                                            process_start_count=processes),minutes=mins)
            b+=timedelta(minutes=3)
        if b>end:
            return


def event_shape(events):
    return [dict(role=x["event"],side=x["side"],fill=float(x["fill"]),
                 route=x.get("route_name") if x["event"]=="ENTRY" else None,
                 reason="; ".join(x["reasons"]) if x["event"]=="EXIT" else None)
            for x in events]


def native_check(repo, day, actual):
    """Qualify against verified native journal decisions, never the broker DB."""
    from market_lab.hilega_production_simulator_bridge_v1 import verified_records
    from market_lab.hilega_three_minute_v1.hilega_combined_policy_v1 import ENTRY, EXIT, VERSION, POLICY_ID
    from market_lab.hilega_e08_independent_combined_v1 import local
    reverse={v:("ENTRY",k) for k,v in ENTRY.items()}|{v:("EXIT",k) for k,v in EXIT.items()}
    journal=repo/"data/live-observation/hilega-directional-v1/step-audit.jsonl"
    expected={};manual=0;duplicates=0;recovered=0
    records=verified_records(journal)
    try:
        for row in records:
            p=row.get("payload") or {}
            t=p.get("decision_timestamp") or p.get("cutoff_timestamp") or row.get("event_time")
            if not t or local(t).date().isoformat()!=day:
                continue
            if row["stage"]=="DIRECTIONAL_MANUAL_EXIT_RESET":
                manual+=1
            if p.get("strategy_version")!=VERSION or p.get("policy_id")!=POLICY_ID:
                continue
            if row["stage"]!="DIRECTIONAL_DECISION":
                continue
            if row["status"]!="PROCESSED" or p.get("reconstructed") is not False:
                recovered+=1;continue
            at=local(t).isoformat()
            details=[]
            for name in p.get("accepted_events",[]):
                need(name in reverse,"UNEXPECTED_NATIVE_EVENT")
                role,side=reverse[name]
                found=[x for x in p.get("event_details",[]) if x.get("event_type")==name]
                need(len(found)==1,"NATIVE_EVENT_PROVENANCE_MISSING")
                d=found[0]
                details.append(dict(role=role,side=side,fill=float(d["entry_price"] if role=="ENTRY" else d["price"]),
                                    route=d.get("route_name") if role=="ENTRY" else None,
                                    reason=d.get("exit_reason") if role=="EXIT" else None))
            value=dict(events=details,owner=p.get("trade_owner_after"))
            if at in expected:
                duplicates+=1
                need(expected[at]==value,"CONFLICTING_NATIVE_BOUNDARY")
            expected[at]=value
    finally:
        if hasattr(records,"close"):records.close()
    differences=[]
    for at in sorted(set(expected)&set(actual)):
        if actual[at]!=expected[at]:
            differences.append(dict(boundary=at,native=expected[at],review=actual[at]))
    missing=sorted(set(expected)-set(actual));extra=sorted(set(actual)-set(expected))
    return dict(native_processed_boundaries=len(expected),review_boundaries=len(actual),
                compared_boundaries=len(set(expected)&set(actual)),native_manual_resets=manual,
                native_recovered_records=recovered,identical_duplicate_records=duplicates,
                missing_review_boundaries=missing,uncompared_review_boundaries=extra,
                differing_boundaries=len(differences),differences=differences[:20],
                exact_native_decision_parity=(len(expected)==125 and len(actual)==125 and
                                               not differences and not missing and not extra and manual==0))


def qualify(repo, day, report, m):
    from market_lab.hilega_three_minute_v1.warmup import load_warmup,warmup_bars
    from market_lab.hilega_three_minute_v1.hilega_v2_alignment_replay_v1 import cache_index
    from market_lab.hilega_market_evidence_v1 import verify_journal
    from market_lab.hilega_rsi_two_route_v1.engine import Engine
    from market_lab.hilega_three_minute_v1.hilega_combined_policy_v1 import SIDE
    warm,coverage=load_warmup(cache_index(),date.fromisoformat(day),source=None)
    seed=[dict(start=b.ts.isoformat(),open=float(b.open),high=float(b.high),low=float(b.low),close=float(b.close))
          for d,rows in warm for b in warmup_bars(rows,date.fromisoformat(d))]
    print("WARMUP_VERIFIED", len(warm), "sessions",len(seed),"bars",flush=True)
    p=repo/"data/live-observation/hilega-directional-market-evidence-v1"/(day+".jsonl")
    snap=report/"market-evidence-snapshot.jsonl"
    source=snapshot(p,snap)
    records=verify_journal(snap)
    source["verified_records"]=len(records)
    source["final_record_hash"]=records[-1]["record_hash"] if records else None
    print("MARKET_EVIDENCE_VERIFIED",source,flush=True)
    ledger=m.ReviewLedger(report/m.LEDGER_NAME,day,seed,trailing_enabled=False)
    native=Engine(day,seed)
    actual={}
    try:
        for inp in causal_boundaries(records,day):
            a=ledger.append(inp)["decision"]
            rows=inp["minutes"]
            r=rows[-4:-1] if len(rows)%3==1 else rows[-3:]
            bar=dict(start=r[0]["timestamp"],open=r[0]["open"],high=max(x["high"] for x in r),
                     low=min(x["low"] for x in r),close=r[-1]["close"])
            b=native.advance(bar,rows,entry_block_reason=ledger.model.entry_block)
            need(event_shape(a["events"])==event_shape(b["events"]) and
                 a["frame"]==b["frame"] and a["entry_evaluation"]==b["entry_evaluation"] and
                 a["exit_evaluation"]==b["exit_evaluation"],"INDEPENDENT_DISABLED_POLICY_PARITY_FAILED")
            actual[a["decision_time"]]=dict(events=event_shape(a["events"]),
                                           owner=SIDE[a["owner_after"]] if a["owner_after"] else "NONE")
        stats=ledger.status()
    finally:
        ledger.close()
    del records
    comparison=native_check(repo,day,actual)
    print("NATIVE_DECISION_COMPARISON",json.dumps(comparison,indent=2),flush=True)
    result=dict(status="CANDLE_AND_NATIVE_DECISION_PARITY_PASS" if comparison["exact_native_decision_parity"]
                else "NATIVE_DECISION_PARITY_REQUIRES_REVIEW",
                session=day,warmup_coverage=coverage,market_evidence=source,
                independent_disabled_policy_parity=bool(actual),native_comparison=comparison,
                review_ledger_hash=stats["ledger_hash"],review_ledger_sequence=stats["ledger_sequence"],
                live_spot_tape_verified=False,independent_live_feed_wired=False,live_activation_authorized=False,
                broker_execution_enabled=False,existing_services_changed=False)
    (report/"RESULT.json").write_text(json.dumps(result,indent=2)+"\n")
    print(json.dumps({k:v for k,v in result.items() if k not in ("warmup_coverage","native_comparison")},indent=2))
    return 0 if comparison["exact_native_decision_parity"] else 2


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo",type=Path,default=Path.home()/"RB-ITOS-AI")
    parser.add_argument("--qualified",type=Path,default=Path.home()/"RB-ITOS-AI-e08-qualification-cb276e6")
    parser.add_argument("--session",default="2026-12-17")
    parser.add_argument("--synthetic-only",action="store_true")
    args=parser.parse_args()
    os.umask(0o077)
    repo=args.repo.resolve();qual=args.qualified.resolve()
    date.fromisoformat(args.session)
    os.chdir(repo)
    report=Path(tempfile.mkdtemp(prefix="e08-independent-combined-qualification.",dir=Path.home()))
    print("REPORT_DIRECTORY:",report,flush=True)
    try:
        need(command("git","-C",qual,"rev-parse","HEAD^{tree}")==TREE,"QUALIFIED_E08_TREE_MISMATCH")
        # The isolated local review and the remote qualified commit have the
        # same tree; no modification or checkout of either worktree is needed.
        need(not command("git","-C",qual,"diff","HEAD","--name-only","--","backend","research/hilega-e08","hilega_policy_live"),
             "QUALIFIED_RUNTIME_SOURCE_CHANGED")
        sys.path[:0]=[str(qual/"backend"),str(qual)]
        install_review_only(report)
        m=load_module(report/"hilega_e08_independent_combined_v1.py")
        print("===== INDEPENDENT COMBINED STRATEGY TESTS =====",flush=True)
        suite=unittest.defaultTestLoader.discover(str(report),pattern="test_independent_combined_review.py")
        need(unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful(),"REVIEW_TESTS_FAILED")
        if args.synthetic_only:
            print("SYNTHETIC_REVIEW_PASS; NO LIVE ACTIVATION",flush=True)
            return 0
        return qualify(repo,args.session,report,m)
    except Exception as exc:
        result=dict(status="INDEPENDENT_QUALIFICATION_BLOCKED",failure=str(exc),
                    production_execution_enabled=False,live_activation_authorized=False)
        (report/"RESULT.json").write_text(json.dumps(result,indent=2)+"\n")
        print(json.dumps(result,indent=2),flush=True)
        return 1


if __name__=="__main__":
    raise SystemExit(main())
