import json
from datetime import datetime, timezone
from decimal import Decimal
from unittest.mock import Mock

import pytest

from market_lab import hilega_manual_buy_v1 as buy


@pytest.fixture
def pilot(tmp_path, monkeypatch):
    (tmp_path / "hilega-private").mkdir(mode=0o700)
    monkeypatch.setattr(buy.Path, "home", lambda: tmp_path)
    at = datetime(2026, 12, 8, 4, 0, tzinfo=timezone.utc)
    monkeypatch.setattr(buy, "now", lambda: at)
    monkeypatch.setattr(buy, "settings", lambda: ("test-token", {"scope": "test"}, Decimal(10000), Decimal(20)))
    client = Mock()
    monkeypatch.setattr(buy, "Client", lambda token: client)
    monkeypatch.setattr(buy, "capture", lambda *_: dict(status="READ_ONLY_CAPTURED", orders=[], positions=[]))
    monkeypatch.setattr(buy, "matches", lambda *_: True)
    monkeypatch.setattr(buy, "sanitize", lambda *_: dict(status="PASS", half_cash_preview="10000"))
    send = Mock(return_value={"order_id": "test-order-1"})
    monkeypatch.setattr(buy, "submit_to_upstox", send)
    stamp = at.isoformat()
    order = dict(quantity=65, price=100.0, instrument_token="NSE_FO|123")
    ticket = dict(order=order, reviewed_at=stamp, signal_at=stamp, offset=0, estimated_debit="6520.0")
    for ticket_id in ("first", "second"):
        with buy.ledger() as db:
            db.execute("INSERT INTO manual_buy VALUES(?,?,?,?,?,NULL)",
                       (ticket_id, "test", "2026-12-08", "REVIEW", json.dumps(ticket)))
    row = dict(offset=0, ask=100.0, instrument_key=order["instrument_token"], quote_at=stamp)
    preview = dict(signal_at=stamp, action="BUY PE", side="PE", rows=[row])
    return send, preview


def test_confirm_acknowledges_without_reposting(pilot):
    send, preview = pilot
    first = buy.confirm("first", lambda: preview, lambda: None)
    repeated = buy.confirm("first", lambda: pytest.fail("read on replay"), lambda: None)
    assert first == repeated == dict(status="ACKNOWLEDGED_NOT_FILLED", order_id="test-order-1",
                                     fill_confirmed=False)
    send.assert_called_once_with("test-token", dict(quantity=65, price=100.0, instrument_token="NSE_FO|123"))


def test_ambiguous_submission_blocks_another_ticket(pilot):
    send, preview = pilot
    send.return_value = {}
    assert buy.confirm("first", lambda: preview, lambda: None)["status"] == "UNKNOWN_REQUIRES_RECONCILIATION"
    with pytest.raises(buy.ManualBuyBlocked, match="RECONCILIATION_REQUIRED"):
        buy.confirm("second", lambda: preview, lambda: None)
    send.assert_called_once()


def test_changed_ask_requires_new_review(pilot):
    send, preview = pilot
    preview["rows"][0]["ask"] = 101
    with pytest.raises(buy.ManualBuyBlocked, match="QUOTE_CHANGED_REVIEW_AGAIN"):
        buy.confirm("first", lambda: preview, lambda: None)
    send.assert_not_called()


def test_manual_buy_disabled_by_default(monkeypatch):
    monkeypatch.delenv("HILEGA_MANUAL_BUY_ENABLED", raising=False)
    with pytest.raises(buy.ManualBuyBlocked, match="MANUAL_BUY_DISABLED"):
        buy.settings()


@pytest.mark.parametrize("lots", [None, 2])
def test_review_binds_exact_contract_and_does_not_submit(pilot, monkeypatch, lots):
    send, preview = pilot
    contract = dict(instrument_key="NSE_FO|123", instrument_type="PE",
                    expiry="2026-12-08", strike_price=25950, underlying_key="NSE_INDEX|Nifty 50",
                    segment="NSE_FO", exchange="NSE", tick_size=5, lot_size=65,
                    minimum_lot=65, freeze_quantity=1800)
    source = Mock()
    source.option_contracts.return_value = [dict(contract, instrument_key="NSE_FO|456"), contract]
    monkeypatch.setattr(buy, "UpstoxLiveShadowSourcesV1", lambda *a, **kw: source)
    preview["expiry"] = contract["expiry"]
    preview["rows"][0]["strike"] = 25950
    monkeypatch.setattr(buy, "settings", lambda: ("test-token", {"scope": "test"}, Decimal(15000), Decimal(20)))
    args = () if lots is None else (lots,)
    ticket = buy.review(preview, preview["signal_at"], 0, *args)
    assert (ticket["strike"], ticket["side"], ticket["order"]["instrument_token"]) == (25950, "PE", "NSE_FO|123")
    assert ticket["lots"] == (lots or 1)
    assert ticket["order"]["quantity"] == 65 * (lots or 1)
    assert Decimal(ticket["estimated_debit"]) == 6500 * (lots or 1) + 20
    assert ticket["order"]["order_type"] == "LIMIT"
    assert ticket["order"]["price"] == 100
    send.assert_not_called()


@pytest.mark.parametrize("lots", [0, 3, True])
def test_review_rejects_invalid_lot_count(lots):
    with pytest.raises(buy.ManualBuyBlocked, match="MANUAL_BUY_LOTS_OUT_OF_RANGE"):
        buy.review({}, "", 0, lots)


def test_private_config_reuses_preview_token(tmp_path, monkeypatch):
    monkeypatch.setattr(buy.Path, "home", lambda: tmp_path)
    monkeypatch.setenv("UPSTOX_ACCESS_TOKEN", "existing-token")
    monkeypatch.delenv("HILEGA_MANUAL_BUY_ACCESS_TOKEN", raising=False)
    monkeypatch.setattr(buy, "read_pin", lambda path: {"scope": "test"})
    root = tmp_path / "hilega-private"
    root.mkdir(mode=0o700)
    config = root / "manual-buy-settings.json"
    config.touch(mode=0o600)
    config.write_text('{"enabled": true, "max_debit_rupees": 10000, "fee_buffer_rupees": 50}')
    assert buy.settings() == ("existing-token", {"scope": "test"}, Decimal(10000), Decimal(50))
    config.chmod(0o644)
    assert not buy.enabled()
