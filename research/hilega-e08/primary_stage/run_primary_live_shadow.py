"""Pre-open worker for the single Hilega observation lifecycle.

The deployment transaction must start and verify the capture receiver,
provide a pinned warmup and publish the API pointer only after this worker
has proved readiness. This entrypoint cannot install files or start units.
"""
import argparse
import hashlib
import json
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path
import sys
from zoneinfo import ZoneInfo


def need(condition, message):
    if not condition:
        raise RuntimeError(message)


def preopen_start_allowed(now, session, prior_closed=False):
    day=date.fromisoformat(session)
    return (now.date()==day and now.time()<time(9,14,30)) or (
        prior_closed is True and now.date()==day-timedelta(days=1)
        and now.time()>=time(15,40))


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--plan",type=Path,required=True)
    args=parser.parse_args()
    plan=json.loads(args.plan.read_text())
    report=args.plan.parent.resolve()
    repo=Path(plan["repo"]).resolve()
    capture=Path(plan["capture"]).resolve()
    session=plan["session"]
    now=datetime.now(ZoneInfo("Asia/Kolkata"))
    need(preopen_start_allowed(now,session,plan.get("allow_previous_after_close",False)),"PREOPEN_SESSION_REQUIRED")
    need(plan["strategy_mode"]=="HILEGA_LIVE_SHADOW_ROUTE_EXITS_PLUS_E08_20_20"
         and plan["boundary_policy"]=="DEFER_AND_RECHECK_FRESH_SPOT_V2","PRIMARY_PLAN_INVALID")
    need(not (report/"STATUS.json").exists() and not (report/"combined-20-20").exists(),"NEW_SHADOW_LEDGER_REQUIRED")
    need({"primary_stage_loader.py","hilega_e08_independent_combined_v1.py","hilega_combined_policy_v1.py",
          "live_profile_validation.py","e08_independent_feed_tap.py"} <= set(plan["stage_hashes"]),
         "REQUIRED_STAGED_WORKER_FILES_NOT_PINNED")
    for name,digest in plan["stage_hashes"].items():
        need(Path(name).name==name and not (report/name).is_symlink()
             and hashlib.sha256((report/name).read_bytes()).hexdigest()==digest,"STAGED_WORKER_FILE_CHANGED")
    seed_raw=(report/"warmup.json").read_bytes()
    need(hashlib.sha256(seed_raw).hexdigest()==plan["seed_hash"],"WARMUP_CHANGED")
    seed=json.loads(seed_raw)
    need(len(seed)==2500,"WARMUP_COVERAGE_REQUIRED")
    health=json.loads((capture/"capture-status.json").read_text())
    need(health["session"]==session and health["capture_only"] is True and health["execution_enabled"] is False
         and health["status"]=="WAITING_FOR_SESSION" and health["records"]==0 and health["invalid_frames"]==0
         and health["sender"]["connected"] is True
         and 0<=(datetime.now(timezone.utc)-datetime.fromisoformat(health["sender"]["received_at"])).total_seconds()<=8,
         "FRESH_PREOPEN_CAPTURE_REQUIRED")
    need((repo/"config/hilega-e08-independent-feed.enabled").read_bytes()==
         ("E08_INDEPENDENT_SPOT_CAPTURE_ONLY_V1\n"+session+"\n").encode(),"CAPTURE_MARKER_MISMATCH")
    sys.path[:0]=[str(report),str(repo/"backend"),str(repo)]
    # Qualifier and live worker must use the identical pinned dependency graph.
    from primary_stage_loader import load_primary_modules
    need(Path(sys.modules["primary_stage_loader"].__file__).resolve()==report/"primary_stage_loader.py",
         "STAGED_LOADER_ORIGIN_MISMATCH")
    load_primary_modules(report,plan["stage_hashes"])
    from live_profile_validation import live
    from market_lab.hilega_e08_native_exit_candidate_v1 import BOUNDARY_DEFER_V2
    live(repo,report,session,capture,seed,boundary_policy=BOUNDARY_DEFER_V2,primary=True)


if __name__=="__main__":
    main()
