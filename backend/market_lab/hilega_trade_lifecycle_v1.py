"""Trade accounting from verified fills attributed to a single execution mode."""
from dataclasses import dataclass
from decimal import Decimal
from typing import Literal

Mode = Literal["AUTOMATED_LIVE", "MANUAL_LIVE", "SANDBOX"]
MODES = {"AUTOMATED_LIVE", "MANUAL_LIVE", "SANDBOX"}


@dataclass(frozen=True)
class VerifiedFill:
    mode: Mode
    trade_id: str
    order_id: str
    fill_id: str
    instrument: str
    side: Literal["BUY", "SELL"]
    quantity: int
    price: Decimal


def account_trade(*, mode: Mode, trade_id: str, instrument: str,
                  fills: list[VerifiedFill], fresh_bid: Decimal | None = None,
                  actual_charges: Decimal | None = None) -> dict:
    """Compute weighted entry, exposure and P&L for one owned long option trade."""
    if mode not in MODES or not trade_id or not instrument:
        raise ValueError("EXACT_TRADE_SCOPE_REQUIRED")
    if fresh_bid is not None and (not fresh_bid.is_finite() or fresh_bid <= 0):
        raise ValueError("VALID_FRESH_BID_REQUIRED")
    if actual_charges is not None and (not actual_charges.is_finite() or actual_charges < 0):
        raise ValueError("VALID_ACTUAL_CHARGES_REQUIRED")
    unique = {}
    bought = sold = 0
    buy_value = sell_value = Decimal(0)
    for fill in fills:
        if (fill.mode, fill.trade_id, fill.instrument) != (mode, trade_id, instrument):
            raise ValueError("FILL_OUTSIDE_TRADE_SCOPE")
        if (not fill.order_id or not fill.fill_id or type(fill.quantity) is not int
                or fill.quantity <= 0 or not fill.price.is_finite() or fill.price <= 0):
            raise ValueError("INVALID_VERIFIED_FILL")
        key = fill.order_id, fill.fill_id
        if key in unique:
            if unique[key] != fill:
                raise ValueError("CONFLICTING_FILL")
            continue
        unique[key] = fill
        if fill.side == "BUY":
            bought += fill.quantity
            buy_value += fill.price * fill.quantity
        elif fill.side == "SELL":
            sold += fill.quantity
            sell_value += fill.price * fill.quantity
        else:
            raise ValueError("INVALID_FILL_SIDE")
    if sold > bought:
        raise ValueError("EXIT_EXCEEDS_OWNED_FILLS")

    remaining = bought - sold
    average_entry = buy_value / bought if bought else None
    closed = bought > 0 and remaining == 0
    realised = (sell_value - buy_value if closed else
                sell_value - buy_value * sold / bought if sold else None)
    unrealised = ((fresh_bid - average_entry) * remaining
                  if remaining and fresh_bid is not None else None)
    return dict(mode=mode, trade_id=trade_id, instrument=instrument,
                status="CLOSED" if closed else "OPEN" if remaining else "UNFILLED",
                bought=bought, sold=sold, remaining=remaining, average_entry=average_entry,
                average_exit=sell_value / sold if sold else None,
                realised_gross=realised, unrealised_gross=unrealised,
                realised_net=realised - actual_charges
                if closed and actual_charges is not None else None)
