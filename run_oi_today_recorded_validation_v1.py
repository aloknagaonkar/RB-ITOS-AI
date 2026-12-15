#!/usr/bin/env python3
"""H01-H04: controlled OI window/frequency sensitivity, fixed DNA references, recorded fills."""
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
VARIANTS={'H01':(10,False),'H02':(5,False),'H03':(10,True),'H04':(5,True)}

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
    parser=argparse.ArgumentParser();parser.add_argument('--date',default='2026-12-14');args=parser.parse_args();variant='H04';wing,minute=VARIANTS[variant];day=args.date
    assert KREF.is_dir(),KREF
    print('H_VARIANT',variant,'wing',wing,'minute_oi',minute,flush=True)
    freeze=a.read_json(a.BASE/'freeze_manifest.json');a.verify(freeze);v.selftest();v.load_features()
    assert len(v.CASES)==29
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
    from datetime import date
    import sqlite3
    from market_lab.hilega_rsi_two_route_v1.calendar import required_sessions
    from market_lab.hilega_rsi_two_route_v1.data import load
    assert day > max(ds.CONTROL), 'DATE_MUST_FOLLOW_FROZEN_DEVELOPMENT'
    out=ROOT/('today-recorded-validation-'+day+'-'+datetime.now().strftime('%Y%m%dT%H%M%S%f'));out.mkdir();print('OUTPUT',out,flush=True)
    folder=out/day;folder.mkdir()
    needed=list(required_sessions(date.fromisoformat(day)));assert len(needed)==20
    prev=str(needed[-1]); evidence=p.EVIDENCE/f'{day}.jsonl'
    live,recorded_warm,evidence_hash=ds.extract(evidence,day,prev)
    opening=ds.dt(day+'T09:15:00+05:30');expected={opening+timedelta(minutes=i) for i in range(375)}
    assert expected-set(live) in (set(),{opening+timedelta(minutes=374)}) and set(live)<=expected,('DIRECT_CANDLE_GAPS',len(live))
    ds.write(folder/'direct_candles.csv',ds.candle_rows(live))
    if recorded_warm:ds.write(folder/'one_session_recorded_warmup.csv',ds.candle_rows(recorded_warm))
    native=[]
    for d in needed:
        rows=load(Path.cwd(),d,source=None);assert rows,('MISSING_WARMUP',str(d))
        native.append(dict(date=str(d),rows=rows,normalized_sha256=ds.digest(rows)))
    ds.dump(folder/'native_warmup.json',native)
    db=Path('data/lab.db').resolve()
    with sqlite3.connect(db.as_uri()+'?mode=ro',uri=True) as con:
        con.execute('PRAGMA query_only=ON');con.execute('BEGIN')
        sr,ba,meta=ds.snapshot_index(con,day)
    ds.write(folder/'snapshot_index.csv',sr);ds.write(folder/'boundary_audit.csv',ba)
    m=dict(meta,date=day,previous_session=prev,recorded_warmup_rows=len(recorded_warm),normalized_native_warmup_sha256=ds.digest(native),cohort='new_day')
    ds.dump(out/'session_manifest.json',m);print('TODAY_DATA',json.dumps(m),flush=True)
    assert meta['missing_3m']==0 and meta['discontinuities_3m']==0,('STRICT_3M_COVERAGE',meta)
    inputs=[evidence,Path(a.__file__),Path(__file__),Path(v.FEATURE),a.BASE/'freeze_manifest.json']
    hashes={str(x):a.sha(x) for x in inputs}
    p.dump(out/'rules.json',dict(date=day,variant=variant,templates=templates,selective=cfg,packages=kpackages,scope='New recorded day replay with frozen H04 rules; full session ranking is retrospective, not a premarket prediction. No strategy selection trained on this day.',production_changes=False))
    w.VALIDATION={day};w.patch_loader(opt);p.warmup=w2.warm
    pn,ps,_=v.init_engine(out,ds.CONTROL[0],'primary-template');ns,src,original=v.init_engine(out,ds.CONTROL[0],'timeframe-template')
    for env in (pn,ns):env['_w01_validation']={day}
    replay=comb.replay;daily=[];trades=[];decisions=[];features=[];similarity=[];parity=[];warm=[]
    def save():
        for name,items in [('daily',daily),('trades',trades),('decisions',decisions),('signal_features',features),('similarity',similarity),('shortlist_parity',parity)]:opt.write(out/(name+'.csv'),items)
        p.dump(out/'warmup_provenance.json',warm)
    for day in [day]:
        rows,ready,tag=p.warmup(folder,m)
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
            met=ex.metrics(tt);u=rs['NO_VALID_EXIT_QUOTE']+rs['MISSING_SESSION_CLOSE_QUOTE'];tags=dict(date=day,test_id=ident,cohort='new_day',warmup_source=tag)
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
                d,trade=labels[v.key(day,fid,s)].pop(0);r=dict(s,**quality_features(s,raw,rawclocks,snaps,clocks,wing,minute),date=day,test_id=fid,cohort='new_day');r['entry_tf']=str(s.get('entry_tf') or '');r['actual_tf']=v.dna.normalize(r)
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
        for ident,routes in {**{k:(k,) for k in sorted(cfg) if not k.endswith('R')},**packages,**kpackages}.items():
            unique={}
            for rid in routes:
                for s in pools[rid]:unique.setdefault(s['_token'],s)
            ss=list(unique.values());tt,rs,dd=replay(dict(times=times,simulate=dispatch),ss,'M01');record(ident,ss,tt,rs,dd)
        save();print('K_DAY_COMPLETE',day,'K_cases',15,'control_parity',len(parity),flush=True)
    assert len(daily)==69,('CONFIGURATION_COUNT',len(daily))
    ranked=sorted(daily,key=lambda r:D(str(r['modelled_net_pnl'])),reverse=True)
    opt.write(out/'ranked.csv',ranked)
    for r in ranked:print('TODAY_RANK',json.dumps(r,default=str),flush=True)
    for r in sorted(trades,key=lambda x:p.dt(x['entry_time'])):
        print('TODAY_TRADE',json.dumps({k:r.get(k) for k in ('test_id','setup','side','signal_time','available_at','entry_time','exit_time','gross_pnl','spot_mfe','spot_mae','exit_reason')},default=str),flush=True)
    a.verify(freeze);assert all(a.sha(Path(q))==expected for q,expected in hashes.items()),'INPUT_DRIFT'
    print('TODAY_REPLAY_COMPLETE',json.dumps(dict(date=day,configurations=len(daily),unresolved=sum(r['unresolved'] for r in daily),output=str(out),premarket_selection_validated=False)),flush=True)
if __name__=='__main__':main()
