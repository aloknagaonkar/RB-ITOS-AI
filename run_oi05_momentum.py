#!/usr/bin/env python3
"""OI-05 standalone research. Run from RB-ITOS-AI root; no broker or production changes."""
import ast
import csv
import json
import math
import shutil
from collections import defaultdict
from datetime import datetime, timedelta
from decimal import Decimal as D
from pathlib import Path

ROOT = Path('data/research/hilega-oi-v1')
BASE = ROOT / 'exit-optimization-v1-unified-20261213T065101346995'
DATES = [f'2026-12-{d:02d}' for d in range(7, 12)]
VARIANTS = ('OI-05A', 'OI-05B', 'OI-05C', 'OI-05D')
POLICIES = [(f'E{i:02d}', i+1 if i <= 2 else f'E{i:02d}') for i in range(1, 13)]
COST = D('100')
BUFFER = 5.0
RULES = {
    'OI-05A': 'Confirmed directional OI; matching candle colour; close advances versus previous close',
    'OI-05B': 'A plus two consecutive directional closes and matching OI confirmation on both bars',
    'OI-05C': 'A plus close beyond previous candle high (CE) or low (PE)',
    'OI-05D': 'B plus close beyond both preceding highs (CE) or lows (PE)',
}

def read(path):
    with path.open(newline='') as f:
        return list(csv.DictReader(f))

def write(path, rows):
    if not rows:
        return
    fields = list(dict.fromkeys(k for r in rows for k in r))
    with path.open('w', newline='') as f:
        w = csv.DictWriter(f, fieldnames=fields)
        w.writeheader(); w.writerows(rows)

def dt(s):
    x = datetime.fromisoformat(s)
    assert x.tzinfo is not None
    return x

def serial(row):
    return {k: '' if v is None else str(v) for k,v in row.items()}

def canonical(rows):
    return sorted(json.dumps(serial(r), sort_keys=True) for r in rows)

def dump(row):
    print(json.dumps(row, default=str, allow_nan=False), flush=True)

def classify(bars, i):
    """Only completed current/prior bars; no subsequent candle access."""
    if i < 1:
        return None, ()
    b, p = bars[i], bars[i-1]
    confirmation = b['oi_confirmation']
    if confirmation.startswith('BULLISH'):
        side, sign, label = 'CE', 1, 'BULLISH'
    elif confirmation.startswith('BEARISH'):
        side, sign, label = 'PE', -1, 'BEARISH'
    else:
        return None, ()
    c = b['candle_close']; pc = p['candle_close']
    momentum = b['momentum_3m_lakh']
    if momentum is None or sign * momentum <= 0:
        return None, ()
    if sign * (c - b['candle_open']) <= 0 or sign * (c - pc) <= 0:
        return None, ()
    result = ['OI-05A']
    two = (i >= 2 and p['oi_confirmation'].startswith(label)
           and p['momentum_3m_lakh'] is not None
           and sign * p['momentum_3m_lakh'] > 0
           and sign * (pc - bars[i-2]['candle_close']) > 0)
    edge = 'candle_high' if side == 'CE' else 'candle_low'
    if two:
        result.append('OI-05B')
    if sign * (c - p[edge]) > 0:
        result.append('OI-05C')
    if two and all(sign * (c - x[edge]) > 0 for x in bars[i-2:i]):
        result.append('OI-05D')
    return side, tuple(result)

def load_engine(date, folder):
    original = BASE / date
    source = original / 'run_exit_unified_session.py'
    assert source.is_file(), source
    shutil.copy2(original/'oi_price_aligned_3m.csv', folder/'oi_price_aligned_3m.csv')
    code = source.read_text()
    tree = ast.parse(code)
    paths = [n for n in ast.walk(tree) if isinstance(n, ast.Constant) and n.value == str(original)]
    assert len(paths) == 1, 'Unexpected frozen output path'
    # Use the original loader, indicators, entry generator and simulator, but not
    # its final full-grid execution loop. Redirect all its research output first.
    code = code.replace(ast.get_source_segment(code, paths[0]), repr(str(folder)), 1)
    marker = 'print("\\n===== BACKTEST RESULTS =====")'
    assert code.count(marker) == 1, 'Unexpected frozen engine execution marker'
    prefix = code.split(marker, 1)[0]
    assert 'def simulate(' in prefix and 'ENTRY_GROUPS' in prefix
    (folder/'frozen_engine_prefix.py').write_text(prefix)
    ns = {'__name__': '__oi05_research__', '__file__': str(source)}
    exec(compile(prefix, str(source), 'exec'), ns)
    assert ns['DATE'] == date and len(ns['bars']) == 125
    assert ns['out'] == folder
    return ns

