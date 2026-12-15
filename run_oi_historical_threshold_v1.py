#!/usr/bin/env python3
"""Research only: H04 reproduction and H05-H10 OI threshold/strike-agreement sensitivity. Recorded execution, frozen DNA and structural levels retained."""
import json, math, argparse
from bisect import bisect_right
from datetime import timedelta
from pathlib import Path
from datetime import datetime
from decimal import Decimal as D
from collections import Counter, defaultdict
import run_oi_expanded_frozen_six_v1 as a
f,v,p,t,h,w,w2,ds,opt,comb,ex=a.f,a.v,a.p,a.t,a.h,a.w,a.w2,a.ds,a.opt,a.comb,a.ex
ROOT=a.ROOT
PREVIOUS=ROOT/'additional-pattern-validation-v1-20261213T185853243082'
OLD=a.OLD_DAYS; NEW=a.NEW_DAYS; DAYS=sorted(OLD+NEW)


KREF=ROOT/'complementary-pattern-k-v1-20261213T191805576133'
VARIANTS={k:(5,True) for k in ('H04R','H05','H06','H07','H08','H09','H10')}
# Multipliers apply to each existing base confirmation profile, not an absolute replacement.
PARAMS={'H04R':(1.0,False),'H05':(.95,False),'H06':(.90,False),'H07':(.85,False),'H08':(.80,False),'H09':(1.0,True),'H10':(.90,True)}
H04REF=ROOT/'historical-resolution-h04-v1-20261214T051341009913'

def agreement_gate(value, threshold, nearest_count):
    if value is None:return False
    # Existing features round percentages to two decimals. Compare the same rounded lattice.
    # Nearest-count thresholds on 11 pairs: 55% -> 6/11, 65% -> 7/11.
    target=round(100*math.floor(threshold*11/100+.5)/11,2) if nearest_count else threshold
    return value>=target

def scaled_regime(r,scale,nearest_count):
    if r['feature_status']!='OK':return 'INVALID_SNAPSHOT'
    a,b,c,m,e,g=[v.number(r,k) for k in ('directional_oi_1m','directional_oi_3m','directional_oi_5m','directional_move_5m','trend_efficiency_5m','strike_agreement_5m')]
    if any(x is None for x in (a,b,c,m,e,g)):return 'INSUFFICIENT_HISTORY'
    if b<=0 or m<=0:return 'DIRECTION_CONFLICT'
    if abs(e)<.25:return 'CHOPPY'
    if a>=15*scale and b>=30*scale and c>0 and agreement_gate(g,65,nearest_count) and e>=.5 and m>=15:return 'STRONG_ALIGNED'
    if a>=5*scale and b>=15*scale and c>0 and agreement_gate(g,55,nearest_count) and e>=.3 and m>=10:return 'MODERATE_ALIGNED'
    if a<=0 and c>0:return 'RECENT_OI_WEAKENING'
    return 'OTHER'

def scaled_opening(s,r,scale,nearest_count):
    a=v.number(r,'directional_oi_1m');b=v.number(r,'directional_oi_3m');g=v.number(r,'strike_agreement_3m')
    result=['OCE' if s['side']=='CE' else 'OPE']
    if a is not None and b is not None and a>0 and b>0:result.append('O01')
    if a is not None and b is not None and g is not None:
        if a>=5*scale and b>=15*scale and agreement_gate(g,55,nearest_count):result.append('O02')
        if a>=15*scale and b>=30*scale and agreement_gate(g,65,nearest_count):result.append('O03')
    if scaled_regime(r,scale,nearest_count) in v.ALIGNED:result.append('O04')
    if a is not None and a>=15*scale:result.append('O05')
    return result

