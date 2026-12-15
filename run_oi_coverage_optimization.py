#!/usr/bin/env python3
"""Phase 13B: ATM range and threshold sensitivity; research only.
Run from repo root with phase 12 dependencies. Full-chain structural zones held fixed.
"""
import json, sqlite3
from collections import Counter
from datetime import datetime
from decimal import Decimal as D
from pathlib import Path
import run_oi_combined_strategy as comb
opt=comb.opt; brk=comb.brk; mig=comb.mig
ROOT=opt.ROOT
PRIOR=ROOT/'oi-coverage-v1-20261213T092832528229'
COVERAGES=('FULL',)+tuple('ATM'+str(n) for n in (2,3,4,5,6,7,8,9,10,11,12,15,20))
PROFILES={'T01':1.0,'T02':0.5,'T03':0.75,'T04':1.5,'T05':2.0}
CASES=[('FULL','T01')]+[(c,t) for c in COVERAGES[1:] for t in PROFILES]
PARITY_CASES={('FULL','T01'),('ATM2','T01'),('ATM5','T01'),('ATM10','T01')}
PACKAGES=(('U01','M01'),('U02','M01'),('U04','M01'),('U06','M01'),('U06','M02'))

def confirmation(history,scale=1.0):
    if not history or history[-1] is None:return 'WAIT'
    v=history[-1]; sign=1 if v>0 else -1
    label='BULLISH' if sign==1 else 'BEARISH'
    for n,threshold,suffix in ((1,15,'STRONG_1'),(2,5,'MEDIUM_2'),(3,1,'PERSISTENT_3')):
        if len(history)>=n and all(x is not None and sign*x>=threshold*scale for x in history[-n:]):return label+'_'+suffix
    return 'WAIT'

