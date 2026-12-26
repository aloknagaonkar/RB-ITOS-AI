"""Read-only replay of the upgraded combined engine, using verified 1m OHLC.
OHLC is NOT tick evidence. Simulate both explicit paths and never send orders.
"""
from argparse import ArgumentParser
from datetime import date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from collections import Counter
import json
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'backend'))
from market_lab.hilega_rsi_two_route_v1 import VERSION
from market_lab.hilega_rsi_two_route_v1.calendar import session_day, required_sessions
from market_lab.hilega_rsi_two_route_v1.data import load, bars, digest
from market_lab.hilega_rsi_two_route_v1.engine import Engine
from market_lab.hilega_rsi_two_route_v1.engine_core import entry_window_open

PROFILES = {'20/20': (20,20), '15/15': (15,15), '20/12': (20,12)}
PATHS = {'OHLC': ('open','high','low','close'), 'OLHC': ('open','low','high','close')}
LOT = 65
D = lambda x: Decimal(str(x))


class Trail:
    def __init__(self, side, entry, profile):
        if side not in ('CE', 'PE'):
            raise ValueError('INVALID_SIDE')
        self.sign = 1 if side == 'CE' else -1
        self.entry = D(entry)
        self.arm, self.distance = map(D, PROFILES[profile])
        self.peak = self.adverse = D(0)
        self.stop = None
        self.last = self.entry

    def points(self, price):
        return self.sign * (D(price) - self.entry)

    def observe(self, price, *, opening=False):
        """Return the modeled stop fill, or None. Gap through at actual open."""
        price = D(price)
        points = self.points(price)
        if self.stop is not None and points <= self.stop:
            fill = price if opening else self.entry + self.sign * self.stop
            self.adverse = min(self.adverse, self.points(fill))
            self.last = fill
            return fill
        self.peak = max(self.peak, points)
        self.adverse = min(self.adverse, points)
        if self.peak >= self.arm:
            self.stop = self.peak - self.distance
        self.last = price
        return None


class Equity:
    def __init__(self):
        self.realized = self.peak = self.max_dd = D(0)
        self.closed_peak = self.closed_dd = D(0)
        self.points = []
        self.reasons = Counter()

    def mark(self, unrealized=0):
        value = self.realized + D(unrealized)
        self.peak = max(self.peak, value)
        self.max_dd = max(self.max_dd, self.peak - value)

    def close(self, points, reasons):
        p = D(points)
        self.realized += p
        self.points.append(p)
        self.reasons.update(reasons)
        self.mark()
        self.closed_peak = max(self.closed_peak, self.realized)
        self.closed_dd = max(self.closed_dd, self.closed_peak - self.realized)

    def report(self):
        wins = sum(p > 0 for p in self.points)
        losses = sum(p < 0 for p in self.points)
        gross_win = sum((p for p in self.points if p > 0), D(0))
        gross_loss = -sum((p for p in self.points if p < 0), D(0))
        return dict(trades=len(self.points), wins=wins, losses=losses,
                    breakeven=len(self.points)-wins-losses,
                    win_rate_pct=round(100*wins/len(self.points),2) if self.points else None,
                    profit_factor=round(float(gross_win/gross_loss),4) if gross_loss else None,
                    gross_profit_points=round(float(gross_win),4),
                    gross_loss_points=round(float(gross_loss),4),
                    net_points=round(float(self.realized),4),
                    modeled_net_inr_lot65=round(float(self.realized*LOT),2),
                    max_drawdown_intrabar_inr=round(float(self.max_dd*LOT),2),
                    max_drawdown_closed_trade_inr=round(float(self.closed_dd*LOT),2),
                    e08_exits=self.reasons['E08_SPOT_TRAILING'],
                    exit_reasons=dict(self.reasons))