def check_controls(ns, date):
    old_summary = read(BASE/date/'oi_backtest_summary_v1.csv')
    old_trades = read(BASE/date/'oi_backtest_trades_v1.csv')
    count = 0
    for group in ('ALL','C02','C09'):
        for interval in (50,100):
            candidates = [s for s in ns['all_signals'] if s['interval']==interval and s['setup'] in ns['ENTRY_GROUPS'][group]]
            for rr in (3,'E08'):
                trades, rejected = ns['simulate'](candidates,rr)
                old = [r for r in old_summary if r['setup']==group and int(r['interval'])==interval and r['rr']==str(rr)]
                assert len(old)==1
                r = old[0]
                assert len(candidates)==int(r['signals']) and len(trades)==int(r['trades'])
                assert round(sum(t['gross_pnl'] for t in trades),2)==float(r['gross_pnl'])
                assert dict(rejected)==json.loads(r['rejected'])
                expected = [t for t in old_trades if t['test_group']==group and int(t['interval'])==interval and t['rr']==str(rr)]
                assert canonical([dict(test_group=group,**t) for t in trades])==canonical(expected), (date,group,interval,rr,'trade parity')
                count += 1
    return count

def make_candidates(ns):
    bars = ns['bars']; result = {v:[] for v in VARIANTS}
    available = None
    for i,b in enumerate(bars):
        assert b['available'] >= b['at']
        if i:
            assert b['at']-bars[i-1]['at']==timedelta(minutes=3)
        # Prefix max respects simultaneous/delayed predecessor evidence.
        available = b['available'] if available is None else max(available,b['available'])
        if i==len(bars)-1:
            continue  # never enter on the final 15:30 boundary
        side, variants = classify(bars,i)
        if not variants:
            continue
        # No OI strike zone prerequisite. Freeze signal-candle extreme as
        # structural reference; same 5-point buffer as Phase 6.
        zone = b['candle_low'] if side=='CE' else b['candle_high']
        stop = zone-BUFFER if side=='CE' else zone+BUFFER
        for v in variants:
            result[v].append(dict(interval=0, setup=v, side=side,
                signal_time=b['at'].isoformat(), available_at=available.isoformat(),
                signal_spot=b['candle_close'], zone=zone, stop=stop,
                oi_momentum=b['momentum_3m_lakh'], confirmation=b['oi_confirmation']))
    return result

def metrics(trades):
    vals = [D(str(t['gross_pnl'])) for t in trades]
    gross = sum(vals,D(0)); net = gross-COST*len(vals)
    profit=sum((v for v in vals if v>0),D(0)); loss=-sum((v for v in vals if v<0),D(0))
    eq=high=dd=neq=nhigh=ndd=D(0)
    for v in vals:
        eq+=v; high=max(high,eq); dd=max(dd,high-eq)
        neq+=v-COST; nhigh=max(nhigh,neq); ndd=max(ndd,nhigh-neq)
    return dict(trades=len(vals), wins=sum(v>0 for v in vals), losses=sum(v<0 for v in vals),
        net_wins=sum(v>COST for v in vals), win_rate_pct=round(100*sum(v>0 for v in vals)/len(vals),2) if vals else 0,
        gross_pnl=str(gross), modelled_net_pnl=str(net), gross_profit_factor=str(round(profit/loss,3)) if loss else ('INF' if profit else 'N/A'),
        closed_trade_drawdown=str(dd), modelled_net_drawdown=str(ndd),
        nifty_points=str(sum((D(str(t['nifty_points'])) for t in trades),D(0))),
        peak_pnl=str(sum((D(str(t['peak_pnl'])) for t in trades),D(0))),
        giveback=str(sum((D(str(t['giveback'])) for t in trades),D(0))),
        quality_flagged_trades=sum(t['data_quality']!='SNAPSHOT_REPLAY' for t in trades))

