from dataclasses import replace
from decimal import Decimal

import pytest

from market_lab.hilega_trade_lifecycle_v1 import VerifiedFill, account_trade


@pytest.mark.parametrize("mode", ["SANDBOX", "MANUAL_LIVE", "AUTOMATED_LIVE"])
def test_partial_and_full_exit(mode):
    entry = VerifiedFill(mode, "trade", "entry", "1", "NSE_FO|1", "BUY", 65, Decimal("100"))
    partial = replace(entry, order_id="exit", side="SELL", quantity=20, price=Decimal("110"))
    scope = dict(mode=mode, trade_id="trade", instrument="NSE_FO|1")

    empty = account_trade(**scope, fills=[])
    assert empty["status"] == "UNFILLED"
    opened = account_trade(**scope, fills=[entry, partial, partial], fresh_bid=Decimal("108"))
    assert (opened["remaining"], opened["realised_gross"], opened["unrealised_gross"]) == (45, 200, 360)
    assert opened["realised_net"] is None

    final = replace(partial, fill_id="2", quantity=45, price=Decimal("105"))
    closed = account_trade(**scope, fills=[entry, partial, final], actual_charges=Decimal("50"))
    assert (closed["status"], closed["remaining"], closed["realised_net"]) == ("CLOSED", 0, 375)
    assert closed["unrealised_gross"] is None


def test_rejects_cross_mode_fill_and_oversell():
    buy = VerifiedFill("MANUAL_LIVE", "trade", "entry", "1", "NSE_FO|1", "BUY", 65, Decimal("100"))
    scope = dict(mode="MANUAL_LIVE", trade_id="trade", instrument="NSE_FO|1")
    with pytest.raises(ValueError, match="FILL_OUTSIDE_TRADE_SCOPE"):
        account_trade(**scope, fills=[buy, replace(buy, mode="AUTOMATED_LIVE")])
    sell = replace(buy, order_id="exit", side="SELL", quantity=130)
    with pytest.raises(ValueError, match="EXIT_EXCEEDS_OWNED_FILLS"):
        account_trade(**scope, fills=[buy, sell])
