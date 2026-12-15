#!/usr/bin/env python3
"""16F.0D research-only. Rebuild W02 candidates, verify exact baseline, then replay
pre-entry filters with the original shared-position lifecycle. No broker actions.
Run from RB-ITOS-AI root with previously installed research scripts/data.
"""
import csv, json, math, inspect, hashlib
from datetime import datetime, timedelta
from decimal import Decimal as D
from collections import Counter, defaultdict
from pathlib import Path
import run_oi_corrective_w02 as w2
import run_oi_dna_similarity_v2 as dna
w=w2.w; p,h,t=w.p,w.h,w.t
opt,comb,ex,ds=p.opt,p.comb,p.ex,p.ds
ROOT=p.ROOT
FEATURE=ROOT/'winning-dna-features-v1-20261213T144049753603'/'signal_features.csv'
REGIME=ROOT/'winning-dna-regime-v1-20261213T152314148100'/'regime_features.csv'
SIM=ROOT/'winning-dna-similarity-v2-20261213T150628312508'/'similarity.csv'
W02='corrective-w02-v1-20261213T134353496115'
FROZEN=[ROOT/(W02+'-primary-20261213T134410977264'),ROOT/(W02+'-timeframe-20261213T135221974624')]
FIDS=('F01','F02','F03','F06','F08','F10','F11','F12','F14')
ALIGNED=('STRONG_ALIGNED','MODERATE_ALIGNED')
NONCHOP=ALIGNED+('RECENT_OI_WEAKENING','OTHER')
# family and side match, followed by optional regime or similarity restriction.
def case(id,fid,family='*',side='*',regimes=(),ref='',same=True,limit=None,exclude=''):
    return dict(id=id,fid=fid,family=family,side=side,regimes=regimes,ref=ref,same=same,limit=limit,exclude=exclude)
R=[case('R01','F11',regimes=NONCHOP),case('R02','F08',regimes=NONCHOP),case('R03','F06',regimes=NONCHOP),
   case('R04','F11','03','CE',ALIGNED),case('R05','F11','02','PE',('CHOPPY',)),case('R06','F14','04','PE',('CHOPPY',)),
   case('R07','F12','03','CE',('STRONG_ALIGNED',)),case('R08','F14','03','CE',('CHOPPY',)),
   case('R09','F12',exclude='02'),case('R10','F12','05')]
Q=[case('Q01','F11','03','CE',ref='EXPANDED_DEV',limit=1.0),case('Q02','F14','03','CE',ref='ORIGINAL_ONLY',same=False,limit=1.0),
   case('Q03','F02','02','PE',ref='ORIGINAL_ONLY',limit=.5),case('Q04','F12','05','CE',ref='ORIGINAL_ONLY',same=False,limit=1.5),
   case('Q05','F03','03','CE',ref='ORIGINAL_ONLY',limit=1.5),case('Q06','F06','01','CE',ref='ORIGINAL_ONLY',limit=1.0),
   case('Q07','F14','04','PE',ref='EXPANDED_DEV',limit=.5),case('Q08','F10','02','PE',ref='ORIGINAL_ONLY',limit=.5),
   case('Q09','F11','03','CE',ref='EXPANDED_DEV',limit=1.5)]
standalone=sorted({(c['fid'],c['family'],c['side']) for c in R+Q if c['family']!='*' and c['id']!='R10'})
S=[case(f'S{i:02d}',fid,fam,side) for i,(fid,fam,side) in enumerate(standalone,1)]
CASES=R+Q+S

def read(path):
    with path.open(newline='') as f:return list(csv.DictReader(f))
def ts(v):return p.dt(str(v)).isoformat() if v not in ('',None) else ''
def num(v):return D(str(v)) if v not in ('',None) else ''
def key(day,fid,r):
    # interval means strike spacing, not candle timeframe. Keep actual signal clock.
    normalized=dna.normalize(dict(r,test_id=fid,entry_tf=str(r.get('entry_tf') or '')))
    return (day,fid,r['setup'],r['side'],normalized,ts(r['signal_time']),ts(r['available_at']),num(r.get('interval')),num(r.get('zone')),num(r.get('stop')),ts(r.get('confirmation_time')))
