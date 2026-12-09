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


def test_manual_buy_disabled_by_default(monkeypatch, tmp_path):
    monkeypatch.setattr(buy.Path, "home", lambda: tmp_path)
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
    monkeypatch.setattr(buy, "sanitize", lambda *_: dict(status="PASS", half_cash_preview="15000"))
    args = () if lots is None else (lots,)
    ticket = buy.review(preview, preview["signal_at"], 0, *args)
    assert (ticket["strike"], ticket["side"], ticket["order"]["instrument_token"]) == (25950, "PE", "NSE_FO|123")
    assert ticket["preflight"]["ready"] is True
    assert ticket["lots"] == (lots or 1)
    assert ticket["order"]["quantity"] == 65 * (lots or 1)
    assert Decimal(ticket["estimated_debit"]) == 6500 * (lots or 1) + 20
    assert ticket["order"]["order_type"] == "LIMIT"
    assert ticket["order"]["price"] == 100
    monkeypatch.setattr(buy, "sanitize", lambda *_: dict(status="PASS", half_cash_preview="1"))
    blocked = buy.review(preview, preview["signal_at"], 0, *args)
    assert blocked["preflight"] == {"ready": False, "blocker": "CURRENT_CASH_CAP_EXCEEDED"}
    with buy.ledger() as db:
        assert db.execute("SELECT id FROM manual_buy WHERE id=?", (blocked["id"],)).fetchone() is None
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


def test_sandbox_ticket_cannot_be_confirmed_live(pilot, monkeypatch):
    send, preview = pilot
    order = dict(quantity=65, price=100.0, instrument_token="NSE_FO|123")
    stamp = preview["signal_at"]
    sandbox_ticket = dict(order=order, reviewed_at=stamp, signal_at=stamp, offset=0)
    monkeypatch.setenv("UPSTOX_ACCESS_TOKEN", "quote-token")
    monkeypatch.setenv("UPSTOX_SANDBOX_ACCESS_TOKEN", "sandbox-token")
    with buy.ledger(sandbox=True) as db:
        db.execute("INSERT INTO manual_buy VALUES(?,?,?,?,?,NULL)",
                   ("sandbox-ticket", "SANDBOX", "2026-12-08", "REVIEW", json.dumps(sandbox_ticket)))
    with pytest.raises(buy.ManualBuyBlocked, match="ORDER_REVIEW_NOT_FOUND"):
        buy.confirm("sandbox-ticket", lambda: preview, lambda: None)
    with pytest.raises(buy.ManualBuyBlocked, match="ORDER_REVIEW_NOT_FOUND"):
        buy.confirm_sandbox("first", lambda: preview)
    send.assert_not_called()
    first = buy.confirm_sandbox("sandbox-ticket", lambda: preview)
    assert first == buy.confirm_sandbox("sandbox-ticket", lambda: pytest.fail("read on replay"))
    send.assert_called_once_with("sandbox-token", order, sandbox=True)


def test_sandbox_submit_uses_sandbox_host(monkeypatch):
    http = Mock()
    http.post.return_value.is_success = True
    http.post.return_value.json.return_value = {"status": "success", "data": {"order_ids": ["sandbox-1"]}}
    http.__enter__ = Mock(return_value=http)
    http.__exit__ = Mock(return_value=False)
    monkeypatch.setenv("HILEGA_MANUAL_BUY_ALGO_NAME", "live-only")
    monkeypatch.setattr(buy.httpx, "Client", lambda **kwargs: http)
    assert buy.submit_to_upstox("sandbox-token", {"quantity": 65}, sandbox=True)["order_id"] == "sandbox-1"
    http.post.assert_called_once_with(
        "https://api-sandbox.upstox.com/v3/order/place", json={"quantity": 65},
        headers={"Authorization": "Bearer sandbox-token", "Accept": "application/json"},
    )