def threshold_selftest():
    r=dict(feature_status='OK',directional_oi_1m=15,directional_oi_3m=30,directional_oi_5m=40,directional_move_5m=20,trend_efficiency_5m=.6,strike_agreement_5m=65,strike_agreement_3m=65)
    for a1 in (-1,0,4.9,5,14.9,15,30,None):
        for a3 in (-1,0,14.9,15,29.9,30,None):
            for g in (45.45,54.55,55,63.64,65,72.73,None):
                z=dict(r,directional_oi_1m=a1,directional_oi_3m=a3,strike_agreement_3m=g,strike_agreement_5m=g)
                assert scaled_regime(z,1,False)==v.regime(z)
                for side in ('CE','PE'):assert scaled_opening(dict(side=side),z,1,False)==f.opening_filters(dict(side=side),z)
    assert scaled_regime(dict(r,directional_oi_1m=13.5,directional_oi_3m=27),.9,False)=='STRONG_ALIGNED'
    assert not agreement_gate(45.45,55,True) and agreement_gate(54.55,55,True) and agreement_gate(63.64,65,True)
    assert not agreement_gate(54.55,55,False) and not agreement_gate(63.64,65,False)
    print('THRESHOLD_SELFTEST_PASS',flush=True)


def sample_minutes(day,raw):
    clocks=[s['at'] for s in raw]; start=p.dt(day+'T09:15:00+05:30'); result=[]
    for i in range(376):
        boundary=start+timedelta(minutes=i); j=bisect_right(clocks,boundary)-1
        if j<0 or (boundary-clocks[j]).total_seconds()>30:continue
        s=raw[j];result.append(dict(s,at=boundary,source_at=s['at']))
    return result

def quality_features(signal,raw,rawclocks,oi,oiclocks,wing,minute):
    if wing==10 and not minute:return a.features(signal,raw,rawclocks)
    at=p.dt(signal['available_at']); boundary=at.replace(second=0,microsecond=0) if minute else at
    i=bisect_right(oiclocks,boundary)-1
    empty=dict(feature_status='INVALID_SNAPSHOT',feature_snapshot_at='',snapshot_age_seconds='',feature_spot='',feature_atm='',oi_source_at='',oi_sample_boundary='')
    for n in a.LOOKBACKS:
        empty['status_'+str(n)+'m']='NO_CURRENT_SNAPSHOT'
        for k in ('directional_oi','strike_agreement','directional_move','price_range','trend_efficiency'):empty[k+'_'+str(n)+'m']=''
    if i<0:return empty
    cur=oi[i]
    if not cur['valid'] or (boundary-oiclocks[i]).total_seconds()>(0 if minute else 30):return empty
    atm=min(cur['chain'],key=lambda k:(abs(k-cur['spot']),k));ks=[atm+50*k for k in range(-wing,wing+1)]
    if not all(k in cur['chain'] and set(cur['chain'][k])=={'CE','PE'} for k in ks):return empty
    # Keep the original recorded price feature path, not a minute-sampled price path.
    try:r=a.features(signal,raw,rawclocks)
    except AssertionError as err:
        if not err.args or not isinstance(err.args[0],tuple) or err.args[0][0] not in ('NO_CURRENT_SNAPSHOT','INVALID_CURRENT_FEATURE'):raise
        return empty
    direction=1 if signal['side']=='CE' else -1
    r.update(feature_snapshot_at=oiclocks[i].isoformat(),snapshot_age_seconds=(at-oiclocks[i]).total_seconds(),feature_spot=cur['spot'],feature_atm=atm,oi_source_at=cur.get('source_at',cur['at']).isoformat(),oi_sample_boundary=boundary.isoformat())
    for n in a.LOOKBACKS:
        target=boundary-timedelta(minutes=n);j=bisect_right(oiclocks,target)-1;status='OK';momentum=agreement=''
        if j<0:status='NO_HISTORY'
        elif (target-oiclocks[j]).total_seconds()>(0 if minute else 30):status='STALE_HISTORY'
        else:
            old=oi[j]
            if not old['valid'] or old['unit']!=cur['unit'] or old['prev']!=cur['prev'] or any(k not in old['chain'] or set(old['chain'][k])!={'CE','PE'} for k in ks):status='CHAIN_DISCONTINUITY'
            else:
                delta=[direction*((cur['chain'][k]['PE']-old['chain'][k]['PE'])-(cur['chain'][k]['CE']-old['chain'][k]['CE'])) for k in ks]
                momentum=round(sum(delta)/100000,6);agreement=round(100*sum(x>0 for x in delta)/len(delta),2)
        suffix='_'+str(n)+'m';r['oi_status'+suffix]=status;r['directional_oi'+suffix]=momentum;r['strike_agreement'+suffix]=agreement
        # Keep price fields and their original provenance/status unchanged.
    return r