def keyrow(r):return key(r['date'],r['test_id'],r)
def number(r,f):
    try:
        v=float(r[f]);return v if math.isfinite(v) else None
    except (KeyError,ValueError,TypeError):return None

def regime(r):
    if r['feature_status']!='OK':return 'INVALID_SNAPSHOT'
    a,b,c,m,e,g=[number(r,f) for f in ('directional_oi_1m','directional_oi_3m','directional_oi_5m','directional_move_5m','trend_efficiency_5m','strike_agreement_5m')]
    if any(v is None for v in (a,b,c,m,e,g)):return 'INSUFFICIENT_HISTORY'
    if b<=0 or m<=0:return 'DIRECTION_CONFLICT'
    if abs(e)<.25:return 'CHOPPY'
    if a>=15 and b>=30 and c>0 and g>=65 and e>=.5 and m>=15:return 'STRONG_ALIGNED'
    if a>=5 and b>=15 and c>0 and g>=55 and e>=.3 and m>=10:return 'MODERATE_ALIGNED'
    if a<=0 and c>0:return 'RECENT_OI_WEAKENING'
    return 'OTHER'

def base_eligible(s):
    at=p.dt(s['available_at']);return at.strftime('%H:%M')<'15:14' and (comb.family(s)!='05' or at.strftime('%H:%M')<'09:45')

def load_features():
    rows=read(FEATURE); assert len(rows)==2494
    indexes=defaultdict(list)
    for r in rows:
        r['actual_tf']=dna.normalize(r)
        assert r['feature_status']=='OK',('FEATURE_STATUS',keyrow(r))
        a=p.dt(r['available_at']);b=p.dt(r['feature_snapshot_at']);age=(a-b).total_seconds()
        assert 0<=age<=30 and abs(age-float(r['snapshot_age_seconds']))<.00001,('FEATURE_CAUSALITY',keyrow(r))
        indexes[keyrow(r)].append(r)
    # Duplicated decision identities may only share identical inputs used for scoring.
    features={}
    for k,items in indexes.items():
        r=items[0]
        fields=set(dna.SCALES)|{'feature_status','feature_snapshot_at','snapshot_age_seconds'}
        assert all(all(x.get(f)==r.get(f) for f in fields) for x in items),('AMBIGUOUS_FEATURE',k)
        features[k]=r
    regrows=read(REGIME);assert len(regrows)==len(rows)
    assert Counter(keyrow(r) for r in regrows)==Counter(keyrow(r) for r in rows)
    for r in regrows:
        expected=regime(features[keyrow(r)]) if base_eligible(r) else 'TIME_INELIGIBLE'
        assert r['market_regime']==expected,('REGIME_DRIFT',keyrow(r),expected,r['market_regime'])
    # Recompute distances solely from frozen development winners, not validation outcomes.
    templates={}
    for name in ('ORIGINAL_ONLY','EXPANDED_DEV'):
        refs={}
        for r in rows:
            if r['cohort']!='development' or (name=='ORIGINAL_ONLY' and r['test_id'] not in dna.ORIGINAL):continue
            if r['outcome_label']!='WIN' or dna.eligible(r)!='ELIGIBLE' or not dna.complete(r):continue
            refs.setdefault(dna.event(r),r)
        assert len(refs)==(13 if name=='ORIGINAL_ONLY' else 37),(name,len(refs))
        for same in (True,False):
            groups=defaultdict(list)
            for r in refs.values():groups[dna.group(r,same)].append(r)
            templates[name,same]=groups
    scores={}
    for r in rows:
        if r['cohort']!='validation':continue
        for (name,same),groups in templates.items():
            candidates=groups.get(dna.group(r,same),[])
            value=min(dna.distance(r,x) for x in candidates) if dna.complete(r) and candidates and base_eligible(r) else None
            scores[keyrow(r),name,same]=value
    sr=read(SIM);assert len(sr)==1936*4
    for r in sr:
        if r['similarity_status']!='COMPARABLE':continue
        score=scores[keyrow(r),r['reference_set'],r['mode']=='S01_SAME_TF']
        assert score is not None and math.isclose(score,float(r['dna_distance']),rel_tol=1e-10,abs_tol=1e-10),('SIMILARITY_DRIFT',keyrow(r))
    print('FEATURE_AND_TEMPLATE_GATE_PASS',len(rows),'13/37 references',flush=True)
    return features,Counter({k:len(v) for k,v in indexes.items()}),scores

