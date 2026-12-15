#!/usr/bin/env python3
"""Research-only extension. No orders, no source edits, read-only market DB."""
import json, hashlib, math
from pathlib import Path
from datetime import datetime, timedelta
from collections import Counter, defaultdict
from bisect import bisect_right
from decimal import Decimal as D
import run_oi_frozen_six_regression_v1 as f
v,p,t,h,w,w2,ds,opt,comb,ex=f.v,f.p,f.t,f.h,f.w,f.w2,f.ds,f.opt,f.comb,f.ex
ROOT=f.ROOT
BASE=ROOT/'frozen-six-regression-v1-20261213T163931180089'
NEW=ROOT/'extended-dataset-v1-20261213T180500909154'
FIX=ROOT/'expanded-w02-warmup-v1-20261213T181852380282'
OLD_DAYS=list(ds.VALIDATION)
NEW_DAYS='2026-09-28 2026-09-29 2026-09-30 2026-10-05 2026-10-08 2026-10-12 2026-10-13 2026-10-14 2026-10-15 2026-10-16 2026-10-19 2026-10-21 2026-10-30'.split()
LOOKBACKS=(1,3,5,10,15)

def sha(path):return hashlib.sha256(Path(path).read_bytes()).hexdigest()
def read_json(path):return json.loads(path.read_text())
def verify(freeze):
    assert len(freeze['sha256'])==88
    for path,expected in freeze['sha256'].items():assert sha(path)==expected,('FROZEN_DRIFT',path)
    print('FROZEN_INTEGRITY_PASS 88',flush=True)

def features(s,snaps,clocks):
    at=p.dt(s['available_at']); i=bisect_right(clocks,at)-1
    assert i>=0,('NO_CURRENT_SNAPSHOT',s)
    cur=snaps[i];age=(at-clocks[i]).total_seconds()
    # Original cohort had no invalid current feature snapshots. Stop rather than
    # invent a new selection rule if that assumption fails on new candidates.
    assert 0<=age<=30 and cur['valid'],('INVALID_CURRENT_FEATURE',s,age)
    spot=float(cur['spot']);atm=min(cur['chain'],key=lambda k:(abs(k-spot),k));ks=[atm+50*k for k in range(-10,11)]
    direction=1 if s['side']=='CE' else -1
    r=dict(feature_status='OK',feature_snapshot_at=clocks[i].isoformat(),snapshot_age_seconds=age,feature_spot=spot,feature_atm=atm)
    for n in LOOKBACKS:
        target=at-timedelta(minutes=n);j=bisect_right(clocks,target)-1
        vals=dict(directional_oi='',strike_agreement='',directional_move='',price_range='',trend_efficiency='');status='OK'
        if j<0:status='NO_HISTORY'
        else:
            old=snaps[j]
            if (target-clocks[j]).total_seconds()>30:status='STALE_HISTORY'
            elif not old['valid'] or cur['unit']!=old['unit'] or cur['prev']!=old['prev'] or any(k not in cur['chain'] or k not in old['chain'] for k in ks):status='CHAIN_DISCONTINUITY'
            else:
                delta=[direction*((cur['chain'][k]['PE']-old['chain'][k]['PE'])-(cur['chain'][k]['CE']-old['chain'][k]['CE'])) for k in ks]
                prices=[float(x['spot']) for x in snaps[j:i+1]];move=direction*(prices[-1]-prices[0]);path=sum(abs(b-a) for a,b in zip(prices,prices[1:]))
                vals=dict(directional_oi=round(sum(delta)/100000,6),strike_agreement=round(100*sum(x>0 for x in delta)/len(delta),2),directional_move=round(move,4),price_range=round(max(prices)-min(prices),4),trend_efficiency=round(move/path if path else 0,6))
        r['status_'+str(n)+'m']=status
        r.update({k+'_'+str(n)+'m':val for k,val in vals.items()})
    return r

