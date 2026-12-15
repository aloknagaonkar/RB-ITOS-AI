#!/usr/bin/env python3
"""Research-only OI-04 diagnostic; reads frozen Phase 6 CSVs, never contacts broker."""
import csv
import json
import math
from collections import Counter, defaultdict
from datetime import datetime, timedelta
from decimal import Decimal
from pathlib import Path
from statistics import mean, median

ROOT = Path('data/research/hilega-oi-v1')
BASE = ROOT / 'exit-optimization-v1-unified-20261213T065101346995'
ENTRY = ROOT / 'entry-combinations-v1-20261213T063258918703'
DATES = [f'2026-12-{d:02d}' for d in range(7, 12)]
SETUP = 'OI-04_SUPPORT_BREAKDOWN'
COST = Decimal('100')

def read(p):
    with p.open(newline='') as f:
        return list(csv.DictReader(f))

def write(p, rows):
    if not rows:
        return
    fields = list(dict.fromkeys(k for r in rows for k in r))
    with p.open('w', newline='') as f:
        w = csv.DictWriter(f, fieldnames=fields)
        w.writeheader(); w.writerows(rows)

def dt(s):
    x = datetime.fromisoformat(s)
    assert x.tzinfo is not None, s
    return x

def num(s):
    try:
        x = float(s)
        return x if math.isfinite(x) else None
    except (TypeError, ValueError):
        return None

def rnd(x):
    return round(x, 4) if x is not None else None

def key(r):
    return (r['date'], int(r['interval']), dt(r['signal_time']), r['setup'])

def dump(obj):
    print(json.dumps(obj, default=str, allow_nan=False), flush=True)