def filter_reason(c,s,r,score):
    fam=comb.family(s)
    if not base_eligible(s):return 'QUALITY_TIME_INELIGIBLE'
    if c['exclude']==fam:return 'QUALITY_EXCLUDED_FAMILY'
    if c['family']!='*' and fam!=c['family']:return 'QUALITY_OTHER_FAMILY'
    if c['side']!='*' and s['side']!=c['side']:return 'QUALITY_OTHER_SIDE'
    if c['regimes'] and regime(r) not in c['regimes']:return 'QUALITY_REGIME_REJECT'
    if c['ref'] and (score is None or score>c['limit']):return 'QUALITY_SIMILARITY_REJECT'
    return ''

def selftest():
    signal=dict(setup='OI-03_BREAKOUT_RETEST',side='CE',signal_time='2026-11-05T10:00:00+05:30',available_at='2026-11-05T10:00:05+05:30',interval=50,zone=25000,stop=24980,entry_tf=1)
    f=dict(feature_status='OK',directional_oi_1m='20',directional_oi_3m='40',directional_oi_5m='50',directional_move_5m='25',trend_efficiency_5m='.6',strike_agreement_5m='70')
    assert regime(f)=='STRONG_ALIGNED'
    assert regime(dict(f,trend_efficiency_5m='.1'))=='CHOPPY'
    assert regime(dict(f,directional_move_5m='-1'))=='DIRECTION_CONFLICT'
    assert regime(dict(f,directional_oi_5m=''))=='INSUFFICIENT_HISTORY'
    assert regime(dict(f,feature_status='STALE_OR_INVALID'))=='INVALID_SNAPSHOT'
    assert filter_reason(R[3],signal,f,None)==''
    assert filter_reason(Q[0],signal,f,.9)==''
    assert filter_reason(Q[0],signal,f,1.1)=='QUALITY_SIMILARITY_REJECT'
    assert filter_reason(Q[0],signal,f,None)=='QUALITY_SIMILARITY_REJECT'
    assert filter_reason(Q[0],dict(signal,available_at='2026-11-05T15:14:00+05:30'),f,0)=='QUALITY_TIME_INELIGIBLE'
    assert key('2026-11-05','F11',signal)==key('2026-11-05','F11',dict(signal,entry_tf='1',zone='25000.0',stop='24980.0',interval='50'))
    # The real combined controller must release an opportunity previously blocked
    # by an earlier trade when the earlier signal is removed BEFORE execution.
    a=dict(signal,signal_time='2026-11-05T10:00:00+05:30',available_at='2026-11-05T10:00:05+05:30')
    b=dict(signal,signal_time='2026-11-05T10:03:00+05:30',available_at='2026-11-05T10:03:05+05:30')
    def sim(ss,rr):
        assert len(ss)==1 and rr=='E08'
        x=ss[0];return [dict(x,exit_time='2026-11-05T10:10:00+05:30',gross_pnl=200)],Counter()
    ns=dict(times=[p.dt(a['available_at']),p.dt(b['available_at'])],simulate=sim)
    full,rs,_=comb.replay(ns,[a,b],'M01')
    filtered,rs2,_=comb.replay(ns,[b],'M01')
    assert len(full)==1 and rs['POSITION_ALREADY_OPEN']==1 and len(filtered)==1 and not rs2
    assert filtered[0]['signal_time']==b['signal_time']
    print('SELECTIVE_SELFTEST_PASS',flush=True)

