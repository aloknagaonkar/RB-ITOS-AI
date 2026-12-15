#!/usr/bin/env python3
"""Phase 12: research-only combined lifecycle; run from RB-ITOS-AI root.
Requires previously executed phase 6, 9, 10, 11 scripts in repository root.
"""
import csv, json
from collections import Counter
from bisect import bisect_right
from datetime import datetime
from decimal import Decimal as D
from pathlib import Path
import run_oi05_optimized as opt
import run_oi04_improved as brk
import run_oi06_migration as mig

ROOT=opt.ROOT; BASE=opt.BASE; COST=opt.COST
COMBOS={'U01':(), 'U02':('01',), 'U03':('04',), 'U04':('05',), 'U05':('06',),
        'U06':('04','05'), 'U07':('04','06'), 'U08':('05','06'),
        'U09':('04','05','06'), 'U10':('01','04','05','06')}
MODES=('M01','M02','M03')
# M01 uses all E08; M02/M03 use the shortlisted alternative configurations.
# Both modes keep original C09 and OI01 exits at E08.
PRIORITY={'02':0,'03':0,'01':0,'04':2,'05':3,'06':4}

def family(s): return s['setup'][3:5]
def rr_for(s,mode):
    return {'04':'E11','06':'E06'}.get(family(s),'E08') if mode!='M01' else 'E08'

def replay(ns,signals,mode):
    trades=[]; rejected=Counter(); decisions=[]; lock=None; owner=None; streak=0
    # stable input order retains the frozen original engine's same-time priority.
    ordered=sorted(signals,key=lambda s:(opt.dt(s['available_at']),opt.dt(s['signal_time']),PRIORITY[family(s)]))
    for s in ordered:
        at=opt.dt(s['available_at']); rr=rr_for(s,mode); reason=None; blocker=''
        if lock is not None and at<=lock:
            reason='POSITION_ALREADY_OPEN'; blocker=owner or ''
        elif family(s)=='05':
            cutoff=at.replace(hour=9,minute=45,second=0,microsecond=0)
            j=bisect_right(ns['times'],at)
            if at>=cutoff or (j<len(ns['times']) and ns['times'][j]>=cutoff): reason='OPENING_CUTOFF'
        if reason is None and mode=='M03' and streak>=2: reason='DAILY_LOSS_PAUSE'
        if reason is None:
            ts,rs=ns['simulate']([s],rr)
            if rs:
                assert not ts and sum(rs.values())==1, (s,rs,ts)
                reason=next(iter(rs))
                if reason in ('NO_VALID_EXIT_QUOTE','MISSING_SESSION_CLOSE_QUOTE'):
                    lock=ns['times'][-1]; owner=s['setup']
            else:
                assert len(ts)==1,(s,ts,rs)
                t=ts[0]; lock=opt.dt(t['exit_time']); owner=s['setup']; trades.append(t)
                streak=streak+1 if D(str(t['gross_pnl']))-COST<0 else 0
        if reason: rejected[reason]+=1
        decisions.append(dict(**s,selected_exit=rr,decision=reason or 'EXECUTED',blocked_by=blocker))
    return trades,rejected,decisions

def parity(ns,date,group,signals,ts,rs):
    old=opt.read(BASE/date/'oi_backtest_summary_v1.csv')
    expected=[r for r in old if r['setup']==group and r['interval']=='50' and r['rr']=='E08']
    assert len(expected)==1
    r=expected[0]; assert int(r['signals'])==len(signals) and int(r['trades'])==len(ts)
    assert dict(rs)==json.loads(r['rejected']), (date,group,rs,r['rejected'])
    oldt=opt.read(BASE/date/'oi_backtest_trades_v1.csv')
    assert opt.canonical([dict(test_group=group,**t) for t in ts])==opt.canonical([t for t in oldt if t['test_group']==group and t['interval']=='50' and t['rr']=='E08']), (date,group,'trade parity')

def key(s): return (s['setup'],s['signal_time'],s['side'],float(s['zone']))