def trade_identity(r):
    return (r['date'],r['setup'],r['side'],p.dt(r['signal_time']).isoformat(),str(r.get('entry_tf') or ''),str(D(str(r['zone']))) if r.get('zone') not in (None,'') else '')

def main():
    parser=argparse.ArgumentParser();parser.add_argument('variant',choices=VARIANTS);args=parser.parse_args();variant=args.variant;wing,minute=VARIANTS[variant]
    assert KREF.is_dir() and H04REF.is_dir(),(KREF,H04REF)
    scale,nearest_count=PARAMS[variant]
    print('H_VARIANT',variant,'wing',wing,'minute_oi',minute,flush=True)
    freeze=a.read_json(a.BASE/'freeze_manifest.json');a.verify(freeze);v.selftest();v.load_features();threshold_selftest()
    # Frozen feature and template gates run before any in-process override.
    original_profiles=dict(p.cov.PROFILES)
    assert t.cov.PROFILES is p.cov.PROFILES and p.mtf.tf.cov.PROFILES is p.cov.PROFILES
    print('THRESHOLD_VARIANT',variant,'scale',scale,'nearest_count',nearest_count,flush=True)
    assert len(DAYS)==33 and len(v.CASES)==29
    assert {k:list(f.PACKAGES[k]) for k in f.SHORTLIST}==freeze['shortlist']
    reference=v.read(v.FEATURE);groups={};templates={}
    for name in ('ORIGINAL_ONLY','EXPANDED_DEV'):
        unique={}
        for r in reference:
            r['actual_tf']=v.dna.normalize(r)
            if r['cohort']!='development' or (name=='ORIGINAL_ONLY' and r['test_id'] not in v.dna.ORIGINAL):continue
            if r['outcome_label']=='WIN' and v.dna.eligible(r)=='ELIGIBLE' and v.dna.complete(r):unique.setdefault(v.dna.event(r),r)
        assert len(unique)==(13 if name=='ORIGINAL_ONLY' else 37)
        templates[name]=list(unique.values())
        for same in (True,False):
            g=defaultdict(list)
            for r in unique.values():g[v.dna.group(r,same)].append(r)
            groups[name,same]=g
    assert templates['ORIGINAL_ONLY']==freeze['similarity_templates'], 'TEMPLATE_DRIFT'
    packages={k:rs for k,rs in f.PACKAGES.items() if k.startswith(('C','P'))}
    assert len(packages)==16
    cfg={c['id']:c for c in v.CASES}
    assert len(cfg)==29
    extra=[v.case('K10R','F12','03','CE',('MODERATE_ALIGNED',)),v.case('K11R','F01','03','CE',('CHOPPY',)),v.case('K12R','F14','04','PE',('MODERATE_ALIGNED',)),v.case('K13R','F11','05','PE',('OTHER',))]
    cfg.update({c['id']:c for c in extra})
    kpackages={'K01':('S08',),'K02':('Q01',),'K03':('Q04',),'K04':('Q06',),'K05':('S08','Q01'),'K06':('S08','Q06'),'K07':('S08','Q01','Q06'),'K08':('OCE',),'K09':('OPE',),'K10':('K10R',),'K11':('K11R',),'K12':('K12R',),'K13':('K13R',),'K14':tuple(f.PACKAGES['P05']),'K15':('S08','Q01','Q06','K10R','K11R','K12R','K13R')}
    previous={};prevtr=defaultdict(list)
    folders=(*v.FROZEN,f.OLD,f.PRIOR,f.BENCH,PREVIOUS,KREF)
    for folder in folders:
        for r in v.read(folder/'daily.csv'):
            if r['date'] in DAYS:previous[r['date'],r['test_id']]=r
        grouped=defaultdict(list)
        for r in v.read(folder/'trades.csv'):
            if r['date'] in DAYS:grouped[r['date'],r['test_id']].append(r)
        prevtr.update(grouped)
    controls=set(f.SHORTLIST)|{'S08','Q01','Q04','Q06','R10','P05'}
    assert all((d,k) in previous for d in DAYS for k in controls)
    manifest={r['date']:r for folder in (p.DATA,a.NEW) for r in a.read_json(folder/'session_manifest.json') if r['date'] in DAYS};assert set(manifest)==set(DAYS)
    inputs=[Path(__file__),Path(a.__file__),a.BASE/'freeze_manifest.json',a.NEW/'session_manifest.json',p.DATA/'session_manifest.json',a.FIX/'warmup_audit.json']
    for folder in folders:inputs.extend(folder/n for n in ('daily.csv','trades.csv'))
    for day in DAYS:
        inputs.extend(x for x in ((p.DATA if day in OLD else a.NEW)/day).iterdir() if x.is_file())
        if day in NEW:inputs.extend(x for x in (a.FIX/day).iterdir() if x.is_file())
    inputs.extend(H04REF/n for n in ('daily.csv','trades.csv','rules.json'))
    inputs.extend(Path(m.__file__) for m in (v,f,p,t,p.cov,p.mtf.tf))
    hashes={str(x):a.sha(x) for x in inputs}
    ref04={(r['date'],r['test_id']):r for r in v.read(H04REF/'daily.csv')}
    tr04=defaultdict(list)
    for r in v.read(H04REF/'trades.csv'):tr04[r['date'],r['test_id']].append(r)
    assert len(ref04)==33*(9+27)
    h04parity=[]
    out=ROOT/('historical-resolution-'+variant.lower()+'-v1-'+datetime.now().strftime('%Y%m%dT%H%M%S%f'));out.mkdir();print('OUTPUT',out,flush=True)
    p.dump(out/'rules.json',dict(dates=DAYS,templates=templates,selective=cfg,packages=kpackages,controls=sorted(controls),source_sha256=hashes,variant=variant,wing=wing,minute_oi=minute,scope='Threshold sensitivity only; original DNA distance inputs and references unchanged; relative scaling of base confirmation profiles and positive regime/opening momentum gates. Full recorded structural levels, price inputs and execution quotes retained. Base F controls may contain legacy exits; selective and K routes E08 only. Sample availability at minute boundary, original snapshot source age <=30s. H04R must reproduce H04; H05-H10 exploratory, not independent validation.',threshold_multiplier=scale,agreement_nearest_count=nearest_count,original_profiles=original_profiles,effective_profiles={k:x*scale for k,x in original_profiles.items()},production_changes=False))
    w.VALIDATION=set(DAYS);w.patch_loader(opt);p.warmup=w2.warm
    w2.patch(t.run_case,"if m['date']=='2026-11-09':warm=json.loads((folder/'native_warmup.json').read_text())[-1]['rows']","if m['date']=='2026-11-09':warm=_w02_trim(json.loads((folder/'native_warmup.json').read_text())[-1]['rows'])",t)
    pn,ps,_=v.init_engine(out,ds.CONTROL[0],'primary-template');ns,src,original=v.init_engine(out,ds.CONTROL[0],'timeframe-template')
    for env in (pn,ns):env['_w01_validation']=set(DAYS)
    # Patch only in this process, after the frozen loaders and self-tests have run.
    p.cov.PROFILES.update({k:x*scale for k,x in original_profiles.items()})
    v.regime=lambda r:scaled_regime(r,scale,nearest_count)
    f.opening_filters=lambda s,r:scaled_opening(s,r,scale,nearest_count)
    replay=comb.replay;daily=[];trades=[];decisions=[];features=[];similarity=[];parity=[];warm=[]
    def save():
        for name,items in [('daily',daily),('trades',trades),('decisions',decisions),('signal_features',features),('similarity',similarity),('shortlist_parity',parity),('h04_parity',h04parity)]:opt.write(out/(name+'.csv'),items)
        p.dump(out/'warmup_provenance.json',warm)
    for day in DAYS:
        folder=(p.DATA if day in OLD else a.NEW)/day;m=manifest[day];rows,ready,tag=p.warmup(folder,m)
        if day in NEW:
            assert len(rows)==360
            native=a.read_json(folder/'native_warmup.json');fixed=a.read_json(a.FIX/day/'native_warmup.json');assert len(native)==len(fixed)==20
            for x,y in zip(native,fixed):assert x['date']==y['date'] and w2.trim(x['rows'])==y['rows'] and ds.digest(y['rows'])==y['normalized_sha256']
            expected=v.read(a.FIX/day/'one_session_recorded_warmup.csv') if tag=='RECORDED_WARMUP' else fixed[-1]['rows']
            assert [(p.dt(x['timestamp']),tuple(float(x[k]) for k in p.FIELDS)) for x in rows]==[(p.dt(x['timestamp']),tuple(float(x[k]) for k in p.FIELDS)) for x in expected]
        warm.append(dict(date=day,source=tag,ready=ready.isoformat(),rows=len(rows)))
        market,levels,raw=p.load_market(folder,day);times=[x['time'] for x in market];rawclocks=[x['at'] for x in raw];assert rawclocks==sorted(rawclocks)
        snaps=sample_minutes(day,raw) if minute else raw;clocks=[x['at'] for x in snaps]
        assert clocks==sorted(set(clocks)),('DUPLICATE_CLOCK',day)
        # Preserve original market/levels/times for execution and structure.
        if minute:assert all(0<=(x['at']-x['source_at']).total_seconds()<=30 for x in snaps)
        for env in (pn,ns):env.update(DATE=day,PREV_DATE=m['previous_session'],EXPECTED_EXPIRY=m['expiry'],market=market,levels=levels,times=times)
        pools=defaultdict(list);outcomes={};context={};seen=[]
        def record(ident,ss,tt,rs,dd):
            assert all(p.dt(x['exit_time'])<p.dt(y['entry_time']) for x,y in zip(tt,tt[1:])),('OVERLAP',day,ident)
            assert all(p.dt(x['entry_time']).strftime('%H:%M')<'15:14' and p.dt(x['exit_time']).strftime('%H:%M')<'15:15' and x['exit_reason']!='SESSION_END_MARK' for x in tt),('CUTOFF',day,ident)
            if not ident.startswith('F'):assert all(x['rr']=='E08' for x in tt)
            met=ex.metrics(tt);u=rs['NO_VALID_EXIT_QUOTE']+rs['MISSING_SESSION_CLOSE_QUOTE'];tags=dict(date=day,test_id=ident,cohort='original_20' if day in OLD else 'additional_13',warmup_source=tag)
            if ident in controls or ident in kpackages:
                ref=previous[day,ident];diff={k:[met[k],ref[k]] for k in h.FIELDS if k in ref and D(str(met[k]))!=D(ref[k])}
                exact=h.trade_projection(tt)==h.trade_projection(prevtr[day,ident]);passed=exact and not diff and u==int(ref['unresolved'])
                if variant=='H01':assert passed,('CONTROL_DRIFT',day,ident,diff)
                parity.append(dict(date=day,test_id=ident,passed=passed,exact_trades=exact,metric_diff=json.dumps(diff),unresolved=u))
            r04=ref04[day,ident];d04={k:[met[k],r04[k]] for k in h.FIELDS if k in r04 and D(str(met[k]))!=D(r04[k])}
            exact04=h.trade_projection(tt)==h.trade_projection(tr04[day,ident]);passed04=exact04 and not d04 and u==int(r04['unresolved']) and len(ss)==int(r04['signals']) and dict(rs)==json.loads(r04['rejected'])
            h04parity.append(dict(date=day,test_id=ident,passed=passed04,exact_trades=exact04,metric_diff=json.dumps(d04),unresolved=u))
            if variant=='H04R':assert passed04,('H04_REGRESSION_DRIFT',day,ident,d04)
            daily.append(dict(**tags,signals=len(ss),unresolved=u,rejected=json.dumps(dict(rs)),**met));trades.extend(dict(**tags,**x) for x in tt);decisions.extend(dict(**tags,**x) for x in dd)
        def capture(env,signals,mode):
            fid=context['fid'];seen.append(fid)
            # Baseline outcomes are report-only. Quality decisions use only as-of features.
            bt,br,bd=replay(env,signals,mode);record(fid,signals,bt,br,bd)
            executed=iter(bt);labels=defaultdict(list)
            for d in bd:
                trade=next(executed) if d['decision']=='EXECUTED' else None
                if trade is not None:assert all(str(d[k])==str(trade[k]) for k in ('setup','side','signal_time','available_at'))
                labels[v.key(day,fid,d)].append((d,trade))
            assert next(executed,None) is None
            for i,s in enumerate(signals):
                d,trade=labels[v.key(day,fid,s)].pop(0);r=dict(s,**quality_features(s,raw,rawclocks,snaps,clocks,wing,minute),date=day,test_id=fid,cohort='original_20' if day in OLD else 'additional_13');r['entry_tf']=str(s.get('entry_tf') or '');r['actual_tf']=v.dna.normalize(r)
                net=D(str(trade['gross_pnl']))-100 if trade else None
                r.update(decision=d['decision'],outcome_label='NOT_EXECUTED' if trade is None else 'WIN' if net>0 else 'NON_WIN',outcome_net='' if net is None else str(net),outcome_mfe=trade['spot_mfe'] if trade else '',outcome_mae=trade['spot_mae'] if trade else '',outcome_exit=trade['exit_reason'] if trade else '',actual_initial_risk=abs(float(trade['entry_spot'])-float(trade['stop'])) if trade else '',market_regime=v.regime(r) if v.base_eligible(r) else 'TIME_INELIGIBLE')
                scores={}
                for (name,same),g in groups.items():
                    candidates=g.get(v.dna.group(r,same),[]);status=v.dna.eligible(r);score=None;nearest=None
                    if status=='ELIGIBLE':
                        if not v.dna.complete(r):status='INCOMPLETE'
                        elif not candidates:status='NO_TEMPLATE'
                        else:nearest=min(candidates,key=lambda x:v.dna.distance(r,x));score=v.dna.distance(r,nearest);status='COMPARABLE'
                    # Filters use the exact frozen base-eligibility rule, independent of baseline decision.
                    scores[name,same]=min(v.dna.distance(r,x) for x in candidates) if candidates and v.dna.complete(r) and v.base_eligible(r) else None
                    similarity.append(dict(r,reference_set=name,mode='S01_SAME_TF' if same else 'S02_CROSS_TF',similarity_status=status,dna_distance=score,reference_date=nearest['date'] if nearest else '',reference_signal=nearest['signal_time'] if nearest else '',reference_tf=nearest['actual_tf'] if nearest else ''))
                eligible=[rid for rid,c in cfg.items() if c['fid']==fid and not v.filter_reason(c,s,r,scores.get((c['ref'],c['same'])))];
                if r['feature_status']!='OK':eligible=[]
                if 'R10' in eligible:eligible.extend(f.opening_filters(s,r))
                features.append(dict(r,eligible_routes=json.dumps(eligible)))
                if eligible:
                    token=f'{fid}:{i}';tt,rs=env['simulate']([dict(s)],'E08');outcomes[token]=(tt,rs)
                    for rid in eligible:pools[rid].append(dict(s,_route=rid,_token=token))
            assert not any(labels.values())
            return bt,br,bd
        comb.replay=capture
        try:
            for label,combo,mode,coverage,profile,lid,_ in ex.PACKAGES:
                context['fid']=p.IDS[label];pn['simulate']=pn['_frozen_simulate'];bars=p.bars_for(folder,day,snaps,coverage if wing==10 else 'ATM5',profile);p.indicators(bars,rows,ready);p.replay(pn,ps,bars,mode,combo,lid)
            for c in t.CASES:
                if c[0] in v.FIDS:
                    context['fid']=c[0];case=c if wing==10 else (*c[:4],'ATM5',*c[5:]);t.run_case(ns,src,case,day,folder,m,market,levels,snaps,rows,ready,False,original)
        finally:comb.replay=replay
        assert Counter(seen)==Counter(v.FIDS),('BASE_COVERAGE',seen)
        def dispatch(ss,rr):
            assert len(ss)==1 and rr=='E08';s=ss[0];tt,rs=outcomes[s['_token']];return [dict(x,source_route=s['_route']) for x in tt],Counter(rs)
        for ident,routes in {**{k:(k,) for k in sorted(controls) if k in cfg},**{k:packages[k] for k in sorted(controls) if k in packages},**kpackages}.items():
            unique={}
            for rid in routes:
                for s in pools[rid]:unique.setdefault(s['_token'],s)
            ss=list(unique.values());tt,rs,dd=replay(dict(times=times,simulate=dispatch),ss,'M01');record(ident,ss,tt,rs,dd)
        save();print('K_DAY_COMPLETE',day,'K_cases',15,'control_parity',len(parity),flush=True)
    assert len(parity)==(len(controls)+len(kpackages))*33
    kd=[r for r in daily if r['test_id'] in kpackages];assert len(kd)==495
    ranked=[]
    for ident in kpackages:
        for cohort,days in [('original_20',OLD),('additional_13',NEW),('combined_33',DAYS)]:
            dr=[r for r in kd if r['test_id']==ident and r['date'] in days];assert len(dr)==len(days)
            tt=sorted([r for r in trades if r['test_id']==ident and r['date'] in days],key=lambda r:p.dt(r['exit_time']))
            row=dict(test_id=ident,cohort=cohort,sessions=len(days),active_days=sum(r['trades']>0 for r in dr),profitable_days=sum(D(r['modelled_net_pnl'])>0 for r in dr),losing_days=sum(D(r['modelled_net_pnl'])<0 for r in dr),unresolved=sum(r['unresolved'] for r in dr),**ex.metrics(tt));ranked.append(row);print('K_RANK',json.dumps(row),flush=True)
    opt.write(out/'k_ranked.csv',ranked);opt.write(out/'k_daily.csv',kd)
    sides=[]
    for ident in ('K08','K09','K14','K15'):
        for side in ('CE','PE'):
            for cohort,days in [('original_20',OLD),('additional_13',NEW),('combined_33',DAYS)]:
                tt=sorted([r for r in trades if r['test_id']==ident and r['date'] in days and r['side']==side and comb.family(r)=='05'],key=lambda r:p.dt(r['exit_time']))
                row=dict(test_id=ident,side=side,cohort=cohort,**ex.metrics(tt));sides.append(row);print('K_OPENING_SIDE',json.dumps(row),flush=True)
    opt.write(out/'k_opening_sides.csv',sides)
    a.verify(freeze);assert all(a.sha(q)==expected for q,expected in hashes.items()),'INPUT_DRIFT'
    comparisons=[];details=[]
    for ident in sorted(controls|set(kpackages)):
        base=[r for day in DAYS for r in prevtr[day,ident]];new=[r for r in trades if r['test_id']==ident]
        bmap=defaultdict(list);nmap=defaultdict(list)
        for r in base:bmap[trade_identity(r)].append(r)
        for r in new:nmap[trade_identity(r)].append(r)
        matched=missed=added=base_wins=retained_wins=0
        for key in sorted(set(bmap)|set(nmap)):
            bb=sorted(bmap[key],key=lambda r:p.dt(r['entry_time']));nn=sorted(nmap[key],key=lambda r:p.dt(r['entry_time']))
            for i in range(max(len(bb),len(nn))):
                b=bb[i] if i<len(bb) else None;n=nn[i] if i<len(nn) else None
                bw=b is not None and D(str(b['gross_pnl']))>100
                base_wins+=bw;retained_wins+=bool(bw and n is not None);matched+=bool(b is not None and n is not None);missed+=bool(b is not None and n is None);added+=bool(b is None and n is not None)
                details.append(dict(variant=variant,test_id=ident,date=key[0],setup=key[1],side=key[2],signal_time=key[3],entry_tf=key[4],zone=key[5],status='MATCHED' if b and n else 'MISSED' if b else 'NEW',baseline_net=str(D(str(b['gross_pnl']))-100) if b else '',variant_net=str(D(str(n['gross_pnl']))-100) if n else '',baseline_entry=b['entry_time'] if b else '',variant_entry=n['entry_time'] if n else '',entry_delay_seconds=(p.dt(n['entry_time'])-p.dt(b['entry_time'])).total_seconds() if b and n else None))
        bm=ex.metrics(sorted(base,key=lambda r:p.dt(r['exit_time'])));nm=ex.metrics(sorted(new,key=lambda r:p.dt(r['exit_time'])))
        result=dict(variant=variant,test_id=ident,baseline_trades=len(base),variant_trades=len(new),matched=matched,missed=missed,new=added,baseline_net_wins=base_wins,retained_baseline_win_signals=retained_wins,baseline_net=bm['modelled_net_pnl'],variant_net=nm['modelled_net_pnl'],baseline_metrics=json.dumps(bm,default=str),variant_metrics=json.dumps(nm,default=str))
        comparisons.append(result);print('H_COMPARISON',json.dumps(result,default=str),flush=True)
    opt.write(out/'h_comparison.csv',comparisons);opt.write(out/'h_trade_matching.csv',details)
    comparisons=[];details=[]
    for ident in sorted(controls|set(kpackages)):
        base=[r for day in DAYS for r in tr04[day,ident]];new=[r for r in trades if r['test_id']==ident]
        bmap=defaultdict(list);nmap=defaultdict(list)
        for r in base:bmap[trade_identity(r)].append(r)
        for r in new:nmap[trade_identity(r)].append(r)
        matched=missed=added=base_wins=retained_wins=0
        for key in sorted(set(bmap)|set(nmap)):
            bb=sorted(bmap[key],key=lambda r:p.dt(r['entry_time']));nn=sorted(nmap[key],key=lambda r:p.dt(r['entry_time']))
            for i in range(max(len(bb),len(nn))):
                b=bb[i] if i<len(bb) else None;n=nn[i] if i<len(nn) else None
                bw=b is not None and D(str(b['gross_pnl']))>100
                base_wins+=bw;retained_wins+=bool(bw and n is not None);matched+=bool(b is not None and n is not None);missed+=bool(b is not None and n is None);added+=bool(b is None and n is not None)
                details.append(dict(variant=variant,test_id=ident,date=key[0],setup=key[1],side=key[2],signal_time=key[3],entry_tf=key[4],zone=key[5],status='MATCHED' if b and n else 'MISSED' if b else 'NEW',baseline_net=str(D(str(b['gross_pnl']))-100) if b else '',variant_net=str(D(str(n['gross_pnl']))-100) if n else '',baseline_entry=b['entry_time'] if b else '',variant_entry=n['entry_time'] if n else '',entry_delay_seconds=(p.dt(n['entry_time'])-p.dt(b['entry_time'])).total_seconds() if b and n else None))
        bm=ex.metrics(sorted(base,key=lambda r:p.dt(r['exit_time'])));nm=ex.metrics(sorted(new,key=lambda r:p.dt(r['exit_time'])))
        result=dict(variant=variant,test_id=ident,baseline_trades=len(base),variant_trades=len(new),matched=matched,missed=missed,new=added,baseline_net_wins=base_wins,retained_baseline_win_signals=retained_wins,baseline_net=bm['modelled_net_pnl'],variant_net=nm['modelled_net_pnl'],baseline_metrics=json.dumps(bm,default=str),variant_metrics=json.dumps(nm,default=str))
        comparisons.append(result);print('H04_COMPARISON',json.dumps(result,default=str),flush=True)
    opt.write(out/'h04_comparison.csv',comparisons);opt.write(out/'h04_trade_matching.csv',details)
    u=sum(r['unresolved'] for r in daily);exact=sum(r['passed'] for r in parity)
    assert len(h04parity)==len(ref04)==1188
    exact04=sum(r['passed'] for r in h04parity)
    if variant=='H04R':assert exact04==1188
    print('H_THRESHOLD_COMPLETE' if not u else 'H_THRESHOLD_REVIEW_REQUIRED',variant,'K_cases',len(kd),'comparison_cases',len(parity),'exact_vs_H01',exact,'H04_cases',len(h04parity),'exact_vs_H04',exact04,'unresolved',u,'output',out,flush=True)
    if u:raise SystemExit(2)
if __name__=='__main__':main()
