"""Read-only benchmark of the exact installed disk-sequence verifier.

Extract only verified snapshot definitions from the manifest-pinned bridge.
Never import the real bridge, controller, worker, broker or execution modules.
Benchmark verification AND one full traversal; the actual complete worker
poll still requires observation after an approved separate deployment.
"""
import argparse
import ast
from collections.abc import Sequence
from contextlib import contextmanager
from contextvars import ContextVar
import fcntl
import gc
import hashlib
import json
import operator
import os
from pathlib import Path
import resource
import struct
import tempfile
import time

from market_lab.hilega_verified_disk_prefix_v1 import verified_disk_prefix_cache
from stage_sealed_disk_worker_review import (
    BRIDGE,LIMITS,verified_release,read_regular,instrument_bridge,verify_shape,
)
from benchmark_verified_snapshot import identity,emit,create_fixture


class ReviewBlocked(ValueError):pass


def isolated_definitions(raw):
    tree=ast.parse(raw);verify_shape(tree)
    selected=[]
    # Permit ordinary literal/struct constants used by the disk class, not
    # arbitrary module initialization or imports. Some sealed index formats
    # use module-level struct.Struct rather than inline struct.pack.
    class_node=next(x for x in tree.body if isinstance(x,ast.ClassDef)
                    and x.name=="_VerifiedSourceRecords")
    referenced={x.id for x in ast.walk(class_node) if isinstance(x,ast.Name)}
    def static_constant(node):
        try:
            ast.literal_eval(node)
            return True
        except (ValueError,TypeError):
            return (isinstance(node,ast.Call) and isinstance(node.func,ast.Attribute)
                    and isinstance(node.func.value,ast.Name) and node.func.value.id=="struct"
                    and node.func.attr in {"Struct","calcsize"} and len(node.args)==1
                    and isinstance(node.args[0],ast.Constant) and isinstance(node.args[0].value,str)
                    and not node.keywords)
    for node in tree.body:
        if isinstance(node,ast.ClassDef) and node.name=="_VerifiedSourceRecords":
            selected.append(node)
        elif isinstance(node,ast.FunctionDef) and node.name in (
                "_read_verified_records","verified_poll_scope","verified_records"):
            selected.append(node)
        elif isinstance(node,ast.Assign) and any(isinstance(t,ast.Name) and
                t.id in (*LIMITS,"_POLL_SNAPSHOT") for t in node.targets):
            selected.append(node)
        elif (isinstance(node,ast.Assign) and len(node.targets)==1
              and isinstance(node.targets[0],ast.Name) and node.targets[0].id in referenced
              and static_constant(node.value)):
            selected.append(node)
    module=ast.Module(body=[ast.parse("from __future__ import annotations").body[0],*selected],type_ignores=[])
    namespace=dict(__name__="market_lab._sealed_disk_review",__package__="market_lab",
                   Sequence=Sequence,contextmanager=contextmanager,_PollContextVar=ContextVar,
                   fcntl=fcntl,hashlib=hashlib,json=json,operator=operator,os=os,
                   Path=Path,struct=struct,tempfile=tempfile,Blocked=ReviewBlocked)
    exec(compile(ast.fix_missing_locations(module),"<verified-sealed-snapshot-definitions>","exec"),namespace)
    return namespace


def sample(module,path,stable,label,cache=None):
    gc.collect()
    start=time.perf_counter()
    with module["verified_poll_scope"](path) as records:
        verified=time.perf_counter()
        if module["verified_records"](path) is not records:
            raise RuntimeError("POLL_SNAPSHOT_IDENTITY_CHANGED")
        digest=hashlib.sha256()
        count=0
        for row in records:
            digest.update(row["record_hash"].encode("ascii")+b"\n");count+=1
        if count!=len(records):raise RuntimeError("DISK_SEQUENCE_COUNT_MISMATCH")
        traversed=time.perf_counter()
    ended=time.perf_counter()
    if identity(path)!=stable:raise RuntimeError("INPUT_CHANGED_DURING_QUALIFICATION")
    metrics=dict(snapshot_seconds=round(verified-start,3),
                 traversal_seconds=round(traversed-verified,3),
                 total_seconds=round(ended-start,3),
                 records=count,ordered_hash_digest=digest.hexdigest(),
                 peak_rss_mib=round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss/1024,1))
    if cache is not None:metrics.update(cache.last_stats)
    emit(label,metrics)
    return metrics