def main():
    assert BASE.is_dir(), 'Run from ~/RB-ITOS-AI with completed Phase 6 results'
    out = ROOT / ('oi05-momentum-v1-'+datetime.now().strftime('%Y%m%dT%H%M%S%f'))
    out.mkdir(exist_ok=False)
    (out/'research_rules.json').write_text(json.dumps(dict(rules=RULES, stop='signal candle extreme +/- 5 NIFTY points', interval=0, interval_meaning='no strike-level grid; original ATM contract selection retained', cost=100, signal_cadence='every qualifying completed candle, one position at a time', dates=DATES),indent=2))
    daily=[]; trades=[]; candidates=[]; checks=0
    print('Output:',out,flush=True)
    for date in DATES:
        folder=out/date; folder.mkdir()
        ns=load_engine(date,folder)
        checks+=check_controls(ns,date)
        signals=make_candidates(ns)
        for variant, ss in signals.items():
            for s in ss: candidates.append(dict(date=date,**s))
            for policy,rr in POLICIES:
                ts,rejected=ns['simulate'](ss,rr)
                daily.append(dict(date=date,variant=variant,exit_policy=policy,signals=len(ss),rejected=json.dumps(dict(rejected)),**metrics(ts)))
                trades.extend(dict(date=date,variant=variant,exit_policy=policy,**t) for t in ts)
        print('SESSION PASS:',date,'48 new variants; 12 control parity checks;', {v:len(s) for v,s in signals.items()},flush=True)
        del ns
    assert len(daily)==240 and checks==60
    assert len(trades)==sum(r['trades'] for r in daily)
    ranked=[]
    for variant in VARIANTS:
        for policy,_ in POLICIES:
            ds=[r for r in daily if r['variant']==variant and r['exit_policy']==policy]
            ts=sorted([t for t in trades if t['variant']==variant and t['exit_policy']==policy],key=lambda t:dt(t['exit_time']))
            ranked.append(dict(variant=variant,exit_policy=policy,sessions=5,signals=sum(r['signals'] for r in ds),profitable_days=sum(D(r['modelled_net_pnl'])>0 for r in ds),losing_days=sum(D(r['modelled_net_pnl'])<0 for r in ds),no_trade_days=sum(r['trades']==0 for r in ds),**metrics(ts)))
    ranked.sort(key=lambda r:D(r['modelled_net_pnl']),reverse=True)
    write(out/'oi05_candidates.csv',candidates); write(out/'oi05_daily_summary.csv',daily)
    write(out/'oi05_all_trades.csv',trades); write(out/'oi05_ranked_summary.csv',ranked)
    opening=[s for s in candidates if dt(s['signal_time']).hour==9 and dt(s['signal_time']).minute<45]
    write(out/'oi05_opening_candidates.csv',opening)
    print('===== TOP 15 ====='); [dump(r) for r in ranked[:15]]
    print('===== BEST PER VARIANT =====')
    for v in VARIANTS: dump(next(r for r in ranked if r['variant']==v))
    print('===== E08 FOR ALL VARIANTS ====='); [dump(r) for r in ranked if r['exit_policy']=='E08']
    print('===== OPENING CANDIDATES (before 09:45 IST) =====')
    for date in DATES:
        for v in VARIANTS:
            ss=[s for s in opening if s['date']==date and s['setup']==v]
            dump(dict(date=date,variant=v,count=len(ss),first=ss[0]['signal_time'] if ss else None))
    print('===== TOP FOUR DAILY RESULTS =====')
    for r in ranked[:4]:
        for d in daily:
            if d['variant']==r['variant'] and d['exit_policy']==r['exit_policy']: dump(d)
    print('===== PHASE 8 OI-05 COMPLETE =====')
    print('New day-wise tests:',len(daily),'Aggregate variants:',len(ranked),'Selected control parity:',checks,'PASS')
    print('Output:',out,'\nResearch only. No live orders. Production unchanged.')

if __name__=='__main__':
    main()
