"""Explicitly confirmed Upstox BUY pilot."""
import json
import os
import sqlite3
import stat
from contextlib import contextmanager
from datetime import date, datetime, time, timezone
from decimal import Decimal
from pathlib import Path
from uuid import uuid4

import httpx

from .domain import IST
from .hilega_execution_port_v1.mapping import draft, place_ack
from .hilega_manual_trade_preview_v1 import timestamp
from .hilega_nifty_option_price_grid_v1 import PROFILE, normalized_tick, number
from .hilega_production_account_adapter_v1 import capture, matches, read_pin
from .hilega_production_broker_observation_v1 import Client, sanitize
from .upstox_live_shadow_sources_v1 import UpstoxLiveShadowSourcesV1

URL = "https://api-hft.upstox.com/v3/order/place"
SANDBOX_URL = "https://api-sandbox.upstox.com/v3/order/place"


class ManualBuyBlocked(ValueError):
    pass


def require(condition, reason):
    if not condition:
        raise ManualBuyBlocked(reason)


def now():
    return datetime.now(timezone.utc)


def local_settings():
    root = Path.home() / "hilega-private"
    path = root / "manual-buy-settings.json"
    try:
        parent = root.lstat()
        require(stat.S_ISDIR(parent.st_mode) and parent.st_uid == os.getuid()
                and not parent.st_mode & 0o077, "MANUAL_CONFIG_DIRECTORY_NOT_PRIVATE")
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except FileNotFoundError:
        return None
    with os.fdopen(fd) as stream:
        info = os.fstat(stream.fileno())
        require(stat.S_ISREG(info.st_mode) and info.st_uid == os.getuid()
                and not info.st_mode & 0o077 and info.st_size <= 4096,
                "MANUAL_CONFIG_NOT_PRIVATE")
        value = json.load(stream)
    require(isinstance(value, dict) and set(value) == {"enabled", "max_debit_rupees", "fee_buffer_rupees"}
            and type(value["enabled"]) is bool, "MANUAL_CONFIG_INVALID")
    return value


def trading_settings():
    config = local_settings()
    if config is not None:
        require(config["enabled"], "MANUAL_BUY_DISABLED")
        return (os.getenv("HILEGA_MANUAL_BUY_ACCESS_TOKEN") or os.getenv("UPSTOX_ACCESS_TOKEN"),
                config["max_debit_rupees"], config["fee_buffer_rupees"])
    require(os.getenv("HILEGA_MANUAL_BUY_ENABLED") == "1", "MANUAL_BUY_DISABLED")
    return (os.getenv("HILEGA_MANUAL_BUY_ACCESS_TOKEN"),
            os.getenv("HILEGA_MANUAL_BUY_MAX_DEBIT_RUPEES"),
            os.getenv("HILEGA_MANUAL_BUY_FEE_BUFFER_RUPEES"))


def settings():
    token, cap, buffer = trading_settings()
    require(token, "MANUAL_BUY_TOKEN_MISSING")
    max_debit = number(cap)
    fee = number(buffer)
    require(fee < max_debit, "MANUAL_FEE_BUFFER_EXCEEDS_CAP")
    pin = read_pin(Path.home() / "hilega-private/upstox-account-pin.json")
    return token, pin, max_debit, fee


def enabled():
    try:
        settings()
    except (ValueError, OSError):
        return False
    return True


def sandbox_enabled():
    return bool(os.getenv("UPSTOX_SANDBOX_ACCESS_TOKEN") and os.getenv("UPSTOX_ACCESS_TOKEN"))


@contextmanager
def ledger(*, sandbox=False):
    root = Path.home() / "hilega-private"
    path = root / ("manual-buy-sandbox-v1.sqlite" if sandbox else "manual-buy-v1.sqlite")
    fd = os.open(path, os.O_CREAT | os.O_NOFOLLOW | os.O_WRONLY, 0o600)
    os.close(fd)
    require(path.is_file() and path.stat().st_uid == os.getuid()
            and path.stat().st_mode & 0o077 == 0, "MANUAL_LEDGER_NOT_PRIVATE")
    db = sqlite3.connect(path, timeout=5, isolation_level=None)
    try:
        db.execute("""CREATE TABLE IF NOT EXISTS manual_buy(
            id TEXT PRIMARY KEY, scope TEXT NOT NULL, session TEXT NOT NULL,
            state TEXT NOT NULL, data TEXT NOT NULL, order_id TEXT)""")
        yield db
    finally:
        db.close()


