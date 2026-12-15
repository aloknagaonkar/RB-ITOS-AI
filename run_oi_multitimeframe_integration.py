#!/usr/bin/env python3
"""15F.4 research only: mixed 1m/3m OI entries and protection."""
import ast, json
from datetime import datetime, timedelta, timezone
from bisect import bisect_left, bisect_right
from decimal import Decimal as D
import run_oi_timeframe_comparison as tf
import run_oi_timeframe_gap_recovery as gap
import run_oi_entry_rsi_exit_optimization as prior
import run_oi_rsi_option_execution_comparison as ex
opt,st,cov,comb=tf.opt,tf.st,tf.cov,tf.comb
ROOT=tf.ROOT
PREVIOUS=ROOT/'oi-entry-rsi-exit-v1-20261213T103801644481'
POLICIES={
'MTF01':'3m control','MTF02':'1m setup + current 3m direction',
'MTF03':'3m + 1m RSI5/9 opposite 50','MTF04':'3m + 1m close breaks previous minute high/low',
'MTF05':'1m OI05 opening only before 09:45; 3m setups thereafter',
'MTF06':'3m structural setup + later 1m directional zone retest within 3 minutes; OI05 unchanged',
'MTF07':'1m setup + next completed 3m directional confirmation within 3 minutes',
'MTF08':'3m + 1m opposite OI and previous minute price break',
'MTF09':'3m setup + current 1m direction',
'MTF10':'3m + any of MTF03/04/08 additional exits'}

def direction(row,side):
    return row is not None and row['oi_confirmation'].startswith('BULLISH' if side=='CE' else 'BEARISH')

def current(rows,at,minutes):
    eligible=[r for r in rows if r['at']<=at and r['available']<=at]
    if not eligible:return None
    r=eligible[-1]
    return r if (at-r['at']).total_seconds()<=minutes*60+30 else None

def price_break(row,prev,side):
    return row['candle_close']<prev['candle_low'] if side=='CE' else row['candle_close']>prev['candle_high']

def retest(row,side,zone):
    o,c,l,h=(row['candle_'+k] for k in ('open','close','low','high'))
    return (abs(l-zone)<=10 and c>zone and c>o) if side=='CE' else (abs(h-zone)<=10 and c<zone and c<o)

def causal(signals,rows,interval):
    lookup={r['at']:r for r in rows}; newest={r['available']:r['at'] for r in rows}
    result=[]
    for s in signals:
        t=ex.dt(s['signal_time']);r=lookup[t];a=max(r['available'],ex.dt(s['available_at']))
        if newest[r['available']]!=t or (a-t).total_seconds()>interval*60+30:continue
        result.append(dict(s,available_at=a.isoformat(),entry_tf=interval))
    return result

def choose(pid,s3,s1,r3,r1,valid):
    if pid in ('MTF01','MTF03','MTF04','MTF08','MTF10'):return s3[:]
    if pid=='MTF02':return [s for s in s1 if direction(current(r3,ex.dt(s['available_at']),3),s['side'])]
    if pid=='MTF09':return [s for s in s3 if direction(current(r1,ex.dt(s['available_at']),1),s['side'])]
    if pid=='MTF05':
        def before(s):return ex.dt(s['available_at']).time()<datetime.strptime('09:45','%H:%M').time()
        return [s for s in s1 if comb.family(s)=='05' and before(s)]+[s for s in s3 if not before(s)]
    result=[]
    for s in (s3 if pid=='MTF06' else s1):
        if pid=='MTF06' and comb.family(s)=='05':result.append(s);continue
        t=ex.dt(s['signal_time']);a=ex.dt(s['available_at']); side=s['side']
        for r in (r1 if pid=='MTF06' else r3):
            b=r['at'];ready=r['available']
            if b<=t or ready<=a:continue
            if b>t+timedelta(minutes=3) or ready>t+timedelta(minutes=3,seconds=30):break
            # Never bridge a missing 1m OI boundary with a pending setup.
            if any(not ok for k,ok in valid.items() if t<k<=b):break
            if current(r1 if pid=='MTF06' else r3,ready,1 if pid=='MTF06' else 3) is not r:continue
            if not direction(r,side):continue
            if pid=='MTF06' and not retest(r,side,float(s['zone'])):continue
            result.append(dict(s,available_at=ready.isoformat(),confirmation_time=b.isoformat()));break
    return result

