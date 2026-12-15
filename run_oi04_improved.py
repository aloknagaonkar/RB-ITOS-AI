#!/usr/bin/env python3
"""OI-04 research only. Run in RB-ITOS-AI. Standard library; frozen Phase 6 engine."""
import ast
import csv
import json
import shutil
from collections import defaultdict
from datetime import datetime, timedelta
from decimal import Decimal as D
from pathlib import Path

ROOT = Path('data/research/hilega-oi-v1')
BASE = ROOT / 'exit-optimization-v1-unified-20261213T065101346995'
DATES = [f'2026-12-{d:02d}' for d in range(7,12)]
VARIANTS = tuple('OI-04'+x for x in 'ABCDEF')
POLICIES = [(f'E{i:02d}', i+1 if i<=2 else f'E{i:02d}') for i in range(1,13)]
COST = D('100')
MIN_DIFF = 1_000_000
BUFFER = 5.0
CONTROL = 'OI-04_SUPPORT_BREAKDOWN'
RULES = {
 'OI-04A':'Unmodified original breakdown control',
 'OI-04B':'Next candle red and closes below original close and broken support',
 'OI-04C':'Next two completed candles both close below original support',
 'OI-04D':'Within next three candles, high within 10 points of broken support, red close below support and previous close; no intervening close reclaim',
 'OI-04E':'Next two candles both have bearish OI confirmation and negative momentum, remain below support, final close lower than original close',
 'OI-04F':'Original candle or next three: original support loses OI qualification and nearest qualified support shifts down at least one strike interval at fixed original-zone anchor; matched paired strikes; bearish OI and lower close; no close reclaim',
}

def read(path):
    with path.open(newline='') as f: return list(csv.DictReader(f))

def write(path, rows):
    if not rows: return
    fields=list(dict.fromkeys(k for r in rows for k in r))
    with path.open('w',newline='') as f:
        w=csv.DictWriter(f,fieldnames=fields); w.writeheader(); w.writerows(rows)

def dt(s):
    x=datetime.fromisoformat(s); assert x.tzinfo is not None; return x

def canonical(rows):
    return sorted(json.dumps({k:'' if v is None else str(v) for k,v in r.items()},sort_keys=True) for r in rows)

def dump(r): print(json.dumps(r,default=str,allow_nan=False),flush=True)

def load_engine(date,folder):
    original=BASE/date
    source=original/'run_exit_unified_session.py'
    assert source.is_file(),source
    shutil.copy2(original/'oi_price_aligned_3m.csv',folder/'oi_price_aligned_3m.csv')
    code=source.read_text(); tree=ast.parse(code)
    nodes=[n for n in ast.walk(tree) if isinstance(n,ast.Constant) and n.value==str(original)]
    assert len(nodes)==1,'Unexpected frozen path'
    code=code.replace(ast.get_source_segment(code,nodes[0]),repr(str(folder)),1)
    marker='print("\\n===== BACKTEST RESULTS =====")'
    assert code.count(marker)==1
    prefix=code.split(marker,1)[0]
    (folder/'frozen_engine_prefix.py').write_text(prefix)
    ns={'__name__':'__oi04_research__','__file__':str(source)}
    exec(compile(prefix,str(source),'exec'),ns)
    assert ns['DATE']==date and len(ns['bars'])==125 and ns['out']==folder
    return ns

def differences(chain, interval):
    return {float(k):float(v['PE'])-float(v['CE']) for k,v in chain.items()
            if float(k)%interval==0 and 'CE' in v and 'PE' in v}

def bearish(b):
    return (b['oi_confirmation'].startswith('BEARISH') and
            b['momentum_3m_lakh'] is not None and b['momentum_3m_lakh']<0)

def genuine_down(old,new,zone,interval):
    if not old or old.keys()!=new.keys() or zone not in old: return False
    before=max((k for k,v in old.items() if k<=zone and v>MIN_DIFF),default=None)
    after=max((k for k,v in new.items() if k<=zone and v>MIN_DIFF),default=None)
    return (before==zone and after is not None and zone-after>=interval
            and old[zone]>MIN_DIFF>=new[zone])

