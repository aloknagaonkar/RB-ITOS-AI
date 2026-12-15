"""Verify and recover Hilega warmup caches before the trading session."""
import argparse
from datetime import date, datetime, time
from pathlib import Path
import os

from dotenv import load_dotenv
from market_lab.hilega_rsi_two_route_v1 import calendar, data
from market_lab.hilega_three_minute_v1 import warmup


def normalize_history(candles, day):
    start = time(14, 20) if day == calendar.SPECIAL else time(9, 15)
    rows = []
    excluded = 0
    for candle in candles:
        stamp = candle.timestamp
        if stamp.tzinfo is None or stamp.utcoffset() is None:
            raise ValueError(f'WARMUP_TIMEZONE_REQUIRED:{day}')
        at = stamp.astimezone(calendar.IST)
        if at.date() != day:
            raise ValueError(f'WARMUP_FETCH_DATE_MISMATCH:{day}')
        if not start <= at.time() < time(15, 30):
            excluded += 1
            continue
        rows.append(dict(timestamp=at.isoformat(), open=candle.open,
                         high=candle.high, low=candle.low, close=candle.close,
                         volume=getattr(candle, 'volume', None)))
    return calendar.validate_rows(rows, day), excluded


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--day', type=date.fromisoformat)
    parser.add_argument('--scheduled', action='store_true')
    args = parser.parse_args()
    now = datetime.now(calendar.IST)
    target = args.day or now.date()
    if args.scheduled and now.time() >= time(9, 15):
        print('SKIP: pre-market window ended')
        return
    if not calendar.session_day(target):
        print(f'SKIP: {target} is not a trading session')
        return

    repo = Path.cwd()
    load_dotenv(repo / '.env')
    from market_lab.upstox_live_shadow_sources_v1 import UpstoxLiveShadowSourcesV1

    source = None
    try:
        for day in calendar.required_sessions(target):
            try:
                rows = data.load(repo, day)
            except (ValueError, OSError, TypeError, KeyError):
                if source is None:
                    token = os.getenv('UPSTOX_ACCESS_TOKEN')
                    if not token:
                        raise SystemExit('UPSTOX_ACCESS_TOKEN_REQUIRED')
                    source = UpstoxLiveShadowSourcesV1(token)
                rows, excluded = normalize_history(source.historical_candles(calendar.UNDERLYING, day), day)
                print(f'{day}: validated {len(rows)} broker minutes, excluded {excluded} outside-session rows', flush=True)
            rows = warmup.validate_rows(rows, day)
            warmup.save_session(repo / warmup.FRESH_ROOT, day, rows)
            calendar.save_session(repo / data.ROOTS[0], day, rows)
    finally:
        if source is not None:
            source.close()

    _, evidence = data.seed(repo, target)
    index = {item: repo / warmup.FRESH_ROOT / f'{item}.json' for item in evidence['sessions']}
    sessions, _ = warmup.load_warmup(index, target)
    print(f'WARMUP VERIFIED for {target}: {len(sessions)} sessions through {sessions[-1][0]}', flush=True)


if __name__ == '__main__':
    main()
