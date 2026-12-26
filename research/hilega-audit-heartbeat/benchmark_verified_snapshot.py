"""Read-only benchmark on an existing journal, or an isolated synthetic fixture.

No production database access, writes to the input journal, broker calls, or
service actions. Use after close with a stable input and spare resources.
"""
import argparse
from datetime import datetime, timedelta, timezone
import gc
import hashlib
import json
from pathlib import Path
import resource
import tempfile
import time

from market_lab.hilega_verified_audit_snapshot_v1 import (
    verified_snapshot, verified_snapshot_cache,
)


def identity(path):
    s=path.stat()
    return s.st_dev,s.st_ino,s.st_size,s.st_mtime_ns,s.st_ctime_ns


def emit(label, value):
    print(label, json.dumps(value, sort_keys=True), flush=True)


def record(seq, prior):
    at = (datetime(2026,12,17,3,45,tzinfo=timezone.utc)+timedelta(seconds=seq)).isoformat()
    row = dict(sequence=seq, previous_hash=prior, stage="DIRECTIONAL_DECISION",
               status="PROCESSED", event_time=at,
               payload=dict(policy_id="SYNTHETIC",strategy_version="BENCHMARK_ONLY",
                            decision_timestamp=at,reconstructed=False,
                            accepted_events=[],trade_owner_after="NONE",
                            observations=[dict(instrument=f"SYNTHETIC_{i}",
                                open=22000.01+i,high=22010.23+i,low=21994.34+i,
                                close=22004.25+i,volume=100*i,
                                indicators=dict(rsi=51.123456+i/17,ema=50.342,
                                                wma=49.879,vwap=21999.73),
                                tags=["observation","काल्पनिक"],valid=True)
                                for i in range(22)]))
    row["record_hash"]=hashlib.sha256(json.dumps(
        row,sort_keys=True,separators=(",",":"),ensure_ascii=False,
        default=str).encode()).hexdigest()
    return (json.dumps(row,ensure_ascii=False)+"\n").encode(),row["record_hash"]


def create_fixture(path, mib):
    start=time.perf_counter();target=mib*1024*1024
    size=0;seq=0;previous=None
    with path.open("wb") as f:
        while size<target:
            seq+=1;line,previous=record(seq,previous)
            f.write(line);size+=len(line)
    emit("SYNTHETIC_FIXTURE",dict(bytes=size,records=seq,seconds=round(time.perf_counter()-start,3)))
    return seq,previous


def read_once(path, expected_identity, label, cache=None):
    gc.collect();start=time.perf_counter()
    rows=verified_snapshot(path)
    seconds=time.perf_counter()-start
    # Full-chain validation binds the content of each ordered record.
    # Compare every record hash, not merely the tail; never print any payload.
    dig=hashlib.sha256()
    for row in rows:dig.update(row["record_hash"].encode("ascii")+b"\n")
    result=dict(seconds=round(seconds,3),records=len(rows),ordered_hash_digest=dig.hexdigest(),
                peak_rss_mib=round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss/1024,1))
    if identity(path)!=expected_identity:raise RuntimeError("INPUT_CHANGED_DURING_QUALIFICATION")
    if cache is not None:result.update(cache.last_stats)
    emit(label,result)
    return result


def qualify(path, warm_runs, synthetic_tail=None):
    stable=identity(path);emit("INPUT",dict(bytes=stable[2],synthetic=synthetic_tail is not None))
    full=read_once(path,stable,"FULL")
    with verified_snapshot_cache(path) as cache:
        cold=read_once(path,stable,"COLD_CACHE",cache)
        warm=[read_once(path,stable,f"WARM_{i+1}",cache) for i in range(warm_runs)]
        for observed in [cold,*warm]:
            if (observed["records"],observed["ordered_hash_digest"])!=(full["records"],full["ordered_hash_digest"]):
                raise RuntimeError("RECORD_PARITY_FAILED")
        if any(x["newly_verified_records"]!=0 for x in warm):
            raise RuntimeError("WARM_REVALIDATED_HISTORICAL_RECORDS")
        if synthetic_tail is not None:
            seq,previous=synthetic_tail
            line,_=record(seq+1,previous)
            with path.open("ab") as f:f.write(line)
            appended_identity=identity(path)
            appended=read_once(path,appended_identity,"APPEND_ONE",cache)
            if appended["newly_verified_records"]!=1:raise RuntimeError("APPEND_VERIFICATION_FAILED")
    if synthetic_tail is not None:
        appended_full=read_once(path,appended_identity,"APPEND_FULL_REFERENCE")
        if (appended["records"],appended["ordered_hash_digest"])!=(appended_full["records"],appended_full["ordered_hash_digest"]):
            raise RuntimeError("APPEND_PARITY_FAILED")
    worst=max(x["seconds"] for x in warm)
    emit("RESULT",dict(record_parity=True,worst_warm_seconds=worst,
                       full_seconds=full["seconds"],speedup=round(full["seconds"]/max(worst,0.001),2),
                       verifier_plus_5s_sleep_estimate=round(worst+5,3),
                       target_verifier_under_5s=worst<5,
                       activation_authorized=False,live_worker_heartbeat_verified=False))


def main():
    p=argparse.ArgumentParser(description=__doc__)
    group=p.add_mutually_exclusive_group(required=True)
    group.add_argument("--journal",type=Path)
    group.add_argument("--synthetic-mib",type=int)
    p.add_argument("--warm-runs",type=int,default=3)
    a=p.parse_args()
    if not 1<=a.warm_runs<=10:p.error("warm runs must be 1–10")
    if a.journal is not None:
        path=a.journal.resolve(strict=True)
        if not path.is_file():p.error("regular existing journal required")
        qualify(path,a.warm_runs)
    else:
        if not 1<=a.synthetic_mib<=512:p.error("synthetic size must be 1–512 MiB")
        with tempfile.TemporaryDirectory(prefix="hilega-audit-benchmark-") as folder:
            path=Path(folder)/"fixture.jsonl"
            qualify(path,a.warm_runs,create_fixture(path,a.synthetic_mib))


if __name__=="__main__":main()
