from datetime import datetime, timezone
from decimal import Decimal
from unittest.mock import Mock

import pytest

from market_lab import hilega_manual_buy_v1 as buy
from market_lab import hilega_manual_sandbox_exit_v1 as exits


def test_competing_sandbox_exit_reviews_submit_only_one_order(tmp_path, monkeypatch):
    (tmp_path / "hilega-private").mkdir(mode=0o700)
    monkeypatch.setattr(buy.Path, "home", lambda: tmp_path)
    monkeypatch.setenv("UPSTOX_SANDBOX_ACCESS_TOKEN", "sandbox-only")
    monkeypatch.setattr(exits, "now", lambda: datetime(2026, 12, 9, 4, tzinfo=timezone.utc))
    entry = dict(expiry="2026-12-15", strike=25950, side="PE",
                 order=dict(transaction_type="BUY", quantity=65, instrument_token="NSE_FO|123"))
    position = dict(remaining=20, instrument="NSE_FO|123")
    monkeypatch.setattr(exits, "load_trade",
                        lambda _: (position, entry, 100.05, True, ()))
    send = Mock(return_value={"order_id": "sandbox-exit"})
    monkeypatch.setattr(exits, "submit_to_upstox", send)

    first = exits.review_exit("owned-entry")
    competing = exits.review_exit("owned-entry")
    assert first["order"]["transaction_type"] == "SELL"
    assert first["order"]["quantity"] == 20
    result = exits.confirm_exit(first["id"])
    assert exits.confirm_exit(first["id"]) == result
    with pytest.raises(buy.ManualBuyBlocked, match="SANDBOX_EXIT_TERMS_CHANGED"):
        exits.confirm_exit(competing["id"])
    send.assert_called_once_with("sandbox-only", first["order"], sandbox=True)


def test_pending_entry_prevents_exit_review(monkeypatch):
    monkeypatch.setattr(exits, "session", lambda: "2026-12-09")
    monkeypatch.setattr(exits, "load_trade",
                        lambda _: ({"remaining": 20}, {}, Decimal("100"), False, ()))
    with pytest.raises(buy.ManualBuyBlocked, match="TERMINAL_ORDERS_AND_OPEN_QUANTITY_REQUIRED"):
        exits.review_exit("pending-entry")


def test_verified_exit_updates_remaining_then_realised_pnl(tmp_path, monkeypatch):
    import json

    (tmp_path / "hilega-private").mkdir(mode=0o700)
    monkeypatch.setattr(buy.Path, "home", lambda: tmp_path)
    monkeypatch.setenv("UPSTOX_SANDBOX_ACCESS_TOKEN", "sandbox-only")
    monkeypatch.delenv("UPSTOX_ACCESS_TOKEN", raising=False)
    order = dict(instrument_token="NSE_FO|123", quantity=65)
    with buy.ledger(sandbox=True) as db:
        exits.table(db)
        db.execute("INSERT INTO manual_buy VALUES(?,?,?,?,?,?)",
                   ("entry", "SANDBOX", "2026-12-09", "ACKNOWLEDGED_NOT_FILLED",
                    json.dumps({"order": dict(order, transaction_type="BUY")}), "buy-1"))
        db.execute("INSERT INTO manual_sandbox_exit VALUES(?,?,?,?,?)",
                   ("exit", "entry", "ACKNOWLEDGED_NOT_FILLED",
                    json.dumps({"order": dict(order, transaction_type="SELL")}), "sell-1"))

    buy_fill = dict(filled_quantity=65, average_price=100, broker_terminal=True)
    sell_fill = dict(filled_quantity=20, average_price=110, broker_terminal=False)
    monkeypatch.setattr(exits, "broker_details",
                        lambda client, token, order_id, order, local_id:
                        buy_fill if order_id == "buy-1" else sell_fill)
    partial, _, _, terminal, _ = exits.load_trade("entry")
    assert (partial["status"], partial["remaining"], partial["realised_gross"], terminal) == ("OPEN", 45, 200, False)

    sell_fill.update(filled_quantity=65, broker_terminal=True)
    closed, _, _, terminal, _ = exits.load_trade("entry")
    assert (closed["status"], closed["remaining"], closed["realised_gross"], terminal) == ("CLOSED", 0, 650, True)
    assert closed["realised_net"] is None
