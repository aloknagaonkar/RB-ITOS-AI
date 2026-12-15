#!/usr/bin/env python3
"""Research only: combine frozen selective routes using one chronological lock."""
import run_oi_selective_replay_v1 as v
from collections import Counter, defaultdict
from datetime import datetime
from decimal import Decimal as D
import json, hashlib, sys
from pathlib import Path
p,t,h,w,w2,ds,opt,comb,ex=v.p,v.t,v.h,v.w,v.w2,v.ds,v.opt,v.comb,v.ex
ROOT=v.ROOT
OLD=ROOT/'selective-oi-replay-v1-20261213T153408996096'
ROUTES=('R09','R05','R06','R01','Q02','R04','R10')
PACKAGES={r:(r,) for r in ROUTES}
PACKAGES.update(C01=('R09','R05'),C02=('R09','R06'),C03=('R09','R05','R06'),C04=('R01','R05','R06'),C05=('R09','Q02'),C06=('R09','R05','R06','Q02'),C07=('R10','R04','R05','R06'))

PRIOR=ROOT/'complementary-oi-replay-v1-20261213T155701286619'
STRUCT=('R04','R05','R06')
PACKAGES.update(P01=STRUCT,P02=STRUCT+('Q02',),P03=('OCE',)+STRUCT,P04=('OPE',)+STRUCT,P05=('O01',)+STRUCT,P06=('O02',)+STRUCT,P07=('O03',)+STRUCT,P08=('O04',)+STRUCT,P09=('O05',)+STRUCT)
OPEN_RULES={'OCE':'CE only','OPE':'PE only','O01':'positive 1m and 3m directional OI','O02':'1m OI >=5, 3m >=15, 3m strike agreement >=55','O03':'1m OI >=15, 3m >=30, 3m agreement >=65','O04':'moderate or strong regime','O05':'1m directional OI >=15 (short history)'}
def opening_filters(s,r):
    a=v.number(r,'directional_oi_1m');b=v.number(r,'directional_oi_3m');g=v.number(r,'strike_agreement_3m')
    result=['OCE' if s['side']=='CE' else 'OPE']
    if a is not None and b is not None and a>0 and b>0:result.append('O01')
    if a is not None and b is not None and g is not None:
        if a>=5 and b>=15 and g>=55:result.append('O02')
        if a>=15 and b>=30 and g>=65:result.append('O03')
    if v.regime(r) in v.ALIGNED:result.append('O04')
    if a is not None and a>=15:result.append('O05')
    return result

SHORTLIST=('P01','P07','C07','C06','C03','C04')
BENCH=ROOT/'opening-quality-replay-v1-20261213T162013957283'

