#!/usr/bin/env python3
"""OI-05 standalone research. Run from RB-ITOS-AI root; no broker or production changes."""
import ast
import csv
import json
import math
import shutil
from collections import defaultdict, Counter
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


MIN_DIFF = 1_000_000
def differences(chain,interval):
    return {float(k):float(v['PE'])-float(v['CE']) for k,v in chain.items() if float(k)%interval==0 and 'CE' in v and 'PE' in v}

def zones(diff,anchor):
    # Nearest qualifying level, NOT largest OI strike. Strict threshold as Phase 6.
    return (max((k for k,v in diff.items() if k<=anchor and v>MIN_DIFF),default=None),
            min((k for k,v in diff.items() if k>=anchor and v < -MIN_DIFF),default=None))

def transition(old,new,old_price,new_price,interval):
    """Require same paired strike universe; hold current price fixed for counterfactual."""
    if not old or old.keys()!=new.keys(): return None
    a=zones(old,old_price); b=zones(new,new_price); frozen=zones(old,new_price)
    # Both observed level shift and counterfactual shift must agree. The
    # destination strike must have crossed the qualification threshold;
    # this intentionally rejects price-only and mixed ambiguous shifts.
    up=(a[0] is not None and b[0] is not None and frozen[0] is not None
        and b[0]-a[0]>=interval and b[0]-frozen[0]>=interval
        and old[b[0]]<=MIN_DIFF<new[b[0]])
    down=(a[1] is not None and b[1] is not None and frozen[1] is not None
        and a[1]-b[1]>=interval and frozen[1]-b[1]>=interval
        and old[b[1]]>=-MIN_DIFF>new[b[1]])
    # Both-level variant permits a genuine shift caused by either the old
    # level losing qualification or the new level gaining it.
    res_up=(a[1] is not None and b[1] is not None and frozen[1] is not None
        and b[1]-a[1]>=interval and b[1]-frozen[1]>=interval
        and (old[frozen[1]] < -MIN_DIFF <= new[frozen[1]] or old[b[1]]>=-MIN_DIFF>new[b[1]]))
    sup_down=(a[0] is not None and b[0] is not None and frozen[0] is not None
        and a[0]-b[0]>=interval and frozen[0]-b[0]>=interval
        and (old[frozen[0]]>MIN_DIFF>=new[frozen[0]] or old[b[0]]<=MIN_DIFF<new[b[0]]))
    return dict(old_support=a[0],old_resistance=a[1],support=b[0],resistance=b[1],counterfactual_support=frozen[0],counterfactual_resistance=frozen[1],up=up,down=down,res_up=res_up,sup_down=sup_down)

def directional(b,p,side,require_oi):
    sign=1 if side=='CE' else -1
    if sign*(b['candle_close']-p['candle_close'])<=0 or sign*(b['candle_close']-b['candle_open'])<=0: return False
    if not require_oi: return True
    m=b['momentum_3m_lakh']
    return m is not None and sign*m>0 and b['oi_confirmation'].startswith('BULLISH' if side=='CE' else 'BEARISH')

def migration_candidates(ns,interval):
    bars=ns['bars']; chains=ns['levels']; result={v:[] for v in ("OI-06A","OI-06B","OI-06C","OI-06D")}; audit=[]; pending={}; prior=None; available=None
    for i,b in enumerate(bars):
        assert b['available']>=b['at']
        if i: assert b['at']-bars[i-1]['at']==timedelta(minutes=3)
        available=b['available'] if available is None else max(available,b['available'])
        # OI snapshot must be from the scoreboard's matched, valid observation.
        oid=b.get('observation_id',''); chain=chains.get(int(oid)) if str(oid).isdigit() else None
        current=differences(chain,interval) if chain else None
        if not current or b.get('oi_confirmation','') not in ('WAIT',) and not b.get('oi_confirmation','').startswith(('BULLISH','BEARISH')):
            pending={}; prior=None; continue
        if i==0 or prior is None:
            prior=current; continue
        p=bars[i-1]; tr=transition(prior,current,p['candle_close'],b['candle_close'],interval); prior=current
        if tr is None:
            pending={}; continue
        audit.append(dict(interval=interval,time=b['at'].isoformat(),available_at=available.isoformat(),**tr))
        if i==len(bars)-1: continue
        def emit(v,side,zone):
            sign=1 if side=='CE' else -1
            if zone is None or sign*(b['candle_close']-zone)<=0: return
            stop=zone-sign*BUFFER
            result[v].append(dict(interval=interval,setup=v,side=side,signal_time=b['at'].isoformat(),available_at=available.isoformat(),signal_spot=b['candle_close'],zone=zone,stop=stop,oi_momentum=b['momentum_3m_lakh'],confirmation=b['oi_confirmation']))
        next_pending={}
        for side,flag,level,both in [('CE','up','support','res_up'),('PE','down','resistance','sup_down')]:
            sign=1 if side=='CE' else -1; z=tr[level]
            old_pending=pending.get(side)
            if old_pending is not None and z is not None and sign*(z-old_pending)>=0 and directional(b,p,side,True):
                # Next candle must not reclaim the originally migrated level,
                # even intrabar (strict research rule).
                edge=b['candle_low'] if side=='CE' else b['candle_high']
                if sign*(edge-old_pending)>=0: emit('OI-06C',side,z)
            if tr[flag] and directional(b,p,side,False):
                emit('OI-06A',side,z)
                if directional(b,p,side,True):
                    emit('OI-06B',side,z); next_pending[side]=z
                    if tr[both]: emit('OI-06D',side,z)
        pending=next_pending
    return result,audit


