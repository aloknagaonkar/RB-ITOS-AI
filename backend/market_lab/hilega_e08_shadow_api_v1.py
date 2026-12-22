"""Read-only E08 workspace status and explicit recorded-spot replay API.
No broker transport. Integrate router explicitly; no service start here."""
import json
import os
import sqlite3
from pathlib import Path
from datetime import date
from fastapi import APIRouter,HTTPException
from .hilega_e08_spot_trailing_v1 import Config, configured_profile, profile_config, profile_details
from .hilega_e08_native_observation_v1 import build_native_replay
router=APIRouter(prefix="/e08",tags=["E08 observation only"])
def repo():
    return Path(os.getenv("HILEGA_RSI_REPO_ROOT",os.getcwd())).resolve()
def enabled():
    return (Path(__file__).resolve().parents[2]/"config/hilega-e08-observation.enabled").is_file() and (Path(__file__).resolve().parents[2]/"config/hilega-e08-observation.enabled").read_bytes()==b"E08_OBSERVATION_ONLY_V1\n"
@router.get("/status")
def status():
    path=repo()/"data/live-observation/hilega-e08-v1/model.sqlite3"
    base=dict(observation_only=True,execution_enabled=False,enabled=enabled(),reference_basis="FIRST_FRESH_SPOT_AFTER_NATIVE_SIGNAL")
    if not enabled():return dict(base,status="DISABLED",positions=[])
    if not path.is_file():return dict(base,status="WAITING_FOR_VERIFIED_OBSERVATIONS",positions=[])
    try:
        con=sqlite3.connect(path.as_uri()+"?mode=ro",uri=True,timeout=2)
        try: rows=[json.loads(r[0]) for r in con.execute("SELECT body FROM e08 ORDER BY position_id")]
        finally:con.close()
    except (sqlite3.Error,ValueError):raise HTTPException(409,"E08_STATE_UNAVAILABLE") from None
    for r in rows:
        r["modeled_exit_timestamp"]=r.get("closed_at");r["actual_exit_timestamp"]=None
    return dict(base,status="RECORDED_MODEL_STATE_NOT_EXECUTION_CERTIFIED",positions=rows)
@router.get("/replay")
def replay(session_date:str,mode:str="C",profile:str|None=None):
    try:
        day=date.fromisoformat(session_date)
        selected=profile if profile is not None else configured_profile(repo())
        cfg=profile_config(selected,enabled=mode=="C",mode=mode)
        if mode not in ("A","C"):raise ValueError("UNSUPPORTED_MODE")
        from .hilega_rsi_two_route_v1.data import load
        from .hilega_rsi_two_route_v1.calendar import required_sessions
        observations=[]
        if mode=="C":
            path=repo()/"data/research/hilega-e08-v1/verified-spot"/(day.isoformat()+".json")
            if not path.is_file():raise ValueError("VERIFIED_TIMESTAMPED_SPOT_INPUT_REQUIRED")
            body=json.loads(path.read_text())
            if body.get("session_date")!=str(day) or body.get("instrument")!="NSE_INDEX|Nifty 50" or body.get("basis")!="RECORDED_SPOT_EXCHANGE_TIMESTAMP" or not isinstance(body.get("observations"),list):
                raise ValueError("INVALID_SPOT_EVIDENCE_ENVELOPE")
            observations=body["observations"]
        return build_native_replay(str(day),load(repo(),day),[(str(d),load(repo(),d)) for d in required_sessions(day)],observations,cfg)
    except (ValueError,OSError,KeyError,TypeError) as exc:raise HTTPException(409,str(exc)) from None