def market_window(*, sandbox=False):
    local = now().astimezone(IST)
    cutoff = time(14, 55) if sandbox else time(15, 30)
    require(local.weekday() < 5 and time(9, 15) <= local.time() < cutoff,
            "OUTSIDE_MANUAL_ENTRY_WINDOW")
    return local.date().isoformat()


def eligible(quote, signal_at, offset, *, sandbox=False):
    instant = now()
    signal = timestamp(quote.get("signal_at"))
    action = quote.get("sandbox_action", quote.get("action")) if sandbox else quote.get("action")
    require(quote.get("signal_at") == signal_at and signal is not None
            and signal.astimezone(IST).date() == instant.astimezone(IST).date()
            and signal <= instant
            and quote.get("side") in {"CE", "PE"}
            and action == "BUY " + quote["side"], "FRESH_BUY_SIGNAL_REQUIRED")
    row = next((row for row in quote.get("rows", []) if row.get("offset") == offset), {})
    stamp = timestamp(row.get("quote_at"))
    require(row.get("instrument_key") and row.get("ask") and stamp
            and 0 <= (instant - stamp).total_seconds() <= 10, "FRESH_LIMIT_QUOTE_REQUIRED")
    return row


def account_cash_cap(token, pin):
    read = Client(token)
    snapshot = capture(read, pin)
    require(snapshot.get("status") == "READ_ONLY_CAPTURED"
            and not snapshot.get("diagnostics", {}).get("issues")
            and all(o["status"] in {"FILLED", "CANCELLED", "REJECTED"} for o in snapshot["orders"])
            and all(p["quantity"] == 0 for p in snapshot["positions"]), "ACCOUNT_NOT_VERIFIED_FLAT")
    funds = sanitize(read.get("funds"), "funds")
    require(funds["status"] == "PASS", "CURRENT_CASH_UNAVAILABLE")
    matches(read.get("profile"), pin)
    return Decimal(funds["half_cash_preview"])


def require_account_ready(token, pin, debit, cap):
    require(debit <= cap and debit <= account_cash_cap(token, pin), "CURRENT_CASH_CAP_EXCEEDED")


def require_no_prior_live_buy(db, scope, session):
    prior = db.execute("""SELECT 1 FROM manual_buy WHERE scope=? AND
            (state IN ('SUBMITTING', 'UNKNOWN_REQUIRES_RECONCILIATION') OR
             (session=? AND state='ACKNOWLEDGED_NOT_FILLED')) LIMIT 1""",
                       (scope, session)).fetchone()
    require(prior is None, "MANUAL_BUY_ALREADY_ATTEMPTED_OR_RECONCILIATION_REQUIRED")


def load_contracts(token, expiry):
    with httpx.Client(timeout=4, trust_env=False) as client:
        source = UpstoxLiveShadowSourcesV1(token, client=client)
        return source.option_contracts("NSE_INDEX|Nifty 50", expiry)


def prepare_ticket(preview, signal_at, offset, lots, sandbox, fee, cap, row, expiry, contracts):
    matches_contract = [c for c in contracts if c.get("instrument_key") == row["instrument_key"]
                        and c.get("instrument_type") == preview["side"]
                        and c.get("expiry") == expiry.isoformat()
                        and num_strike(c.get("strike_price")) == row["strike"]]
    require(len(matches_contract) == 1, "EXACT_CONTRACT_REQUIRED")
    contract = dict(matches_contract[0])
    for key in ("lot_size", "minimum_lot", "freeze_quantity"):
        value = number(contract[key])
        require(value == value.to_integral_value(), "INVALID_CONTRACT_QUANTITY")
        contract[key] = int(value)
    order_id = uuid4().hex
    order = draft(contract, request_id=order_id, side="BUY", lots=lots,
                  as_of=now().isoformat(), order_type="LIMIT", limit_price=row["ask"],
                  normalized_tick_rupees=normalized_tick(contract, profile=PROFILE))["body"]
    debit = Decimal(str(order["price"])) * order["quantity"] + fee
    require(cap is None or debit <= cap, "MANUAL_DEBIT_CAP_EXCEEDED")
    eligible(preview, signal_at, offset, sandbox=sandbox)
    ticket = dict(environment="SANDBOX" if sandbox else "LIVE", id=order_id, signal_at=signal_at, offset=offset, strike=row["strike"], lots=lots,
                  side=preview["side"], expiry=expiry.isoformat(), reviewed_at=now().isoformat(),
                  estimated_debit=str(debit), fee_buffer=str(fee), order=order)
    return ticket


