"""Read-only E08 workspace status and explicit recorded-spot replay API.
No broker transport. Integrate router explicitly; no service start here."""
import json
import os
import sqlite3
from pathlib import Path
from datetime import date
from fastapi import APIRouter,HTTPException
from .hilega_e08_spot_trailing_v1 import Config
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
def replay(session_date:str,mode:str="C"):
    try:
        day=date.fromisoformat(session_date)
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
        return build_native_replay(str(day),load(repo(),day),[(str(d),load(repo(),d)) for d in required_sessions(day)],observations,Config(mode=="C",mode))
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
    return dict(base,status=status,positions=rows,collector_error=collector.get("e08_native_shadow_error"))