@router.get("/native-shadow/status")
def native_shadow_status():
    """Read only the separate matched-entry ledger, never broker state."""
    from datetime import datetime, timezone
    from .hilega_e08_native_shadow_ledger_v1 import LEDGER, MODEL, enabled as native_enabled
    from .hilega_e08_spot_trailing_v1 import stamp
    root=repo()
    base=dict(model=MODEL, observation_only=True, execution_enabled=False,
              independent_entry_recomputation=False, enabled=native_enabled(root), positions=[])
    if not base["enabled"]:
        return dict(base,status="DISABLED")
    health_path=root/"data/live-observation/hilega-strike-observation-v1/collector-status.json"
    collector={}
    try:
        candidate=json.loads(health_path.read_text())
        if 0 <= (datetime.now(timezone.utc)-stamp(candidate["timestamp"])).total_seconds() <= 15:
            collector=candidate
    except (OSError,ValueError,TypeError,KeyError):
        pass
    attached=(collector.get("e08_native_shadow_attached") is True and
              collector.get("stream_connected") is True and collector.get("status")=="RUNNING")
    status="RUNNING_MATCHED_NATIVE_SHADOW" if attached else "NOT_CONFIRMED_RUNNING"
    path=root/LEDGER
    if not path.is_file():
        return dict(base,status="WAITING_FOR_SHADOW_LEDGER")
    try:
        con=sqlite3.connect(path.as_uri()+"?mode=ro",uri=True,timeout=2)
        try:
            rows=[json.loads(r[0]) for r in con.execute("SELECT body FROM positions ORDER BY id DESC LIMIT 100")]
        finally:
            con.close()
    except (sqlite3.Error,ValueError):
        raise HTTPException(409,"E08_NATIVE_SHADOW_STATE_UNAVAILABLE") from None
    return dict(base,status=status,positions=rows,collector_error=collector.get("e08_native_shadow_error"),
                active_profile=collector.get("e08_native_shadow_profile") if attached else None,
                active_boundary_policy=collector.get("e08_native_boundary_policy") if attached else None)

