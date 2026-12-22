"""Exact installed CLOSED disk-sequence compatibility; review delta only."""
import argparse
import ast
import json
from pathlib import Path

from stage_closed_worker_review import (
    MANIFEST_SHA,REPO,SOURCE,WORKER,sha,need,read_regular,instrument_worker,
)

BRIDGE="backend/market_lab/hilega_production_simulator_bridge_v1.py"
HELPER="backend/market_lab/hilega_verified_disk_prefix_v1.py"
GUARD="backend/market_lab/hilega_exclusive_closed_route_v1.py"
BASE_BRIDGE_SHA="e33acdf365e25037101652b9877fd66f916d0d0325ef6c42037ecbfddd98283e"
SEALED_SOURCE_SHA="f8001b66bbbfc0992f1155ade3e0ede93c9b6bbd8c4b382a3274aa48e7c01201"
BASE_WORKER_SHA="cdafeeaab3c918e55737dcd016b4c8abfbc1625f2734a3ba249a77a9c74185fd"
LIMITS={"SOURCE_SNAPSHOT_MAX_BYTES":"2 * 1024 * 1024 * 1024",
        "SOURCE_RECORD_MAX_BYTES":"8 * 1024 * 1024",
        "SOURCE_RECORD_MAX_COUNT":"1_000_000"}


def function(tree,name):
    nodes=[x for x in tree.body if isinstance(x,ast.FunctionDef) and x.name==name]
    need(len(nodes)==1,"EXACT_FUNCTION_REQUIRED: "+name)
    return nodes[0]


def assignment(tree,name):
    nodes=[x for x in tree.body if isinstance(x,ast.Assign)
           and any(isinstance(t,ast.Name) and t.id==name for t in x.targets)]
    need(len(nodes)==1,"EXACT_ASSIGNMENT_REQUIRED: "+name)
    return nodes[0]


def verify_shape(tree):
    for name,expr in LIMITS.items():
        need(ast.dump(assignment(tree,name).value)==ast.dump(ast.parse(expr,mode="eval").body),
             "SEALED_RESOURCE_LIMIT_CHANGED: "+name)
    need(len([x for x in tree.body if isinstance(x,ast.ClassDef)
              and x.name=="_VerifiedSourceRecords"])==1,"DISK_SEQUENCE_CLASS_REQUIRED")
    for name in ("_read_verified_records","verified_records","verified_poll_scope"):
        function(tree,name)
    assignment(tree,"_POLL_SNAPSHOT")


def instrument_bridge(raw):
    text=raw.decode("utf-8");tree=ast.parse(text);verify_shape(tree)
    old=function(tree,"_read_verified_records")
    need(ast.get_docstring(old) is not None,"READER_DOCSTRING_REQUIRED")
    line=old.body[0].end_lineno
    indent=" "*(old.col_offset+4)
    hook=(
        indent+"from .hilega_verified_disk_prefix_v1 import cached_disk_snapshot\n"
        +indent+"cached = cached_disk_snapshot(path, _VerifiedSourceRecords, Blocked,\n"
        +indent+"    max_bytes=SOURCE_SNAPSHOT_MAX_BYTES, max_record_bytes=SOURCE_RECORD_MAX_BYTES,\n"
        +indent+"    max_count=SOURCE_RECORD_MAX_COUNT)\n"
        +indent+"if cached is not None:\n"
        +indent+"    return cached\n"
    )
    lines=text.splitlines(keepends=True)
    need(lines[line-1].endswith("\n"),"READER_FORMAT_REQUIRES_REVIEW")
    modified="".join(lines[:line])+hook+"".join(lines[line:])
    candidate=ast.parse(modified);verify_shape(candidate)
    new=function(candidate,"_read_verified_records")
    # Removing exactly the import/assignment/conditional must reproduce the
    # entire previous module AST, including the original verifier fallback,
    # disk class, poll-scope close and all strategy/source decisions.
    del new.body[1:4]
    need(ast.dump(candidate)==ast.dump(tree),"SEALED_BRIDGE_SEMANTICS_CHANGED")
    return modified.encode("utf-8")


