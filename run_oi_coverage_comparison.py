#!/usr/bin/env python3
"""Phase 13A: matched-strike momentum coverage; research only.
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
PRIOR=ROOT/'oi-combined-v1-20261213T074058414069'
COVERAGES=('FULL','FIXED_PANEL','MOVING_PANEL','ATM10','ATM5','ATM2')
PACKAGES=(('U01','M01'),('U02','M01'),('U04','M01'),('U06','M01'),('U06','M02'))

def confirmation(history):
    if not history or history[-1] is None:return 'WAIT'
    v=history[-1]; sign=1 if v>0 else -1
    label='BULLISH' if sign==1 else 'BEARISH'
    for n,threshold,suffix in ((1,15,'STRONG_1'),(2,5,'MEDIUM_2'),(3,1,'PERSISTENT_3')):
        if len(history)>=n and all(x is not None and sign*x>=threshold for x in history[-n:]):return label+'_'+suffix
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

def recalc(ns,original,mode,stored):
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
            b['momentum_3m_lakh']=m; b['oi_confirmation']=confirmation(history)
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
    out=ROOT/('oi-coverage-v1-'+datetime.now().strftime('%Y%m%dT%H%M%S%f'));out.mkdir()
    print('Output:',out,flush=True)
    expected=opt.read(PRIOR/'combined_daily_summary.csv'); oldtrades=opt.read(PRIOR/'combined_all_trades.csv')
    daily=[];trades=[];audit=[];decisions=[]; checks=0; skipped=[]
    rules=dict(coverage=COVERAGES,packages=PACKAGES,stage='momentum only; full-chain structural support/resistance unchanged',thresholds='15/5/1 lakh unchanged; 1/2/3 same-direction readings',moving='intersection of adjacent selected universes; stored panels reconstructed only on unique exact totals match',cost=100,limitations='Provider OI units provisional; snapshot execution; no threshold optimization; full baseline retains original confirmation. Missing panels not substituted.')
    (out/'research_rules.json').write_text(json.dumps(rules,indent=2))
    for date in opt.DATES:
        folder=out/date;folder.mkdir();ns=opt.load_engine(date,folder)
        original=[dict(b) for b in ns['bars']]; original_signals=list(ns['all_signals']); stored=panels(ns)
        for coverage in COVERAGES:
            a=recalc(ns,original,coverage,stored); audit.extend(dict(date=date,**r) for r in a)
            if coverage.endswith('_PANEL') and any(not r['panel_resolved'] for r in a if r['full_momentum'] is not None):
                skipped.append(dict(date=date,coverage=coverage,reason='PANEL_MEMBERSHIP_NOT_FULLY_VERIFIED'));continue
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
                if coverage=='FULL':
                    ref=[r for r in expected if (r['date'],r['combination'],r['mode'])==(date,combo,mode)];assert len(ref)==1
                    assert int(ref[0]['signals'])==len(ss) and dict(rs)==json.loads(ref[0]['rejected'])
                    actual=[dict(date=date,combination=combo,mode=mode,**t) for t in ts]
                    assert opt.canonical(actual)==opt.canonical([t for t in oldtrades if (t['date'],t['combination'],t['mode'])==(date,combo,mode)]),(date,combo,mode,'FULL parity')
                    checks+=1
                daily.append(dict(date=date,coverage=coverage,combination=combo,mode=mode,signals=len(ss),rejected=json.dumps(dict(rs)),**opt.metrics(ts)))
                trades.extend(dict(date=date,coverage=coverage,combination=combo,mode=mode,**t) for t in ts)
                decisions.extend(dict(date=date,coverage=coverage,combination=combo,mode=mode,**d) for d in ds)
            print('COVERAGE PASS',date,coverage, 'matched readings',sum(r['matched_strikes']>0 for r in a),flush=True)
        del ns
    assert checks==25
    ranked=[]
    for coverage in COVERAGES:
        for combo,mode in PACKAGES:
            ds=[r for r in daily if (r['coverage'],r['combination'],r['mode'])==(coverage,combo,mode)]
            if len(ds)!=5:continue
            ts=sorted([t for t in trades if (t['coverage'],t['combination'],t['mode'])==(coverage,combo,mode)],key=lambda t:opt.dt(t['exit_time']))
            r=dict(coverage=coverage,combination=combo,mode=mode,sessions=5,signals=sum(d['signals'] for d in ds),profitable_days=sum(D(d['modelled_net_pnl'])>0 for d in ds),losing_days=sum(D(d['modelled_net_pnl'])<0 for d in ds),no_trade_days=sum(d['trades']==0 for d in ds),**opt.metrics(ts))
            peak=D(r['peak_pnl']);r['peak_retention_pct']=str(round(100*D(r['gross_pnl'])/peak,2)) if peak>0 else 'N/A'
            r['delta_vs_C09']=str(D(r['modelled_net_pnl'])-D('17305'));ranked.append(r)
    ranked.sort(key=lambda r:D(r['modelled_net_pnl']),reverse=True)
    for name,rows in [('daily',daily),('trades',trades),('audit',audit),('decisions',decisions),('ranked',ranked),('skipped',skipped)]:opt.write(out/f'coverage_{name}.csv',rows)
    print('===== COVERAGE RESULTS (NET PNL, NOT RISK RANK) =====');[opt.dump(r) for r in ranked]
    print('===== SKIPPED =====');[opt.dump(r) for r in skipped]
    print('PHASE 13A COMPLETE',len(daily),'day tests;',len(ranked),'complete aggregates;',checks,'FULL parity PASS; output:',out)
    print('Research only. Production unchanged.')

if __name__=='__main__':main()