@router.get("/combined-live/status")
def combined_live_status():
    """Primary validation owner projection, never the shared execution journal."""
    from datetime import datetime, timezone, timedelta, time
    from zoneinfo import ZoneInfo
    import stat
    from .hilega_three_minute_v1.hilega_combined_policy_v1 import POLICY_ID, VERSION
    from .hilega_e08_native_exit_candidate_v1 import BOUNDARY_DEFER_V2
    primary_mode="HILEGA_LIVE_SHADOW_ROUTE_EXITS_PLUS_E08_20_20"
    root=repo()
    pointer=root/"config/hilega-e08-combined-live-view.json"
    base=dict(observation_only=True,execution_enabled=False,shared_native_owner_mutation=False,
              model="HILEGA_E08_COMBINED_LIVE_VIEW_V1",enabled=False,active_profile="20/20")
    if not pointer.exists():return dict(base,status="DISABLED")
    try:
        if pointer.is_symlink() or pointer.stat().st_size>4096:raise ValueError("POINTER_INVALID")
        cfg=json.loads(pointer.read_text())
        if cfg.get("model")!=base["model"] or cfg.get("profile")!="20/20":raise ValueError("POINTER_INVALID")
        mode=cfg.get("strategy_mode")
        if mode not in (None,primary_mode):raise ValueError("POINTER_MODE_INVALID")
        primary=mode==primary_mode
        day=date.fromisoformat(cfg["session"])
        report=Path(cfg["report_directory"])
        if (not report.is_absolute() or report.parent!=Path.home() or not report.name.startswith("e08-20-20-live-validation.")
                or any(p.is_symlink() for p in (report,*report.parents))):raise ValueError("REPORT_PATH_INVALID")
        meta=report.stat()
        if not stat.S_ISDIR(meta.st_mode) or meta.st_uid!=os.getuid() or stat.S_IMODE(meta.st_mode)&0o077:raise ValueError("REPORT_NOT_PRIVATE")
        path=report/"STATUS.json"
        if path.is_symlink() or not path.is_file() or path.stat().st_size>4*1024*1024:raise ValueError("STATUS_INVALID")
        s=json.loads(path.read_text())
        if (s.get("session")!=str(day) or s.get("observation_only") is not True or s.get("validation_only") is not True
                or s.get("broker_execution_enabled") is not False or s.get("native_owner_mutation") is not False):raise ValueError("STATUS_SAFETY_MISMATCH")
        if primary:
            if (s.get("strategy_mode")!=primary_mode or s.get("strategy_id")!=POLICY_ID
                    or s.get("strategy_version")!=VERSION or s.get("primary_profile")!="20/20"
                    or s.get("entry_policy_unchanged") is not True or s.get("legacy_exits_retained") is not True):
                raise ValueError("PRIMARY_STRATEGY_CONTRACT_MISMATCH")
            base.update(strategy_mode=primary_mode,strategy_id=POLICY_ID,strategy_version=VERSION,
                        entry_policy_unchanged=True,legacy_exits_retained=True)
        elif s.get("strategy_mode") is not None:
            raise ValueError("PRIMARY_POINTER_REQUIRED")
        state=s["status"]
        if state not in ("WAITING_FOR_SESSION","VALIDATING_ACTIVE_MODEL_EXITS","SESSION_REVIEW_COMPLETE"):
            return dict(base,status=state,session=str(day),failure=s.get("failure"))
        current=datetime.now(timezone.utc)
        stamp=datetime.fromisoformat(s["timestamp"])
        if stamp.tzinfo is None:raise ValueError("STATUS_CLOCK_INVALID")
        local_now=current.astimezone(ZoneInfo("Asia/Kolkata"))
        previous_closed=(primary and cfg.get("preopen_cutover")=="PREVIOUS_CLOSED_SESSION_V1"
            and state=="WAITING_FOR_SESSION" and local_now.date()==day-timedelta(days=1)
            and local_now.time()>=time(15,40))
        if state!="SESSION_REVIEW_COMPLETE" and (not 0<=(current-stamp).total_seconds()<=10 or
                (local_now.date()!=day and not previous_closed)):
            return dict(base,status="VALIDATOR_STALE_OR_WRONG_SESSION",session=str(day))
        models=s["models"]
        expected={"combined-20-20":(True,20)} if primary else {"legacy":(False,40),"combined-40-20":(True,40),"combined-20-20":(True,20)}
        if set(models)!=set(expected):raise ValueError("PROFILE_SET_INVALID")
        for name,(trailing,activation) in expected.items():
            m=models[name];cfg=m["e08_configuration"]
            if (m["execution_enabled"] is not False or m["broker_orders_sent"] is not False or m["trailing_enabled"] is not trailing
                or cfg["activation_points"]!=activation or cfg["trailing_distance_points"]!=20):raise ValueError("PROFILE_SAFETY_INVALID")
        if primary and (models["combined-20-20"].get("boundary_policy")!=BOUNDARY_DEFER_V2
                        or not isinstance(models["combined-20-20"].get("decision_candles"),list)):
            raise ValueError("PRIMARY_MODEL_EVIDENCE_INVALID")
        if previous_closed:
            m=models["combined-20-20"]
            if (m.get("owner")!="NONE" or m.get("active_trade") is not None
                    or m.get("trades")!=[] or m.get("unpriced_exits")!=[]
                    or m.get("decision_candles")!=[] or m.get("e08_exits")!=0
                    or type(m.get("ledger_sequence")) is not int or m["ledger_sequence"]!=0
                    or s.get("spot_ready") is not False or s.get("spot_records")!=0
                    or s.get("market_records")!=0):
                raise ValueError("OVERNIGHT_STRATEGY_NOT_EMPTY")
            base["overnight_preopen_ready"]=True
        return dict(base,enabled=state!="SESSION_REVIEW_COMPLETE",status=state,session=str(day),timestamp=s["timestamp"],
                    spot_ready=s.get("spot_ready"),market_records=s.get("market_records"),spot_records=s.get("spot_records"),
                    selected=models["combined-20-20"],comparators={} if primary else {k:models[k] for k in ("legacy","combined-40-20")},
                    first_live_exit_verified=models["combined-20-20"]["e08_exits"]>0,
                    full_session_verified=s.get("spot_tape_continuity_verified",False))
    except (OSError,ValueError,TypeError,KeyError):
        return dict(base,status="VALIDATOR_EVIDENCE_UNAVAILABLE")