def review(preview, signal_at, offset, lots=1, *, sandbox=False):
    require(type(lots) is int and 1 <= lots <= 2, "MANUAL_BUY_LOTS_OUT_OF_RANGE")
    if sandbox:
        require(sandbox_enabled(), "MANUAL_SANDBOX_UNAVAILABLE")
        token = os.environ["UPSTOX_ACCESS_TOKEN"]
        scope, cap, fee = "SANDBOX", None, Decimal(0)
    else:
        token, pin, cap, fee = settings()
        scope = pin["scope"]
    session = market_window(sandbox=sandbox)
    row = eligible(preview, signal_at, offset, sandbox=sandbox)
    expiry = date.fromisoformat(preview["expiry"])
    contracts = load_contracts(token, expiry)
    ticket = prepare_ticket(preview, signal_at, offset, lots, sandbox, fee, cap, row, expiry, contracts)
    order_id = ticket["id"]
    debit = Decimal(ticket["estimated_debit"])
    if not sandbox:
        try:
            with ledger() as db:
                require_no_prior_live_buy(db, scope, session)
            require_account_ready(token, pin, debit, cap)
        except ManualBuyBlocked as exc:
            return dict(ticket, preflight=dict(ready=False, blocker=str(exc)))
        ticket["reviewed_at"] = now().isoformat()
        ticket["preflight"] = dict(ready=True, blocker=None)
    with ledger(sandbox=sandbox) as db:
        db.execute("INSERT INTO manual_buy VALUES(?,?,?,?,?,NULL)",
                   (order_id, scope, session, "REVIEW", json.dumps(ticket)))
    return ticket


def review_live_ladder(preview_provider, signal_at, lots, workspace_guard):
    return review_ladder(preview_provider, signal_at, lots, workspace_guard)


def review_ladder(preview_provider, signal_at, lots, workspace_guard=None, *, sandbox=False):
    require(type(lots) is int and 1 <= lots <= 2, "MANUAL_BUY_LOTS_OUT_OF_RANGE")
    session = market_window(sandbox=sandbox)
    if sandbox:
        require(sandbox_enabled(), "MANUAL_SANDBOX_UNAVAILABLE")
        token = os.environ["UPSTOX_ACCESS_TOKEN"]
        scope, cap, fee, cash_cap = "SANDBOX", None, Decimal(0), None
    else:
        token, pin, cap, fee = settings()
        scope = pin["scope"]
        workspace_guard()
        with ledger() as db:
            require_no_prior_live_buy(db, scope, session)
        cash_cap = account_cash_cap(token, pin)
    preview = preview_provider()
    action = preview.get("sandbox_action", preview.get("action")) if sandbox else preview.get("action")
    require(preview.get("signal_at") == signal_at and action in ("BUY CE", "BUY PE"),
            "FRESH_BUY_SIGNAL_REQUIRED")
    expiry = date.fromisoformat(preview["expiry"])
    contracts = load_contracts(token, expiry)
    results = {}
    tickets = []
    for offset in range(-5, 6):
        try:
            row = eligible(preview, signal_at, offset, sandbox=sandbox)
            ticket = prepare_ticket(preview, signal_at, offset, lots, sandbox, fee, cap,
                                    row, expiry, contracts)
            require(cash_cap is None or Decimal(ticket["estimated_debit"]) <= cash_cap, "CURRENT_CASH_CAP_EXCEEDED")
        except ManualBuyBlocked as exc:
            results[str(offset)] = dict(ticket=None, blocker=str(exc))
        except (ValueError, TypeError, KeyError):
            results[str(offset)] = dict(ticket=None, blocker="CONTRACT_REVIEW_UNAVAILABLE")
        else:
            ticket["preflight"] = dict(ready=True, blocker=None)
            tickets.append(ticket)
            results[str(offset)] = dict(ticket=ticket, blocker=None)

    require(session == market_window(sandbox=sandbox), "OUTSIDE_MANUAL_ENTRY_WINDOW")
    if not sandbox:
        workspace_guard()
        require(settings() == (token, pin, cap, fee), "MANUAL_BUY_SETTINGS_CHANGED")
    with ledger(sandbox=sandbox) as db:
        db.execute("BEGIN IMMEDIATE")
        if sandbox:
            prior = db.execute("""SELECT 1 FROM manual_buy
                WHERE state IN ('SUBMITTING', 'UNKNOWN_REQUIRES_RECONCILIATION') LIMIT 1""").fetchone()
            require(prior is None, "MANUAL_SANDBOX_RECONCILIATION_REQUIRED")
        else:
            require_no_prior_live_buy(db, scope, session)
        db.executemany("INSERT INTO manual_buy VALUES(?,?,?,?,?,NULL)",
                       [(ticket["id"], scope, session, "REVIEW", json.dumps(ticket))
                        for ticket in tickets])
        db.commit()
    return {"signal_at": signal_at, "lots": lots, "rows": results}