def make_candidates(ns,interval):
    bars=ns['bars']; bytime={b['at']:i for i,b in enumerate(bars)}
    original=[s for s in ns['all_signals'] if s['interval']==interval and s['setup']==CONTROL]
    result={v:[] for v in VARIANTS}; result['OI-04A']=original
    audit=[dict(variant='OI-04A',origin_time=s['signal_time'],**s) for s in original]
    seen=set()
    for i,b in enumerate(bars):
        assert b['available']>=b['at']
        if i: assert b['at']-bars[i-1]['at']==timedelta(minutes=3)
    def chain(b):
        oid=b.get('observation_id',''); raw=ns['levels'].get(int(oid)) if str(oid).isdigit() else None
        return differences(raw,interval) if raw else {}
    for s in original:
        i=bytime[dt(s['signal_time'])]; assert i>0
        origin=bars[i]; z=s['zone']; oc=origin['candle_close']; old=chain(bars[i-1]); done=set()
        def emit(v,j):
            if v in done: return
            done.add(v)
            b=bars[j]; available=max([dt(s['available_at']),bars[i-1]['available']]+[x['available'] for x in bars[i:j+1]])
            # The last session boundary cannot have a subsequent in-session fill.
            if j==len(bars)-1: return
            key=(v,b['at'],z)
            if key in seen: return
            seen.add(key)
            candidate=dict(interval=interval,setup=v,side='PE',signal_time=b['at'].isoformat(),available_at=available.isoformat(),signal_spot=b['candle_close'],zone=z,stop=z+BUFFER,oi_momentum=b['momentum_3m_lakh'],confirmation=b['oi_confirmation'])
            result[v].append(candidate)
            audit.append(dict(variant=v,origin_time=s['signal_time'],**candidate))
        for j in range(i,min(i+4,len(bars))):
            b=bars[j]; prev=bars[j-1]; c=b['candle_close']; k=j-i
            # Frozen broken zone; cancel pending candidates on close reclaim.
            if c>=z: break
            if k==1 and c<b['candle_open'] and c<oc: emit('OI-04B',j)
            if k==2:
                emit('OI-04C',j)
                if all(bearish(x) for x in bars[i+1:j+1]) and c<oc: emit('OI-04E',j)
            if k>=1 and abs(b['candle_high']-z)<=10 and c<b['candle_open'] and c<prev['candle_close']: emit('OI-04D',j)
            if bearish(b) and c<prev['candle_close'] and genuine_down(old,chain(b),z,interval): emit('OI-04F',j)
    for v in VARIANTS[1:]:
        result[v].sort(key=lambda s:(dt(s['available_at']),dt(s['signal_time']),s['zone']))
    return result,audit

def check_control(date,interval,policy,rr,ss,ts,rejected):
    summary=read(BASE/date/'oi_backtest_summary_v1.csv')
    old=read(BASE/date/'oi_backtest_trades_v1.csv')
    rows=[r for r in summary if r['setup']==CONTROL and int(r['interval'])==interval and r['rr']==str(rr)]
    assert len(rows)==1
    r=rows[0]
    assert len(ss)==int(r['signals']) and len(ts)==int(r['trades'])
    assert round(sum(t['gross_pnl'] for t in ts),2)==float(r['gross_pnl'])
    assert dict(rejected)==json.loads(r['rejected'])
    expected=[t for t in old if t['test_group']==CONTROL and int(t['interval'])==interval and t['rr']==str(rr)]
    assert canonical([dict(test_group=CONTROL,**t) for t in ts])==canonical(expected),(date,interval,policy)

def metrics(trades):
    vals=[D(str(t['gross_pnl'])) for t in trades]; gross=sum(vals,D(0)); net=gross-COST*len(vals)
    profit=sum((v for v in vals if v>0),D(0)); loss=-sum((v for v in vals if v<0),D(0))
    eq=high=dd=neq=nhigh=ndd=D(0)
    for v in vals:
        eq+=v; high=max(high,eq); dd=max(dd,high-eq)
        neq+=v-COST; nhigh=max(nhigh,neq); ndd=max(ndd,nhigh-neq)
    peak=sum((D(str(t['peak_pnl'])) for t in trades),D(0)); giveback=sum((D(str(t['giveback'])) for t in trades),D(0))
    return dict(trades=len(vals),wins=sum(v>0 for v in vals),net_wins=sum(v>COST for v in vals),losses=sum(v<0 for v in vals),win_rate_pct=round(100*sum(v>0 for v in vals)/len(vals),2) if vals else 0,gross_pnl=str(gross),modelled_net_pnl=str(net),gross_profit_factor=str(round(profit/loss,3)) if loss else ('INF' if profit else 'N/A'),closed_trade_drawdown=str(dd),modelled_net_drawdown=str(ndd),nifty_points=str(sum((D(str(t['nifty_points'])) for t in trades),D(0))),peak_pnl=str(peak),giveback=str(giveback),peak_retention_pct=str(round(100*gross/peak,2)) if peak>0 else 'N/A',quality_flagged_trades=sum(t['data_quality']!='SNAPSHOT_REPLAY' for t in trades))

