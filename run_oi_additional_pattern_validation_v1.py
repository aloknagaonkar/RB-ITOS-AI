#!/usr/bin/env python3
"""Repeat frozen pattern research on 13 additional dates. Research only."""
import json, math
from pathlib import Path
from datetime import datetime
from decimal import Decimal as D
from collections import Counter, defaultdict
import run_oi_expanded_frozen_six_v1 as a
f,v,p,t,h,w,w2,ds,opt,comb,ex=a.f,a.v,a.p,a.t,a.h,a.w,a.w2,a.ds,a.opt,a.comb,a.ex
ROOT=a.ROOT
PREVIOUS=ROOT/'expanded-frozen-six-v1-20261213T184603141594'
OLD=a.OLD_DAYS; DAYS=a.NEW_DAYS


def main():
    freeze=a.read_json(a.BASE/'freeze_manifest.json');a.verify(freeze);v.selftest();v.load_features()
    assert len(DAYS)==13 and len(v.CASES)==29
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
    previous={(r['date'],r['test_id']):r for r in v.read(PREVIOUS/'daily.csv') if r['date'] in DAYS};assert len(previous)==78
    prevtr=defaultdict(list)
    for r in v.read(PREVIOUS/'trades.csv'):
        if r['date'] in DAYS:prevtr[r['date'],r['test_id']].append(r)
    manifest={r['date']:r for r in a.read_json(a.NEW/'session_manifest.json')};assert set(manifest)==set(DAYS)
    inputs=[Path(__file__),Path(a.__file__),a.BASE/'freeze_manifest.json',PREVIOUS/'daily.csv',PREVIOUS/'trades.csv',a.NEW/'session_manifest.json',a.FIX/'warmup_audit.json']
    for day in DAYS:
        inputs.extend(x for x in (a.NEW/day).iterdir() if x.is_file());inputs.extend(x for x in (a.FIX/day).iterdir() if x.is_file())
    hashes={str(x):a.sha(x) for x in inputs}
    out=ROOT/('additional-pattern-validation-v1-'+datetime.now().strftime('%Y%m%dT%H%M%S%f'));out.mkdir();print('OUTPUT',out,flush=True)
    p.dump(out/'rules.json',dict(dates=DAYS,templates=templates,selective=v.CASES,packages=packages,scales=v.dna.SCALES,thresholds=[.5,1,1.5],source_sha256=hashes,scope='Retrospective replication, no retuning; legacy base exits for reference only; all selective and package executions E08',production_changes=False))
    w.VALIDATION=set(OLD+DAYS);w.patch_loader(opt);p.warmup=w2.warm
    w2.patch(t.run_case,"if m['date']=='2026-11-09':warm=json.loads((folder/'native_warmup.json').read_text())[-1]['rows']","if m['date']=='2026-11-09':warm=_w02_trim(json.loads((folder/'native_warmup.json').read_text())[-1]['rows'])",t)
    pn,ps,_=v.init_engine(out,ds.CONTROL[0],'primary-template');ns,src,original=v.init_engine(out,ds.CONTROL[0],'timeframe-template')
    for env in (pn,ns):env['_w01_validation']=set(OLD+DAYS)
    replay=comb.replay;daily=[];trades=[];decisions=[];features=[];similarity=[];parity=[];warm=[]
    def save():
        for name,items in [('daily',daily),('trades',trades),('decisions',decisions),('signal_features',features),('similarity',similarity),('shortlist_parity',parity)]:opt.write(out/(name+'.csv'),items)
        p.dump(out/'warmup_provenance.json',warm)
    for day in DAYS:
        folder=a.NEW/day;m=manifest[day];rows,ready,tag=p.warmup(folder,m);assert len(rows)==360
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
            met=ex.metrics(tt);u=rs['NO_VALID_EXIT_QUOTE']+rs['MISSING_SESSION_CLOSE_QUOTE'];tags=dict(date=day,test_id=ident,cohort='additional_13',warmup_source=tag)
            if ident in f.SHORTLIST:
                ref=previous[day,ident];diff={k:[met[k],ref[k]] for k in h.FIELDS if k in ref and D(str(met[k]))!=D(ref[k])}
                assert h.trade_projection(tt)==h.trade_projection(prevtr[day,ident]) and not diff and u==int(ref['unresolved']) and len(ss)==int(ref['signals']) and dict(rs)==json.loads(ref['rejected']),('SHORTLIST_DRIFT',day,ident,diff)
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
                d,trade=labels[v.key(day,fid,s)].pop(0);r=dict(s,**a.features(s,snaps,clocks),date=day,test_id=fid,cohort='additional_13');r['entry_tf']=str(s.get('entry_tf') or '');r['actual_tf']=v.dna.normalize(r)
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
        for ident,routes in {**{k:(k,) for k in cfg},**packages}.items():
            unique={}
            for rid in routes:
                for s in pools[rid]:unique.setdefault(s['_token'],s)
            ss=list(unique.values());tt,rs,dd=replay(dict(times=times,simulate=dispatch),ss,'M01');record(ident,ss,tt,rs,dd)
        save();print('PATTERN_DAY_COMPLETE',day,'cases',54,'shortlist_parity',len(parity),flush=True)
    assert len(daily)==702 and len(parity)==78 and len(similarity)==4*len(features)
    ranked=[]
    for ident in (*v.FIDS,*cfg,*packages):
        dr=[r for r in daily if r['test_id']==ident];tt=sorted([r for r in trades if r['test_id']==ident],key=lambda r:p.dt(r['exit_time']));assert len(dr)==13
        row=dict(test_id=ident,sessions=13,active_days=sum(r['trades']>0 for r in dr),profitable_days=sum(D(r['modelled_net_pnl'])>0 for r in dr),losing_days=sum(D(r['modelled_net_pnl'])<0 for r in dr),unresolved=sum(r['unresolved'] for r in dr),**ex.metrics(tt));ranked.append(row);print('PATTERN_RANK',json.dumps(row),flush=True)
    opt.write(out/'ranked.csv',ranked)
    # Same descriptive similarity matrix as DNA V2; report baseline executed outcomes separately from fresh strategy replay.
    buckets=defaultdict(list)
    for r in similarity:
        if v.dna.eligible(r)=='ELIGIBLE':buckets[r['reference_set'],r['mode'],r['test_id'],r['setup'],r['side'],r['actual_tf']].append(r)
    report=[]
    for key,base in sorted(buckets.items()):
        comp=[r for r in base if r['similarity_status']=='COMPARABLE']
        subsets=[('BASE',base),('COMPARABLE',comp)]+[(str(x),[r for r in comp if r['dna_distance']<=x]) for x in (.5,1,1.5)]
        for label,subset in subsets:
            row=dict(zip(('reference_set','mode','test_id','setup','side','tf'),key),filter=label,**v.dna.stats(subset));report.append(row)
    opt.write(out/'similarity_summary.csv',report)
    regimes=defaultdict(list)
    for r in features:regimes[r['test_id'],r['setup'],r['side'],r['market_regime']].append(r)
    opt.write(out/'regime_summary.csv',[dict(zip(('test_id','setup','side','regime'),key),**v.dna.stats(rr)) for key,rr in sorted(regimes.items())])
    # Compare with the original 20-session outputs; do not pool distinct strategies.
    olddaily={};oldtrades=defaultdict(list)
    for folder in (*v.FROZEN,f.OLD,f.PRIOR,f.BENCH):
        for r in v.read(folder/'daily.csv'):
            if r['date'] in OLD:olddaily[r['date'],r['test_id']]=r
        grouped=defaultdict(list)
        for r in v.read(folder/'trades.csv'):
            if r['date'] in OLD:grouped[r['date'],r['test_id']].append(r)
        oldtrades.update(grouped)
    comparison=[]
    for ident in (*v.FIDS,*cfg,*packages):
        dr=[olddaily[d,ident] for d in OLD];tt=[x for d in OLD for x in oldtrades[d,ident]];tt.sort(key=lambda x:p.dt(x['exit_time']))
        oldmet=ex.metrics(tt);new=next(r for r in ranked if r['test_id']==ident)
        assert sum(int(r['trades']) for r in dr)==len(tt),(ident,'OLD_TRADE_COUNT')
        assert sum(D(r['modelled_net_pnl']) for r in dr)==D(oldmet['modelled_net_pnl']),(ident,'OLD_NET_TOTAL')
        for cohort,days,met in [('original_20',20,oldmet),('additional_13',13,new),('combined_33',33,ex.metrics(sorted(tt+[x for x in trades if x['test_id']==ident],key=lambda x:p.dt(x['exit_time']))))]:
            comparison.append(dict(met,test_id=ident,cohort=cohort,sessions=days))
    opt.write(out/'cohort_comparison.csv',comparison)
    # Match versus outcome, with unavailable similarity kept separate from nonmatches.
    outcomes_report=[]
    for (name,mode,fid,setup,side,tf),base in sorted(buckets.items()):
        for limit in (.5,1,1.5):
            for status in ('MATCH','NO_MATCH','UNAVAILABLE'):
                rr=[r for r in base if ('UNAVAILABLE' if r['similarity_status']!='COMPARABLE' else 'MATCH' if r['dna_distance']<=limit else 'NO_MATCH')==status]
                outcomes_report.append(dict(reference_set=name,mode=mode,test_id=fid,setup=setup,side=side,tf=tf,threshold=limit,match_status=status,**v.dna.stats(rr),unexecuted=sum(r['outcome_label']=='NOT_EXECUTED' for r in rr)))
    opt.write(out/'match_outcomes.csv',outcomes_report)
    a.verify(freeze);assert all(a.sha(q)==expected for q,expected in hashes.items()),'INPUT_DRIFT'
    u=sum(r['unresolved'] for r in daily);print('ADDITIONAL_PATTERN_VALIDATION_COMPLETE' if not u else 'ADDITIONAL_PATTERN_REVIEW_REQUIRED','cases',len(daily),'shortlist_parity',len(parity),'features',len(features),'unresolved',u,'output',out,flush=True)
if __name__=='__main__':main()
