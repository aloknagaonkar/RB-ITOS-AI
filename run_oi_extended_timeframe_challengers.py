#!/usr/bin/env python3
"""Phase 16D.2, research only. Frozen controls first, historical adapter second."""
import inspect, json
from datetime import datetime, timedelta
from decimal import Decimal as D
import run_oi_extended_primary as p
import run_oi_extended_primary_hybrid as h
mtf=p.mtf; tf=mtf.tf; gap=mtf.gap; opt=p.opt; cov=p.cov; comb=p.comb; st=p.st; ex=p.ex; ds=p.ds
ROOT=p.ROOT; DATA=p.DATA
TFREF=ROOT/'oi-timeframe-gap-recovery-v1-20261213T095309415459'
CASES=[('F09',3,'U06','M01','ATM10','T01','L01',None,None,'23217.25'),('F10',3,'U06','M02','ATM10','T05','L01','A','MTF05','19198'),('F11',3,'U04','M01','ATM10','T01','L01','C','MTF07','19160.50'),('F12',1,'U04','M01','ATM10','T01','L01',None,None,'15268.25'),('F14',5,'U06','M01','ATM10','T01','L01',None,None,'13819.75')]
# Reuse original alignment code, but stop at the final complete group rather than
# manufacturing a missing final minute. No other alignment rules changed.
src=inspect.getsource(tf.aligned); old='range(0,375,tf)'; assert src.count(old)==1
_env=dict(tf.aligned.__globals__);exec(compile(src.replace(old,'range(0,len(minutes)-tf+1,tf)'),'<extended alignment>','exec'),_env); aligned=_env['aligned']

def minute_input(folder,day):
    start=p.dt(day+'T09:15:00+05:30'); rr=p.read(folder/'direct_candles.csv'); result={}
    for i,r in enumerate(rr):
        t=p.dt(r['timestamp']); assert t==start+timedelta(minutes=i); a=p.dt(r['available_at']);assert a>=t+timedelta(minutes=1)
        result[t]=dict(**{k:float(r[k]) for k in p.FIELDS},available=a)
    assert len(result) in (374,375);return start,result

def indicators(bars,rows,ready,interval):
    tracker=p.reference.Indicators();ema=None
    def update(g):
        nonlocal ema
        frame=dict(open=float(g[0]['open']),high=max(float(r['high']) for r in g),low=min(float(r['low']) for r in g),close=float(g[-1]['close']))
        v=tracker.update(frame);c=frame['close'];ema=c if ema is None else .2*c+.8*ema;return v
    # Special session: anchor complete warmup groups at session end, no padding.
    rows=rows[len(rows)%interval:]
    for i in range(0,len(rows),interval):update(rows[i:i+interval])
    for b in bars:
        ready=max(ready,b['available']);v=update([{k:b['candle_'+k] for k in p.FIELDS}]);b.update(ema9=ema,rsi5=v['rsi5'],rsi9=v['rsi9'],indicator_available=ready)
        assert v['rsi5'] is not None and v['rsi9'] is not None

def seg_signals(ns,rows,audit,interval,combo,mode):
    ss=[]
    for part in gap.segments(rows,audit):
        ns['bars']=part;ss.extend(tf.candidates(ns,interval,combo,mode))
    ns['bars']=rows;ns['signal_bar_by_time']={b['at']:b for b in rows};return ss

def normal_ready(rows):
    last=None
    for b in rows:
        last=max(b['available'],b['indicator_available'],last or b['available']);b['available']=last

def suppress(ss,rows):
    ready={b['at']:b['available'] for b in rows};newest={v:k for k,v in sorted(ready.items())}
    return [dict(s,available_at=max(ready[p.dt(s['signal_time'])],p.dt(s['available_at'])).isoformat()) for s in ss if newest[ready[p.dt(s['signal_time'])]]==p.dt(s['signal_time'])]

def reference(case):
    fid,interval,combo,mode,c,profile,lid,label,policy,total=case
    if policy:
        base=h.MTF;prefix='mtf';match=lambda r:r['candidate']==label and r['policy']==policy
    else:
        base=TFREF;prefix='timeframe';tags=dict(timeframe=interval,persistence='COUNT',combination=combo,mode=mode,coverage=c,profile=profile,strength=lid,structure='S01');match=lambda r:all(r[k]==str(v) for k,v in tags.items())
    daily=[r for r in p.read(base/(prefix+'_daily.csv')) if match(r)];trades=[r for r in p.read(base/(prefix+'_trades.csv')) if match(r)]
    assert len(daily)==5 and sum(D(r['modelled_net_pnl']) for r in daily)==D(total),('REFERENCE_DRIFT',fid)
    return daily,trades

