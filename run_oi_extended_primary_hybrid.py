#!/usr/bin/env python3
"""Phase 16D.1B: frozen MTF09 and P07; research only, read-only market inputs."""
import json, bisect, copy
from datetime import datetime, timedelta, date
from decimal import Decimal as D
from pathlib import Path
import run_oi_extended_primary as p
from market_lab.hilega_rsi_two_route_v1 import VERSION
from market_lab.hilega_rsi_two_route_v1.engine_core import Indicators
from market_lab.hilega_rsi_two_route_v1.reference import exit_checks
from market_lab.hilega_rsi_two_route_v1.data import bars as native_bars
from market_lab.hilega_rsi_two_route_v1.calendar import required_sessions, validate_rows
mtf=p.mtf; prior=mtf.prior; opt=p.opt; ex=p.ex; ds=p.ds; comb=p.comb; cov=p.cov
ROOT=p.ROOT; DATA=p.DATA
MTF=ROOT/'oi-multitimeframe-v1-20261213T104900271628'
RSI=prior.PREVIOUS if hasattr(prior,'PREVIOUS') else mtf.PREVIOUS
CASES=[('F04','A','MTF09'),('F05','B','P07'),('F07','B','MTF09')]
FIELDS=('trades','net_wins','gross_pnl','modelled_net_pnl','nifty_points','peak_pnl','giveback','modelled_net_drawdown','quality_flagged_trades','session_end_marks')

def minute_rows(folder,day,snaps,coverage,profile):
    # Same COUNT confirmation as Phase 15F.4, including reset on gaps.
    start=p.dt(day+'T09:15:00+05:30'); clocks=[s['at'] for s in snaps]; history=[]; last=None; lastkeys=None; ready=start; result=[]
    for i,c in enumerate(p.read(folder/'direct_candles.csv')):
        t=start+timedelta(minutes=i+1); assert p.dt(c['timestamp'])==t-timedelta(minutes=1)
        ca=p.dt(c['available_at']); assert ca>=t; ready=max(ready,ca,t)
        j=bisect.bisect_right(clocks,t)-1; s=snaps[j] if j>=0 else None
        valid=bool(s and s['valid'] and (t-s['at']).total_seconds()<=30); keys=None; momentum=None
        if valid:
            chain=s['chain']; atm=min(chain,key=lambda k:(abs(k-s['spot']),k)); n=int(coverage[3:]); keys={atm+50*k for k in range(-n,n+1)}; valid=keys<=chain.keys()
        if valid and last and s['oid']!=last['oid'] and s['unit']==last['unit'] and s['prev']==last['prev'] and s['chain'].keys()==last['chain'].keys():
            momentum=cov.matched_delta(last['chain'],s['chain'],keys&lastkeys)
        history.append(momentum); label=mtf.tf.confirmation(history,cov.PROFILES[profile],1,'COUNT')
        result.append(dict(at=t,available=ready,oi_confirmation=label)); last=s if valid else None; lastkeys=keys if valid else None
    return result

def signals(ns,bars,combo,mode,lid):
    ns['bars']=bars; ns['signal_bar_by_time']={b['at']:b for b in bars}; ns['get_levels']=ns['_original_levels']
    opening=[dict(s,setup='OI-05E') for s in opt.make_candidates(ns)['OI-05B']]
    ns['get_levels']=ns['_patched_levels']; ns['_structure_min_diff']=p.st.STRENGTH[lid]
    orig,b50,b100,_=cov.candidates(ns); add=comb.COMBOS[combo]
    ss=[s for s in orig if comb.family(s) in (('01','02','03') if '01' in add else ('02','03'))]
    if '04' in add:ss.extend(b50['OI-04C'] if mode=='M01' else b100['OI-04D'])
    if '05' in add:ss.extend(opening)
    ready={}; last=None
    for b in bars:
        last=max(b['available'],b['indicator_available'],last or b['available']); b['available']=last; ready[b['at']]=last
    newest={v:k for k,v in sorted(ready.items())}
    return [dict(s,available_at=max(ready[p.dt(s['signal_time'])],p.dt(s['available_at'])).isoformat()) for s in ss if newest[ready[p.dt(s['signal_time'])]]==p.dt(s['signal_time'])],len(ss)

def normalized(rows):
    return [dict(timestamp=r['timestamp'],**{k:float(r[k]) for k in p.FIELDS},volume=float(r.get('volume') or 0)) for r in rows]