def install(ns,source,r1,valid):
    node=next(n for n in ast.parse(source).body if isinstance(n,ast.FunctionDef) and n.name=='simulate')
    code=ast.get_source_segment(source,node);marker='            q = valid_quote(m, key)';assert code.count(marker)==1
    code=code.replace(marker,'''            if pending_exit_reason is None and _mtf_policy in ('MTF03','MTF04','MTF08','MTF10'):
                pending_exit_reason = _mtf_extra(entry, m, side, _mtf_policy)

'''+marker,1)
    ready=[max(r['available'],r['indicator_available']) for r in r1];assert ready==sorted(ready)
    def extra(entry,m,side,pid):
        lo=max(1,bisect_right(ready,entry['time']));hi=bisect_left(ready,m['time'])
        for i in range(lo,hi):
            r,p=r1[i],r1[i-1]
            if r['at']<=entry['time']:continue
            # RSI and price use completed price candles even if OI is missing.
            momentum=(r['rsi5']<50 and r['rsi9']<50) if side=='CE' else (r['rsi5']>50 and r['rsi9']>50)
            broken=price_break(r,p,side)
            opposite=valid[r['at']] and valid[p['at']] and direction(r,'PE' if side=='CE' else 'CE')
            if pid in ('MTF03','MTF10') and momentum:return 'MTF_1M_RSI'
            if pid in ('MTF04','MTF10') and broken:return 'MTF_1M_PRICE'
            if pid in ('MTF08','MTF10') and broken and opposite:return 'MTF_1M_OI_PRICE'
        return None
    ns['_mtf_extra']=extra;ns['_mtf_policy']='MTF01'
    exec(compile(code,'<research-only MTF simulator>','exec'),ns);return ns['simulate']

def selftest():
    t=ex.dt('2026-12-07T10:00:00+05:30');r=dict(at=t,available=t+timedelta(seconds=5),oi_confirmation='BULLISH_STRONG_1',candle_close=101,candle_open=99,candle_low=98,candle_high=102)
    assert current([r],t,1) is None and current([r],t+timedelta(seconds=5),1) is r
    assert current([r],t+timedelta(seconds=91),1) is None
    assert direction(r,'CE') and not direction(r,'PE') and retest(r,'CE',100)
    assert price_break(r,dict(candle_low=102,candle_high=105),'CE')

