#!/usr/bin/env python3
"""Research only: combine frozen selective routes using one chronological lock."""
import run_oi_selective_replay_v1 as v
from collections import Counter, defaultdict
from datetime import datetime
from decimal import Decimal as D
import json
p,t,h,w,w2,ds,opt,comb,ex=v.p,v.t,v.h,v.w,v.w2,v.ds,v.opt,v.comb,v.ex
ROOT=v.ROOT
OLD=ROOT/'selective-oi-replay-v1-20261213T153408996096'
ROUTES=('R09','R05','R06','R01','Q02','R04','R10')
PACKAGES={r:(r,) for r in ROUTES}
PACKAGES.update(C01=('R09','R05'),C02=('R09','R06'),C03=('R09','R05','R06'),C04=('R01','R05','R06'),C05=('R09','Q02'),C06=('R09','R05','R06','Q02'),C07=('R10','R04','R05','R06'))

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
    out=ROOT/('complementary-oi-replay-v1-'+datetime.now().strftime('%Y%m%dT%H%M%S%f'));out.mkdir()
    print('OUTPUT',out,flush=True)
    p.dump(out/'rules.json',dict(packages=PACKAGES,entry='Frozen W02 candidates and selective quality filters',priority='availability, signal time, existing family priority, listed route order for exact ties',exit='E08 only',cost=100,cutoff='W02',scope='Same 20 previously examined sessions; no independent holdout',production_changes=False))
    w.patch_loader(opt);p.warmup=w2.warm
    w2.patch(t.run_case,"if m['date']=='2026-11-09':warm=json.loads((folder/'native_warmup.json').read_text())[-1]['rows']","if m['date']=='2026-11-09':warm=_w02_trim(json.loads((folder/'native_warmup.json').read_text())[-1]['rows'])",t)
    manifest={r['date']:r for r in json.loads((p.DATA/'session_manifest.json').read_text())}
    ns,src,original=v.init_engine(out,ds.CONTROL[0],'timeframe-template')
    replay=comb.replay; daily=[]; trades=[]; decisions=[]; parity=[]
    for day in ds.VALIDATION:
        m=manifest[day];folder=p.DATA/day;rows,ready,tag=p.warmup(folder,m)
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
                context['fid']=c[0];t.run_case(ns,src,c,day,folder,m,market,levels,snaps,rows,ready,False,original)
        finally:comb.replay=replay
        def dispatch(ss,rr):
            assert len(ss)==1 and rr=='E08';s=ss[0];tt,rs=outcomes[s['_token']]
            return [dict(x,source_route=s['_route']) for x in tt],Counter(rs)
        for ident,routes in PACKAGES.items():
            # Avoid duplicate source candidates if a package includes overlapping routes.
            unique={}
            for rid in routes:
                for s in pools[rid]:unique.setdefault(s['_token'],s)
            tt,rs,dd=replay(dict(times=times,simulate=dispatch),list(unique.values()),'M01')
            assert all(p.dt(a['exit_time'])<p.dt(b['entry_time']) for a,b in zip(tt,tt[1:])),('OVERLAP',day,ident)
            assert all(p.dt(x['entry_time']).strftime('%H:%M')<'15:14' and p.dt(x['exit_time']).strftime('%H:%M')<'15:15' and x['rr']=='E08' for x in tt)
            metrics=ex.metrics(tt);u=rs['NO_VALID_EXIT_QUOTE']+rs['MISSING_SESSION_CLOSE_QUOTE']
            if ident in ROUTES:
                ref=refs[day,ident];exact=h.trade_projection(tt)==h.trade_projection(rt[day,ident]);diff={k:[metrics[k],ref[k]] for k in h.FIELDS if k in ref and D(str(metrics[k]))!=D(ref[k])}
                assert exact and not diff and u==int(ref['unresolved']),('ROUTE_PARITY_FAIL',day,ident,exact,diff,u)
                parity.append(dict(date=day,test_id=ident,passed=True));print('ROUTE_PARITY_PASS',day,ident,flush=True)
            tags=dict(date=day,test_id=ident,cohort='validation');row=dict(**tags,signals=len(unique),unresolved=u,rejected=json.dumps(dict(rs)),**metrics)
            daily.append(row);trades.extend(dict(**tags,**x) for x in tt);decisions.extend(dict(**tags,**x) for x in dd)
            print('DAILY',json.dumps(row),flush=True)
        for name,items in [('daily',daily),('trades',trades),('decisions',decisions),('parity',parity)]:opt.write(out/(name+'.csv'),items)
        print('DAY_COMPLETE',day,flush=True)
    ranked=[]
    for ident in PACKAGES:
        dr=[r for r in daily if r['test_id']==ident];tt=sorted([r for r in trades if r['test_id']==ident],key=lambda x:p.dt(x['exit_time']));met=ex.metrics(tt);net=D(met['modelled_net_pnl']);draw=D(met['modelled_net_drawdown'])
        ranked.append(dict(test_id=ident,active_days=sum(r['trades']>0 for r in dr),profitable_days=sum(D(r['modelled_net_pnl'])>0 for r in dr),unresolved=sum(r['unresolved'] for r in dr),recovery=str(round(net/draw,4)) if draw else None,**met))
    for r in sorted(ranked,key=lambda x:D(x['modelled_net_pnl']),reverse=True):print('COMPLEMENTARY_RANK',json.dumps(r),flush=True)
    opt.write(out/'ranked.csv',ranked)
    assert len(parity)==140 and len(daily)==280
    u=sum(r['unresolved'] for r in daily)
    print('COMPLEMENTARY_REPLAY_COMPLETE' if not u else 'COMPLEMENTARY_REPLAY_REVIEW_REQUIRED','controls',len(parity),'combined',len(daily)-len(parity),'unresolved',u,'output',out,flush=True)
if __name__=='__main__':main()