def frames_for(day,folder,bars,m,byday):
    native=json.loads((folder/'native_warmup.json').read_text()); assert ds.digest(native)==m['normalized_native_warmup_sha256']
    assert [r['date'] for r in native]==[str(d) for d in required_sessions(date.fromisoformat(day))] and len(native)==20
    tracker=Indicators(); provenance=[]
    for item in native:
        d=item['date']; rows=item['rows']; tag='NATIVE_CACHE_TIMING_UNVERIFIED'
        if d in byday:
            # As in Phase 15F.2 use common evidence for overlapping target dates.
            rr=normalized(p.read(DATA/d/'direct_candles.csv'))
            if len(rr)==374:
                assert len(rows)==375 and rr[-1]['timestamp'][:16]==d+'T15:28'; rr.append(normalized([rows[-1]])[0]); tag='COMMON_PLUS_CACHE_FINAL_PRIOR_DAY'
            else:tag='COMMON_PRIOR_DAY'
            rows=rr
        rows=validate_rows(rows,date.fromisoformat(d))
        for b in native_bars(rows,date.fromisoformat(d)):tracker.update(b)
        provenance.append(dict(date=d,source=tag,sha256=ds.digest(rows)))
    frames={}; av={}; ready=p.dt(day+'T09:15:00+05:30')
    for b in bars:
        bar=dict(start=(b['at']-timedelta(minutes=3)).isoformat(),**{k:b['candle_'+k] for k in p.FIELDS}); frame=dict(bar,**tracker.update(bar)); ready=max(ready,b['available']);frames[b['at']]=(frame,{}) ;av[b['at']]=ready
    return frames,av,provenance

def trade_projection(rows):
    # Check execution identity, timestamps, prices, exit reasons, excursions and P&L.
    keys=('setup','side','signal_time','available_at','entry_time','exit_time','instrument_key','expiry','strike','quantity','entry_ask','exit_bid','entry_spot','exit_spot','exit_reason','rr','stop','nifty_points','spot_mfe','spot_mae','gross_pnl','peak_pnl','worst_pnl','giveback','data_quality')
    numeric=set(('strike','quantity','entry_ask','exit_bid','entry_spot','exit_spot','stop','nifty_points','spot_mfe','spot_mae','gross_pnl','peak_pnl','worst_pnl','giveback'))
    def val(r,k):
        assert k in r,('MISSING_TRADE_FIELD',k)
        return D(str(r[k])) if k in numeric else str(r[k])
    return sorted(tuple(val(r,k) for k in keys) for r in rows)

