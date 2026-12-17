"""Inspect the exact sealed source worker; optionally emit an unsealed review delta.

This intentionally never modifies/activates a sealed release, manifest,
migration approval, database, source journal, or service. Unknown versions
require separate review. The emitted pair of files is NOT a release package.
"""
import argparse
import ast
import hashlib
import json
from pathlib import Path

REPO=Path(__file__).resolve().parents[2]
MANIFEST_SHA="1c70eb2440c3872c8d14397bf9e911fe444c3ddc9221f15db896fa176f885d14"
VERIFIER="backend/market_lab/hilega_verified_audit_snapshot_v1.py"
WORKER="scripts/hilega_production_simulator_bridge.py"
SOURCE="backend/market_lab/hilega_preparation_runtime_v1/source.py"
BASE_VERIFIER_SHA="e65ca3742c8db7f6584dc3c269a19cb098a7fe2596e841db9a231fe259664b3a"
BASE_SOURCE_SHA="d451edda4f7f28bfa38d2e095a543d4e36b83b9484027fb1ddff1375464b22e2"


def sha(value):return hashlib.sha256(value).hexdigest()


def need(ok,reason):
    if not ok:raise ValueError(reason)


def read_regular(root,relative):
    rel=Path(relative)
    need(not rel.is_absolute() and ".." not in rel.parts and bool(rel.parts),"MANIFEST_PATH_INVALID")
    path=root/rel
    for parent in (path,*path.parents):
        if parent==root:break
        need(not parent.is_symlink(),"RELEASE_SYMLINK_FORBIDDEN")
    need(path.is_file(),"RELEASE_FILE_MISSING")
    return path.read_bytes()


def call_names(node):
    return {x.func.id for x in ast.walk(node) if isinstance(x,ast.Call) and isinstance(x.func,ast.Name)}


def instrument_worker(raw,*,cache_module='hilega_verified_audit_snapshot_v1',cache_name='verified_snapshot_cache'):
    text=raw.decode("utf-8")
    tree=ast.parse(text)
    loops=[x for x in ast.walk(tree) if isinstance(x,ast.While)
           and isinstance(x.test,ast.Constant) and x.test.value is True
           and {"registered_worker_poll","heartbeat"}<=call_names(x)]
    need(len(loops)==1,"EXACT_WORKER_POLL_LOOP_NOT_FOUND")
    loop=loops[0]
    need(any(isinstance(n,ast.Call) and isinstance(n.func,ast.Attribute)
             and n.func.attr=="sleep" and isinstance(n.func.value,ast.Name)
             and n.func.value.id=="time" and len(n.args)==1
             and isinstance(n.args[0],ast.Constant) and n.args[0].value==5
             for n in ast.walk(loop)),"EXPECTED_FIVE_SECOND_SLEEP_NOT_FOUND")
    need(any(isinstance(n,ast.Attribute) and isinstance(n.value,ast.Name)
             and n.value.id=="a" and n.attr=="source" for n in ast.walk(loop)),
         "SOURCE_ARGUMENT_NOT_FOUND")
    lines=text.splitlines(keepends=True)
    start=loop.lineno-1;end=loop.end_lineno;indent=" "*loop.col_offset
    need(lines[start].startswith(indent+"while True:") and bool(lines[end-1].endswith("\n")),
         "WORKER_LOOP_FORMAT_REQUIRES_REVIEW")
    need(all(not line.strip() or line.startswith(indent) for line in lines[start:end]),
         "WORKER_LOOP_INDENTATION_REQUIRES_REVIEW")
    scoped=(indent+f"from market_lab.{cache_module} import {cache_name}\n"
            +indent+f"with {cache_name}(a.source):\n"
            +"".join("    "+line if line.strip() else line for line in lines[start:end]))
    modified="".join(lines[:start])+scoped+"".join(lines[end:])
    candidate=ast.parse(modified)
    contexts=[n for n in ast.walk(candidate) if isinstance(n,ast.With)
              and any(isinstance(i.context_expr,ast.Call)
                      and isinstance(i.context_expr.func,ast.Name)
                      and i.context_expr.func.id==cache_name for i in n.items)]
    need(len(contexts)==1 and len(contexts[0].body)==1
         and ast.dump(contexts[0].body[0])==ast.dump(loop),"WORKER_LOOP_SEMANTICS_CHANGED")
    return modified.encode("utf-8")


def review(release,*,expected_manifest=MANIFEST_SHA,output=None):
    release=Path(release)
    need(release.is_dir() and not release.is_symlink(),"REGULAR_RELEASE_REQUIRED")
    release=release.resolve()
    raw=read_regular(release,"RELEASE-MANIFEST.json")
    need(sha(raw)==expected_manifest,"SEALED_RELEASE_IDENTITY_MISMATCH")
    manifest=json.loads(raw)
    need(manifest.get("production_execution_enabled") is False
         and manifest.get("execution_factory_configured") is False,"CLOSED_RELEASE_REQUIRED")
    files=manifest["files"]
    need(isinstance(files,dict),"SEALED_MANIFEST_FILE_MAP_INVALID")
    missing=[p for p in (VERIFIER,WORKER,SOURCE) if p not in files]
    need(not missing,"REQUIRED_SEALED_FILES_MISSING: "+", ".join(missing))
    for name,digest in files.items():
        need(sha(read_regular(release,name))==digest,"SEALED_RELEASE_INPUT_CHANGED: "+name)
    need(files[VERIFIER]==BASE_VERIFIER_SHA,"VERIFIER_VERSION_REQUIRES_REVIEW")
    need(files[SOURCE]==BASE_SOURCE_SHA,"GUARDED_SOURCE_VERSION_REQUIRES_REVIEW")
    new_verifier=(REPO/VERIFIER).read_bytes()
    ast.parse(new_verifier)
    new_worker=instrument_worker(read_regular(release,WORKER))
    report=dict(status="UNSEALED_REVIEW_DELTA_ONLY",base_manifest_sha256=expected_manifest,
                verified_manifest_files=len(files),guarded_source_sha256=files[SOURCE],
                changed_files={VERIFIER:dict(before=files[VERIFIER],after=sha(new_verifier)),
                               WORKER:dict(before=files[WORKER],after=sha(new_worker))},
                release_manifest_rewritten=False,activation_authorized=False,
                production_execution_enabled=False,services_signalled=False)
    if output is not None:
        output=Path(output).resolve()
        need(not output.is_relative_to(release) and not output.exists(),
             "NEW_REVIEW_DIRECTORY_OUTSIDE_SEALED_RELEASE_REQUIRED")
        if release.name==expected_manifest:
            need(not output.is_relative_to(release.parent),
                 "REVIEW_DIRECTORY_MUST_BE_OUTSIDE_SEALED_RELEASE_STORE")
        output.mkdir(mode=0o700,parents=False)
        for rel,data in ((VERIFIER,new_verifier),(WORKER,new_worker)):
            path=output/rel
            path.parent.mkdir(parents=True,exist_ok=True)
            path.write_bytes(data)
        (output/"REVIEW.json").write_text(json.dumps(report,indent=2)+"\n")
    return report


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--release",required=True,type=Path)
    p.add_argument("--output",type=Path,help="optional new review directory outside sealed release")
    a=p.parse_args()
    print(json.dumps(review(a.release,output=a.output),indent=2))


if __name__=="__main__":main()