def pattern_report(out,scores):
    # Descriptive reproduction of previous similarity contributions only.
    # Outcome columns are used here for reporting, never to pass/reject a signal.
    rows=read(FEATURE);val=[r for r in rows if r['cohort']=='validation'];assert len(val)==1936
    detail=[];summary=[]
    expected={'Q01':(5,4,3,'9291.50'),'Q02':(19,14,9,'16995.00'),'Q03':(3,3,3,'3122.25'),
              'Q04':(27,6,5,'5016.00'),'Q05':(25,15,8,'14707.75'),'Q06':(8,8,3,'11173.00'),
              'Q07':(5,5,3,'3166.00'),'Q08':(5,5,3,'1710.00'),'Q09':(15,12,6,'8680.00')}
    for c in Q:
        rows_=[]
        for r in val:
            if r['test_id']!=c['fid'] or dna.eligible(r)!='ELIGIBLE':continue
            sc=scores[keyrow(r),c['ref'],c['same']]
            if not filter_reason(c,r,r,sc):rows_.append(r)
        st=dna.stats(rows_); e=expected[c['id']]
        assert (st['signals'],st['trades'],st['wins'],D(st['net']))==(e[0],e[1],e[2],D(e[3])),('PRIOR_PATTERN_DRIFT',c['id'],st,e)
        summary.append(dict(test_id=c['id'],base_strategy=c['fid'],**st))
        for day in sorted(ds.VALIDATION):
            dd=dna.stats([r for r in rows_ if r['date']==day]);row=dict(test_id=c['id'],base_strategy=c['fid'],date=day,**dd);detail.append(row)
            if c['id']=='Q02':print('F14_OI03_PATTERN_DAY',json.dumps(row),flush=True)
        print('PATTERN_SUMMARY',json.dumps(summary[-1]),flush=True)
    opt.write(out/'pattern_coverage.csv',detail);opt.write(out/'pattern_summary.csv',summary)
    print('PRIOR_PATTERN_GATE_PASS 9/9',flush=True)

def init_engine(out,day,tag):
    folder=out/(tag+'-'+day);folder.mkdir()
    ns=opt.load_engine(day,folder);source=(folder/'frozen_engine_prefix.py').read_text()
    ns['_original_levels']=ns['get_levels'];ns['_patched_levels'],_=p.st.threshold_function(ns,source)
    ns['_frozen_simulate']=ns['simulate']
    return ns,source,[dict(b) for b in ns['bars']]

