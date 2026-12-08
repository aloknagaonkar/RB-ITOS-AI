"""Read-only Hilega Upstox Sandbox dashboard projection."""
from __future__ import annotations
from .hilega_active_strategy_v1 import effective_strategy

import json
import os
from datetime import datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from fastapi import APIRouter

from .hilega_upstox_sandbox_execution_v1 import SandboxConfig, UpstoxTransport, JsonlJournal
from .hilega_single_order_fills_v1 import trade_state
from .hilega_upstox_sandbox_live_worker_v1 import (
    DEFAULT_CONTROL,
    DEFAULT_DISPATCH,
    DEFAULT_PID,
    DispatchStore,
    JsonControl,
)

router = APIRouter(
    prefix="/api/live-shadow/hilega-upstox-sandbox", tags=["hilega-upstox-sandbox"]
)
IST = ZoneInfo("Asia/Kolkata")


def _pid_running(path: Path = DEFAULT_PID) -> bool:
    try:
        pid = int(path.read_text().strip())
        os.kill(pid, 0)
        return True
    except (OSError, ValueError):
        return False


def _terminal_rows(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    rows = [json.loads(line) for line in path.read_text().splitlines() if line.strip()]
    return [row for row in rows if row.get("terminal") is True]


def _price_index(config: SandboxConfig) -> dict[str, float]:
    result: dict[str, float] = {}
    for row in _terminal_rows(config.journal_path):
        value = row.get("observed_option_price")
        if row.get("event_id") and value is not None:
            result[str(row["event_id"])] = float(value)
    return result


def _current_quote(config: SandboxConfig, instrument_key: str | None) -> tuple[float | None, str | None]:
    if not instrument_key or not config.analytics_token:
        return None, None
    try:
        transport = UpstoxTransport(config.analytics_token, config.sandbox_token)
        try:
            value = transport.instrument_ltp(instrument_key)
        finally:
            transport.analytics.close()
            transport.sandbox.close()
        return value, datetime.now(IST).isoformat()
    except Exception:
        return None, None


def build_dashboard(
    control_path: Path = DEFAULT_CONTROL,
    dispatch_path: Path = DEFAULT_DISPATCH,
    env_path: Path = Path(".env"),
    pid_path: Path = DEFAULT_PID,
) -> dict[str, Any]:
    from .hilega_upstox_sandbox_basket_v2 import CONTROL as BASKET_CONTROL, build_dashboard as basket_dashboard
    if control_path == DEFAULT_CONTROL and dispatch_path == DEFAULT_DISPATCH and BASKET_CONTROL.exists():
        return basket_dashboard(env_path)
    control = JsonControl(control_path).read()
    store = DispatchStore(dispatch_path)
    day = str(control.get("session_date") or datetime.now(IST).date().isoformat())
    rows = store.accepted_orders(day)
    history = JsonlJournal(SandboxConfig.from_env(env_path).journal_path).rows()
    by_trade: dict[str, dict[str, Any]] = {}
    blocked = [
        row for row in store.rows()
        if row.get("session_date") == day and row.get("status") not in {"ACCEPTED"}
    ]
    for row in rows:
        trade = by_trade.setdefault(str(row["trade_id"]), {"entry": None, "exit": None})
        trade[str(row["event_type"]).lower()] = row

    config = SandboxConfig.from_env(env_path)
    trades = []
    for trade_id, pair in by_trade.items():
        entry, exit_row = pair["entry"], pair["exit"]
        if not entry:
            continue
        state = trade_state(history, trade_id)
        entry_price = state["entry_fill_price"]
        exit_price = state["exit_fill_price"]
        current_price, quote_at = (None, None)
        quantity = state["remaining_quantity"]
        if quantity:
            current_price, quote_at = _current_quote(config, entry.get("instrument_key"))
        points = current_price - entry_price if current_price is not None and entry_price is not None else None
        unrealized = points * quantity if points is not None else None
        realized = state["realized_pnl_rupees"]
        pnl = ((realized or 0) + (unrealized or 0)) if (realized is not None or unrealized is not None) else None
        trades.append({
            "trade_id": trade_id,
            "strategy_id": entry.get("strategy_id") or control.get("strategy_id"),
            "status": state["status"],
            "filled_buy_quantity": state["filled_buy_quantity"],
            "filled_sell_quantity": state["filled_sell_quantity"],
            "remaining_quantity": quantity,
            "realized_pnl_rupees": realized,
            "unrealized_pnl_rupees": unrealized,
            "position_basis": "CONFIRMED_BROKER_FILLS",
            "broker_orders": [{k: o.get(k) for k in (
                "broker_order_id", "broker_status", "filled_quantity", "average_price", "checked_at"
            )} for o in state["orders"]],
            "direction": entry.get("direction"),
            "option_type": entry.get("option_type"),
            "instrument_key": entry.get("instrument_key"),
            "strike": entry.get("strike"),
            "expiry": entry.get("expiry"),
            "quantity": quantity,
            "entry_signal_time": entry.get("event_timestamp"),
            "exit_signal_time": (exit_row or {}).get("event_timestamp"),
            "entry_time": entry.get("timestamp"),
            "exit_time": (exit_row or {}).get("timestamp"),
            "entry_order_id": entry.get("broker_order_id"),
            "exit_order_id": (exit_row or {}).get("broker_order_id"),
            "entry_reference_price": entry_price,
            "exit_reference_price": exit_price,
            "current_option_ltp": current_price,
            "quote_timestamp": quote_at,
            "estimated_points": points,
            "estimated_pnl_rupees": pnl,
            "estimate_only": bool(quantity),
        })

    closed = [x for x in trades if x["status"] == "CLOSED" and x["estimated_pnl_rupees"] is not None]
    opened = [x for x in trades if x["remaining_quantity"] > 0]
    closed_pnl = sum(x["estimated_pnl_rupees"] for x in closed)
    open_pnl = sum(x["estimated_pnl_rupees"] for x in opened if x["estimated_pnl_rupees"] is not None)
    gross_profit = sum(max(0.0, x["estimated_pnl_rupees"]) for x in closed)
    gross_loss = abs(sum(min(0.0, x["estimated_pnl_rupees"]) for x in closed))
    wins = sum(x["estimated_pnl_rupees"] > 0 for x in closed)
    losses = sum(x["estimated_pnl_rupees"] < 0 for x in closed)
    active_strategy = effective_strategy(os.getenv("LIVE_SHADOW_STRATEGY", "HILEGA_DIRECTIONAL_SHADOW_V1"))
    armed_strategy = str(control.get("strategy_id") or active_strategy)
    return {
        "model": "HILEGA_UPSTOX_SANDBOX_DASHBOARD_V1",
        "strategy": {
            "active_strategy_id": active_strategy,
            "armed_strategy_id": armed_strategy,
            "strategy_match": active_strategy == armed_strategy,
            "mode": "LIVE_SHADOW_UPSTOX_SANDBOX",
        },
        "worker": {
            **control,
            "running": _pid_running(pid_path),
            "accepted_orders": len(rows),
            "orders_remaining": max(0, int(control.get("max_orders") or 0) - len(rows)),
        },
        "pnl": {
            "closed_estimated_rupees": closed_pnl,
            "open_estimated_rupees": open_pnl,
            "total_estimated_rupees": closed_pnl + open_pnl,
            "gross_profit_rupees": gross_profit,
            "gross_loss_rupees": gross_loss,
            "gain_loss_ratio": gross_profit / gross_loss if gross_loss else None,
            "wins": wins,
            "losses": losses,
            "win_rate_pct": wins * 100 / (wins + losses) if wins + losses else None,
        },
        "active_trade": opened[0] if opened else None,
        "pending_trades": [x for x in trades if x["status"] == "PENDING_FILL"],
        "no_position_trades": [x for x in trades if x["status"] == "NO_POSITION"],
        "completed_trades": sorted([x for x in trades if x["status"] == "CLOSED"], key=lambda x: str(x["exit_time"]), reverse=True),
        "blocked_events": blocked[-50:][::-1],
        "last_refresh": datetime.now(IST).isoformat(),
        "safety": {"sandbox_only": True, "live_execution_enabled": False},
        "warning": "Positions and entry/exit prices use verified broker fills. Open P&L uses returned LTP estimates; quote freshness is not established. Reconcile the V1 journal to refresh order states. Missing fills remain unknown, not positions.",
    }


@router.get("/dashboard")
def dashboard():
    return build_dashboard()
