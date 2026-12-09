"""Sandbox-only reviewed exits for orders recorded by Manual Sandbox Buy."""
import hashlib
import json
import os
from datetime import time
from decimal import Decimal
from uuid import uuid4

import httpx

from .hilega_manual_buy_v1 import IST, ledger, now, require, submit_to_upstox
from .hilega_manual_trade_preview_v1 import _read_quotes, project_quote, timestamp
from .hilega_single_order_fills_v1 import verified_snapshot
from .hilega_trade_lifecycle_v1 import VerifiedFill, account_trade


def broker_details(client, token, order_id, order, local_id):
    response = client.get("https://api-sandbox.upstox.com/v2/order/details",
                          params={"order_id": order_id}, headers={"Authorization": "Bearer " + token})
    response.raise_for_status()
    body = response.json()
    require(body.get("status") == "success", "SANDBOX_DETAILS_UNAVAILABLE")
    return verified_snapshot(dict(event_id=local_id, trade_id=local_id,
        broker_order_id=order_id, contract={"instrument_key": order["instrument_token"]},
        quantity=order["quantity"], transaction_type=order["transaction_type"]), body["data"])


def table(db):
    db.execute("""CREATE TABLE IF NOT EXISTS manual_sandbox_exit(
        id TEXT PRIMARY KEY, entry_id TEXT NOT NULL, state TEXT NOT NULL,
        data TEXT NOT NULL, order_id TEXT)""")