def num_strike(value):
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def submit_to_upstox(token, order, *, sandbox=False):
    headers = {"Authorization": "Bearer " + token, "Accept": "application/json"}
    algo_name = os.getenv("HILEGA_MANUAL_BUY_ALGO_NAME")
    if algo_name and not sandbox:
        headers["X-Algo-Name"] = algo_name
    try:
        with httpx.Client(timeout=8, follow_redirects=False, trust_env=False) as client:
            response = client.post(SANDBOX_URL if sandbox else URL, json=order, headers=headers)
        return place_ack(response.json() if response.is_success else None)
    except (httpx.HTTPError, ValueError):
        return place_ack(None)


def confirm(ticket_id, preview_provider, workspace_guard):
    token, pin, cap, fee = settings()
    with ledger() as db:
        stored = db.execute("SELECT session,state,data,order_id FROM manual_buy WHERE id=? AND scope=?",
                            (ticket_id, pin["scope"])).fetchone()
    require(stored is not None, "ORDER_REVIEW_NOT_FOUND")
    session, state, data, broker_id = stored
    if state != "REVIEW":
        return dict(status=state, order_id=broker_id, fill_confirmed=False)
    require(session == market_window(), "ORDER_REVIEW_EXPIRED")
    ticket = json.loads(data)
    require(0 <= (now() - timestamp(ticket["reviewed_at"])).total_seconds() <= 45,
            "ORDER_REVIEW_EXPIRED")
    workspace_guard()
    order = ticket["order"]
    debit = Decimal(str(order["price"])) * order["quantity"] + fee
    require(str(debit) == ticket["estimated_debit"], "CURRENT_CASH_CAP_EXCEEDED")
    require_account_ready(token, pin, debit, cap)
    quote = eligible(preview_provider(), ticket["signal_at"], ticket["offset"])
    require(quote["instrument_key"] == order["instrument_token"]
            and Decimal(str(quote["ask"])) == Decimal(str(order["price"])),
            "QUOTE_CHANGED_REVIEW_AGAIN")
    require(session == market_window()
            and 0 <= (now() - timestamp(ticket["reviewed_at"])).total_seconds() <= 45,
            "ORDER_REVIEW_EXPIRED")
    workspace_guard()
    require(settings() == (token, pin, cap, fee), "MANUAL_BUY_SETTINGS_CHANGED")
    with ledger() as db:
        db.execute("BEGIN IMMEDIATE")
        current = db.execute("SELECT state,order_id FROM manual_buy WHERE id=?", (ticket_id,)).fetchone()
        if current[0] != "REVIEW":
            return dict(status=current[0], order_id=current[1], fill_confirmed=False)
        require_no_prior_live_buy(db, pin["scope"], session)
        require(session == market_window() and
                0 <= (now() - timestamp(ticket["reviewed_at"])).total_seconds() <= 45,
                "ORDER_REVIEW_EXPIRED")
        db.execute("UPDATE manual_buy SET state='SUBMITTING' WHERE id=?", (ticket_id,))
        db.commit()
    ack = submit_to_upstox(token, order)
    broker_id = ack.get("order_id")
    state = "ACKNOWLEDGED_NOT_FILLED" if broker_id else "UNKNOWN_REQUIRES_RECONCILIATION"
    with ledger() as db:
        db.execute("UPDATE manual_buy SET state=?,order_id=? WHERE id=?", (state, broker_id, ticket_id))
    return dict(status=state, order_id=broker_id, fill_confirmed=False)