def compare_features(r,old):
    for k,a in r.items():
        b=old[k]
        if isinstance(a,(int,float)):ok=b!='' and math.isclose(a,float(b),abs_tol=1e-6,rel_tol=0)
        elif k=='feature_snapshot_at':ok=p.dt(a)==p.dt(b)
        else:ok=a==b
        assert ok,('FEATURE_DRIFT',k,a,b,old['date'],old['signal_time'])

def main():
    freeze=read_json(BASE/'freeze_manifest.json');verify(freeze);v.selftest()
    assert len(OLD_DAYS)==20 and len(NEW_DAYS)==13 and not set(OLD_DAYS)&set(NEW_DAYS)
    assert {k:list(f.PACKAGES[k]) for k in f.SHORTLIST}==freeze['shortlist']
    templates=freeze['similarity_templates'];assert len(templates)==13
    old_features,_,old_scores=v.load_features()
    cfg={c['id']:c for c in v.CASES if c['id'] in f.ROUTES}
    assert json.loads(json.dumps(cfg))==freeze['routes']
    old_manifest={r['date']:r for r in read_json(p.DATA/'session_manifest.json')}
    new_manifest={r['date']:r for r in read_json(NEW/'session_manifest.json')};assert set(new_manifest)==set(NEW_DAYS)
    refs={(r['date'],r['test_id']):r for r in v.read(BASE/'daily.csv') if r['cohort']=='validation' and r['test_id'] in f.SHORTLIST};assert len(refs)==120
    rt=defaultdict(list);rd=defaultdict(list)
    for r in v.read(BASE/'trades.csv'):
        if (r['date'],r['test_id']) in refs:rt[r['date'],r['test_id']].append(r)
    for folder in v.FROZEN:
        for r in v.read(folder/'decisions.csv'):
            if r['date'] in OLD_DAYS and r['test_id'] in ('F11','F12','F14'):rd[r['date'],r['test_id']].append(r)
    out=ROOT/('expanded-frozen-six-v1-'+datetime.now().strftime('%Y%m%dT%H%M%S%f'));out.mkdir();print('OUTPUT',out,flush=True)
    files=[NEW/'session_manifest.json',FIX/'warmup_audit.json',BASE/'freeze_manifest.json',Path(__file__)]
    for day in NEW_DAYS:
        for name in ('direct_candles.csv','snapshot_index.csv','boundary_audit.csv','native_warmup.json','one_session_recorded_warmup.csv','recovered_final_diagnostic.json'):
            q=NEW/day/name
            if q.is_file():files.append(q)
        files.extend(q for q in (FIX/day).iterdir() if q.is_file())
    hashes={str(q):sha(q) for q in files}
    p.dump(out/'rules.json',dict(shortlist=freeze['shortlist'],old=OLD_DAYS,new=NEW_DAYS,source_hashes=hashes,exit='E08',cost=100,cutoff='15:14; exit before 15:15',scope='Retrospective research; not independent forward validation',production_changes=False))
    w.VALIDATION=set(OLD_DAYS+NEW_DAYS);w.patch_loader(opt);p.warmup=w2.warm
    w2.patch(t.run_case,"if m['date']=='2026-11-09':warm=json.loads((folder/'native_warmup.json').read_text())[-1]['rows']","if m['date']=='2026-11-09':warm=_w02_trim(json.loads((folder/'native_warmup.json').read_text())[-1]['rows'])",t)
    ns,src,original=v.init_engine(out,ds.CONTROL[0],'timeframe-template');ns['_w01_validation']=set(OLD_DAYS+NEW_DAYS)
    replay=comb.replay;daily=[];trades=[];decisions=[];feat=[];parity=[];warm=[];base_runs=[]
    def save():
        for name,items in [('daily',daily),('trades',trades),('decisions',decisions),('features',feat),('parity',parity),('base_runs',base_runs)]:opt.write(out/(name+'.csv'),items)
        p.dump(out/'warmup_provenance.json',warm)
    for day in OLD_DAYS+NEW_DAYS:
        old=day in OLD_DAYS;cohort='historical_regression' if old else 'additional_direct_evidence';folder=(p.DATA if old else NEW)/day;m=(old_manifest if old else new_manifest)[day]
        assert m['status'].startswith('PREPARED')
        rows,ready,tag=p.warmup(folder,m)
        if not old:
            assert len(rows)==360
            original_native=read_json(folder/'native_warmup.json');corrected_native=read_json(FIX/day/'native_warmup.json')
            assert len(original_native)==len(corrected_native)==20
            for a,b in zip(original_native,corrected_native):assert a['date']==b['date'] and w2.trim(a['rows'])==b['rows'] and ds.digest(b['rows'])==b['normalized_sha256']
            expected=v.read(FIX/day/'one_session_recorded_warmup.csv') if tag=='RECORDED_WARMUP' else corrected_native[-1]['rows']
            assert [(p.dt(x['timestamp']),tuple(float(x[k]) for k in p.FIELDS)) for x in rows]==[(p.dt(x['timestamp']),tuple(float(x[k]) for k in p.FIELDS)) for x in expected],('WARMUP_DRIFT',day)
        warm.append(dict(date=day,source=tag,rows=len(rows),ready=ready.isoformat(),sha256=ds.digest(rows)))
        market,levels,snaps=p.load_market(folder,day);times=[x['time'] for x in market];clocks=[x['at'] for x in snaps]
        assert clocks==sorted(clocks)
        ns.update(DATE=day,PREV_DATE=m['previous_session'],EXPECTED_EXPIRY=m['expiry'],market=market,levels=levels,times=times)
        pools=defaultdict(list);outcomes={};context={}
        def capture(env,signals,mode):
            fid=context['fid']
            if old:assert Counter(v.key(day,fid,s) for s in signals)==Counter(v.keyrow(s) for s in rd[day,fid]),('CANDIDATE_DRIFT',day,fid)
            for i,s in enumerate(signals):
                k=v.key(day,fid,s);values=features(s,snaps,clocks)
                if old:compare_features(values,old_features[k])
                r=dict(s,**values,date=day,test_id=fid);r['entry_tf']=str(s.get('entry_tf') or '');r['actual_tf']=v.dna.normalize(r)
                candidates=[x for x in templates if v.dna.group(x,False)==v.dna.group(r,False)]
                score=min(v.dna.distance(r,x) for x in candidates) if candidates and v.dna.complete(r) and v.base_eligible(r) else None
                if old:
                    expected=old_scores[k,'ORIGINAL_ONLY',False]
                    assert (score is None and expected is None) or (score is not None and expected is not None and math.isclose(score,expected,rel_tol=1e-10,abs_tol=1e-10)),('SCORE_DRIFT',day,k,score,expected)
                eligible=[rid for rid,c in cfg.items() if c['fid']==fid and not v.filter_reason(c,s,r,score if c['ref'] else None)]
                if 'R10' in eligible:eligible.extend(f.opening_filters(s,r))
                feat.append(dict(r,cohort=cohort,market_regime=v.regime(r),similarity_distance=score,eligible_routes=json.dumps(eligible)))
                if not eligible:continue
                token=f'{fid}:{i}';tt,rs=env['simulate']([dict(s)],'E08');outcomes[token]=(tt,rs)
                for rid in eligible:pools[rid].append(dict(s,_route=rid,_token=token))
            return replay(env,signals,mode)
        comb.replay=capture
        try:
            for c in t.CASES:
                if c[0] not in ('F11','F12','F14'):continue
                context['fid']=c[0];_,_,_,count,aa=t.run_case(ns,src,c,day,folder,m,market,levels,snaps,rows,ready,False,original)
                base_runs.append(dict(date=day,test_id=c[0],signals=count,boundary_audit_rows=len(aa)))
        finally:comb.replay=replay
        def dispatch(ss,rr):
            assert len(ss)==1 and rr=='E08';s=ss[0];tt,rs=outcomes[s['_token']];return [dict(x,source_route=s['_route']) for x in tt],Counter(rs)
        for ident in f.SHORTLIST:
            unique={}
            for rid in f.PACKAGES[ident]:
                for s in pools[rid]:unique.setdefault(s['_token'],s)
            tt,rs,dd=replay(dict(times=times,simulate=dispatch),list(unique.values()),'M01')
            assert all(p.dt(a['exit_time'])<p.dt(b['entry_time']) for a,b in zip(tt,tt[1:])),('OVERLAP',day,ident)
            assert all(p.dt(x['entry_time']).strftime('%H:%M')<'15:14' and p.dt(x['exit_time']).strftime('%H:%M')<'15:15' and x['rr']=='E08' and x['exit_reason']!='SESSION_END_MARK' for x in tt),('CUTOFF',day,ident)
            metrics=ex.metrics(tt);u=rs['NO_VALID_EXIT_QUOTE']+rs['MISSING_SESSION_CLOSE_QUOTE']
            if old:
                ref=refs[day,ident];diff={k:[metrics[k],ref[k]] for k in h.FIELDS if k in ref and D(str(metrics[k]))!=D(ref[k])}
                exact=h.trade_projection(tt)==h.trade_projection(rt[day,ident])
                assert exact and not diff and u==int(ref['unresolved']) and len(unique)==int(ref['signals']) and dict(rs)==json.loads(ref['rejected']),('STRATEGY_PARITY_FAIL',day,ident,exact,diff)
                parity.append(dict(date=day,test_id=ident,passed=True))
            tags=dict(date=day,test_id=ident,cohort=cohort,warmup_source=tag)
            row=dict(**tags,signals=len(unique),unresolved=u,rejected=json.dumps(dict(rs)),**metrics);daily.append(row);trades.extend(dict(**tags,**x) for x in tt);decisions.extend(dict(**tags,**x) for x in dd)
            print('DAILY',json.dumps(row,default=str),flush=True)
        save();print('DAY_COMPLETE',day,flush=True)
        if day==OLD_DAYS[-1]:assert len(parity)==120;print('HISTORICAL_PARITY_GATE_PASS 120/120',flush=True)
    assert len(base_runs)==99 and len(daily)==198 and len(parity)==120
    ranks=[]
    for cohort,days in [('historical_20',OLD_DAYS),('additional_13',NEW_DAYS),('combined_33',OLD_DAYS+NEW_DAYS)]:
        for ident in f.SHORTLIST:
            dr=[r for r in daily if r['test_id']==ident and r['date'] in days];tt=sorted([r for r in trades if r['test_id']==ident and r['date'] in days],key=lambda r:p.dt(r['exit_time']));assert len(dr)==len(days)
            met=ex.metrics(tt);row=dict(cohort=cohort,test_id=ident,sessions=len(days),active_days=sum(r['trades']>0 for r in dr),profitable_days=sum(D(r['modelled_net_pnl'])>0 for r in dr),losing_days=sum(D(r['modelled_net_pnl'])<0 for r in dr),unresolved=sum(r['unresolved'] for r in dr),**met);ranks.append(row);print('EXPANDED_RANK',json.dumps(row,default=str),flush=True)
    opt.write(out/'ranked.csv',ranks);verify(freeze)
    assert all(sha(q)==expected for q,expected in hashes.items()),'INPUT_DRIFT'
    u=sum(r['unresolved'] for r in daily);print('EXPANDED_FROZEN_SIX_COMPLETE' if not u else 'EXPANDED_FROZEN_SIX_REVIEW_REQUIRED','historical 120 additional 78 unresolved',u,'output',out,flush=True)
if __name__=='__main__':main()