def run_case(ns,source,case,day,folder,m,market,levels,snaps,rows,ready,control,original):
    fid,interval,combo,mode,c,profile,lid,label,policy,total=case
    ns['get_levels']=ns['_original_levels'];ns['_structure_min_diff']=st.STRENGTH[lid];ns['simulate']=ns['_frozen_simulate']
    start,minutes=minute_input(folder,day)
    # Original stored 3m alignment is retained on controls for exact frozen parity.
    if interval==3 or policy:
        if control:
            ns['bars']=[dict(b) for b in original];ns['signal_bar_by_time']={b['at']:b for b in ns['bars']};cov.recalc(ns,original,c,{},cov.PROFILES[profile]);r3=ns['bars']
        else:r3=p.bars_for(folder,day,snaps,c,profile);p.indicators(r3,rows,ready)
        if policy:s3,_=h.signals(ns,r3,combo,mode,lid)
        else:
            ns['bars']=r3;ns['get_levels']=ns['_patched_levels'];s3=tf.candidates(ns,3,combo,mode)
            if not control:normal_ready(r3);s3=suppress(s3,r3)
        ns['signal_bar_by_time']={b['at']:b for b in r3}
    if interval!=3 or policy:
        it=1 if policy else interval; rr,aa=aligned(ns,start,minutes,snaps,it,c,profile,'COUNT')
        warm=rows
        if m['date']=='2026-11-09':warm=json.loads((folder/'native_warmup.json').read_text())[-1]['rows']
        indicators(rr,warm,ready,it);ns['get_levels']=ns['_patched_levels'];ss=seg_signals(ns,rr,aa,it,combo,mode)
        if policy:s1=mtf.causal(ss,rr,1)
        elif not control:normal_ready(rr);ss=suppress(ss,rr)
    else:aa=[]
    if policy:
        valid={b['at']:a['valid'] for b,a in zip(rr,aa)};selected=mtf.choose(policy,[dict(s,entry_tf=3) for s in s3],s1,r3,rr,valid)
        ns['bars']=r3; maps={1:{b['at']:b for b in rr},3:{b['at']:b for b in r3}};research=mtf.install(ns,source,rr,valid);ns['_mtf_policy']=policy
        def sim(signals,exit_id):
            ns['signal_bar_by_time']=maps[signals[0]['entry_tf']];return research(signals,exit_id)
        ns['simulate']=sim
    elif interval==3:selected=s3;ns['bars']=r3
    else:selected=ss;ns['bars']=rr
    ts,rs,dd=comb.replay(ns,selected,mode);ns['simulate']=ns['_frozen_simulate'];assert all(p.dt(a['exit_time'])<p.dt(b['entry_time']) for a,b in zip(ts,ts[1:]))
    return ts,rs,dd,len(selected),aa

