"""Read-only strike ladder anchored to the most recent Hilega shadow entry."""
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timezone
from functools import lru_cache
from threading import Lock

import httpx

from .domain import IST
from .hilega_active_live_marks_v1 import MAX_AGE, num
from .hilega_milega_option_candidate_v1 import _normalize_contracts
from .upstox_live_shadow_sources_v1 import UpstoxLiveShadowSourcesV1

_lock = Lock()
_baselines = {}
_anchor = None


def timestamp(value):
    try:
        stamp = datetime.fromisoformat(value)
        return stamp if stamp.utcoffset() is not None else None
    except (TypeError, ValueError):
        return None


def positive(value):
    number = num(value)
    return number if number is not None and number > 0 else None


def select_trade(trades, now):
    eligible = []
    for trade in trades:
        boundary = timestamp(trade.get("signal_boundary"))
        side = {"BULLISH": "CE", "BEARISH": "PE"}.get(trade.get("direction"))
        if (boundary and boundary <= now and boundary.astimezone(IST).date() == now.astimezone(IST).date()
                and side and trade.get("option_side") == side and trade.get("expiry")
                and positive(trade.get("atm"))
                and trade.get("status") in {"ACTIVE", "PENDING_EXACT_EXIT", "CLOSED"}):
            eligible.append((boundary, trade))
    if not eligible:
        return None
    latest = max(boundary for boundary, _ in eligible)
    winners = [trade for boundary, trade in eligible if boundary == latest]
    return winners[0] if len(winners) == 1 else None


def _signal_open(source, key, boundary):
    try:
        rows = source.option_intraday_1m(key)
    except (ValueError, RuntimeError, KeyError, TypeError, httpx.HTTPError):
        return None
    exact = [positive(row.open) for row in rows if row.timestamp == boundary]
    return exact[0] if len(exact) == 1 else None


def project_quote(row, now, baseline):
    value = row.get("timestamp")
    stamp = timestamp(value)
    if stamp is None and isinstance(value, (str, int)) and str(value).isdigit():
        try:
            stamp = datetime.fromtimestamp(int(value) / 1000, timezone.utc)
        except (OverflowError, OSError, ValueError):
            pass
    fresh = stamp is not None and 0 <= (now - stamp).total_seconds() <= MAX_AGE
    ltp = positive(row.get("last_price")) if fresh else None
    depth = row.get("depth") or {}
    bids, asks = depth.get("buy") or [], depth.get("sell") or []
    bid = positive(bids[0].get("price")) if fresh and bids else None
    ask = positive(asks[0].get("price")) if fresh and asks else None
    return dict(ltp=ltp, bid=bid, ask=ask, quote_at=stamp.isoformat() if stamp else None,
                points=round(ltp-baseline, 2) if ltp is not None and baseline is not None else None)


@lru_cache(maxsize=8)
def _read_quotes(token, keys, bucket):
    with httpx.Client(timeout=3) as client:
        source = UpstoxLiveShadowSourcesV1(token, client=client)
        rows = source.gateway._get("/v2/market-quote/quotes", params={"instrument_key": ",".join(keys)})["data"]
        return {row["instrument_token"]: row for row in rows.values() if row.get("instrument_token") in keys}


def ladder(trade, token, now):
    global _anchor
    boundary = timestamp(trade["signal_boundary"])
    expiry = date.fromisoformat(trade["expiry"])
    side, atm = trade["option_side"], float(trade["atm"])
    anchor = (boundary, expiry, side, atm)
    audited = {leg.get("instrument_key"): positive(leg.get("entry_open")) for leg in trade.get("legs", [])}
    with httpx.Client(timeout=3) as client, _lock:
        source = UpstoxLiveShadowSourcesV1(token, client=client)
        if not _anchor or _anchor[0] != anchor:
            contract_rows = list(source.option_contracts("NSE_INDEX|Nifty 50", expiry))
            contracts = _normalize_contracts(contract_rows, expiry=expiry)
            lot_sizes = {}
            for contract in contract_rows:
                if not isinstance(contract, dict) or contract.get("expiry") != expiry.isoformat():
                    continue
                size = positive(contract.get("lot_size"))
                if size is not None and float(size).is_integer():
                    lot_sizes[contract.get("instrument_key")] = int(size)
            for leg in trade.get("legs", []):
                if leg.get("instrument_key") and positive(leg.get("strike")):
                    contracts[(float(leg["strike"]), side)] = leg["instrument_key"]
            _anchor = (anchor, contracts, lot_sizes)
            _baselines.clear()
        _, contracts, lot_sizes = _anchor
        strikes = [(offset, atm + offset * 50) for offset in range(-5, 6)]
        keys = tuple(dict.fromkeys(key for _, strike in strikes
                                   if (key := contracts.get((strike, side)))))
        bucket = int(now.timestamp()) // 60
        pending = [key for key in keys if audited.get(key) is None and (
            key not in _baselines or (_baselines[key][0] is None and _baselines[key][1] != bucket))]
        with ThreadPoolExecutor(max_workers=6) as executor:
            for key, premium in zip(pending, executor.map(lambda key: _signal_open(source, key, boundary), pending)):
                _baselines[key] = (premium, bucket)
        baselines = {key: audited.get(key) or _baselines.get(key, (None,))[0] for key in keys}
    try:
        quotes = _read_quotes(token, keys, int(datetime.now(timezone.utc).timestamp()) // 2) if keys else {}
    except (ValueError, RuntimeError, KeyError, TypeError, httpx.HTTPError):
        quotes = {}
    assessed = datetime.now(timezone.utc)
    return [dict(offset=offset, strike=strike, instrument_key=key, lot_size=lot_sizes.get(key),
                 signal_premium=baselines.get(key),
                 **project_quote(quotes.get(key, {}), assessed, baselines.get(key)))
            for offset, strike in strikes for key in (contracts.get((strike, side)),)]
