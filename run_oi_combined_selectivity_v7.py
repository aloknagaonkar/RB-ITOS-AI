#!/usr/bin/env python3
"""Executed-fill overlay research only; no candidate replay or live actions."""
import argparse, json
from collections import defaultdict, Counter
from datetime import datetime, timezone
from decimal import Decimal as D
from pathlib import Path
import run_oi_recorded_dna_v4 as v
import run_oi_entry_risk_v6 as riskmod
ROOT=v.ROOT
SOURCE=ROOT/'entry-risk-v6-20261214T182625943543'
PORTFOLIOS={
 'CORE75':{'K13':75,'P07':75,'P01':75},
 'CORE30_50':{'K13':30,'P07':50,'P01':75},
 'CORE_PLUS':{'K13':75,'P07':75,'P01':75,'C07':75,'C04':75,'C03':75,'C06':75},
 'HIST_CHALLENGERS':{'Q07':None,'K12':75,'K11':75},
}
POLICIES=('ONE','TWO','TWO_FRESH','TWO_FRESH_STOP_LOSS','TWO_FRESH_STOP_WIN')

def eligible(r,cap):
    return v.safe(r) and (cap is None or riskmod.eligible(r,cap)) and riskmod.risk(r) is not None and riskmod.risk(r)>0

def choose(rows, routes, policy):
    priority={s:i for i,s in enumerate(routes)}
    rows=sorted((r for r in rows if r['test_id'] in routes),key=lambda r:(v.dt(r['entry_time']),priority[r['test_id']],v.dt(r['available_at']),r['instrument_key']))
    kept=[]; audit=[]; seen=set()
    for r in rows:
        sig=(r['side'],r['setup'],r['signal_time'],r['zone'])
        reason='ACCEPTED'
        if not eligible(r,routes[r['test_id']]): reason='RISK_OR_TIMESTAMP_GATE'
        elif len(kept)>=(1 if policy=='ONE' else 2):reason='DAILY_LIMIT'
        elif sig in seen:reason='DUPLICATE_SIGNAL'
        elif kept:
            prev=kept[-1]
            if v.dt(r['entry_time'])<=v.dt(prev['exit_time']):reason='POSITION_BUSY_OR_SAME_TIMESTAMP'
            elif 'FRESH' in policy and v.dt(r['available_at'])<=v.dt(prev['exit_time']):reason='NOT_FRESH_AFTER_EXIT'
            elif policy=='TWO_FRESH_STOP_LOSS' and v.net(prev)<=0:reason='STOP_AFTER_NONWIN'
            elif policy=='TWO_FRESH_STOP_WIN' and v.net(prev)>0:reason='STOP_AFTER_WIN'
        if reason=='ACCEPTED':kept.append(r);seen.add(sig)
        audit.append((r,reason))
    return kept,audit

def selftest():
    def make(s,st,en,ex,p='100'):
        t=lambda x:'2026-01-01T'+x+':00+05:30'
        return dict(test_id=s,side='CE',setup='OI-03',signal_time=t(st),available_at=t(st),entry_time=t(en),exit_time=t(ex),entry_spot='100',stop='90',feature_join='EXACT_ROUTE',instrument_key='X',zone='95',net_pnl=p,date='2026-01-01')
    a=make('K13','09:18','09:19','09:25','-100'); b=make('P07','09:18','09:19','09:30','999');c=make('P01','09:24','09:26','09:28');d=make('P07','09:29','09:30','09:31');r=PORTFOLIOS['CORE75']
    assert choose([b,a,c,d],r,'ONE')[0]==[a]
    assert choose([b,a,c,d],r,'TWO')[0]==[a,c]
    assert choose([b,a,c,d],r,'TWO_FRESH')[0]==[a,d]
    assert choose([b,a,c,d],r,'TWO_FRESH_STOP_LOSS')[0]==[a]
    assert choose([b,a,c,d],r,'TWO_FRESH_STOP_WIN')[0]==[a,d]
    assert not choose([dict(a,stop='0')],r,'TWO')[0]
    assert not choose([dict(a,snapshot_at=a['exit_time'])],r,'TWO')[0]
    assert choose([dict(b,net_pnl='-999999'),a],r,'ONE')[0]==[a]
    print('COMBINED_SELFTEST_PASS 8')