def load_trade(trade_id):
    token = os.getenv("UPSTOX_SANDBOX_ACCESS_TOKEN")
    require(token, "MANUAL_SANDBOX_UNAVAILABLE")
    with ledger(sandbox=True) as db:
        table(db)
        entry = db.execute("""SELECT data,order_id FROM manual_buy
            WHERE id=? AND scope='SANDBOX' AND state='ACKNOWLEDGED_NOT_FILLED'""", (trade_id,)).fetchone()
        exits = db.execute("""SELECT id,state,data,order_id FROM manual_sandbox_exit
            WHERE entry_id=? AND state!='REVIEW' ORDER BY rowid""", (trade_id,)).fetchall()
    require(entry is not None and entry[1], "VERIFIED_SANDBOX_BUY_REQUIRED")
    ticket, entry_order_id = json.loads(entry[0]), entry[1]
    order = ticket["order"]
    instrument = order["instrument_token"]
    fills = []
    with httpx.Client(timeout=3, follow_redirects=False, trust_env=False) as client:
        entry_details = broker_details(client, token, entry_order_id, order, trade_id)
        def append(details, order_id, side):
            if details["filled_quantity"]:
                fills.append(VerifiedFill("SANDBOX", trade_id, order_id, "broker-aggregate", instrument,
                    side, details["filled_quantity"], Decimal(str(details["average_price"]))))
        append(entry_details, entry_order_id, "BUY")
        terminal = entry_details["broker_terminal"]
        for exit_id, state, raw, order_id in exits:
            require(state == "ACKNOWLEDGED_NOT_FILLED" and order_id, "SANDBOX_EXIT_RECONCILIATION_REQUIRED")
            details = broker_details(client, token, order_id, json.loads(raw)["order"], exit_id)
            append(details, order_id, "SELL")
            terminal = terminal and details["broker_terminal"]

    quote_token = os.getenv("UPSTOX_ACCESS_TOKEN")
    bid = None
    if quote_token:
        try:
            quote = _read_quotes(quote_token, (instrument,), int(now().timestamp()) // 2)
            bid = project_quote(quote.get(instrument, {}), now(), None)["bid"]
        except (httpx.HTTPError, ValueError, RuntimeError, KeyError, TypeError):
            pass
    scope = dict(mode="SANDBOX", trade_id=trade_id, instrument=instrument)
    result = account_trade(**scope, fills=fills, fresh_bid=Decimal(str(bid)) if bid else None)
    return result, ticket, bid, terminal, tuple(row[0] for row in exits)


def session():
    local = now().astimezone(IST)
    require(local.weekday() < 5 and time(9, 15) <= local.time() < time(15, 30),
            "OUTSIDE_SANDBOX_EXIT_WINDOW")
    return local.date().isoformat()


def exit_terms(trade_id):
    day = session()
    state, entry, bid, terminal, exit_ids = load_trade(trade_id)
    require(terminal and state["remaining"] > 0, "TERMINAL_ORDERS_AND_OPEN_QUANTITY_REQUIRED")
    require(entry["expiry"] >= day and bid and Decimal(str(bid)) % Decimal("0.05") == 0,
            "FRESH_SANDBOX_EXIT_BID_REQUIRED")
    return day, state, entry, bid, exit_ids


def review_exit(trade_id):
    day, state, entry, bid, exit_ids = exit_terms(trade_id)
    exit_id = uuid4().hex
    order = dict(entry["order"], transaction_type="SELL", quantity=state["remaining"], price=bid,
                 tag="HILEGA-" + hashlib.sha256(exit_id.encode()).hexdigest()[:32])
    ticket = dict(id=exit_id, entry_id=trade_id, instrument=state["instrument"], strike=entry["strike"],
                  side=entry["side"], expiry=entry["expiry"], session=day, reviewed_at=now().isoformat(),
                  prior_exits=list(exit_ids), order=order)
    with ledger(sandbox=True) as db:
        table(db)
        db.execute("INSERT INTO manual_sandbox_exit VALUES(?,?,'REVIEW',?,NULL)",
                   (exit_id, trade_id, json.dumps(ticket)))
    return ticket


def confirm_exit(exit_id):
    token = os.getenv("UPSTOX_SANDBOX_ACCESS_TOKEN")
    require(token, "MANUAL_SANDBOX_UNAVAILABLE")
    with ledger(sandbox=True) as db:
        table(db)
        row = db.execute("SELECT entry_id,state,data,order_id FROM manual_sandbox_exit WHERE id=?",
                         (exit_id,)).fetchone()
    require(row is not None, "SANDBOX_EXIT_REVIEW_NOT_FOUND")
    trade_id, state, raw, order_id = row
    if state != "REVIEW":
        return dict(status=state, order_id=order_id)
    ticket = json.loads(raw)
    day, trade, _, bid, exit_ids = exit_terms(trade_id)
    order = ticket["order"]
    require(day == ticket["session"] and order["quantity"] == trade["remaining"]
            and order["price"] == bid and list(exit_ids) == ticket["prior_exits"],
            "SANDBOX_EXIT_TERMS_CHANGED")
    with ledger(sandbox=True) as db:
        db.execute("BEGIN IMMEDIATE")
        state, order_id = db.execute("SELECT state,order_id FROM manual_sandbox_exit WHERE id=?",
                                     (exit_id,)).fetchone()
        if state != "REVIEW":
            return dict(status=state, order_id=order_id)
        current = db.execute("""SELECT id FROM manual_sandbox_exit
            WHERE entry_id=? AND state!='REVIEW' ORDER BY rowid""", (trade_id,)).fetchall()
        require(tuple(row[0] for row in current) == exit_ids, "SANDBOX_EXIT_TERMS_CHANGED")
        require(session() == day and 0 <= (now() - timestamp(ticket["reviewed_at"])).total_seconds() <= 45,
                "SANDBOX_EXIT_REVIEW_EXPIRED")
        db.execute("UPDATE manual_sandbox_exit SET state='SUBMITTING' WHERE id=?", (exit_id,))
        db.commit()
    ack = submit_to_upstox(token, order, sandbox=True)
    order_id = ack.get("order_id")
    state = "ACKNOWLEDGED_NOT_FILLED" if order_id else "UNKNOWN_REQUIRES_RECONCILIATION"
    with ledger(sandbox=True) as db:
        db.execute("UPDATE manual_sandbox_exit SET state=?,order_id=? WHERE id=?", (state, order_id, exit_id))
    return dict(status=state, order_id=order_id)


def trade_report():
    from .hilega_manual_buy_v1 import sandbox_order_report

    trades = []
    for order in sandbox_order_report()["orders"]:
        if order["verification"] != "VERIFIED" or not order["filled_quantity"]:
            continue
        try:
            state, entry, bid, terminal, _ = load_trade(order["id"])
        except (httpx.HTTPError, ValueError, RuntimeError, KeyError, TypeError, AttributeError):
            trades.append(dict(id=order["id"], strike=order["strike"], side=order["side"],
                               expiry=order["expiry"], status="RECONCILIATION_REQUIRED", can_exit=False))
            continue
        trades.append(dict(**state, id=order["id"], strike=entry["strike"], side=entry["side"],
                           expiry=entry["expiry"], bid=bid, can_exit=bool(terminal and state["remaining"] and bid)))
    return {"trades": trades}