def main():
    selftest()
    assert len(CASES)==29 and len({c['id'] for c in CASES})==29
    features,feature_counts,scores=load_features()
    baselines={};oldtrades=defaultdict(list);olddec=defaultdict(list)
    for folder in FROZEN:
        for r in read(folder/'daily.csv'):
            if r['test_id'] in FIDS:baselines[r['date'],r['test_id']]=r
        for r in read(folder/'trades.csv'):
            if r['test_id'] in FIDS:oldtrades[r['date'],r['test_id']].append(r)
        for r in read(folder/'decisions.csv'):
            if r['test_id'] in FIDS:olddec[r['date'],r['test_id']].append(r)
    assert len(baselines)==225
    assert sum(map(len,olddec.values()))==2494
    assert sum(map(len,oldtrades.values()))==534
    assert feature_counts==Counter(keyrow(r) for rows in olddec.values() for r in rows), 'FEATURE_DECISION_IDENTITY_DRIFT'
    out=ROOT/('selective-oi-replay-v1-'+datetime.now().strftime('%Y%m%dT%H%M%S%f'));out.mkdir()
    files=[FEATURE,REGIME,SIM]+[folder/n for folder in FROZEN for n in ('daily.csv','trades.csv','decisions.csv')]
    rules=dict(purpose='RESEARCH_ONLY',cases=CASES,baseline_fids=FIDS,baseline_cases=225,new_validation_cases=580,source_sha256={str(f):hashlib.sha256(f.read_bytes()).hexdigest() for f in files},cutoff='15:14; first valid subsequent bid before 15:15',opening='actual quote before 09:45',new_exit='E08 only',cost=100,feature_clock='signal availability',notes='Retrospective comparison on already examined 20 sessions; development templates originate from later five dates. No independent holdout. Original baseline exits retained including legacy E11 where applicable; no new RSI strategy. Recompute candidate generation and position lifecycle, use frozen pre-entry features. Incomplete history excluded only by filters requiring it. All existing raw OI and price definitions unchanged.',production_changes=False)
    p.dump(out/'rules.json',rules);print('OUTPUT',out,flush=True)
    pattern_report(out,scores)
    daily=[];trades=[];decisions=[];parity=[];warm=[]
    def save():
        for n,items in [('daily',daily),('trades',trades),('decisions',decisions),('baseline_parity',parity)]:opt.write(out/(n+'.csv'),items)
        p.dump(out/'warmup_provenance.json',warm)
    original_replay=comb.replay
    context={}
    def record(id,fid,day,cohort,signals,ts_,rs,dd,filtered=0):
        metrics=ex.metrics(ts_);u=rs['NO_VALID_EXIT_QUOTE']+rs['MISSING_SESSION_CLOSE_QUOTE']
        assert all(p.dt(a['exit_time'])<p.dt(b['entry_time']) for a,b in zip(ts_,ts_[1:])),('OVERLAP',id,day)
        if cohort=='validation':
            for x in ts_:
                assert p.dt(x['entry_time']).strftime('%H:%M')<'15:14' and p.dt(x['exit_time']).strftime('%H:%M')<'15:15' and x['exit_reason']!='SESSION_END_MARK',('CUTOFF',id,x)
                if id.startswith(('R','Q','S')):assert x['rr']=='E08',('NEW_NON_OI_EXIT',id,x['rr'])
        tags=dict(date=day,cohort=cohort,test_id=id,base_strategy=fid)
        row=dict(**tags,signals=len(signals),quality_filtered=filtered,unresolved=u,rejected=json.dumps(dict(rs)),**metrics)
        daily.append(row);trades.extend(dict(**tags,**x) for x in ts_);decisions.extend(dict(**tags,**x) for x in dd)
        print('DAILY',json.dumps(row),flush=True)
    def wrapped(ns,signals,mode):
        day,fid,cohort=(context[k] for k in ('day','fid','cohort'))
        old=baselines[day,fid];old_d=olddec[day,fid]
        assert Counter(key(day,fid,s) for s in signals)==Counter(keyrow(s) for s in old_d),('CANDIDATE_PARITY_FAIL',day,fid)
        ts_,rs,dd=original_replay(ns,signals,mode);m=ex.metrics(ts_)
        fields=[k for k in h.FIELDS if k in old]
        mismatch={k:[m[k],old[k]] for k in fields if D(str(m[k]))!=D(old[k])}
        def decision_id(x):return (key(day,fid,x),x['decision'],str(x['selected_exit']),str(x.get('blocked_by') or ''))
        exact=h.trade_projection(ts_)==h.trade_projection(oldtrades[day,fid])
        exact_dec=Counter(map(decision_id,dd))==Counter(map(decision_id,old_d))
        ok=not mismatch and exact and exact_dec and dict(rs)==json.loads(old['rejected'])
        parity.append(dict(date=day,test_id=fid,passed=ok,trade_parity=exact,decision_parity=exact_dec,mismatch=json.dumps(mismatch)))
        if not ok:save();raise AssertionError(('W02_BASELINE_DRIFT',day,fid,mismatch,exact,exact_dec))
        record(fid,fid,day,cohort,signals,ts_,rs,dd)
        print('W02_BASELINE_PASS',day,fid,flush=True)
        if cohort!='validation':return ts_,rs,dd
        for c in CASES:
            if c['fid']!=fid:continue
            accepted=[];removed=[]
            for s in signals:
                k=key(day,fid,s);r=features[k]
                score=scores.get((k,c['ref'],c['same'])) if c['ref'] else None
                why=filter_reason(c,s,r,score)
                if why:removed.append(dict(s,decision=why,selected_exit='E08',blocked_by=''))
                else:accepted.append(s)
            # Fresh single-position lock, no filtering of frozen trade outcomes.
            new_t,new_r,new_d=original_replay(ns,accepted,'M01')
            new_r.update(x['decision'] for x in removed)
            assert len(new_d)+len(removed)==len(signals)
            all_d=sorted(new_d+removed,key=lambda s:(p.dt(s['available_at']),p.dt(s['signal_time']),comb.PRIORITY[comb.family(s)]))
            record(c['id'],fid,day,cohort,signals,new_t,new_r,all_d,len(removed))
        return ts_,rs,dd
    # Use identical W02 source adapters; W02 original control dates retain their original warmups.
    w.patch_loader(opt);p.warmup=w2.warm
    w2.patch(t.run_case,"if m['date']=='2026-11-09':warm=json.loads((folder/'native_warmup.json').read_text())[-1]['rows']","if m['date']=='2026-11-09':warm=_w02_trim(json.loads((folder/'native_warmup.json').read_text())[-1]['rows'])",t)
    manifest={r['date']:r for r in json.loads((p.DATA/'session_manifest.json').read_text())}
    assert set(manifest)==set(ds.CONTROL+ds.VALIDATION)
    primary_ns,primary_src,_=init_engine(out,ds.CONTROL[0],'primary-template')
    comb.replay=wrapped
    try:
        for day in ds.CONTROL+ds.VALIDATION:
            control=day in ds.CONTROL;m=manifest[day];folder=p.DATA/day;rows,ready,tag=p.warmup(folder,m)
            warm.append(dict(date=day,source=tag,rows=len(rows),sha256=ds.digest(rows)))
            if control or day==ds.VALIDATION[0]:
                ns,src,original=init_engine(out,day if control else ds.CONTROL[0],'timeframe-template-'+day)
            market,levels,snaps=p.load_market(folder,day)
            for env in (primary_ns,ns):env.update(DATE=day,PREV_DATE=m['previous_session'],EXPECTED_EXPIRY=m['expiry'],market=market,levels=levels,times=[x['time'] for x in market])
            for label,combo,mode,coverage,profile,lid,_ in ex.PACKAGES:
                fid=p.IDS[label];context.update(day=day,fid=fid,cohort=m['cohort'])
                bars=p.bars_for(folder,day,snaps,coverage,profile);p.indicators(bars,rows,ready)
                p.replay(primary_ns,primary_src,bars,mode,combo,lid)
            for c in t.CASES:
                if c[0] not in FIDS:continue
                context.update(day=day,fid=c[0],cohort=m['cohort'])
                t.run_case(ns,src,c,day,folder,m,market,levels,snaps,rows,ready,control,original)
            save();print('DAY_COMPLETE',day,'baseline_checks',len(parity),flush=True)
            if day==ds.CONTROL[-1]:assert len(parity)==45 and all(x['passed'] for x in parity);print('DEVELOPMENT_CONTROL_GATE_PASS 45/45',flush=True)
    finally:comb.replay=original_replay
    assert len(parity)==225 and all(x['passed'] for x in parity)
    assert sum(r['cohort']=='validation' and r['test_id'] in FIDS for r in daily)==180
    assert sum(r['test_id'] not in FIDS for r in daily)==580
    ranked=[]
    for id in list(FIDS)+[c['id'] for c in CASES]:
        dr=[r for r in daily if r['test_id']==id and r['cohort']=='validation'];tt=sorted([r for r in trades if r['test_id']==id and r['cohort']=='validation'],key=lambda x:p.dt(x['exit_time']))
        assert len(dr)==20;met=ex.metrics(tt);net=D(met['modelled_net_pnl']);draw=D(met['modelled_net_drawdown']);u=sum(r['unresolved'] for r in dr)
        row=dict(test_id=id,base_strategy=dr[0]['base_strategy'],sessions=20,active_days=sum(r['trades']>0 for r in dr),profitable_days=sum(D(r['modelled_net_pnl'])>0 for r in dr),losing_days=sum(D(r['modelled_net_pnl'])<0 for r in dr),unresolved=u,recovery=str(round(net/draw,4)) if draw else None,average_net=str(round(net/len(tt),2)) if tt else None,quality_filtered=sum(r['quality_filtered'] for r in dr),**met)
        ranked.append(row)
    for row in sorted(ranked,key=lambda x:D(x['modelled_net_pnl']),reverse=True):print('SELECTIVE_RANK',json.dumps(row),flush=True)
    opt.write(out/'ranked.csv',ranked);save()
    unresolved=sum(x['unresolved'] for x in daily if x['cohort']=='validation')
    if unresolved:
        print('SELECTIVE_REPLAY_REVIEW_REQUIRED baseline 225/225 new 580/580 unresolved',unresolved,'output',out,flush=True)
    else:
        print('SELECTIVE_REPLAY_COMPLETE baseline 225/225 new 580/580 unresolved 0 output',out,flush=True)

if __name__=='__main__':main()