def verified_release(release,*,expected_manifest=MANIFEST_SHA):
    release=Path(release)
    need(release.is_dir() and not release.is_symlink(),"REGULAR_RELEASE_REQUIRED")
    release=release.resolve()
    raw=read_regular(release,"RELEASE-MANIFEST.json")
    need(sha(raw)==expected_manifest,"SEALED_RELEASE_IDENTITY_MISMATCH")
    manifest=json.loads(raw)
    need(manifest.get("production_execution_enabled") is False and
         manifest.get("execution_factory_configured") is False,"CLOSED_RELEASE_REQUIRED")
    files=manifest["files"]
    need(isinstance(files,dict) and all(x in files for x in (BRIDGE,WORKER,SOURCE,GUARD)),
         "REQUIRED_SEALED_FILES_MISSING")
    need(HELPER not in files and not (release/HELPER).exists(),"HELPER_ALREADY_PRESENT")
    for name,digest in files.items():
        need(sha(read_regular(release,name))==digest,"SEALED_RELEASE_INPUT_CHANGED: "+name)
    for name,digest in ((BRIDGE,BASE_BRIDGE_SHA),(WORKER,BASE_WORKER_SHA),(SOURCE,SEALED_SOURCE_SHA)):
        need(files[name]==digest,"SEALED_MODULE_VERSION_REQUIRES_REVIEW: "+name)
    guard=ast.parse(read_regular(release,GUARD))
    need(ast.literal_eval(assignment(guard,"STAGED_SOURCE_SHA256").value)==SEALED_SOURCE_SHA,
         "GUARDED_SOURCE_BINDING_MISMATCH")
    return release,files


def review(release,*,expected_manifest=MANIFEST_SHA,output=None):
    release,files=verified_release(release,expected_manifest=expected_manifest)
    changes={BRIDGE:instrument_bridge(read_regular(release,BRIDGE)),
             WORKER:instrument_worker(read_regular(release,WORKER),
                    cache_module="hilega_verified_disk_prefix_v1",cache_name="verified_disk_prefix_cache"),
             HELPER:(REPO/HELPER).read_bytes()}
    ast.parse(changes[HELPER])
    # Existing release may bind the old bridge/launcher bytes elsewhere.
    # Report such references by filename only for the eventual seal review.
    refs={}
    for changed in (BRIDGE,WORKER):
        marker=files[changed].encode("ascii")
        refs[changed]=[name for name in files if name!=changed
                       and marker in read_regular(release,name)]
    report=dict(status="UNSEALED_DISK_REVIEW_DELTA_ONLY",
                base_manifest_sha256=expected_manifest,verified_manifest_files=len(files),
                guarded_source_sha256=files[SOURCE],guard_sha256=files[GUARD],
                changed_files={p:dict(before=files.get(p),after=sha(data)) for p,data in changes.items()},
                snapshot_contract="EXISTING_DISK_SEQUENCE_AND_POLL_SCOPE",
                additional_old_hash_references=refs,
                limits=dict(snapshot_bytes=2*1024**3,record_bytes=8*1024**2,record_count=1_000_000),
                release_manifest_rewritten=False,activation_authorized=False,
                production_execution_enabled=False,services_signalled=False)
    if output is not None:
        output=Path(output).resolve()
        need(not output.exists() and not output.is_relative_to(release),
             "NEW_REVIEW_DIRECTORY_OUTSIDE_SEALED_RELEASE_REQUIRED")
        if release.name==expected_manifest:
            need(not output.is_relative_to(release.parent),"REVIEW_DIRECTORY_MUST_BE_OUTSIDE_SEALED_RELEASE_STORE")
        output.mkdir(mode=0o700,parents=False)
        for rel,data in changes.items():
            p=output/rel;p.parent.mkdir(parents=True,exist_ok=True);p.write_bytes(data)
        (output/"REVIEW.json").write_text(json.dumps(report,indent=2)+"\n")
    return report


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--release",type=Path,required=True)
    p.add_argument("--output",type=Path)
    a=p.parse_args()
    print(json.dumps(review(a.release,output=a.output),indent=2))


if __name__=="__main__":main()