@router.get("/combined-live/trade-audit")
def combined_live_trade_audit(trade_id:str):
    """Reconstruct trailing changes for the exact combined owner, not broker orders."""
    from .hilega_e08_trade_audit_v1 import combined_audit
    import re, stat
    from datetime import datetime, timezone
    try:
        if len(trade_id)>80 or not re.fullmatch(r"\d{4}-\d{2}-\d{2}-E08C-\d{3,6}",trade_id):
            raise ValueError("COMBINED_TRADE_ID_INVALID")
        pointer=repo()/"config/hilega-e08-combined-live-view.json"
        if pointer.is_symlink() or not pointer.is_file() or pointer.stat().st_size>4096:raise ValueError("VIEW_POINTER_INVALID")
        cfg=json.loads(pointer.read_text())
        archived=cfg.get("session")!=trade_id[:10]
        if archived:
            # Only a locally installed, date-bound private report binding may
            # serve an old audit; no caller-supplied database path is accepted.
            day=str(date.fromisoformat(trade_id[:10]))
            pointer=repo()/("config/hilega-e08-combined-live-view-"+day+".json")
            if pointer.is_symlink() or not pointer.is_file() or pointer.stat().st_size>4096:raise ValueError("ARCHIVED_VIEW_POINTER_INVALID")
            cfg=json.loads(pointer.read_text())
        if cfg["model"]!="HILEGA_E08_COMBINED_LIVE_VIEW_V1" or cfg["profile"]!="20/20" or str(date.fromisoformat(cfg["session"]))!=trade_id[:10]:
            raise ValueError("VIEW_SESSION_OR_PROFILE_INVALID")
        report=Path(cfg["report_directory"])
        if not report.is_absolute() or report.parent!=Path.home() or not report.name.startswith("e08-20-20-live-validation.") or any(p.is_symlink() for p in (report,*report.parents)):
            raise ValueError("REPORT_PATH_INVALID")
        info=report.stat()
        if not stat.S_ISDIR(info.st_mode) or info.st_uid!=os.getuid() or stat.S_IMODE(info.st_mode)&0o077:raise ValueError("REPORT_NOT_PRIVATE")
        # The filename and directory are fixed; no caller-supplied database path.
        result=combined_audit(report/"combined-20-20/e08-independent-review.sqlite3",cfg["session"],trade_id)
        view=combined_live_status() if not archived else {"status":"HISTORICAL_SESSION","enabled":False}
        result.update(live_status=view["status"],live_confirmed=view["enabled"],read_at=datetime.now(timezone.utc).isoformat())
        return result
    except (ValueError,OSError,KeyError,TypeError,sqlite3.Error) as exc:
        raise HTTPException(409,"COMBINED_TRADE_AUDIT_UNAVAILABLE") from None

@router.get("/native-shadow/trade-audit")
def native_shadow_trade_audit(position_id:str|None=None,entry_at:str|None=None,side:str|None=None):
    """Exact native identity or exact native entry boundary and CE/PE."""
    from .hilega_e08_trade_audit_v1 import matched_audit
    from .hilega_e08_native_shadow_ledger_v1 import LEDGER
    from datetime import datetime, timezone
    try:
        if position_id is not None and (not position_id or len(position_id)>128):raise ValueError("POSITION_ID_INVALID")
        if entry_at is not None and len(entry_at)>40:raise ValueError("BOUNDARY_INVALID")
        p=repo()/LEDGER
        if not p.exists():return dict(status="NO_MATCHED_POSITION",observation_only=True,execution_enabled=False,broker_orders_sent=False,timeline=[])
        result=matched_audit(p,position_id=position_id,entry_at=entry_at,side=side)
        # Current feed health is separate from historical evidence.
        health_path=repo()/"data/live-observation/hilega-strike-observation-v1/collector-status.json"
        live=False
        try:
            health=json.loads(health_path.read_text())
            live=health["observation_only"] is True and health["execution_enabled"] is False and health["stream_connected"] is True and health["e08_native_shadow_attached"] is True and 0<=(datetime.now(timezone.utc)-datetime.fromisoformat(health["timestamp"])).total_seconds()<=15
        except (OSError,ValueError,TypeError,KeyError):pass
        result.update(live_confirmed=live,read_at=datetime.now(timezone.utc).isoformat())
        return result
    except (ValueError,OSError,KeyError,TypeError,sqlite3.Error):
        raise HTTPException(409,"MATCHED_TRADE_AUDIT_UNAVAILABLE") from None


@router.get("/combined-history/session")
def combined_history_session(session_date:str,mode:str="CURRENT"):
    """Completed, evidence-bound historical replay only; never alter live owner."""
    from .hilega_e08_historical_primary_v1 import ReplayUnavailable,run
    try:
        if len(session_date)!=10 or date.fromisoformat(session_date).isoformat()!=session_date:
            raise ValueError("INVALID_SESSION_DATE")
        return run(repo(),session_date,mode)
    except ReplayUnavailable as exc:
        raise HTTPException(exc.http_status,str(exc)) from None
    except (OSError,ValueError,KeyError,TypeError,sqlite3.Error):
        raise HTTPException(409,"E08_REPLAY_EVIDENCE_UNAVAILABLE_OR_INVALID") from None