def test_sandbox_order_report_verifies_fills_and_excludes_live_tickets(pilot, monkeypatch):
    monkeypatch.setenv("UPSTOX_SANDBOX_ACCESS_TOKEN", "sandbox-token")
    ticket = dict(strike=25950, side="PE", expiry="2026-12-08",
                  order=dict(quantity=65, instrument_token="NSE_FO|123"))
    with buy.ledger(sandbox=True) as db:
        for local_id, broker_id in (("verified", "sandbox-1"), ("mismatch", "sandbox-2")):
            db.execute("INSERT INTO manual_buy VALUES(?,?,?,?,?,?)",
                       (local_id, "SANDBOX", "2026-12-08", "ACKNOWLEDGED_NOT_FILLED",
                        json.dumps(ticket), broker_id))
    client = Mock()
    client.__enter__ = Mock(return_value=client)
    client.__exit__ = Mock(return_value=False)

    def get(url, *, params, headers):
        assert url == "https://api-sandbox.upstox.com/v2/order/details"
        assert headers["Authorization"] == "Bearer sandbox-token"
        response = Mock()
        response.json.return_value = dict(status="success", data=dict(
            order_id="sandbox-1", quantity=65, filled_quantity=20, average_price=101.5,
            instrument_token="NSE_FO|123", transaction_type="BUY", status="open"))
        return response

    client.get.side_effect = get
    monkeypatch.setattr(buy.httpx, "Client", lambda **kwargs: client)
    report = {row["id"]: row for row in buy.sandbox_order_report()["orders"]}
    assert set(report) == {"verified", "mismatch"}
    assert report["verified"]["filled_quantity"] == 20
    assert report["verified"]["average_price"] == 101.5
    assert report["mismatch"]["verification"] == "UNAVAILABLE"
    assert report["mismatch"]["filled_quantity"] is None
    assert client.get.call_count == 2


def test_older_active_entry_is_manual_only_and_still_needs_fresh_quote(pilot):
    from datetime import timedelta

    _, preview = pilot
    preview["signal_at"] = (buy.now() - timedelta(minutes=37)).isoformat()
    preview["sandbox_action"] = "WAIT"
    assert buy.eligible(preview, preview["signal_at"], 0) == preview["rows"][0]
    with pytest.raises(buy.ManualBuyBlocked, match="FRESH_BUY_SIGNAL_REQUIRED"):
        buy.eligible(preview, preview["signal_at"], 0, sandbox=True)
    preview["rows"][0]["quote_at"] = (buy.now() - timedelta(seconds=11)).isoformat()
    with pytest.raises(buy.ManualBuyBlocked, match="FRESH_LIMIT_QUOTE_REQUIRED"):
        buy.eligible(preview, preview["signal_at"], 0)


def test_preview_keeps_active_manual_entry_after_sandbox_window(monkeypatch):
    from datetime import timedelta
    from market_lab import hilega_directional_live_shadow_ui_v1 as signals
    from market_lab import hilega_manual_trade_preview_v1 as preview
    from market_lab import hilega_production_workspace_v1 as workspace

    signal_at = (datetime.now(timezone.utc) - timedelta(minutes=37)).isoformat()
    payload = dict(strategy_id="strategy", strategy_version="version", decision_timestamp=signal_at,
                   accepted_events=["ENTRY_BEARISH_ROUTE_B_STRUCTURAL"])
    trade = dict(signal_boundary=signal_at, status="ACTIVE", option_side="PE", expiry="2026-12-09")
    monkeypatch.setattr(workspace, "mode", lambda: "SIMULATION_ONLY")
    monkeypatch.setattr(workspace, "_manual_preview_chain_verified", lambda *_: True)
    monkeypatch.setattr(signals, "status", lambda **_: dict(strategy_version="version",
        active_strategy_id="strategy", directional_mode_active=True, latest_accepted_record={"payload": payload}))
    monkeypatch.setattr(signals, "trade_dashboard", lambda: {"trades": []})
    monkeypatch.setattr(preview, "select_trade", lambda *_: trade)
    monkeypatch.setattr(buy, "enabled", lambda: True)
    monkeypatch.delenv("UPSTOX_ACCESS_TOKEN", raising=False)

    result = workspace.manual_trade_preview("test")
    assert result["action"] == "BUY PE"
    assert result["sandbox_action"] == "WAIT"
    assert result["rows"] == []
    monkeypatch.setenv("UPSTOX_ACCESS_TOKEN", "test-token")
    ladder = Mock(side_effect=AssertionError("signal-only preview must skip broker quotes"))
    monkeypatch.setattr(preview, "ladder", ladder)
    summary = workspace.manual_trade_preview("test", signal_only=True)
    assert summary["action"] == "BUY PE"
    assert summary["rows"] == []
    ladder.assert_not_called()
    monkeypatch.delenv("UPSTOX_ACCESS_TOKEN")
    trade["status"] = "CLOSED"
    assert workspace.manual_trade_preview("test")["action"] == "WAIT"