def main():
    assert VERSION=='rsi-two-route-1.4.0-3m-body60-zone-followup-old-directional'; mtf.selftest(); prior.selftest()
    for path,h in json.loads((prior.common.OLD/'source_hashes.json').read_text()).items():assert ex.sha(Path(path))==h,('NATIVE_SOURCE_CHANGED',path)
    byday={r['date']:r for r in json.loads((DATA/'session_manifest.json').read_text())}; assert set(byday)==set(ds.CONTROL+ds.VALIDATION)
    out=ROOT/('extended-primary-hybrid-v1-'+datetime.now().strftime('%Y%m%dT%H%M%S%f'));out.mkdir(); print('OUTPUT',out,flush=True)
    refs={}; expected={}
    for fid,label,policy in CASES:
        base,prefix=(RSI,'oi_rsi_exit') if policy=='P07' else (MTF,'mtf')
        refs[fid]=[r for r in p.read(base/(prefix+'_daily.csv')) if r['candidate']==label and r['policy']==policy]
        expected[fid]=[r for r in p.read(base/(prefix+'_trades.csv')) if r['candidate']==label and r['policy']==policy]
        assert len(refs[fid])==5
        total=sum(D(r['modelled_net_pnl']) for r in refs[fid]); assert total==D({'F04':'20842.75','F05':'20069.25','F07':'19620'}[fid]),('FROZEN_REFERENCE_DRIFT',fid,total)
        print('FROZEN_REFERENCE',fid,total,flush=True)
    template=out/'frozen_template';template.mkdir();ns=opt.load_engine(ds.CONTROL[0],template);source=(template/'frozen_engine_prefix.py').read_text();frozen=ns['simulate'];ns['_original_levels']=ns['get_levels'];ns['_patched_levels'],_=p.st.threshold_function(ns,source)
    daily=[]; trades=[]; decisions=[]; parity=[]; provenance=[]
    def persist():
        for name,rows in [('daily',daily),('trades',trades),('decisions',decisions),('control_parity',parity)]:opt.write(out/(name+'.csv'),rows)
        p.dump(out/'warmup_provenance.json',provenance)
    p.dump(out/'rules.json',dict(cases=CASES,source_sha256=p.sha(template/'frozen_engine_prefix.py'),data=str(DATA),cost=100,limitations='Historical warmup assumptions unchanged; P07 20-session prior cache/common provenance recorded; MTF09 uses current completed 1m OI only, no new 1m entries; missing final candle excluded; quote timestamps unverified; session-end marks not fills.'))
    for day in ds.CONTROL+ds.VALIDATION:
        m=byday[day];folder=DATA/day;rows,ready,tag=p.warmup(folder,m);market,levels,snaps=p.load_market(folder,day);ns.update(DATE=day,PREV_DATE=m['previous_session'],EXPECTED_EXPIRY=m['expiry'],market=market,levels=levels,times=[x['time'] for x in market])
        for fid,label,policy in CASES:
            _,combo,mode,coverage,profile,lid,_=next(x for x in ex.PACKAGES if x[0]==label)
            bars=p.bars_for(folder,day,snaps,coverage,profile);p.indicators(bars,rows,ready); ss,total=signals(ns,bars,combo,mode,lid);ns['simulate']=frozen
            if policy=='MTF09':
                provenance.append(dict(date=day,test_id=fid,source=tag,previous_session=m['previous_session'],warmup_sha256=ds.digest(rows)))
                r1=minute_rows(folder,day,snaps,coverage,profile); selected=mtf.choose('MTF09',[dict(s,entry_tf=3) for s in ss],[],bars,r1,{})
            else:
                common_days={d:byday[d] for d in ds.CONTROL} if day in ds.CONTROL else byday
                frames,av,pv=frames_for(day,folder,bars,m,common_days);provenance.append(dict(date=day,test_id=fid,source=tag,prior_sessions=pv))
                if day in ds.CONTROL:
                    # Original control used common candles only on Dec 7–11, native cache otherwise.
                    # Check the reconstructed tracker exit checks against the original stateful audit.
                    audit=json.loads((prior.STATEFUL/day/'S01_audit.json').read_text()); original={p.dt(a['decision_time']):a['frame'] for a in audit}
                    assert set(frames)==set(original)
                    for t,(frame,_) in frames.items():
                        for side in ('CE','PE'):assert exit_checks(frame,side,'ALL_THREE')['all_three_exit']==exit_checks(original[t],side,'ALL_THREE')['all_three_exit'],('RSI_FRAME_PARITY',day,t,side)
                ns['simulate']=prior.install(ns,source,frames,av,exit_checks);ns['_research_exit_kind']='ALL_THREE';selected=ss
            ts,rs,dd=comb.replay(ns,selected,mode); assert all(p.dt(a['exit_time'])<p.dt(b['entry_time']) for a,b in zip(ts,ts[1:]));metrics=ex.metrics(ts);u=rs['NO_VALID_EXIT_QUOTE']+rs['MISSING_SESSION_CLOSE_QUOTE'];key=dict(date=day,cohort=m['cohort'],candidate=label,test_id=fid,policy=policy,warmup=tag)
            row=dict(**key,signals=len(selected),unresolved=u,catchup_suppressed=total-len(ss),research_exits=sum(t['exit_reason'].startswith('RESEARCH_RSI_') for t in ts),**metrics);daily.append(row);trades.extend(dict(**key,**t) for t in ts);decisions.extend(dict(**key,**d) for d in dd)
            if day in ds.CONTROL:
                r=next(x for x in refs[fid] if x['date']==day); mismatch={k:[metrics[k],r[k]] for k in FIELDS if D(str(metrics[k]))!=D(r[k])}; exact=trade_projection(ts)==trade_projection([x for x in expected[fid] if x['date']==day]);passed=not mismatch and exact and u==int(r['unresolved']);parity.append(dict(date=day,test_id=fid,passed=passed,trade_parity=exact,mismatch=json.dumps(mismatch)));persist();print('CONTROL_PARITY',day,fid,passed,flush=True);assert passed,('CONTROL_GATE_FAIL',day,fid,mismatch,exact)
            print('DAILY',json.dumps(row),flush=True); ns['simulate']=frozen
        persist()
        if day==ds.CONTROL[-1]:assert len(parity)==15 and all(r['passed'] for r in parity);print('CONTROL_GATE_PASS 15/15',flush=True)
    ranked=[]
    for cohort in ('development','validation'):
        for fid,label,policy in CASES:
            for stratum in ('ALL','RECORDED_ONLY','RETROSPECTIVE_REGULAR','SPECIAL'):
                def match(r):return r['cohort']==cohort and r['test_id']==fid and (stratum=='ALL' or stratum=='RECORDED_ONLY' and r['warmup'].startswith('RECORDED') or stratum=='RETROSPECTIVE_REGULAR' and r['warmup']=='RETROSPECTIVE_CACHE_TIMING_UNVERIFIED' or stratum=='SPECIAL' and r['warmup']=='RETROSPECTIVE_SPECIAL_70_ROWS')
                dr=[r for r in daily if match(r)];tt=[r for r in trades if match(r)]
                if not dr:continue
                r=dict(cohort=cohort,test_id=fid,candidate=label,policy=policy,stratum=stratum,sessions=len(dr),unresolved=sum(r['unresolved'] for r in dr),profitable_days=sum(D(r['modelled_net_pnl'])>0 for r in dr),losing_days=sum(D(r['modelled_net_pnl'])<0 for r in dr),**ex.metrics(tt));ranked.append(r);print('AGGREGATE',json.dumps(r),flush=True)
    opt.write(out/'ranked.csv',ranked);assert len(daily)==75;print('EXTENDED_PRIMARY_HYBRID_STAGE validation 60/60; control 15/15; unresolved',sum(r['unresolved'] for r in daily),'research only',flush=True)
if __name__=='__main__':main()