def main():
    p=argparse.ArgumentParser();p.add_argument('--selftest',action='store_true');a=p.parse_args();selftest()
    if a.selftest:return
    frozen=json.loads(v.FREEZE.read_text())['sha256'];assert len(frozen)==88
    def verify():
        for k,h in frozen.items():
            if v.sha(Path(k))!=h:raise RuntimeError('FROZEN_DRIFT '+k)
    verify();print('FROZEN_INTEGRITY_PASS 88')
    paths=[SOURCE/'entry_risk_evidence.csv',SOURCE/'risk_policy_rank.csv',v.SRC/'session_fingerprints.csv',SOURCE/'summary.json']; hashes={str(p):v.sha(p) for p in paths}
    rows=v.read(paths[0]);assert len(rows)==2218
    ranks=v.read(paths[1]);assert len(ranks)==336
    fp=v.read(paths[2]);assert len(fp)==214
    out=ROOT/('combined-selectivity-v7-'+datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%f'));out.mkdir()
    grouped=defaultdict(list)
    for r in rows:grouped[r['model'],r['date']].append(r)
    daily=[];summary=[];selected=[];decisions=[];daybest=[];overlap=[];individual=[];months=[]
    for m in v.MODELS:
        dates=sorted({r['date'] for r in fp if r['model']==('HISTORICAL' if m=='HE02' else 'RECORDED') and r['date']!='2026-12-14'})
        assert len(dates)==(180 if m=='HE02' else 33)
        assert all(d in dates for mm,d in grouped if mm==m)
        for d in dates:
            day=grouped[m,d]; per=defaultdict(list)
            for r in day:per[r['test_id']].append(r)
            stats=[]
            for s in v.SHORT:
                rr=per[s]; z=v.stats(rr);stats.append((s,D(z['net_pnl']),len(rr)))
                individual.append(dict(model=m,date=d,test_id=s,**z,status='EXECUTED_FILLS_PRESENT' if rr else 'NO_SOURCE_FILL_NOT_CERTIFIED_NO_SIGNAL'))
            best=max((n for s,n,t in stats if t),default=D(0)); winners=[s for s,n,t in stats if t and n==best and n>0]
            daybest.append(dict(model=m,date=d,best_profitable_routes='|'.join(winners),best_net_pnl=str(best) if winners else '',profitable_routes=sum(n>0 for s,n,t in stats),losing_routes=sum(n<0 for s,n,t in stats),no_source_fill_routes=sum(t==0 for s,n,t in stats),interpretation='RETROSPECTIVE_UNRESTRICTED'))
            for i,s in enumerate(v.SHORT):
                for t in v.SHORT[i+1:]:
                    x,y=per[s],per[t]
                    if not x and not y:continue
                    count=sum(v.dt(a['entry_time'])<v.dt(b['exit_time']) and v.dt(b['entry_time'])<v.dt(a['exit_time']) for a in x for b in y)
                    same=sum(a['entry_time']==b['entry_time'] and a['instrument_key']==b['instrument_key'] for a in x for b in y)
                    overlap.append(dict(model=m,date=d,route_a=s,route_b=t,a_fills=len(x),b_fills=len(y),overlapping_pairs=count,same_entry_instrument_pairs=same))
        for name,routes in PORTFOLIOS.items():
            if name=='HIST_CHALLENGERS' and m!='HE02':continue
            for policy in POLICIES:
                allkept=[];counts=Counter();by_month=defaultdict(list)
                for d in dates:
                    kept,audit=choose(grouped[m,d],routes,policy);allkept.extend(kept);counts[len(kept)]+=1;by_month[d[:7]].extend(kept)
                    daily.append(dict(model=m,portfolio=name,policy=policy,date=d,**v.stats(kept),source_fills=len(audit),route_sequence='|'.join(r['test_id'] for r in kept),interpretation='EXECUTED_FILL_OVERLAY'))
                    for r,why in audit:
                        z=dict(model=m,portfolio=name,policy=policy,date=d,test_id=r['test_id'],setup=r['setup'],side=r['side'],signal_time=r['signal_time'],available_at=r['available_at'],entry_time=r['entry_time'],exit_time=r['exit_time'],risk=riskmod.risk(r),net_pnl=r['net_pnl'],decision=why)
                        decisions.append(z)
                        if why=='ACCEPTED':selected.append(z)
                z=dict(model=m,portfolio=name,policy=policy,sessions=len(dates),zero_execution_days=counts[0],one_trade_days=counts[1],two_trade_days=counts[2],**v.stats(allkept));summary.append(z);print('COMBINED_POLICY',json.dumps(z),flush=True)
                for mo,rr in sorted(by_month.items()):months.append(dict(model=m,portfolio=name,policy=policy,month=mo,**v.stats(rr)))
    for name,rr in [('combined_policy_rank',summary),('daily_combined',daily),('selected_fills',selected),('overlay_decisions',decisions),('daily_individual_routes',individual),('daily_best_retrospective',daybest),('pairwise_day_overlap',overlap),('monthly_combined',months)]:v.write(out/(name+'.csv'),rr)
    assert all(v.sha(Path(k))==h for k,h in hashes.items());verify();print('FROZEN_INTEGRITY_PASS 88')
    z=dict(output=str(out),source_records=len(rows),policy_rows=len(summary),daily_rows=len(daily),source_hashes=hashes,executed_fill_overlay_only=True,full_candidate_replay=False,independent_oos=False,full_236_complete=False,production_changes=False,route_priority='FIXED_ORDER_FOR_SIMULTANEOUS_ENTRIES',missing_route_fills='NOT_CERTIFIED_NO_SIGNAL')
    (out/'summary.json').write_text(json.dumps(z,indent=2));print('COMBINED_PHASE7_COMPLETE',json.dumps(z))
if __name__=='__main__':main()