def main():
    mtf.selftest();refs={c[0]:reference(c) for c in CASES};byday={r['date']:r for r in json.loads((DATA/'session_manifest.json').read_text())};assert set(byday)==set(ds.CONTROL+ds.VALIDATION)
    out=ROOT/('extended-timeframe-challengers-v1-'+datetime.now().strftime('%Y%m%dT%H%M%S%f'));out.mkdir();print('OUTPUT',out,flush=True)
    daily=[];trades=[];decisions=[];parity=[];audit=[];warm=[]
    p.dump(out/'rules.json',dict(cases=CASES,cost=100,control='Frozen stored 3m alignment for development; historical reconstruction for validation; exact selected execution fields plus metrics compared',limitations='Historical warmup timing unverified for 13 sessions. No recovered current final candle. Complete groups only; special warmup aligned to session end. Standalone validation suppresses stale catch-up entries sharing availability; original control schedule retained. MTF original causal policy retained. Quote freshness unverified; session-end marks not fills.'))
    def save():
        for n,r in [('daily',daily),('trades',trades),('decisions',decisions),('control_parity',parity),('boundary_audit',audit)]:opt.write(out/(n+'.csv'),r)
        p.dump(out/'warmup_provenance.json',warm)
    for day in ds.CONTROL+ds.VALIDATION:
        control=day in ds.CONTROL;m=byday[day];folder=DATA/day;rows,ready,tag=p.warmup(folder,m);warm.append(dict(date=day,source=tag,rows=len(rows),sha256=ds.digest(rows)))
        if control or day==ds.VALIDATION[0]:
            template=out/('template-'+day);template.mkdir();ns=opt.load_engine(day if control else ds.CONTROL[0],template);source=(template/'frozen_engine_prefix.py').read_text();ns['_original_levels']=ns['get_levels'];ns['_patched_levels'],_=st.threshold_function(ns,source);ns['_frozen_simulate']=ns['simulate'];original=[dict(b) for b in ns['bars']]
        market,levels,snaps=p.load_market(folder,day);ns.update(DATE=day,PREV_DATE=m['previous_session'],EXPECTED_EXPIRY=m['expiry'],market=market,levels=levels,times=[x['time'] for x in market])
        for case in CASES:
            fid=case[0];ts,rs,dd,count,aa=run_case(ns,source,case,day,folder,m,market,levels,snaps,rows,ready,control,original);metrics=ex.metrics(ts);u=rs['NO_VALID_EXIT_QUOTE']+rs['MISSING_SESSION_CLOSE_QUOTE'];key=dict(date=day,cohort=m['cohort'],test_id=fid,warmup=tag)
            row=dict(**key,signals=count,unresolved=u,one_minute_entries=sum(t.get('entry_tf')==1 for t in ts) if case[7] else len(ts) if case[1]==1 else 0,rejected=json.dumps(dict(rs)),**metrics);daily.append(row);trades.extend(dict(**key,**t) for t in ts);decisions.extend(dict(**key,**d) for d in dd);audit.extend(dict(**key,**a) for a in aa)
            if control:
                rd,rt=refs[fid];ref=next(r for r in rd if r['date']==day);expected=[t for t in rt if t['date']==day];diff={k:[metrics[k],ref[k]] for k in h.FIELDS if k in ref and D(str(metrics[k]))!=D(ref[k])};exact=h.trade_projection(ts)==h.trade_projection(expected);passed=not diff and exact and u==int(ref.get('unresolved') or 0);parity.append(dict(date=day,test_id=fid,passed=passed,trade_parity=exact,mismatch=json.dumps(diff)));save();print('CONTROL_PARITY',day,fid,passed,flush=True);assert passed,('CONTROL_GATE_FAIL',day,fid,diff,exact)
            print('DAILY',json.dumps(row),flush=True)
        save()
        if day==ds.CONTROL[-1]:assert len(parity)==25 and all(r['passed'] for r in parity);print('CONTROL_GATE_PASS 25/25',flush=True)
    ranked=[]
    for cohort in ('development','validation'):
        for fid,*_ in CASES:
            for stratum in ('ALL','RECORDED_ONLY','RETROSPECTIVE_REGULAR','SPECIAL'):
                def match(r):return r['cohort']==cohort and r['test_id']==fid and (stratum=='ALL' or stratum=='RECORDED_ONLY' and r['warmup'].startswith('RECORDED') or stratum=='RETROSPECTIVE_REGULAR' and r['warmup']=='RETROSPECTIVE_CACHE_TIMING_UNVERIFIED' or stratum=='SPECIAL' and r['warmup']=='RETROSPECTIVE_SPECIAL_70_ROWS')
                dr=[r for r in daily if match(r)];tt=[r for r in trades if match(r)]
                if not dr:continue
                r=dict(cohort=cohort,test_id=fid,stratum=stratum,sessions=len(dr),unresolved=sum(r['unresolved'] for r in dr),profitable_days=sum(D(r['modelled_net_pnl'])>0 for r in dr),losing_days=sum(D(r['modelled_net_pnl'])<0 for r in dr),**ex.metrics(tt));ranked.append(r);print('AGGREGATE',json.dumps(r),flush=True)
    opt.write(out/'ranked.csv',ranked);assert len(daily)==125;print('EXTENDED_TIMEFRAME_STAGE validation 100/100; control 25/25; unresolved',sum(r['unresolved'] for r in daily),'research only',flush=True)
if __name__=='__main__':main()
