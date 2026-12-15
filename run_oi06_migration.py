#!/usr/bin/env python3
"""OI-06 research only. Run in RB-ITOS-AI. Standard library; frozen Phase 6 engine."""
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
VARIANTS = ('OI-06A','OI-06B','OI-06C','OI-06D')
POLICIES = [(f'E{i:02d}', i+1 if i<=2 else f'E{i:02d}') for i in range(1,13)]
COST = D('100')
MIN_DIFF = 1_000_000 # provider-reported units, provisional
BUFFER = 5.0
RULES = {
 'OI-06A':'Genuine upward support or downward resistance shift by at least one strike step; matching directional candle and close advance',
 'OI-06B':'A plus matching directional OI confirmation and signed momentum',
 'OI-06C':'B plus next completed candle holds migrated level or improves it, matching OI and another directional close; no intervening reclaim',
 'OI-06D':'B plus both support and resistance migrate in same direction on same transition; both changes genuine',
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
    ns={'__name__':'__oi06_research__','__file__':str(source)}
    exec(compile(prefix,str(source),'exec'),ns)
    assert ns['DATE']==date and len(ns['bars'])==125 and ns['out']==folder
    return ns

def check_controls(ns,date):
    summary=read(BASE/date/'oi_backtest_summary_v1.csv'); old=read(BASE/date/'oi_backtest_trades_v1.csv')
    count=0
    for group in ('ALL','C02','C09'):
        for interval in (50,100):
            ss=[s for s in ns['all_signals'] if s['interval']==interval and s['setup'] in ns['ENTRY_GROUPS'][group]]
            for rr in (3,'E08'):
                ts,rejected=ns['simulate'](ss,rr)
                rows=[r for r in summary if r['setup']==group and int(r['interval'])==interval and r['rr']==str(rr)]
                assert len(rows)==1
                r=rows[0]; assert len(ss)==int(r['signals']) and len(ts)==int(r['trades'])
                assert round(sum(t['gross_pnl'] for t in ts),2)==float(r['gross_pnl'])
                assert dict(rejected)==json.loads(r['rejected'])
                expected=[t for t in old if t['test_group']==group and int(t['interval'])==interval and t['rr']==str(rr)]
                assert canonical([dict(test_group=group,**t) for t in ts])==canonical(expected),(date,group,interval,rr)
                count+=1
    return count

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

def make_candidates(ns,interval):
    bars=ns['bars']; chains=ns['levels']; result={v:[] for v in VARIANTS}; audit=[]; pending={}; prior=None; available=None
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
    out=ROOT/('oi06-migration-v1-'+datetime.now().strftime('%Y%m%dT%H%M%S%f')); out.mkdir(exist_ok=False)
    (out/'research_rules.json').write_text(json.dumps(dict(rules=RULES,threshold_provider_units=MIN_DIFF,stop='migrated zone +/- 5 spot points',counterfactual='prior OI evaluated at current candle close; matched paired strikes; newly qualifying destination for primary migration',cost=100,dates=DATES,intervals=[50,100],reentry='every qualifying candle; one position at a time',notes='Strict experimental definition; not proof of writer activity. E06/E11 retain frozen reference semantics.'),indent=2))
    daily=[]; trades=[]; candidates=[]; audit=[]; checks=0
    print('Output:',out,flush=True)
    for date in DATES:
        folder=out/date; folder.mkdir(); ns=load_engine(date,folder); checks+=check_controls(ns,date)
        for interval in (50,100):
            signals, a=make_candidates(ns,interval); audit.extend(dict(date=date,**r) for r in a)
            for v,ss in signals.items():
                candidates.extend(dict(date=date,**s) for s in ss)
                for policy,rr in POLICIES:
                    ts,rejected=ns['simulate'](ss,rr)
                    daily.append(dict(date=date,interval=interval,variant=v,exit_policy=policy,signals=len(ss),rejected=json.dumps(dict(rejected)),**metrics(ts)))
                    trades.extend(dict(date=date,variant=v,exit_policy=policy,**t) for t in ts)
            print('INTERVAL PASS:',date,interval,{v:len(s) for v,s in signals.items()},flush=True)
        del ns
    assert len(daily)==480 and checks==60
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
    assert len(ranked)==96
    ranked.sort(key=lambda r:D(r['modelled_net_pnl']),reverse=True)
    opening=[s for s in candidates if dt(s['available_at']).hour==9 and dt(s['available_at']).minute<45]
    for name,rows in [('candidates',candidates),('daily_summary',daily),('all_trades',trades),('ranked_summary',ranked),('migration_audit',audit),('opening_candidates',opening)]: write(out/f'oi06_{name}.csv',rows)
    print('===== TOP 20 (NET PNL; NOT RISK RANK) ====='); [dump(r) for r in ranked[:20]]
    print('===== BEST PER VARIANT AND INTERVAL =====')
    for interval in (50,100):
        for v in VARIANTS: dump(next(r for r in ranked if r['interval']==interval and r['variant']==v))
    print('===== E08 COMPARISON ====='); [dump(r) for r in ranked if r['exit_policy']=='E08']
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
    print('===== PHASE 9 COMPLETE ====='); print('New day-wise tests:',len(daily),'Aggregate variants:',len(ranked),'Selected control parity:',checks,'PASS'); print('Output:',out,'\nResearch only. No live orders. Production unchanged.')

if __name__=='__main__': main()