def main():
    assert BASE.is_dir(),'Run from repository root with Phase 6 results'
    out=ROOT/('oi04-improved-v1-'+datetime.now().strftime('%Y%m%dT%H%M%S%f')); out.mkdir(exist_ok=False)
    (out/'research_rules.json').write_text(json.dumps(dict(rules=RULES,threshold_provider_units=MIN_DIFF,stop='original broken support + 5 spot points',cost=100,dates=DATES,intervals=[50,100],notes='Delayed signals replay at confirmation availability; original zone stays fixed; E11 midpoint uses actual confirmation candle; no production changes. Frozen simulator limitations retained.'),indent=2))
    daily=[]; trades=[]; candidates=[]; audit=[]; checks=0
    print('Output:',out,flush=True)
    for date in DATES:
        folder=out/date; folder.mkdir(); ns=load_engine(date,folder)
        for interval in (50,100):
            signals, a=make_candidates(ns,interval); audit.extend(dict(date=date,**r) for r in a)
            for v,ss in signals.items():
                candidates.extend(dict(date=date,**s) for s in ss)
                for policy,rr in POLICIES:
                    ts,rejected=ns['simulate'](ss,rr)
                    if v=="OI-04A":
                        check_control(date,interval,policy,rr,ss,ts,rejected); checks+=1
                    daily.append(dict(date=date,interval=interval,variant=v,exit_policy=policy,signals=len(ss),rejected=json.dumps(dict(rejected)),**metrics(ts)))
                    trades.extend(dict(date=date,variant=v,exit_policy=policy,**t) for t in ts)
            print('INTERVAL PASS:',date,interval,{v:len(s) for v,s in signals.items()},flush=True)
        del ns
    assert len(daily)==720 and checks==120
    assert len(trades)==sum(r['trades'] for r in daily)
    ranked=[]
    for interval in (50,100):
        for v in VARIANTS:
            for policy,_ in POLICIES:
                ds=[r for r in daily if (r['interval'],r['variant'],r['exit_policy'])==(interval,v,policy)]
                ts=sorted([t for t in trades if (t['interval'],t['variant'],t['exit_policy'])==(interval,v,policy)],key=lambda t:dt(t['exit_time']))
                r=dict(interval=interval,variant=v,exit_policy=policy,sessions=5,signals=sum(d['signals'] for d in ds),profitable_days=sum(D(d['modelled_net_pnl'])>0 for d in ds),losing_days=sum(D(d['modelled_net_pnl'])<0 for d in ds),no_trade_days=sum(d['trades']==0 for d in ds),**metrics(ts))
                r['net_delta_vs_C09_E08']=str(D(r['modelled_net_pnl'])-D('17305'))
                r['net_delta_vs_C02_E08']=str(D(r['modelled_net_pnl'])-D('17682.50'))
                r['net_delta_vs_C01_E02']=str(D(r['modelled_net_pnl'])-D('7684.25'))
                ranked.append(r)
    assert len(ranked)==144
    ranked.sort(key=lambda r:D(r['modelled_net_pnl']),reverse=True)
    opening=[s for s in candidates if dt(s['available_at']).hour==9 and dt(s['available_at']).minute<45]
    for name,rows in [('candidates',candidates),('daily_summary',daily),('all_trades',trades),('ranked_summary',ranked),('signal_origin_audit',audit),('opening_candidates',opening)]: write(out/f'oi04_improved_{name}.csv',rows)
    print('===== TOP 20 (NET PNL; NOT RISK RANK) ====='); [dump(r) for r in ranked[:20]]
    print('===== BEST PER VARIANT AND INTERVAL =====')
    for interval in (50,100):
        for v in VARIANTS: dump(next(r for r in ranked if r['interval']==interval and r['variant']==v))
    print('===== ORIGINAL CONTROL AND E08 COMPARISON ====='); [dump(r) for r in ranked if r['variant']=='OI-04A']; [dump(r) for r in ranked if r['exit_policy']=='E08']
    print('===== OPENING CANDIDATES (AVAILABLE BEFORE 09:45) =====')
    for date in DATES:
        for interval in (50,100):
            for v in VARIANTS:
                ss=[s for s in opening if s['date']==date and s['interval']==interval and s['setup']==v]
                dump(dict(date=date,interval=interval,variant=v,count=len(ss),first=ss[0]['signal_time'] if ss else None))
    print('===== TOP FOUR DAILY RESULTS =====')
    for r in ranked[:4]:
        for d in daily:
            if all(d[k]==r[k] for k in ('interval','variant','exit_policy')): dump(d)
    print('===== PHASE 10 COMPLETE ====='); print('Total day-wise tests:',len(daily),'Aggregate variants:',len(ranked),'Original OI-04 control parity:',checks,'PASS'); print('Output:',out,'\nResearch only. No live orders. Production unchanged.')

if __name__=='__main__': main()