def qualify(original_raw,path,warm_runs=3,synthetic_tail=None):
    stable=identity(path)
    original=isolated_definitions(original_raw)
    candidate=isolated_definitions(instrument_bridge(original_raw))
    emit("DISK_INPUT",dict(bytes=stable[2],synthetic=synthetic_tail is not None))
    baseline=sample(original,path,stable,"DISK_FULL")
    with verified_disk_prefix_cache(path) as cache:
        cold=sample(candidate,path,stable,"DISK_COLD",cache)
        warm=[sample(candidate,path,stable,f"DISK_WARM_{i+1}",cache) for i in range(warm_runs)]
        for observed in [cold,*warm]:
            if (observed["records"],observed["ordered_hash_digest"])!=(baseline["records"],baseline["ordered_hash_digest"]):
                raise RuntimeError("SEALED_DISK_RECORD_PARITY_FAILED")
        if any(x["newly_verified_records"]!=0 for x in warm):
            raise RuntimeError("CACHED_PREFIX_REVALIDATED")
        if synthetic_tail is not None:
            from benchmark_verified_snapshot import record
            seq,previous=synthetic_tail
            line,_=record(seq+1,previous)
            with path.open("ab") as f:f.write(line)
            appended_identity=identity(path)
            appended=sample(candidate,path,appended_identity,"DISK_APPEND",cache)
            if appended["newly_verified_records"]!=1:raise RuntimeError("APPEND_VERIFICATION_FAILED")
    if synthetic_tail is not None:
        ref=sample(original,path,appended_identity,"DISK_APPEND_REFERENCE")
        if (appended["records"],appended["ordered_hash_digest"])!=(ref["records"],ref["ordered_hash_digest"]):
            raise RuntimeError("APPEND_PARITY_FAILED")
    worst_reader=max(x["snapshot_seconds"] for x in warm)
    worst_total=max(x["total_seconds"] for x in warm)
    emit("DISK_RESULT",dict(record_parity=True,
         original_snapshot_seconds=baseline["snapshot_seconds"],
         worst_warm_snapshot_seconds=worst_reader,
         worst_warm_with_traversal_seconds=worst_total,
         measured_work_plus_5s_sleep_estimate=round(worst_total+5,3),
         target_snapshot_under_5s=worst_reader<5,
         estimate_below_15s=worst_total+5<15,
         live_worker_heartbeat_verified=False,activation_authorized=False))


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--release",type=Path,required=True)
    group=p.add_mutually_exclusive_group(required=True)
    group.add_argument("--journal",type=Path)
    group.add_argument("--synthetic-mib",type=int)
    p.add_argument("--warm-runs",type=int,default=3)
    a=p.parse_args()
    if not 1<=a.warm_runs<=10:p.error("warm runs must be 1–10")
    root,_=verified_release(a.release)
    raw=read_regular(root,BRIDGE)
    if a.journal is not None:
        path=a.journal.resolve(strict=True)
        if not path.is_file():p.error("regular existing journal required")
        qualify(raw,path,a.warm_runs)
    else:
        if not 1<=a.synthetic_mib<=512:p.error("synthetic size must be 1–512 MiB")
        with tempfile.TemporaryDirectory(prefix="hilega-sealed-disk-bench-") as d:
            path=Path(d)/"fixture.jsonl"
            qualify(raw,path,a.warm_runs,create_fixture(path,a.synthetic_mib))


if __name__=="__main__":main()