def test_ladder_shares_checks_and_confirms_only_clicked_strike(pilot, monkeypatch):
    send, preview = pilot
    option = dict(instrument_type="PE", expiry="2026-12-08", underlying_key="NSE_INDEX|Nifty 50",
                  segment="NSE_FO", exchange="NSE", tick_size=5, lot_size=65,
                  minimum_lot=65, freeze_quantity=1800)
    preview["expiry"] = option["expiry"]
    base = preview["rows"][0]
    preview["rows"] = [
        dict(base, offset=offset, strike=25950 + 50 * offset, ask=price, instrument_key=f"NSE_FO|{123+offset}")
        for offset, price in enumerate((100.0, 110.0, 200.0))
    ]
    contracts = Mock(return_value=[
        dict(option, instrument_key=row["instrument_key"], strike_price=row["strike"])
        for row in preview["rows"]
    ])
    cash = Mock(return_value=Decimal(10000))
    monkeypatch.setattr(buy, "load_contracts", contracts)
    monkeypatch.setattr(buy, "account_cash_cap", cash)

    result = buy.review_live_ladder(lambda: preview, preview["signal_at"], 1, lambda: None)
    assert result["rows"]["2"]["blocker"] == "MANUAL_DEBIT_CAP_EXCEEDED"
    assert result["rows"]["-1"]["blocker"] == "FRESH_LIMIT_QUOTE_REQUIRED"
    assert result["rows"]["0"]["ticket"]["preflight"]["ready"]
    contracts.assert_called_once()
    cash.assert_called_once()
    send.assert_not_called()

    selected = result["rows"]["1"]["ticket"]
    assert buy.confirm(selected["id"], lambda: preview, lambda: None)["order_id"] == "test-order-1"
    send.assert_called_once_with("test-token", selected["order"])
    assert selected["order"]["instrument_token"] == "NSE_FO|124"
    with pytest.raises(buy.ManualBuyBlocked, match="MANUAL_BUY_ALREADY_ATTEMPTED"):
        buy.confirm(result["rows"]["0"]["ticket"]["id"], lambda: preview, lambda: None)
    assert send.call_count == 1


@pytest.mark.parametrize("hour,minute,second,live_open,sandbox_open", [
    (14, 54, 59, True, True),
    (14, 55, 0, True, False),
    (15, 29, 59, True, False),
    (15, 30, 0, False, False),
])
def test_manual_and_sandbox_entry_cutoffs(monkeypatch, hour, minute, second, live_open, sandbox_open):
    monkeypatch.setattr(buy, "now", lambda: datetime(2026, 12, 9, hour, minute, second, tzinfo=buy.IST))
    for sandbox, is_open in ((False, live_open), (True, sandbox_open)):
        if is_open:
            assert buy.market_window(sandbox=sandbox) == "2026-12-09"
        else:
            with pytest.raises(buy.ManualBuyBlocked, match="OUTSIDE_MANUAL_ENTRY_WINDOW"):
                buy.market_window(sandbox=sandbox)


def test_preview_requests_share_journal_verification(monkeypatch, tmp_path):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier
    from market_lab import hilega_production_workspace_v1 as workspace
    from market_lab import hilega_verified_audit_snapshot_v1 as audit

    path = tmp_path / "audit.jsonl"
    start = Barrier(4)
    verify = Mock(return_value=[])
    monkeypatch.setattr(workspace, "_preview_verification", None)
    monkeypatch.setattr(audit, "verified_snapshot", verify)

    def request():
        start.wait(timeout=5)
        return workspace._manual_preview_chain_verified(path)

    with ThreadPoolExecutor(max_workers=4) as workers:
        results = [workers.submit(request) for _ in range(4)]
        assert all(result.result(timeout=5) for result in results)
    verify.assert_called_once_with(path)