def confirm_sandbox(ticket_id, preview_provider):
    require(sandbox_enabled(), "MANUAL_SANDBOX_UNAVAILABLE")
    token = os.environ["UPSTOX_SANDBOX_ACCESS_TOKEN"]
    with ledger(sandbox=True) as db:
        row = db.execute("SELECT session,state,data,order_id FROM manual_buy WHERE id=? AND scope='SANDBOX'",
                         (ticket_id,)).fetchone()
        require(row is not None, "ORDER_REVIEW_NOT_FOUND")
        session, state, data, order_id = row
        if state != "REVIEW":
            return dict(status=state, order_id=order_id, fill_confirmed=False)
        ticket = json.loads(data)
        require(session == market_window(sandbox=True)
                and 0 <= (now() - timestamp(ticket["reviewed_at"])).total_seconds() <= 45,
                "ORDER_REVIEW_EXPIRED")
    order = ticket["order"]
    quote = eligible(preview_provider(), ticket["signal_at"], ticket["offset"], sandbox=True)
    require(quote["instrument_key"] == order["instrument_token"]
            and Decimal(str(quote["ask"])) == Decimal(str(order["price"])),
            "QUOTE_CHANGED_REVIEW_AGAIN")
    with ledger(sandbox=True) as db:
        db.execute("BEGIN IMMEDIATE")
        state, order_id = db.execute("SELECT state,order_id FROM manual_buy WHERE id=?", (ticket_id,)).fetchone()
        if state != "REVIEW":
            return dict(status=state, order_id=order_id, fill_confirmed=False)
        require(session == market_window(sandbox=True)
                and 0 <= (now() - timestamp(ticket["reviewed_at"])).total_seconds() <= 45,
                "ORDER_REVIEW_EXPIRED")
        prior = db.execute("""SELECT 1 FROM manual_buy
            WHERE state IN ('SUBMITTING', 'UNKNOWN_REQUIRES_RECONCILIATION') LIMIT 1""").fetchone()
        require(prior is None, "MANUAL_SANDBOX_RECONCILIATION_REQUIRED")
        db.execute("UPDATE manual_buy SET state='SUBMITTING' WHERE id=?", (ticket_id,))
        db.commit()
    ack = submit_to_upstox(token, order, sandbox=True)
    order_id = ack.get("order_id")
    state = "ACKNOWLEDGED_NOT_FILLED" if order_id else "UNKNOWN_REQUIRES_RECONCILIATION"
    with ledger(sandbox=True) as db:
        db.execute("UPDATE manual_buy SET state=?,order_id=? WHERE id=?", (state, order_id, ticket_id))
    return dict(status=state, order_id=order_id, fill_confirmed=False)


def sandbox_order_report():
    """Read sandbox orders recorded by the manual confirmation flow."""
    from .hilega_single_order_fills_v1 import verified_snapshot

    token = os.getenv("UPSTOX_SANDBOX_ACCESS_TOKEN")
    require(token, "MANUAL_SANDBOX_UNAVAILABLE")
    path = Path.home() / "hilega-private/manual-buy-sandbox-v1.sqlite"
    if not path.exists():
        return {"orders": []}
    with ledger(sandbox=True) as db:
        rows = db.execute("""SELECT id,state,data,order_id FROM manual_buy
            WHERE scope='SANDBOX' AND state!='REVIEW' ORDER BY rowid DESC LIMIT 5""").fetchall()

    orders = []
    with httpx.Client(timeout=2, follow_redirects=False, trust_env=False) as client:
        for ticket_id, state, raw, order_id in rows:
            ticket = json.loads(raw)
            order = ticket["order"]
            result = dict(id=ticket_id, order_id=order_id, instrument=order["instrument_token"],
                          strike=ticket["strike"], side=ticket["side"], expiry=ticket["expiry"],
                          quantity=order["quantity"], submission_status=state, broker_status=None,
                          filled_quantity=None, average_price=None)
            if order_id:
                try:
                    response = client.get("https://api-sandbox.upstox.com/v2/order/details",
                        params={"order_id": order_id}, headers={"Authorization": "Bearer " + token})
                    response.raise_for_status()
                    body = response.json()
                    require(body.get("status") == "success", "SANDBOX_DETAILS_UNAVAILABLE")
                    snapshot = verified_snapshot(dict(event_id=ticket_id, trade_id=ticket_id,
                        broker_order_id=order_id, contract={"instrument_key": order["instrument_token"]},
                        quantity=order["quantity"], transaction_type="BUY"), body["data"])
                except (httpx.HTTPError, ValueError, TypeError, KeyError, AttributeError):
                    result["verification"] = "UNAVAILABLE"
                else:
                    result.update(verification="VERIFIED", broker_status=snapshot["broker_status"],
                                  filled_quantity=snapshot["filled_quantity"],
                                  average_price=snapshot["average_price"])
            else:
                result["verification"] = "NO_BROKER_ORDER_ID"
            orders.append(result)
    return {"orders": orders}