def replay_session(day, rows, seed, profile, path, equity):
    engine = Engine(str(day), seed)
    completed = bars(rows, day)
    boundaries = {(datetime.fromisoformat(b['start'])+timedelta(minutes=3)).isoformat(): b for b in completed}
    tracker = None
    count = 0
    entries = Counter()

    def native_boundary(key, history):
        nonlocal tracker, count
        b = boundaries[key]
        audit = engine.advance(b, history)
        count += 1
        for event in audit['events']:
            if event['event'] == 'EXIT':
                t = engine.trades[-1]
                if t['trade_id'] != event['trade_id']:
                    raise ValueError('NATIVE_EXIT_OWNER_MISMATCH')
                equity.close(D(t['exit_price'])*tracker.sign-tracker.entry*tracker.sign, t['exit_reasons'])
                tracker = None
            else:
                if not entry_window_open(datetime.fromisoformat(key)):
                    raise ValueError('ENTRY_WINDOW_BREACH')
                if tracker is not None:
                    raise ValueError('DUPLICATE_POSITION')
                tracker = Trail(event['side'], event['fill'], profile)
                entries[event['route_name']] += 1

    for i, row in enumerate(rows):
        key = row['timestamp']
        if key in boundaries:
            # The previous completed 3m candle owns boundary decisions. Only
            # this minute's OPEN (not its H/L/C) is visible to the engine.
            if tracker is not None:
                equity.mark(tracker.points(row['open']))
            native_boundary(key, rows[:i]+[dict(timestamp=key,open=row['open'])])
        if engine.active is None:
            if tracker is not None:
                raise ValueError('TRAIL_OWNER_MISMATCH')
            continue
        for name in PATHS[path]:
            value = row[name]
            fill = tracker.observe(value, opening=name=='open')
            if fill is None:
                equity.mark(tracker.points(value))
                continue
            active = engine.active
            result = tracker.points(fill)
            equity.mark(result)
            equity.close(result, ['E08_SPOT_TRAILING'])
            # Same ownership semantics as the independent gate: retire the
            # model owner without clearing native pending confirmations.
            engine.trades.append(dict(active, exit_time=key, exit_signal_time=key,
                exit_price=float(fill), points=float(result), exit_reasons=['E08_SPOT_TRAILING'],
                exit_fill_basis='MODELED_1M_OHLC_PATH', peak_positive_points=float(tracker.peak),
                giveback_points=float(tracker.peak-result), worst_unrealized_points=float(tracker.adverse)))
            engine.active = None
            tracker = None
            break
    end = (datetime.fromisoformat(rows[-1]['timestamp'])+timedelta(minutes=1)).isoformat()
    native_boundary(end, rows)
    if tracker is not None or engine.active or count != len(completed):
        raise ValueError('SESSION_NOT_FLAT_OR_INCOMPLETE')
    if sum(entries.values()) != len(engine.trades):
        raise ValueError('TRADE_COUNT_MISMATCH')
    return entries


def qualify(repo):
    start, end = date(2026,11,1), date(2026,12,24)
    days = [start+timedelta(days=i) for i in range((end-start).days+1)
            if session_day(start+timedelta(days=i))]
    if len(days) != 38:
        raise ValueError('EXPECTED_38_REVIEWED_SESSIONS')
    inputs = sorted(set(days).union(*(required_sessions(day) for day in days)))
    # Validate ALL inputs before any simulated execution; no network fallback.
    minute_rows = {day:load(repo,day,source=None) for day in inputs}
    evidence = {str(day):digest(rows) for day,rows in minute_rows.items()}
    seed_bars = {day:bars(rows,day) for day,rows in minute_rows.items()}
    report = []
    for path in PATHS:
        for profile in PROFILES:
            equity = Equity()
            route_counts = Counter()
            for day in days:
                seed = [b for prior in required_sessions(day) for b in seed_bars[prior]]
                route_counts.update(replay_session(day,minute_rows[day],seed,profile,path,equity))
            row = dict(profile=profile, path=path, **equity.report(), entries_by_route=dict(route_counts))
            report.append(row)
            print('PROFILE_RESULT',json.dumps(row,allow_nan=False),flush=True)
    return dict(strategy_version=VERSION, sessions=len(days),
                session_dates=[str(day) for day in days], evidence_sha256=evidence,
                evidence_manifest_sha256=digest(evidence), results=report,
                price_basis='MODELED_NIFTY_SPOT_POINTS_X_65; NOT OPTION PREMIUM P&L',
                path_assumption='Both continuous-extrema paths, stop-cross fills unless opening gap; no tick continuity certification',
                costs_included=False, observation_only=True, broker_orders_sent=False)


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--repo', type=Path, required=True, help='Original evidence root (read only)')
    parser.add_argument('--output', type=Path, required=True, help='New report outside evidence root')
    args = parser.parse_args()
    repo = args.repo.resolve()
    target = args.output.resolve()
    if target == repo or repo in target.parents:
        raise ValueError('OUTPUT_MUST_BE_OUTSIDE_LIVE_REPO')
    if target.exists():
        raise ValueError('OUTPUT_EXISTS')
    report = qualify(repo)
    with target.open('x') as f:
        json.dump(report, f, indent=2, allow_nan=False)
    print('38_SESSION_QUALIFICATION_PASS',report['evidence_manifest_sha256'],str(target))


if __name__ == '__main__':
    main()