def main():
    assert BASE.is_dir() and ENTRY.is_dir(), 'Run from ~/RB-ITOS-AI with completed Phase 6 data'
    daily = read(BASE / 'unified_daily_summary.csv')
    trades = read(BASE / 'unified_all_trades.csv')
    assert len(daily) == 1800
    assert len(trades) == sum(int(r['trades']) for r in daily)
    controls = [r for r in daily if r['combination']=='C15' and r['exit_policy']=='E02']
    assert len(controls)==10
    assert {i:sum(int(r['signals']) for r in controls if int(r['interval'])==i) for i in (50,100)} == {50:14,100:7}, 'Unexpected OI04 baseline signal counts'
    out = ROOT / ('oi04-diagnostics-v1-' + datetime.now().strftime('%Y%m%dT%H%M%S%f'))
    out.mkdir(exist_ok=False)
    trade_index = defaultdict(list)
    isolated = [r for r in trades if r['combination']=='C15']
    for r in isolated:
        assert r['setup']==SETUP
        trade_index[(key(r),r['exit_policy'])].append(r)
    assert all(len(v)==1 for v in trade_index.values()), 'Duplicate trade per signal/policy'
    diagnostics=[]; policy_details=[]
    for date in DATES:
        folder=BASE/date
        bars=read(folder/'oi_price_aligned_3m.csv')
        assert len(bars)==125
        for r in bars:
            r['_at']=dt(r['time']); r['_available']=dt(r['decision_available_at'])
            for k in ('candle_open','candle_high','candle_low','candle_close','momentum_3m_lakh'):
                r[k]=num(r[k])
            o,h,l,c=(r['candle_'+k] for k in ('open','high','low','close'))
            assert all(v is not None for v in (o,h,l,c)) and l<=min(o,c)<=max(o,c)<=h
            assert r['_available']>=r['_at']
        assert all(b['_at']-a['_at']==timedelta(minutes=3) for a,b in zip(bars,bars[1:]))
        by_time={r['_at']:i for i,r in enumerate(bars)}
        candidates_path=ENTRY/date/'oi_entry_candidates_v1.csv'
        if not candidates_path.exists():
            candidates_path=folder/'oi_entry_candidates_v1.csv'
        candidates=[dict(r,date=date) for r in read(candidates_path) if r['setup']==SETUP]
        for s in candidates:
            k=key(s); i=by_time[k[2]]; b=bars[i]; prev=bars[i-1] if i else None
            assert s['side']=='PE'
            zone=float(s['zone']); stop=float(s['stop']); close=b['candle_close']; span=b['candle_high']-b['candle_low']
            available=dt(s['available_at'])
            assert available>=b['_available'], (date,s['signal_time'],'signal before evidence')
            later=bars[i+1:]
            row={'date':date,'interval':k[1],'setup':SETUP,'signal_time':s['signal_time'],'available_at':s['available_at'], 'zone':zone,'stop':stop,'signal_close':close,'signal_delay_seconds':rnd((available-b['_at']).total_seconds()),'body_pct':rnd(100*abs(close-b['candle_open'])/span) if span else None,'lower_wick_pct':rnd(100*(min(close,b['candle_open'])-b['candle_low'])/span) if span else None,'break_distance':rnd(zone-close),'previous_close':prev['candle_close'] if prev else None,'oi_momentum_lakh':b['momentum_3m_lakh'],'oi_confirmation':b['oi_confirmation']}
            # Forward candle outcomes are retrospective labels, never entry filters.
            for n in (1,2,3,5):
                h=f'{n*3}m'; window=later[:n]; complete=len(window)==n
                row[f'followthrough_{h}']=rnd(close-window[-1]['candle_close']) if complete else None
                row[f'mfe_{h}']=rnd(max(0,close-min(x['candle_low'] for x in window))) if complete else None
                row[f'mae_{h}']=rnd(max(0,max(x['candle_high'] for x in window)-close)) if complete else None
                row[f'reclaim_{h}']=int(any(x['candle_close']>=zone for x in window)) if complete else None
                row[f'bearish_oi_count_{h}']=sum(x['oi_confirmation'].startswith('BEARISH') for x in window) if complete else None
                row[f'forward_evidence_available_{h}']=max(x['_available'] for x in window).isoformat() if complete else None
            row['next_candle_oi']=later[0]['oi_confirmation'] if later else None
            row['next_candle_close']=later[0]['candle_close'] if later else None
            for policy in [f'E{n:02d}' for n in range(1,13)]:
                matches=trade_index.get((k,policy),[])
                row[policy+'_gross']=matches[0]['gross_pnl'] if matches else None
                row[policy+'_exit']=matches[0]['exit_reason'] if matches else 'NOT_EXECUTED_OR_NOT_REPORTED'
                if matches:
                    t=matches[0]
                    policy_details.append(dict(t, diagnostic_body_pct=row['body_pct'],diagnostic_break_distance=row['break_distance'],diagnostic_reclaim_3m=row['reclaim_3m'],diagnostic_followthrough_15m=row['followthrough_15m']))
            diagnostics.append(row)
    assert len(diagnostics)==21
    assert len({key(r) for r in diagnostics})==21
    assert len(policy_details)==len(isolated), 'Some trades did not match candidates'
    diagnostics.sort(key=lambda r:(r['date'],r['signal_time'],r['interval']))
    write(out/'oi04_signal_diagnostics.csv',diagnostics)
    write(out/'oi04_policy_trade_details.csv',policy_details)
    summaries=[]
    for interval in (50,100):
        rows=[r for r in diagnostics if r['interval']==interval]
        for policy in [f'E{n:02d}' for n in range(1,13)]:
            ts=[t for t in isolated if int(t['interval'])==interval and t['exit_policy']==policy]
            vals=[Decimal(t['gross_pnl']) for t in ts]
            gross=sum(vals,Decimal(0)); net=gross-COST*len(vals)
            summaries.append({'interval':interval,'policy':policy,'signals':len(rows),'trades':len(ts),'wins':sum(v>0 for v in vals),'losses':sum(v<0 for v in vals),'gross':str(gross),'modelled_net':str(net),'exit_reasons':json.dumps(dict(Counter(t['exit_reason'] for t in ts))), 'quality_flagged':sum(t['data_quality']!='SNAPSHOT_REPLAY' for t in ts)})
    write(out/'oi04_exit_comparison.csv',summaries)
    # Descriptive associations only; no claims of counterfactual strategy profitability.
    cohorts=[]
    for interval in (50,100):
        subset=[r for r in diagnostics if r['interval']==interval]
        for policy in ('E02','E08'):
            for label, predicate in [('ALL',lambda r:True),('GROSS_WIN',lambda r:Decimal(r[policy+'_gross'])>0),('GROSS_LOSS',lambda r:Decimal(r[policy+'_gross'])<0)]:
                rows=[r for r in subset if r[policy+'_gross'] is not None and predicate(r)]
                result={'interval':interval,'policy':policy,'cohort':label,'count':len(rows)}
                for field in ('body_pct','lower_wick_pct','break_distance','oi_momentum_lakh','followthrough_3m','followthrough_6m','followthrough_9m','followthrough_15m','mfe_15m','mae_15m','reclaim_3m','reclaim_6m','reclaim_15m','bearish_oi_count_15m'):
                    xs=[r[field] for r in rows if r[field] is not None]
                    result[field+'_mean']=rnd(mean(xs)) if xs else None
                    result[field+'_n']=len(xs)
                cohorts.append(result)
    write(out/'oi04_cohort_diagnostics.csv',cohorts)
    print('===== OI04 SIGNALS (50/100 SEPARATE; MAY OVERLAP) =====')
    for r in diagnostics:
        dump({k:r[k] for k in ('date','interval','signal_time','zone','body_pct','lower_wick_pct','break_distance','oi_momentum_lakh','oi_confirmation','reclaim_3m','reclaim_6m','followthrough_15m','mfe_15m','mae_15m','E02_gross','E02_exit','E08_gross','E08_exit')})
    print('===== ALL 12 EXIT POLICIES / BOTH INTERVALS =====')
    for r in sorted(summaries,key=lambda r:(r['interval'],-Decimal(r['modelled_net']))): dump(r)
    print('===== WIN/LOSS COHORTS =====')
    for r in cohorts: dump(r)
    print('===== 9 AND 10 DECEMBER =====')
    for r in diagnostics:
        if r['date'] in ('2026-12-09','2026-12-10'): dump(r)
    print('===== PHASE 7 DIAGNOSTIC COMPLETE =====')
    print('Signals:',len(diagnostics),'Policy trade records:',len(policy_details),'Policy variants:',len(summaries))
    print('Output:',out)
    print('Forward labels are retrospective, measured from signal close, not executable trade returns.')
    print('No strategy filters tuned, no live orders, no production changes.')

if __name__=='__main__':
    main()
