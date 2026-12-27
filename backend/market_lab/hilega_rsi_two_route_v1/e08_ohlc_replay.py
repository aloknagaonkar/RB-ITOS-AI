"""Offline candle-path simulation, derived from the qualified 38-session runner.
No recorded ledgers, live owners, broker access or tick-continuity claims.
"""
from datetime import datetime, timedelta
from decimal import Decimal
from collections import Counter
from .data import bars
from .engine import Engine
from .engine_core import entry_window_open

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


def replay_session(day, rows, seed, profile, path, equity, *, detail=False):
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
    return (entries, engine) if detail else entries


# The entire numerical loop above is the qualified runner, with an optional
# export of its in-memory engine. The API is restricted to the selected profile.
from datetime import date
from pathlib import Path
import json
import threading
from . import VERSION, STRATEGY_ID
from .calendar import required_sessions, session_day
from .data import load, digest, code_hash, atomic_json, OWN_ROOT

MODEL = 'HILEGA_V15_E08_20_20_OHLC_SIMULATION_V1'
_BUSY = threading.BoundedSemaphore(1)
MAX_CACHE = 16 * 1024 * 1024


def simulate(repo, day, path):
    if path not in PATHS:
        raise ValueError('INVALID_PRICE_PATH')
    if not session_day(day):
        raise ValueError('NON_TRADING_SESSION')
    previous = required_sessions(day)
    target = load(repo, day, source=None)
    warm = [(d, load(repo, d, source=None)) for d in previous]
    identity = dict(model=MODEL, strategy_version=VERSION, profile='20/20',
                    path=path, session_date=str(day), code_sha256=code_hash(),
                    target_sha256=digest(target),
                    warmup_sha256={str(d):digest(r) for d,r in warm})
    key = digest(identity)
    cache = Path(repo)/OWN_ROOT/'e08_ohlc_simulation'/VERSION/str(day)/path/(key+'.json')
    if cache.is_file() and not cache.is_symlink() and cache.stat().st_size <= MAX_CACHE:
        try:
            value = json.loads(cache.read_text())
            checksum = value.pop('result_sha256',None)
            if (value.get('identity') == identity and value.get('status') == 'COMPLETE'
                    and digest(value) == checksum):
                return dict(value,result_sha256=checksum)
        except (ValueError, OSError, AttributeError, TypeError):
            pass
    seed = [b for d,r in warm for b in bars(r,d)]
    equity = Equity()
    entries, engine = replay_session(day,target,seed,'20/20',path,equity,detail=True)
    # Keep complete native decisions for inspection. Modeled intrabar E08
    # exits are in trades (not fabricated as native boundary events).
    result = dict(model=MODEL, strategy_id=STRATEGY_ID, strategy_version=VERSION,
                  session_date=str(day), profile='20/20', price_path=path,
                  status='COMPLETE', identity=identity, cache_key=key,
                  observation_only=True, execution_enabled=False, recorded_live=False,
                  tick_continuity_verified=False, option_premiums_tested=False,
                  costs_included=False, lot_size=LOT,
                  summary=dict(equity.report(),entries_by_route=dict(entries)),
                  trades=engine.trades, audit=engine.audits,
                  warning='Modeled NIFTY spot points × 65 (not option P&L). Intraminute path assumption; no tick continuity, fees or slippage.')
    result['result_sha256'] = digest(result)
    if len(json.dumps(result,allow_nan=False).encode()) <= MAX_CACHE:
        atomic_json(cache,result)
    return result