def main():
    assert BASE.is_dir(), 'Run from repository root'
    out=ROOT/('oi-combined-v1-'+datetime.now().strftime('%Y%m%dT%H%M%S%f'));out.mkdir()
    rules=dict(combinations=COMBOS,modes={'M01':'all E08; 04C 50; 06C 50','M02':'E08 core/opening; 04D 100 E11; 06C 100 E06','M03':'M02 plus global session pause after two consecutive net losses'}, note='M02 changes entry variants/intervals as well as exits; not a pure exit comparison. No parallel positions. OI05 actual entry before 09:45. Core 50-point signals first on exact time ties. All variants experimental.',cost=100,priority=PRIORITY)
    (out/'research_rules.json').write_text(json.dumps(rules,indent=2))
    daily=[]; alltrades=[]; decisions=[]; candidates=[]; displaced=[]; checks=0
    print('Output:',out,flush=True)
    for date in opt.DATES:
        folder=out/date;folder.mkdir();ns=opt.load_engine(date,folder)
        orig=[s for s in ns['all_signals'] if s['interval']==50]
        base=[s for s in orig if family(s) in ('02','03')]
        one=[s for s in orig if family(s)=='01']
        b50,_=brk.make_candidates(ns,50);b100,_=brk.make_candidates(ns,100)
        m50,_=mig.make_candidates(ns,50);m100,_=mig.make_candidates(ns,100)
        opening=[dict(s,setup='OI-05E') for s in opt.make_candidates(ns)['OI-05B']]
        # For baseline parity, original same-time ordering (including OI01) is preserved.
        for mode in MODES:
            extra={'01':one,'04':b50['OI-04C'] if mode=='M01' else b100['OI-04D'], '05':opening,'06':m50['OI-06C'] if mode=='M01' else m100['OI-06C']}
            for combo,add in COMBOS.items():
                ss=[s for s in orig if family(s) in (('01','02','03') if '01' in add else ('02','03'))]
                for f in add:
                    if f!='01':ss.extend(extra[f])
                ts,rs,ds=replay(ns,ss,mode)
                if mode in ('M01','M02') and combo in ('U01','U02'):
                    parity(ns,date,'C09' if combo=='U01' else 'C02',ss,ts,rs);checks+=1
                daily.append(dict(date=date,combination=combo,mode=mode,signals=len(ss),rejected=json.dumps(dict(rs)),**opt.metrics(ts)))
                alltrades.extend(dict(date=date,combination=combo,mode=mode,**t) for t in ts)
                decisions.extend(dict(date=date,combination=combo,mode=mode,**d) for d in ds)
                candidates.extend(dict(date=date,combination=combo,mode=mode,**s) for s in ss)
        # Compare actual executed baseline signals, rather than add independent P&L.
        control=[t for t in alltrades if t['date']==date and t['combination']=='U01' and t['mode']=='M01']
        for mode in MODES:
            for combo in COMBOS:
                current={key(t) for t in alltrades if t['date']==date and t['combination']==combo and t['mode']==mode}
                lookup={key(d):d for d in decisions if d['date']==date and d['combination']==combo and d['mode']==mode}
                for t in control:
                    if key(t) not in current:
                        d=lookup.get(key(t),{})
                        displaced.append(dict(date=date,combination=combo,mode=mode,setup=t['setup'],signal_time=t['signal_time'],baseline_gross=t['gross_pnl'],reason=d.get('decision','NOT_FOUND'),blocked_by=d.get('blocked_by','')))
        print('SESSION PASS',date,'30 tests; controls cumulative',checks,flush=True)
        del ns
    assert len(daily)==150 and checks==20
    ranked=[]
    for mode in MODES:
        for combo in COMBOS:
            ds=[d for d in daily if (d['mode'],d['combination'])==(mode,combo)]
            ts=sorted([t for t in alltrades if (t['mode'],t['combination'])==(mode,combo)],key=lambda t:opt.dt(t['exit_time']))
            r=dict(combination=combo,mode=mode,sessions=5,signals=sum(d['signals'] for d in ds),profitable_days=sum(D(d['modelled_net_pnl'])>0 for d in ds),losing_days=sum(D(d['modelled_net_pnl'])<0 for d in ds),no_trade_days=sum(d['trades']==0 for d in ds),**opt.metrics(ts))
            peak=D(r['peak_pnl']);r['peak_retention_pct']=str(round(100*D(r['gross_pnl'])/peak,2)) if peak>0 else 'N/A'
            r['delta_vs_C09']=str(D(r['modelled_net_pnl'])-D('17305'));r['delta_vs_C02']=str(D(r['modelled_net_pnl'])-D('17682.50'))
            r['displaced_C09_trades']=sum(x['combination']==combo and x['mode']==mode for x in displaced)
            ranked.append(r)
    ranked.sort(key=lambda r:D(r['modelled_net_pnl']),reverse=True)
    for name,rows in [('daily_summary',daily),('all_trades',alltrades),('candidates',candidates),('decisions',decisions),('displaced_core',displaced),('ranked_summary',ranked)]:opt.write(out/f'combined_{name}.csv',rows)
    print('===== ALL 30 CONFIGURATIONS (NET PNL, NOT RISK RANK) =====');[opt.dump(r) for r in ranked]
    print('===== TOP FIVE DAILY RESULTS =====')
    for r in ranked[:5]:
        for d in daily:
            if (d['combination'],d['mode'])==(r['combination'],r['mode']):opt.dump(d)
    print('===== PHASE 12 COMPLETE =====');print('150 tests; 30 aggregate; 20 baseline parity PASS; output:',out)
    print('Research only. No production changes or live orders.')

if __name__=='__main__':main()