def panel_members(chain,anchor,call,put):
    # Reconstruct a symmetric contiguous 50-point panel only if stored totals
    # uniquely identify it. Never substitute an invented panel for missing data.
    if anchor is None or call is None or put is None:return None
    a=float(anchor); keys=set(chain); matches=[]
    for n in range(0, max(1,len(keys)//2+1)):
        ks={a+50*k for k in range(-n,n+1)}
        if not ks<=keys:break
        if abs(sum(chain[k]['CE'] for k in ks)-float(call))<0.01 and abs(sum(chain[k]['PE'] for k in ks)-float(put))<0.01:matches.append(ks)
    return matches[0] if len(matches)==1 else None

def panels(ns):
    ids=[int(b['observation_id']) for b in ns['bars'] if str(b.get('observation_id','')).isdigit()]
    db=Path('data/lab.db').resolve(); result={}
    with sqlite3.connect(db.as_uri()+'?mode=ro',uri=True,timeout=10) as c:
        c.execute('PRAGMA query_only=ON')
        for oid,mode,a,ce,pe,status in c.execute('SELECT observation_id,mode,atm_reference,call_oi,put_oi,data_status FROM pcr_history_snapshots WHERE record_kind=? AND mode IN (?,?) AND observation_id IN ('+','.join('?' for _ in ids)+')',('panel','fixed','moving',*ids)):
            key=(oid,mode)
            chain={k:v for k,v in ns['levels'].get(oid,{}).items() if 'CE' in v and 'PE' in v}
            found=panel_members(chain,a,ce,pe) if status=='AVAILABLE' else None
            if key in result and result[key]!=found:result[key]=None
            else:result[key]=found
    return result

def matched_delta(old,new,keys):
    if not keys or not keys<=old.keys() or not keys<=new.keys():return None
    return round(sum((new[k]['PE']-new[k]['CE'])-(old[k]['PE']-old[k]['CE']) for k in keys)/100000,4)

def recalc(ns,original,mode,stored,scale=1.0):
    audit=[]; history=[]; prior=None; prior_keys=None; prior_oid=None
    for b,src in zip(ns['bars'],original):
        b.update(src)
        oid=int(b['observation_id']) if str(b.get('observation_id','')).isdigit() else None
        chain={k:v for k,v in ns['levels'].get(oid,{}).items() if 'CE' in v and 'PE' in v}
        valid=bool(chain) and (src['oi_confirmation']=='WAIT' or src['oi_confirmation'].startswith(('BULLISH','BEARISH')))
        # Only reuse rows accepted by original scoreboard. A null momentum
        # resets history, including the opening baseline and data discontinuities.
        keys=None
        if valid:
            if mode=='FULL':keys=set(chain)
            elif mode.endswith('_PANEL'):keys=stored.get((oid,mode.split('_')[0].lower()))
            else:
                n=int(mode[3:]); spot=float(b['spot']); atm=min(chain,key=lambda k:(abs(k-spot),k)); keys={atm+50*j for j in range(-n,n+1)}
                if not keys<=chain.keys():keys=None
        common=keys & prior_keys if keys and prior_keys else set()
        m=matched_delta(prior,chain,common) if prior is not None and src['momentum_3m_lakh'] is not None and oid!=prior_oid else None
        # Keep full reference byte-for-byte. Recomputed full delta is audited.
        if mode=='FULL':
            if m is not None and abs(m-src['momentum_3m_lakh'])>0.00011:raise RuntimeError(('full momentum mismatch',b['time'],m,src['momentum_3m_lakh']))
        else:
            history.append(m)
            b['momentum_3m_lakh']=m; b['oi_confirmation']=confirmation(history,scale)
        audit.append(dict(time=b['time'],observation_id=oid,coverage=mode,strikes=len(keys or ()),matched_strikes=len(common),momentum=b['momentum_3m_lakh'],confirmation=b['oi_confirmation'],full_momentum=src['momentum_3m_lakh'],full_confirmation=src['oi_confirmation'],panel_resolved=bool(keys)))
        prior=chain if keys else None;prior_keys=keys;prior_oid=oid
    return audit

def candidates(ns):
    # Reuse original function, which reads bars and full-chain levels via globals.
    ns['all_signals']=[s for interval in (50,100) for s in ns['find_signals'](interval)]
    # Preserve original same-time ordering from the frozen engine (verify via parity).
    ns['all_signals'].sort(key=lambda s:(opt.dt(s['available_at']),opt.dt(s['signal_time'])))
    orig=[s for s in ns['all_signals'] if s['interval']==50]
    b50,_=brk.make_candidates(ns,50);b100,_=brk.make_candidates(ns,100)
    opening=[dict(s,setup='OI-05E') for s in opt.make_candidates(ns)['OI-05B']]
    return orig,b50,b100,opening

def main():
    out=ROOT/('oi-coverage-optimization-v1-'+datetime.now().strftime('%Y%m%dT%H%M%S%f'));out.mkdir()
    print('Output:',out,flush=True)
    expected=opt.read(PRIOR/'coverage_daily.csv'); oldtrades=opt.read(PRIOR/'coverage_trades.csv')
    daily=[];trades=[];audit=[];decisions=[]; checks=0; skipped=[]
    rules=dict(coverage=COVERAGES,packages=PACKAGES,stage='momentum only; full-chain structural support/resistance unchanged',thresholds=PROFILES, cases=CASES, threshold_base='15/5/1 lakh; 1/2/3 same-direction readings',moving='intersection of adjacent selected universes; stored panels reconstructed only on unique exact totals match',cost=100,limitations='Provider OI units provisional; snapshot execution; in-sample sensitivity only; full baseline retains original confirmation. Missing panels not substituted.')
    (out/'research_rules.json').write_text(json.dumps(rules,indent=2))
    for date in opt.DATES:
        folder=out/date;folder.mkdir();ns=opt.load_engine(date,folder)
        original=[dict(b) for b in ns['bars']]; original_signals=list(ns['all_signals']); stored={}
        for coverage,profile in CASES:
            a=recalc(ns,original,coverage,stored,PROFILES[profile]); audit.extend(dict(date=date,profile=profile,**r) for r in a)
            if any(not r['panel_resolved'] for r in a if r['full_momentum'] is not None):
                skipped.append(dict(date=date,coverage=coverage,profile=profile,reason='PANEL_MEMBERSHIP_NOT_FULLY_VERIFIED'));continue
            if coverage=='FULL':ns['all_signals']=original_signals
            else:
                ns['all_signals']=[s for interval in (50,100) for s in ns['find_signals'](interval)]
                ns['all_signals'].sort(key=lambda s:(opt.dt(s['available_at']),opt.dt(s['signal_time'])))
            orig=[s for s in ns['all_signals'] if s['interval']==50]
            b50,_=brk.make_candidates(ns,50);b100,_=brk.make_candidates(ns,100)
            opening=[dict(s,setup='OI-05E') for s in opt.make_candidates(ns)['OI-05B']]
            for combo,mode in PACKAGES:
                add=comb.COMBOS[combo];ss=[s for s in orig if comb.family(s) in (('01','02','03') if '01' in add else ('02','03'))]
                if '04' in add:ss.extend(b50['OI-04C'] if mode=='M01' else b100['OI-04D'])
                if '05' in add:ss.extend(opening)
                ts,rs,ds=comb.replay(ns,ss,mode)
                if (coverage,profile) in PARITY_CASES:
                    ref=[r for r in expected if (r['date'],r['coverage'],r['combination'],r['mode'])==(date,coverage,combo,mode)];assert len(ref)==1
                    assert int(ref[0]['signals'])==len(ss) and dict(rs)==json.loads(ref[0]['rejected'])
                    actual=[dict(date=date,coverage=coverage,combination=combo,mode=mode,**t) for t in ts]
                    assert opt.canonical(actual)==opt.canonical([t for t in oldtrades if (t['date'],t['coverage'],t['combination'],t['mode'])==(date,coverage,combo,mode)]),(date,combo,mode,'FULL parity')
                    checks+=1
                daily.append(dict(date=date,coverage=coverage,profile=profile,combination=combo,mode=mode,signals=len(ss),rejected=json.dumps(dict(rs)),**opt.metrics(ts)))
                trades.extend(dict(date=date,coverage=coverage,profile=profile,combination=combo,mode=mode,**t) for t in ts)
                decisions.extend(dict(date=date,coverage=coverage,profile=profile,combination=combo,mode=mode,**d) for d in ds)
            print('COVERAGE PASS',date,coverage,profile, 'matched readings',sum(r['matched_strikes']>0 for r in a),flush=True)
        del ns
    assert checks==100, checks
    ranked=[]
    for coverage,profile in CASES:
        for combo,mode in PACKAGES:
            ds=[r for r in daily if (r['coverage'],r['profile'],r['combination'],r['mode'])==(coverage,profile,combo,mode)]
            if len(ds)!=5:continue
            ts=sorted([t for t in trades if (t['coverage'],t['profile'],t['combination'],t['mode'])==(coverage,profile,combo,mode)],key=lambda t:opt.dt(t['exit_time']))
            r=dict(coverage=coverage,profile=profile,combination=combo,mode=mode,sessions=5,signals=sum(d['signals'] for d in ds),profitable_days=sum(D(d['modelled_net_pnl'])>0 for d in ds),losing_days=sum(D(d['modelled_net_pnl'])<0 for d in ds),no_trade_days=sum(d['trades']==0 for d in ds),**opt.metrics(ts))
            peak=D(r['peak_pnl']);r['peak_retention_pct']=str(round(100*D(r['gross_pnl'])/peak,2)) if peak>0 else 'N/A'
            r['delta_vs_C09']=str(D(r['modelled_net_pnl'])-D('17305'));ranked.append(r)
    stability=[]
    for combo,mode in PACKAGES:
        for profile in PROFILES:
            rows={int(r['coverage'][3:]):r for r in ranked if r['coverage'].startswith('ATM') and (r['combination'],r['mode'],r['profile'])==(combo,mode,profile)}
            for n in range(3,12):
                if not all(k in rows for k in (n-1,n,n+1)):continue
                rr=[rows[k] for k in (n-1,n,n+1)]
                vals=[D(r['modelled_net_pnl']) for r in rr]
                stability.append(dict(combination=combo,mode=mode,profile=profile,center=n,mean_net=str(round(sum(vals)/3,2)),worst_net=str(min(vals)),max_net_drawdown=str(max(D(r['modelled_net_drawdown']) for r in rr)),min_win_rate=min(r['win_rate_pct'] for r in rr),min_trades=min(r['trades'] for r in rr),max_quality_flags=max(r['quality_flagged_trades'] for r in rr)))
    opt.write(out/'coverage_neighbor_stability.csv',stability)
    ranked.sort(key=lambda r:D(r['modelled_net_pnl']),reverse=True)
    for name,rows in [('daily',daily),('trades',trades),('audit',audit),('decisions',decisions),('ranked',ranked),('skipped',skipped)]:opt.write(out/f'coverage_{name}.csv',rows)
    print('===== COVERAGE RESULTS (NET PNL, NOT RISK RANK) =====');[opt.dump(r) for r in ranked[:20]]
    print("===== ORIGINAL THRESHOLD RANGE SWEEP =====");[opt.dump(r) for r in ranked if r["profile"]=="T01"]
    print("===== ATM10 THRESHOLD SWEEP =====");[opt.dump(r) for r in ranked if r["coverage"]=="ATM10"]
    print('===== SKIPPED =====');[opt.dump(r) for r in skipped]
    print('PHASE 13B COMPLETE',len(daily),'day tests;',len(ranked),'complete aggregates;',checks,'Phase 13A parity PASS; output:',out)
    print('Research only. Production unchanged.')

if __name__=='__main__':main()
