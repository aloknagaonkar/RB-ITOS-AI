from __future__ import annotations

from collections import Counter
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException

from .hilega_milega_strategy_v1 import STRATEGY_ID, STRATEGY_VERSION
from .live_shadow_step_audit_v1 import ShadowStepAuditStoreV1
from .hilega_milega_audit_report_v1 import build_audit_index, build_detailed_audit_report
from .hilega_milega_trade_dashboard_v1 import project_shadow_dashboard

MODEL = "HILEGA_MILEGA_LIVE_SHADOW_UI_V1"
DATA_DIR = Path("data/live-observation/hilega-milega-v1")
STEP_AUDIT_PATH = DATA_DIR / "step-audit.jsonl"
router = APIRouter(prefix="/api/live-shadow/hilega-milega", tags=["live-shadow-hilega-milega"])


def _store() -> ShadowStepAuditStoreV1:
    return ShadowStepAuditStoreV1(STEP_AUDIT_PATH)


def _all_rows() -> list[dict[str, Any]]:
    from .hilega_ui_journal_cache_v1 import read_rows
    return read_rows(STEP_AUDIT_PATH)


def _row_session_date(row: dict[str, Any]) -> str | None:
    payload = row.get("payload") or {}
    for value in (
        row.get("checkpoint"), row.get("event_time"), row.get("bar_timestamp"), row.get("signal_bar"),
        payload.get("checkpoint"), payload.get("event_time"), payload.get("bar_timestamp"), payload.get("signal_bar"),
    ):
        text = str(value or "")
        if len(text) >= 10 and text[4:5] == "-" and text[7:8] == "-":
            return text[:10]
    return None


def _recent_session_rows(rows: list[dict[str, Any]], keep: int = 2) -> list[dict[str, Any]]:
    days = sorted({d for row in rows if (d := _row_session_date(row))}, reverse=True)
    allowed = set(days[:keep])
    return rows if not allowed else [row for row in rows if _row_session_date(row) in allowed]


def _rows() -> list[dict[str, Any]]:
    from .hilega_ui_journal_cache_v1 import entry
    return entry(STEP_AUDIT_PATH).read_recent(keep=2)


@router.get("/status")
def status():
    rows = _rows()
    transitions = [x for x in rows if x.get("stage") == "STRATEGY_TRANSITION"]
    decisions = [x for x in rows if x.get("stage") == "STRATEGY_DECISION_RESULT"]
    store = _store()
    chain_ok, chain_issue = store.verify_chain() if STEP_AUDIT_PATH.exists() else (True, None)
    counts = Counter(x.get("status") for x in transitions)
    latest = decisions[-1] if decisions else None
    option_shadow_rows = [x for x in rows if x.get("stage") in {
        "OPTION_SHADOW_LIFECYCLE_START",
        "OPTION_SHADOW_LIFECYCLE_RESTORE",
        "OPTION_SHADOW_LIFECYCLE_UPDATE",
        "OPTION_SHADOW_LIFECYCLE_EXIT",
        "OPTION_SHADOW_LIFECYCLE_ENTRY_RETRY",
        "OPTION_SHADOW_LIFECYCLE_EXIT_RETRY",
        "OPTION_SHADOW_PENDING_EXIT_RESTORE",
    }]
    latest_option_shadow = option_shadow_rows[-1] if option_shadow_rows else None
    return {
        "model": MODEL,
        "strategy_id": STRATEGY_ID,
        "strategy_version": STRATEGY_VERSION,
        "observation_only": True,
        "execution_enabled": False,
        "paper_order_enabled": False,
        "step_audit_present": STEP_AUDIT_PATH.exists(),
        "step_audit_chain_ok": chain_ok,
        "step_audit_chain_issue": chain_issue,
        "transition_counts": dict(counts),
        "latest_decision": latest,
        "latest_option_shadow": latest_option_shadow,
    }


@router.get("/decision-audit")
def decision_audit(limit: int = 200):
    if limit < 1 or limit > 2000:
        raise HTTPException(422, "limit must be between 1 and 2000")
    rows = [x for x in _rows() if x.get("stage") in {"STRATEGY_DECISION", "STRATEGY_DECISION_RESULT", "STRATEGY_TRANSITION", "SESSION_CUTOFF_SOURCE"}]
    rows = rows[-limit:]
    rows.reverse()
    chain_ok, chain_issue = _store().verify_chain() if STEP_AUDIT_PATH.exists() else (True, None)
    return {"chain_ok": chain_ok, "chain_issue": chain_issue, "rows": rows}


@router.get("/transitions")
def transitions(limit: int = 100):
    if limit < 1 or limit > 1000:
        raise HTTPException(422, "limit must be between 1 and 1000")
    rows = [x for x in _rows() if x.get("stage") == "STRATEGY_TRANSITION"][-limit:]
    rows.reverse()
    return rows


@router.get("/option-shadow")
def option_shadow(limit: int = 200):
    if limit < 1 or limit > 2000:
        raise HTTPException(422, "limit must be between 1 and 2000")
    stages = {
        "OPTION_CANDIDATE_SET",
        "OPTION_CANDIDATE_MARKET_SNAPSHOT",
        "OPTION_SHADOW_LIFECYCLE_START",
        "OPTION_SHADOW_LIFECYCLE_RESTORE",
        "OPTION_SHADOW_LIFECYCLE_UPDATE",
        "OPTION_SHADOW_LIFECYCLE_EXIT",
        "OPTION_SHADOW_LIFECYCLE_ENTRY_RETRY",
        "OPTION_SHADOW_LIFECYCLE_EXIT_RETRY",
        "OPTION_SHADOW_PENDING_EXIT_RESTORE",
    }
    rows = [x for x in _rows() if x.get("stage") in stages][-limit:]
    rows.reverse()
    chain_ok, chain_issue = _store().verify_chain() if STEP_AUDIT_PATH.exists() else (True, None)
    return {"chain_ok": chain_ok, "chain_issue": chain_issue, "rows": rows}


@router.get("/audit-index")
def audit_index(limit: int = 200):
    if limit < 1 or limit > 2000:
        raise HTTPException(422, "limit must be between 1 and 2000")
    rows = _rows()
    chain_ok, chain_issue = _store().verify_chain() if STEP_AUDIT_PATH.exists() else (True, None)
    reports = build_audit_index(rows, mode="LIVE_SHADOW", chain_ok=chain_ok, chain_issue=chain_issue)
    return reports[-limit:][::-1]


@router.get("/audit-detail")
def audit_detail(checkpoint: str):
    rows = _rows()
    if not any(x.get("checkpoint") == checkpoint for x in rows):
        raise HTTPException(404, "checkpoint not found")
    chain_ok, chain_issue = _store().verify_chain() if STEP_AUDIT_PATH.exists() else (True, None)
    return build_detailed_audit_report(
        rows, checkpoint=checkpoint, mode="LIVE_SHADOW",
        chain_ok=chain_ok, chain_issue=chain_issue,
    )


@router.get("/trade-dashboard")
def trade_dashboard():
    """Same read-only projector usable by historical replay and live shadow."""
    return project_shadow_dashboard(_rows())