def main():
    v.selftest(); features,counts,scores=v.load_features()
    cfg={c['id']:c for c in v.CASES if c['id'] in ROUTES}
    refs={(r['date'],r['test_id']):r for r in v.read(OLD/'daily.csv') if r['cohort']=='validation' and r['test_id'] in ROUTES}
    rt=defaultdict(list); rd=defaultdict(list)
    for r in v.read(OLD/'trades.csv'):
        if r['cohort']=='validation' and r['test_id'] in ROUTES:rt[r['date'],r['test_id']].append(r)
    for r in v.read(OLD/'decisions.csv'):
        if r['cohort']=='validation' and r['test_id'] in ('F11','F12','F14'):rd[r['date'],r['test_id']].append(r)
    assert len(refs)==140
    prior_daily={(r['date'],r['test_id']):r for r in v.read(PRIOR/'daily.csv')}
    prior_trades=defaultdict(list)
    for r in v.read(PRIOR/'trades.csv'):prior_trades[r['date'],r['test_id']].append(r)
    assert len(prior_daily)==280
    frozen_daily={(r['date'],r['test_id']):r for r in v.read(BENCH/'daily.csv')}
    frozen_trades=defaultdict(list)
    for r in v.read(BENCH/'trades.csv'):frozen_trades[r['date'],r['test_id']].append(r)
    assert len(frozen_daily)==460
    for folder in v.FROZEN:
        for r in v.read(folder/'decisions.csv'):
            if r['cohort']=='development' and r['test_id'] in ('F11','F12','F14'):rd[r['date'],r['test_id']].append(r)
    # Use exactly the original frozen templates even when replaying their source dates.
    # This is a regression diagnostic, never an independent holdout.
    refs_dev={}
    for r in v.read(v.FEATURE):
        r['actual_tf']=v.dna.normalize(r)
        if r['cohort']=='development' and r['test_id'] in v.dna.ORIGINAL and r['outcome_label']=='WIN' and v.dna.eligible(r)=='ELIGIBLE' and v.dna.complete(r):
            refs_dev.setdefault(v.dna.event(r),r)
    assert len(refs_dev)==13
    for k,r in features.items():
        if r['cohort']!='development':continue
        candidates=[x for x in refs_dev.values() if v.dna.group(x,False)==v.dna.group(r,False)]
        scores[k,'ORIGINAL_ONLY',False]=min(v.dna.distance(r,x) for x in candidates) if candidates and v.dna.complete(r) and v.base_eligible(r) else None
    frozen_parity=[]
    prior_parity=[]
    out=ROOT/('frozen-six-regression-v1-'+datetime.now().strftime('%Y%m%dT%H%M%S%f'));out.mkdir()
    print('OUTPUT',out,flush=True)
    p.dump(out/'rules.json',dict(packages=PACKAGES,opening_rules=OPEN_RULES,entry='Frozen W02 candidates and selective quality filters',priority='availability, signal time, existing family priority, listed route order for exact ties',exit='E08 only',cost=100,cutoff='W02',scope='20 historical parity sessions and five original development regression sessions; no independent holdout',production_changes=False))
    # Fingerprint strategy definitions, loaded local Python dependencies, and reference outputs.
    paths={Path(__file__).resolve(),Path(v.__file__).resolve(),Path(v.dna.__file__).resolve(),v.FEATURE.resolve(),v.REGIME.resolve(),v.SIM.resolve(),(p.DATA/'session_manifest.json').resolve()}
    for folder in [BENCH,PRIOR,OLD,*v.FROZEN]:
        for name in ('rules.json','daily.csv','trades.csv','decisions.csv','ranked.csv'):
            f=folder/name
            if f.is_file():paths.add(f.resolve())
    cwd=Path.cwd().resolve()
    for module in tuple(sys.modules.values()):
        f=getattr(module,'__file__',None)
        if f:
            path=Path(f).resolve()
            if path.is_file() and path.suffix=='.py' and path.is_relative_to(cwd) and '.venv' not in path.parts:paths.add(path)
    opening=Path('run_oi_opening_quality_replay_v1.py').resolve();assert opening.is_file();paths.add(opening)
    p.dump(out/'freeze_manifest.json',dict(shortlist={i:PACKAGES[i] for i in SHORTLIST},routes=cfg,opening_rules=OPEN_RULES,similarity_templates=list(refs_dev.values()),cost=100,exit='E08',cutoff='15:14; exit before 15:15',scope='Historical parity then original development regression; template self-inclusion permitted, NOT independent validation',sha256={str(f):hashlib.sha256(f.read_bytes()).hexdigest() for f in sorted(paths)},production_changes=False))
    print('FREEZE_MANIFEST_WRITTEN',flush=True)
    w.patch_loader(opt);p.warmup=w2.warm
    w2.patch(t.run_case,"if m['date']=='2026-11-09':warm=json.loads((folder/'native_warmup.json').read_text())[-1]['rows']","if m['date']=='2026-11-09':warm=_w02_trim(json.loads((folder/'native_warmup.json').read_text())[-1]['rows'])",t)
    manifest={r['date']:r for r in json.loads((p.DATA/'session_manifest.json').read_text())}
    ns,src,original=v.init_engine(out,ds.CONTROL[0],'timeframe-template')
    replay=comb.replay; daily=[]; trades=[]; decisions=[]; parity=[]
    for day in list(ds.VALIDATION)+list(ds.CONTROL):
        m=manifest[day];folder=p.DATA/day;rows,ready,tag=p.warmup(folder,m)
        control=day in ds.CONTROL
        if control:
            ns,src,original=v.init_engine(out,day,'development-template')
            # Preserve original development candidate adapter and warmup, but apply
            # the frozen strategy's actual W01 execution cutoff on these dates too.
            ns['_w01_validation']=set(w.VALIDATION)|set(ds.CONTROL)
        market,levels,snaps=p.load_market(folder,day);times=[x['time'] for x in market]
        ns.update(DATE=day,PREV_DATE=m['previous_session'],EXPECTED_EXPIRY=m['expiry'],market=market,levels=levels,times=times)
        pools=defaultdict(list); outcomes={}; context={}
        def capture(env,signals,mode):
            fid=context['fid']
            assert Counter(v.key(day,fid,s) for s in signals)==Counter(v.keyrow(s) for s in rd[day,fid]),('CANDIDATE_DRIFT',day,fid)
            for i,s in enumerate(signals):
                k=v.key(day,fid,s);r=features[k];token=f'{fid}:{i}'
                eligible=[]
                for rid,c in cfg.items():
                    if c['fid']!=fid:continue
                    score=scores.get((k,c['ref'],c['same'])) if c['ref'] else None
                    if not v.filter_reason(c,s,r,score):eligible.append(rid)
                if 'R10' in eligible:eligible.extend(opening_filters(s,r))
                if not eligible:continue
                # Cache independent quote-path simulation while its source timeframe context exists.
                # Never choose a route using simulated outcomes; the shared controller consumes
                # these results only after the causal entry decision and enforces exit lock.
                tt,rs=env['simulate']([dict(s)],'E08')
                outcomes[token]=(tt,rs)
                for rid in eligible:pools[rid].append(dict(s,_route=rid,_token=token))
            return replay(env,signals,mode)
        comb.replay=capture
        try:
            for c in t.CASES:
                if c[0] not in ('F11','F12','F14'):continue
                context['fid']=c[0];t.run_case(ns,src,c,day,folder,m,market,levels,snaps,rows,ready,control,original)
        finally:comb.replay=replay
        def dispatch(ss,rr):
            assert len(ss)==1 and rr=='E08';s=ss[0];tt,rs=outcomes[s['_token']]
            return [dict(x,source_route=s['_route']) for x in tt],Counter(rs)
        for ident,routes in PACKAGES.items():
            if control and ident not in SHORTLIST:continue
            # Avoid duplicate source candidates if a package includes overlapping routes.
            unique={}
            for rid in routes:
                for s in pools[rid]:unique.setdefault(s['_token'],s)
            tt,rs,dd=replay(dict(times=times,simulate=dispatch),list(unique.values()),'M01')
            assert all(p.dt(a['exit_time'])<p.dt(b['entry_time']) for a,b in zip(tt,tt[1:])),('OVERLAP',day,ident)
            assert all(p.dt(x['entry_time']).strftime('%H:%M')<'15:14' and p.dt(x['exit_time']).strftime('%H:%M')<'15:15' and x['rr']=='E08' for x in tt)
            metrics=ex.metrics(tt);u=rs['NO_VALID_EXIT_QUOTE']+rs['MISSING_SESSION_CLOSE_QUOTE']
            if not control and ident in ROUTES:
                ref=refs[day,ident];exact=h.trade_projection(tt)==h.trade_projection(rt[day,ident]);diff={k:[metrics[k],ref[k]] for k in h.FIELDS if k in ref and D(str(metrics[k]))!=D(ref[k])}
                assert exact and not diff and u==int(ref['unresolved']),('ROUTE_PARITY_FAIL',day,ident,exact,diff,u)
                parity.append(dict(date=day,test_id=ident,passed=True));print('ROUTE_PARITY_PASS',day,ident,flush=True)
            if (day,ident) in prior_daily:
                ref=prior_daily[day,ident]
                exact=h.trade_projection(tt)==h.trade_projection(prior_trades[day,ident])
                diff={k:[metrics[k],ref[k]] for k in h.FIELDS if k in ref and D(str(metrics[k]))!=D(ref[k])}
                assert exact and not diff and u==int(ref['unresolved']),('PRIOR_COMBINED_PARITY_FAIL',day,ident,exact,diff)
                prior_parity.append(dict(date=day,test_id=ident,passed=True))
            if not control:
                ref=frozen_daily[day,ident]
                exact=h.trade_projection(tt)==h.trade_projection(frozen_trades[day,ident])
                diff={k:[metrics[k],ref[k]] for k in h.FIELDS if k in ref and D(str(metrics[k]))!=D(ref[k])}
                assert exact and not diff and u==int(ref['unresolved']) and len(unique)==int(ref['signals']) and dict(rs)==json.loads(ref['rejected']),('FROZEN_PARITY_FAIL',day,ident,exact,diff)
                frozen_parity.append(dict(date=day,test_id=ident,passed=True))
            tags=dict(date=day,test_id=ident,cohort='development_regression' if control else 'validation');row=dict(**tags,signals=len(unique),unresolved=u,rejected=json.dumps(dict(rs)),**metrics)
            daily.append(row);trades.extend(dict(**tags,**x) for x in tt);decisions.extend(dict(**tags,**x) for x in dd)
            print('DAILY',json.dumps(row),flush=True)
        for name,items in [('daily',daily),('trades',trades),('decisions',decisions),('parity',parity),('prior_parity',prior_parity),('frozen_parity',frozen_parity)]:opt.write(out/(name+'.csv'),items)
        print('DAY_COMPLETE',day,flush=True)
        if day==ds.VALIDATION[-1]:
            assert len(frozen_parity)==460
            print('FROZEN_HISTORICAL_GATE_PASS 460/460',flush=True)
    ranked=[]
    for cohort in ('validation','development_regression'):
        for ident in SHORTLIST:
            dr=[r for r in daily if r['test_id']==ident and r['cohort']==cohort]
            tt=sorted([r for r in trades if r['test_id']==ident and r['cohort']==cohort],key=lambda x:p.dt(x['exit_time']))
            assert len(dr)==(20 if cohort=='validation' else 5)
            met=ex.metrics(tt);net=D(met['modelled_net_pnl']);draw=D(met['modelled_net_drawdown'])
            row=dict(test_id=ident,cohort=cohort,sessions=len(dr),active_days=sum(r['trades']>0 for r in dr),profitable_days=sum(D(r['modelled_net_pnl'])>0 for r in dr),losing_days=sum(D(r['modelled_net_pnl'])<0 for r in dr),unresolved=sum(r['unresolved'] for r in dr),recovery=str(round(net/draw,4)) if draw else None,**met)
            ranked.append(row);print('FROZEN_RANK',json.dumps(row),flush=True)
    opt.write(out/'ranked.csv',ranked)
    assert len(parity)==140 and len(prior_parity)==280 and len(frozen_parity)==460 and len(daily)==490
    u=sum(r['unresolved'] for r in daily)
    print('FROZEN_SIX_REGRESSION_COMPLETE' if not u else 'FROZEN_SIX_REGRESSION_REVIEW_REQUIRED','historical',len(frozen_parity),'development',30,'unresolved',u,'output',out,flush=True)
if __name__=='__main__':main()