PREVIOUS = ROOT / 'oi05-momentum-v1-20261213T071405744657'
OPT = ('OI-05B','OI-05D','OI-05E','OI-05F','OI-05G','OI-05H','OI-05I','OI-05J')
RULES.update({
 'OI-05E':'B; actual entry snapshot before 09:45 IST',
 'OI-05F':'B; actual entry snapshot before 10:00 IST',
 'OI-05G':'B; one executed entry per continuous confirmed OI direction; WAIT or opposite resets episode',
 'OI-05H':'B; after exit require both confirming bars to close strictly after last exit',
 'OI-05I':'B; stop entering for remainder of session after two consecutive completed net losses (100 INR cost)',
 'OI-05J':'B plus simultaneous OI-06B genuine migration, 50-point grid; retain B stop',
})

def episode_map(bars):
    result={}; prev=None; episode=0
    for b in bars:
        conf=b['oi_confirmation']; direction=next((x for x in ('BULLISH','BEARISH') if conf.startswith(x)),None)
        if direction!=prev: episode+=1
        result[b['at'].isoformat()]=episode
        prev=direction
    return result

def optimized_replay(ns,ss,rr,variant):
    # Single-signal replay is equivalent to the frozen loop if its lock is
    # carried forward, including unresolved exits. Never use future outcome
    # to admit a signal before the recorded exit.
    if variant in ('OI-05B','OI-05D','OI-05J'):
        return ns['simulate'](ss,rr)
    trades=[]; rejected=Counter(); lock=None; used=set(); streak=0
    episodes=episode_map(ns['bars'])
    for s in ss:
        avail=dt(s['available_at']); at=dt(s['signal_time'])
        if lock is not None and avail<=lock:
            rejected['POSITION_ALREADY_OPEN']+=1; continue
        if variant in ('OI-05E','OI-05F'):
            cutoff=at.replace(hour=9 if variant=='OI-05E' else 10,minute=45 if variant=='OI-05E' else 0,second=0,microsecond=0)
            from bisect import bisect_right
            j=bisect_right(ns['times'],avail)
            if avail>=cutoff or (j<len(ns['times']) and ns['times'][j]>=cutoff):
                rejected['OPENING_CUTOFF']+=1; continue
        if variant=='OI-05G' and episodes[s['signal_time']] in used:
            rejected['EPISODE_ALREADY_TRADED']+=1; continue
        if variant=='OI-05H' and lock is not None and at-timedelta(minutes=3)<=lock:
            rejected['FRESH_CONFIRMATION_REQUIRED']+=1; continue
        if variant=='OI-05I' and streak>=2:
            rejected['DAILY_LOSS_PAUSE']+=1; continue
        ts,rs=ns['simulate']([s],rr); rejected.update(rs)
        if rs.get('NO_VALID_EXIT_QUOTE') or rs.get('MISSING_SESSION_CLOSE_QUOTE'):
            lock=ns['times'][-1]; continue
        if not ts: continue
        assert len(ts)==1
        t=ts[0]; trades.append(t); lock=dt(t['exit_time'])
        used.add(episodes[s['signal_time']])
        net=D(str(t['gross_pnl']))-COST
        streak=streak+1 if net<0 else 0
    return trades,rejected

