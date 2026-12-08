"""Conservative projections for the V1 single-order sandbox journal.

Submission acknowledgement and broker execution are separate facts. This module
does not submit orders or import the basket ledger.
"""
from __future__ import annotations

import math
from typing import Any

FINAL = {"complete", "cancelled", "canceled", "rejected"}
SNAPSHOT = "BROKER_ORDER_SNAPSHOT_V1"


def integer(value: Any, name: str) -> int:
    if isinstance(value, bool):
        raise ValueError(f"INVALID_{name}")
    number = float(value)
    if not math.isfinite(number) or number < 0 or not number.is_integer():
        raise ValueError(f"INVALID_{name}")
    return int(number)


def order_states(rows: list[dict]) -> dict[str, dict]:
    states: dict[str, dict] = {}
    for row in rows:
        if row.get("status") == "ACCEPTED" and row.get("terminal"):
            states.setdefault(row["event_id"], dict(
                row, broker_status="unknown", filled_quantity=0,
                average_price=None, broker_terminal=False, fill_verified=False,
            ))
        elif row.get("record_type") == SNAPSHOT:
            state = states.get(row.get("event_id"))
            if state is None or state["broker_order_id"] != row["broker_order_id"]:
                raise ValueError("ORPHAN_BROKER_SNAPSHOT")
            states[row["event_id"]] = {**state, **row}
    return states


def verified_snapshot(order: dict, data: dict) -> dict:
    if not isinstance(data, dict):
        raise ValueError("INVALID_ORDER_DETAILS")
    if str(data.get("order_id")) != str(order["broker_order_id"]):
        raise ValueError("BROKER_ORDER_ID_MISMATCH")
    quantity = integer(data.get("quantity"), "QUANTITY")
    filled = integer(data.get("filled_quantity"), "FILLED_QUANTITY")
    if quantity != order["quantity"] or filled > quantity:
        raise ValueError("BROKER_QUANTITY_MISMATCH")
    if filled < order.get("filled_quantity", 0):
        raise ValueError("BROKER_FILL_REGRESSION")
    if data.get("instrument_token") != order["contract"]["instrument_key"]:
        raise ValueError("BROKER_INSTRUMENT_MISMATCH")
    if data.get("transaction_type") != order["transaction_type"]:
        raise ValueError("BROKER_SIDE_MISMATCH")
    status = str(data.get("status") or "").strip().lower()
    if not status:
        raise ValueError("BROKER_STATUS_MISSING")
    if status == "complete" and filled != quantity:
        raise ValueError("COMPLETE_WITHOUT_FULL_FILL")
    price = float(data.get("average_price") or 0)
    if not math.isfinite(price) or price < 0 or (filled and price <= 0):
        raise ValueError("BROKER_FILL_PRICE_MISSING")
    return dict(
        record_type=SNAPSHOT, event_id=order["event_id"],
        trade_id=order["trade_id"], broker_order_id=order["broker_order_id"],
        broker_status=status, filled_quantity=filled,
        average_price=price if filled else None,
        # pending_quantity is intentionally ignored: sandbox can report zero
        # for an entirely unfilled open order.
        broker_terminal=status in FINAL, fill_verified=True, terminal=False,
        sandbox_only=True, live_execution_enabled=False,
    )


def trade_state(rows: list[dict], trade_id: str) -> dict:
    orders = [s for s in order_states(rows).values() if s["trade_id"] == trade_id]
    entries = [s for s in orders if s["event_type"] == "ENTRY"]
    exits = [s for s in orders if s["event_type"] == "EXIT"]
    if len(entries) > 1:
        raise ValueError("MULTIPLE_ENTRIES_REQUIRE_RECONCILIATION")
    bought = sum(s["filled_quantity"] for s in entries)
    sold = sum(s["filled_quantity"] for s in exits)
    if sold > bought:
        raise ValueError("SELL_FILLS_EXCEED_BUY_FILLS")
    pending = any(not s["broker_terminal"] for s in orders)
    quantity = bought - sold
    entry_price = entries[0]["average_price"] if bought else None
    exit_value = sum(s["filled_quantity"] * (s["average_price"] or 0) for s in exits)
    realized = exit_value - sold * entry_price if sold and entry_price else None
    status = ("FILL_STATUS_UNKNOWN" if not orders else
              "PENDING_FILL" if not bought and pending else
              "NO_POSITION" if not bought else
              "EXIT_PENDING" if quantity and any(not s["broker_terminal"] for s in exits) else
              "OPEN" if quantity else "CLOSED")
    return dict(trade_id=trade_id, orders=orders, entry=entries[0] if entries else None,
                filled_buy_quantity=bought, filled_sell_quantity=sold,
                remaining_quantity=quantity, pending_orders=pending, status=status,
                entry_fill_price=entry_price,
                exit_fill_price=exit_value / sold if sold else None,
                realized_pnl_rupees=realized)


def unresolved_requests(rows: list[dict]) -> list[dict]:
    done = {r.get("event_id") for r in rows if r.get("terminal")}
    return [r for r in rows if r.get("status") == "REQUESTED" and r.get("event_id") not in done]