def main():
    selftest();out=ROOT/('oi-multitimeframe-v1-'+datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%f'));out.mkdir();print('OUTPUT',out,flush=True)
    old=opt.read(ex.STRUCT/'structure_trades.csv');oldd=opt.read(ex.STRUCT/'structure_daily.csv');prev=opt.read(PREVIOUS/'oi_rsi_exit_daily.csv')
    daily=[];trades=[];decisions=[];parity=[];audits=[];ranked=[]
    for day in opt.DATES:
        folder=out/day;folder.mkdir();ns=opt.load_engine(day,folder);source=(folder/'frozen_engine_prefix.py').read_text();original=[dict(b) for b in ns['bars']];frozen=ns['simulate'];original_get=ns['get_levels'];patched,_=st.threshold_function(ns,source)
        start,minutes=tf.read_minutes(ns,day);snaps=tf.snapshots(ns,day)
        av=ex.availability(opt.read(ex.BATCH/day/'nifty_1m_verified.csv'),day)
        for label,combo,mode,coverage,profile,lid,_ in ex.PACKAGES:
            ns['simulate']=frozen;ns['get_levels']=original_get;ns['bars']=[dict(b) for b in original];ns['signal_bar_by_time']={b['at']:b for b in ns['bars']}
            cov.recalc(ns,original,coverage,{},cov.PROFILES[profile]);opening=[dict(s,setup='OI-05E') for s in opt.make_candidates(ns)['OI-05B']]
            ns['get_levels']=patched;ns['_structure_min_diff']=st.STRENGTH[lid]
            s3=tf.candidates(ns,3,combo,mode);s3=[s for s in s3 if comb.family(s)!='05']+ (opening if '05' in comb.COMBOS[combo] else [])
            tags=dict(date=day,coverage=coverage,profile=profile,combination=combo,mode=mode,structure='S01',strength=lid);match=lambda r:all(r[k]==v for k,v in tags.items())
            ts,rs,ds=comb.replay(ns,s3,mode);ref=[r for r in oldd if match(r)];assert len(ref)==1 and len(s3)==int(ref[0]['signals']) and dict(rs)==json.loads(ref[0]['rejected'])
            assert opt.canonical([dict(**tags,**t) for t in ts])==opt.canonical([t for t in old if match(t)]),('FROZEN_PARITY',day,label)
            r3=ns['bars'];last=None
            for b in r3:
                last=max(b['available'],av[b['at']],last or b['available']);b['available']=last;b['indicator_available']=max(b['indicator_available'],last)
            # Reproduce phase 15F.2 catch-up rule exactly for the control.
            newest={b['available']:b['at'] for b in r3}; lookup={b['at']:b for b in r3}
            base3=[dict(s,available_at=max(lookup[ex.dt(s['signal_time'])]['available'],ex.dt(s['available_at'])).isoformat(),entry_tf=3) for s in s3 if newest[lookup[ex.dt(s['signal_time'])]['available']]==ex.dt(s['signal_time'])]
            r1,aa=tf.aligned(ns,start,minutes,snaps,1,coverage,profile,'COUNT');valid={r['at']:a['valid'] for r,a in zip(r1,aa)}
            bad=[a for a in aa if not a['valid']];assert [a['time'] for a in bad]==([gap.GAP] if day==gap.DATE else []),('UNEXPECTED_GAP',day,label,bad)
            ns['bars']=r1;tf.install_indicators(ns,source,1);ns['get_levels']=patched
            s1=[]
            for part in gap.segments(r1,aa):
                ns['bars']=part;s1.extend(tf.candidates(ns,1,combo,mode))
            s1=causal(s1,r1,1);audits.extend(dict(date=day,candidate=label,**a) for a in aa)
            ns['bars']=r3;maps={1:{b['at']:b for b in r1},3:{b['at']:b for b in r3}};research=install(ns,source,r1,valid)
            for pid in POLICIES:
                selected=choose(pid,base3,s1,r3,r1,valid);ns['_mtf_policy']=pid
                def sim(signals,rr):
                    assert len(signals)==1;ns['signal_bar_by_time']=maps[signals[0]['entry_tf']]
                    return research(signals,rr)
                ns['simulate']=sim;ts,rs,ds=comb.replay(ns,selected,mode)
                m=ex.metrics(ts);u=rs['NO_VALID_EXIT_QUOTE']+rs['MISSING_SESSION_CLOSE_QUOTE'];key=dict(date=day,candidate=label,policy=pid)
                if pid=='MTF01':
                    p=[r for r in prev if r['date']==day and r['candidate']==label and r['policy']=='P00'];assert len(p)==1
                    for k in ('trades','net_wins','modelled_net_pnl','gross_pnl','nifty_points','giveback','peak_pnl','modelled_net_drawdown','quality_flagged_trades'):assert D(str(m[k]))==D(p[0][k]),('NORMALIZED_PARITY',day,label,k,m[k],p[0][k])
                    parity.append(key);print('CONTROL_PARITY_PASS',day,label,flush=True)
                assert all(ex.dt(x['exit_time'])<ex.dt(y['entry_time']) for x,y in zip(ts,ts[1:])),('OVERLAP',key)
                row=dict(**key,signals=len(selected),unresolved=u,one_minute_entries=sum(t['entry_tf']==1 for t in ts),extra_exits=sum(t['exit_reason'].startswith('MTF_') for t in ts),**m);daily.append(row);trades.extend(dict(**key,**t) for t in ts);decisions.extend(dict(**key,**d) for d in ds);print('DAILY',json.dumps(row),flush=True)
        for name,rows in [('daily',daily),('trades',trades),('decisions',decisions),('parity',parity),('minute_audit',audits)]:opt.write(out/f'mtf_{name}.csv',rows)
    for label,*_ in ex.PACKAGES:
        for pid in POLICIES:
            dd=[r for r in daily if r['candidate']==label and r['policy']==pid];tt=[t for t in trades if t['candidate']==label and t['policy']==pid];assert len(dd)==5
            ranked.append(dict(candidate=label,policy=pid,sessions=5,unresolved=sum(r['unresolved'] for r in dd),one_minute_entries=sum(r['one_minute_entries'] for r in dd),extra_exits=sum(r['extra_exits'] for r in dd),profitable_days=sum(D(r['modelled_net_pnl'])>0 for r in dd),losing_days=sum(D(r['modelled_net_pnl'])<0 for r in dd),**ex.metrics(tt)))
    ranked.sort(key=lambda r:(r['unresolved']==0,D(r['modelled_net_pnl'])),reverse=True);opt.write(out/'mtf_ranked.csv',ranked)
    (out/'research_rules.json').write_text(json.dumps(dict(policies=POLICIES,one_minute_persistence='COUNT, same per-reading thresholds as 3m',warmup='previous full session, 375 1m bars; frozen 3m original warmup',exit='original 3m exits and structural stop retained; E11 midpoint uses originating setup candle; extra 1m evidence strictly before quote; MTF10 union includes MTF08 which is subsumed by MTF04',gap='split pending candidate state; no OI forward fill; price-only exit remains active',cost=100,limitations='in-sample snapshot replay; 1m structural patterns retain native candle counts; MTF06/07 delayed confirmations are experimental; same-boundary catchup suppressed for 1m entries; original normalized control unchanged'),indent=2))
    for r in ranked:print('AGGREGATE',json.dumps(r),flush=True)
    assert len(daily)==250 and len(ranked)==50 and len(parity)==25
    print('MTF_STAGE 250 /250; 50 /50; CONTROL_PARITY 25 /25; unresolved',sum(r['unresolved'] for r in daily),'research only')
if __name__=='__main__':main()