def main():
    assert BASE.is_dir() and PREVIOUS.is_dir(), 'Run from repository root with phases 6 and 8 completed'
    out=ROOT/('oi05-optimized-v1-'+datetime.now().strftime('%Y%m%dT%H%M%S%f')); out.mkdir()
    (out/'research_rules.json').write_text(json.dumps({v:RULES[v] for v in OPT},indent=2))
    olddaily=read(PREVIOUS/'oi05_daily_summary.csv'); oldtrades=read(PREVIOUS/'oi05_all_trades.csv')
    daily=[]; trades=[]; candidates=[]; checks=0
    print('Output:',out,flush=True)
    for date in DATES:
        folder=out/date; folder.mkdir(); ns=load_engine(date,folder)
        original=make_candidates(ns); migration,_=migration_candidates(ns,50)
        keys={(s['signal_time'],s['side']):dt(s['available_at']) for s in migration['OI-06B']}
        groups={v:[dict(s,setup=v) for s in original[v if v in ('OI-05B','OI-05D') else 'OI-05B']] for v in OPT}
        groups['OI-05J']=[dict(s,available_at=max(dt(s['available_at']),keys[(s['signal_time'],s['side'])]).isoformat()) for s in groups['OI-05J'] if (s['signal_time'],s['side']) in keys]
        for v,ss in groups.items():
            candidates.extend(dict(date=date,**s) for s in ss)
            for policy,rr in POLICIES:
                ts,rs=optimized_replay(ns,ss,rr,v)
                row=dict(date=date,variant=v,exit_policy=policy,signals=len(ss),rejected=json.dumps(dict(rs)),**metrics(ts))
                tagged=[dict(date=date,variant=v,exit_policy=policy,**t) for t in ts]
                if v in ('OI-05B','OI-05D'):
                    expected=[r for r in olddaily if (r['date'],r['variant'],r['exit_policy'])==(date,v,policy)]
                    assert len(expected)==1
                    assert all(str(row[k])==expected[0][k] for k in row if k!='rejected'),(date,v,policy,'summary parity')
                    assert dict(rs)==json.loads(expected[0]['rejected'])
                    assert canonical(tagged)==canonical([t for t in oldtrades if (t['date'],t['variant'],t['exit_policy'])==(date,v,policy)]),(date,v,policy,'trade parity')
                    checks+=1
                daily.append(row); trades.extend(tagged)
        print('SESSION PASS:',date,'96 tests;', {v:len(ss) for v,ss in groups.items()},flush=True)
        del ns
    assert len(daily)==480 and checks==120
    ranked=[]
    for v in OPT:
        for policy,_ in POLICIES:
            ds=[r for r in daily if r['variant']==v and r['exit_policy']==policy]
            ts=sorted([t for t in trades if t['variant']==v and t['exit_policy']==policy],key=lambda t:dt(t['exit_time']))
            r=dict(variant=v,exit_policy=policy,sessions=5,signals=sum(d['signals'] for d in ds),profitable_days=sum(D(d['modelled_net_pnl'])>0 for d in ds),losing_days=sum(D(d['modelled_net_pnl'])<0 for d in ds),no_trade_days=sum(d['trades']==0 for d in ds),**metrics(ts))
            peak=D(r['peak_pnl']); r['peak_retention_pct']=str(round(100*D(r['gross_pnl'])/peak,2)) if peak>0 else 'N/A'
            r['net_delta_vs_C09_E08']=str(D(r['modelled_net_pnl'])-D('17305'))
            r['net_delta_vs_C02_E08']=str(D(r['modelled_net_pnl'])-D('17682.50'))
            ranked.append(r)
    ranked.sort(key=lambda r:D(r['modelled_net_pnl']),reverse=True)
    for name,rows in [('candidates',candidates),('daily_summary',daily),('all_trades',trades),('ranked_summary',ranked)]: write(out/f'oi05_optimized_{name}.csv',rows)
    print('===== TOP 15 (NET PNL, NOT RISK RANK) ====='); [dump(r) for r in ranked[:15]]
    print('===== BEST PER VARIANT ====='); [dump(next(r for r in ranked if r['variant']==v)) for v in OPT]
    print('===== E08 COMPARISON ====='); [dump(r) for r in ranked if r['exit_policy']=='E08']
    print('===== TOP FOUR DAILY RESULTS =====')
    for r in ranked[:4]:
        for d in daily:
            if (d['variant'],d['exit_policy'])==(r['variant'],r['exit_policy']): dump(d)
    print('===== PHASE 11 COMPLETE =====')
    print('Total day-wise tests:',len(daily),'Aggregate variants:',len(ranked),'Phase 8 parity:',checks,'PASS')
    print('Output:',out,'\nResearch only. No live orders. Production unchanged.')

if __name__=='__main__': main()
