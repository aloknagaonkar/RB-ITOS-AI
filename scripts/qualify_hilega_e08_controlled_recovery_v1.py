#!/usr/bin/env python3
"""Read-only qualification of E08 restart/rollover. Never starts or arms services.

A missed pre-open session cannot be relabeled full live evidence. This tool
does not authorize late attachment; it verifies pins and warmup for the
existing lifecycle, and reports precisely why an unsafe launch is blocked.
"""
import argparse
import json
import os
import stat
import sys
from datetime import datetime
from pathlib import Path

def assessment(life, at, trading, pointer, units, lifecycle, native, health, collector):
    day=at.date().isoformat()
    safe=(health.get("status")=="ok" and health.get("execution")=="not_enabled"
          and collector.get("observation_only") is True and collector.get("execution_enabled") is False
          and lifecycle.get("broker_execution_enabled") is False
          and lifecycle.get("observation_only") is True
          and native.get("execution_enabled") is False)
    if not safe:
        return "EXECUTION_SAFETY_NOT_PROVEN"
    if pointer.get("session","")>day:
        return "FUTURE_POINTER_REVIEW"
    if not trading:
        return "NON_TRADING_DAY"
    if pointer.get("session")==day and units:
        if sum(u.startswith(life.CAP_PREFIX) for u in units)==1 and sum(u.startswith(life.VAL_PREFIX) for u in units)==1:
            return "MONITOR_EXISTING_ONLY"
        return "DUPLICATE_OR_INCOMPLETE_E08_UNITS"
    if units:
        return "UNMANAGED_OR_INTERRUPTED_E08_UNITS"
    if at.time()>=life.CLOSE:
        return "SESSION_CLOSED_NEXT_PREOPEN_ONLY"
    if not life.within_start_window(at):
        if at.time()<life.START:return "WAIT_FOR_PREOPEN"
        return "MISSED_PREOPEN_LATE_LIVE_ACTIVATION_BLOCKED"
    if pointer.get("session")==day:
        return "CURRENT_DAY_LEDGER_REVIEW"
    return "PREOPEN_LIFECYCLE_MAY_PROCEED"

def check_pins(life, repo, home, pointer):
    life.need(pointer.get("model")=="HILEGA_E08_COMBINED_LIVE_VIEW_V1"
              and pointer.get("profile")=="20/20" and pointer.get("strategy_mode")==life.MODE,
              "POINTER_CONTRACT_INVALID")
    report=Path(pointer["report_directory"])
    life.need(report.parent==home and report.name.startswith("e08-20-20-live-validation."),"REPORT_PATH_INVALID")
    life.need(not any(p.is_symlink() for p in (report,*report.parents)),"REPORT_PATH_SYMLINK")
    st=report.stat()
    life.need(stat.S_ISDIR(st.st_mode) and st.st_uid==os.getuid() and not st.st_mode&0o077,"REPORT_NOT_PRIVATE")
    pins=life.read(report/"PLAN.json")["stage_hashes"]
    required={"primary_stage_loader.py","run_primary_live_shadow.py","live_profile_validation.py",
              "e08_independent_feed_tap.py","hilega_e08_independent_combined_v1.py","hilega_combined_policy_v1.py"}
    life.need(required<=set(pins),"ARCHIVE_PINS_MISSING")
    for name,digest in pins.items():
        life.need(Path(name).name==name and life.sha(life.regular(report/name))==digest,"ARCHIVE_PIN_MISMATCH:"+name)
    life.need(pins["live_profile_validation.py"] in (life.CONTINUITY_V1_SHA,life.CONTINUITY_V2_SHA),"ARCHIVED_VALIDATOR_UNREVIEWED")
    life.need(pins["hilega_combined_policy_v1.py"] in (life.V14_POLICY_SHA,life.V15_POLICY_SHA),"ARCHIVED_POLICY_UNREVIEWED")
    for path,expected in ((life.CONTINUITY_V2_PATH,life.CONTINUITY_V2_SHA),
                          (life.V15_POLICY_PATH,life.V15_POLICY_SHA),
                          (life.V15_ENGINE_INIT,life.V15_ENGINE_INIT_SHA)):
        life.need(life.sha(life.regular(repo/path))==expected,"LIVE_PIN_MISMATCH:"+path)
    return len(pins)

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--repo",type=Path,required=True)
    args=p.parse_args();repo=args.repo.resolve();home=Path.home()
    os.chdir(repo);sys.path[:0]=[str(repo/"scripts"),str(repo/"backend")]
    import hilega_e08_lifecycle_v1 as life
    system=life.System(repo);at=datetime.now(life.IST)
    manager=life.Lifecycle(repo,home,system,now=lambda:at)
    pointer=life.read(manager.pointer)
    lifecycle=life.read(manager.root/"STATUS.json")
    health=system.api("/api/health")
    native=system.api("/api/live-shadow/hilega-directional/status?fast=true")
    collector=life.read(repo/"data/live-observation/hilega-strike-observation-v1/collector-status.json")
    units=system.current_units()
    result=assessment(life,at,manager.trading_day(at.date()),pointer,units,lifecycle,native,health,collector)
    print("RECOVERY_GATE",result)
    print("ARCHIVE_PINS_PASS",check_pins(life,repo,home,pointer))
    if manager.trading_day(at.date()):
        seed,coverage=manager.seed(at.date())
        print("WARMUP_PASS",len(seed),coverage["expected_last_session"])
    print("NATIVE",json.dumps({k:native.get(k) for k in ("strategy_version","current_session_date","current_session_ready","execution_enabled")}))
    print("E08_UNITS",sorted(units),"POINTER_SESSION",pointer["session"])
    print("NO_SERVICE_OR_POINTER_CHANGES")
    if result in ("EXECUTION_SAFETY_NOT_PROVEN","FUTURE_POINTER_REVIEW","DUPLICATE_OR_INCOMPLETE_E08_UNITS","UNMANAGED_OR_INTERRUPTED_E08_UNITS","CURRENT_DAY_LEDGER_REVIEW"):
        raise SystemExit(2)
    print("E08_READ_ONLY_RECOVERY_QUALIFICATION_PASS")
if __name__=="__main__":main()
