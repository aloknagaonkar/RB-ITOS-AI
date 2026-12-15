#!/usr/bin/env python3
"""K01–K15 exploratory research on 33 dates; no production changes."""
import json, math
from pathlib import Path
from datetime import datetime
from decimal import Decimal as D
from collections import Counter, defaultdict
import run_oi_expanded_frozen_six_v1 as a
f,v,p,t,h,w,w2,ds,opt,comb,ex=a.f,a.v,a.p,a.t,a.h,a.w,a.w2,a.ds,a.opt,a.comb,a.ex
ROOT=a.ROOT
PREVIOUS=ROOT/'additional-pattern-validation-v1-20261213T185853243082'
OLD=a.OLD_DAYS; NEW=a.NEW_DAYS; DAYS=sorted(OLD+NEW)


def main():
    freeze=a.read_json(a.BASE/'freeze_manifest.json');a.verify(freeze);v.selftest();v.load_features()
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
    folders=(*v.FROZEN,f.OLD,f.PRIOR,f.BENCH,PREVIOUS)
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
    hashes={str(x):a.sha(x) for x in inputs}
    out=ROOT/('complementary-pattern-k-v1-'+datetime.now().strftime('%Y%m%dT%H%M%S%f'));out.mkdir();print('OUTPUT',out,flush=True)
    p.dump(out/'rules.json',dict(dates=DAYS,templates=templates,selective=cfg,packages=kpackages,controls=sorted(controls),source_sha256=hashes,scope='Exploratory 33-session development evidence; K15 route union chosen for research, not independent holdout; E08 for all K cases',production_changes=False))
    w.VALIDATION=set(DAYS);w.patch_loader(opt);p.warmup=w2.warm
    w2.patch(t.run_case,"if m['date']=='2026-11-09':warm=json.loads((folder/'native_warmup.json').read_text())[-1]['rows']","if m['date']=='2026-11-09':warm=_w02_trim(json.loads((folder/'native_warmup.json').read_text())[-1]['rows'])",t)
    pn,ps,_=v.init_engine(out,ds.CONTROL[0],'primary-template');ns,src,original=v.init_engine(out,ds.CONTROL[0],'timeframe-template')
    for env in (pn,ns):env['_w01_validation']=set(DAYS)
    replay=comb.replay;daily=[];trades=[];decisions=[];features=[];similarity=[];parity=[];warm=[]
    def save():
        for name,items in [('daily',daily),('trades',trades),('decisions',decisions),('signal_features',features),('similarity',similarity),('shortlist_parity',parity)]:opt.write(out/(name+'.csv'),items)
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
        market,levels,snaps=p.load_market(folder,day);times=[x['time'] for x in market];clocks=[x['at'] for x in snaps];assert clocks==sorted(clocks)
        for env in (pn,ns):env.update(DATE=day,PREV_DATE=m['previous_session'],EXPECTED_EXPIRY=m['expiry'],market=market,levels=levels,times=times)
        pools=defaultdict(list);outcomes={};context={};seen=[]
        def record(ident,ss,tt,rs,dd):
            assert all(p.dt(x['exit_time'])<p.dt(y['entry_time']) for x,y in zip(tt,tt[1:])),('OVERLAP',day,ident)
            assert all(p.dt(x['entry_time']).strftime('%H:%M')<'15:14' and p.dt(x['exit_time']).strftime('%H:%M')<'15:15' and x['exit_reason']!='SESSION_END_MARK' for x in tt),('CUTOFF',day,ident)
            if not ident.startswith('F'):assert all(x['rr']=='E08' for x in tt)
            met=ex.metrics(tt);u=rs['NO_VALID_EXIT_QUOTE']+rs['MISSING_SESSION_CLOSE_QUOTE'];tags=dict(date=day,test_id=ident,cohort='original_20' if day in OLD else 'additional_13',warmup_source=tag)
            if ident in controls:
                ref=previous[day,ident];diff={k:[met[k],ref[k]] for k in h.FIELDS if k in ref and D(str(met[k]))!=D(ref[k])}
                assert h.trade_projection(tt)==h.trade_projection(prevtr[day,ident]) and not diff and u==int(ref['unresolved']),('CONTROL_DRIFT',day,ident,diff)
                parity.append(dict(date=day,test_id=ident,passed=True))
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
                d,trade=labels[v.key(day,fid,s)].pop(0);r=dict(s,**a.features(s,snaps,clocks),date=day,test_id=fid,cohort='original_20' if day in OLD else 'additional_13');r['entry_tf']=str(s.get('entry_tf') or '');r['actual_tf']=v.dna.normalize(r)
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
                context['fid']=p.IDS[label];pn['simulate']=pn['_frozen_simulate'];bars=p.bars_for(folder,day,snaps,coverage,profile);p.indicators(bars,rows,ready);p.replay(pn,ps,bars,mode,combo,lid)
            for c in t.CASES:
                if c[0] in v.FIDS:
                    context['fid']=c[0];t.run_case(ns,src,c,day,folder,m,market,levels,snaps,rows,ready,False,original)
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
    assert len(parity)==len(controls)*33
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
    u=sum(r['unresolved'] for r in kd);print('K_REPLAY_COMPLETE' if not u else 'K_REPLAY_REVIEW_REQUIRED','cases',len(kd),'control_parity',len(parity),'unresolved',u,'output',out,flush=True)
if __name__=='__main__':main()
