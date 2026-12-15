#!/usr/bin/env python3
"""Phase 15D.3: fixed native decision schedule, causal quote projection, research only."""
import csv, json, hashlib, bisect, math
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path
import run_oi05_optimized as opt
ROOT=opt.ROOT
COMMON=ROOT/'rsi-common-source-v1-20261213T100626337218'
STRUCT=ROOT/'oi-structure-optimization-v1-20261213T093909509565'
BATCH=ROOT/'batch-20261207-20261211-20261213T062554209807'
CONFIGS={'R01':38,'R01B':47,'R01C':33,'R01D':22}
PACKAGES=[('A','U06','M02','ATM10','T05','L01',23573.50),('B','U06','M02','ATM10','T05','L03',22350.75),('C','U04','M01','ATM10','T01','L01',21127.75),('D','U02','M01','ATM9','T01','L06',19873.25),('E','U01','M01','ATM10','T01','L01',18874.75)]
def dt(s):return opt.dt(s)
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def availability(rows,day):
    start=dt(day+'T09:15:00+05:30'); ready=start; result={}
    mapping={dt(r['timestamp']):dt(r['available_at']) for r in rows}
    assert len(rows)==len(mapping)==375
    for i in range(0,375,3):
        boundary=start+timedelta(minutes=i+3)
        a=[mapping[start+timedelta(minutes=j)] for j in range(i,i+3)]
        assert all(x>=start+timedelta(minutes=j+1) for j,x in zip(range(i,i+3),a))
        ready=max(ready,boundary,*a);result[boundary]=ready
    return result

def project(ns, native, avail):
    market=ns['market']; times=ns['times']; quote=ns['valid_quote']; trades=[]; decisions=[]; lock=None
    assert times==sorted(times) and len(market)==len(times)
    for t in sorted(native,key=lambda t:dt(t['entry_signal_time'])):
        e=max(dt(t['entry_signal_time']),dt(t['entry_time'])); x=max(dt(t['exit_signal_time']),dt(t['exit_time']))
        assert e in avail and x in avail and e<x
        ea=avail[e]; xa=avail[x]; side=t['side']; assert side in ('CE','PE'); sign=1 if side=='CE' else -1
        end=x.hour==15 and x.minute==30
        record=dict(trade_id=t['trade_id'],route=t['route_name'],side=side,native_entry=e.isoformat(),native_exit=x.isoformat(),entry_available=ea.isoformat(),exit_available=xa.isoformat(),native_points=t['points'],native_exit_reason=t['exit_reason'])
        reason=None; j=bisect.bisect_right(times,ea)
        if lock is not None and ea<=lock:reason='POSITION_ALREADY_OPEN'
        elif ea>=xa:reason='ENTRY_EXIT_ALREADY_AVAILABLE'
        elif j>=len(times)-1:reason='NO_NEXT_OBSERVATION'
        elif times[j]>=xa:reason='ENTRY_AFTER_EXIT_AVAILABLE'
        elif (times[j]-ea).total_seconds()>30:reason='ENTRY_DATA_DELAY'
        if reason:decisions.append(dict(**record,status=reason));continue
        m=market[j]; strikes=[k for k,s in m['catalog'] if s==side]
        if not strikes:decisions.append(dict(**record,status='NO_ATM_CONTRACT'));continue
        strike=min(strikes,key=lambda k:(abs(k-m['spot']),k));key=m['catalog'][(strike,side)]; q=quote(m,key)
        if q is None or m['lots'].get(key)!=65:
            decisions.append(dict(**record,status='INVALID_ENTRY_QUOTE_OR_LOT'));continue
        ask=q[1]; peak=worst=q[0]-ask; mfe=mae=0; flag=False; final=None
        for k in range(j+1,len(market)):
            z=market[k]; at=times[k]; movement=sign*(z['spot']-m['spot']);mfe=max(mfe,movement);mae=min(mae,movement)
            if (at-times[k-1]).total_seconds()>30:flag=True
            q=quote(z,key) if z['expiry']==m['expiry'] else None
            if q is None:flag=True;continue
            bid=q[0];peak=max(peak,bid-ask);worst=min(worst,bid-ask)
            if (end and k==len(market)-1) or (not end and at>=xa):
                final=(z,bid);break
        if final is None:
            lock=times[-1];decisions.append(dict(**record,status='UNRESOLVED_EXIT',entry_time=times[j].isoformat(),entry_ask=ask,instrument_key=key));continue
        z,bid=final;lock=z['time'];gross=round((bid-ask)*65,2)
        if not end and (lock-xa).total_seconds()>30:flag=True
        trades.append(dict(**record,entry_time=times[j].isoformat(),exit_time=lock.isoformat(),entry_delay_seconds=(times[j]-ea).total_seconds(),exit_delay_seconds=None if end else (lock-xa).total_seconds(),strike=strike,instrument_key=key,expiry=m['expiry'],quantity=65,entry_ask=ask,exit_bid=bid,entry_spot=m['spot'],exit_spot=z['spot'],nifty_points=round(sign*(z['spot']-m['spot']),2),spot_mfe=round(mfe,2),spot_mae=round(mae,2),gross_pnl=gross,net_pnl=round(gross-100,2),peak_pnl=round(peak*65,2),worst_pnl=round(worst*65,2),giveback=round(peak*65-gross,2),exit_reason='SESSION_END_MARK' if end else t['exit_reason'],data_quality='GAP_OR_MISSING_QUOTE' if flag else 'SNAPSHOT_REPLAY'))
        decisions.append(dict(**record,status='MARKED' if end else 'EXECUTED',entry_time=times[j].isoformat(),exit_time=lock.isoformat()))
    return trades,decisions

def metrics(ts):
    r=opt.metrics(ts);r['net_win_rate_pct']=round(100*r['net_wins']/len(ts),2) if ts else None
    r['session_end_marks']=sum(t['exit_reason']=='SESSION_END_MARK' for t in ts)
    r['peak_retention_pct']=round(100*float(r['gross_pnl'])/float(r['peak_pnl']),2) if float(r['peak_pnl'])>0 else None
    return r

def main():
    audit={r['date']:r for r in opt.read(COMMON/'candle_audit.csv')}
    old=opt.read(STRUCT/'structure_trades.csv');old_daily=opt.read(STRUCT/'structure_daily.csv')
    out=ROOT/('rsi-option-execution-v1-'+datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%f'));out.mkdir()
    print('OUTPUT',out,flush=True)
    daily=[];alltrades=[];decisions=[];ranked=[]; input_hashes={}
    for day in opt.DATES:
        folder=out/day;folder.mkdir(); p=BATCH/day/'nifty_1m_verified.csv';assert sha(p)==audit[day]['file_sha256'];av=availability(opt.read(p),day)
        ns=opt.load_engine(day,folder)
        for key in CONFIGS:
            path=COMMON/f'{day}_{key}_common_replay.json';input_hashes[str(path)]=sha(path);r=json.loads(path.read_text());assert r['observation_only'] and not r['execution_enabled'] and len(r['audit'])==125
            ts,ds=project(ns,r['trades'],av);assert len(ds)==len(r['trades'])
            tags=dict(date=day,test_id=key,source='RSI_FIXED_SCHEDULE')
            counts=Counter(d['status'] for d in ds);row=dict(**tags,scheduled=len(ds),unresolved=counts['UNRESOLVED_EXIT'],statuses=json.dumps(counts),**metrics(ts));daily.append(row);alltrades.extend(dict(**tags,**t) for t in ts);decisions.extend(dict(**tags,**d) for d in ds);print('DAILY',json.dumps(row),flush=True)
        del ns
    for label,c,m,v,p,l,expected in PACKAGES:
        def match(r):return (r['combination'],r['mode'],r['coverage'],r['profile'],r['structure'],r['strength'])==(c,m,v,p,'S01',l)
        tt=[r for r in old if match(r)];dd=[r for r in old_daily if match(r)];assert len(dd)==5
        for day in opt.DATES:
            ts=[r for r in tt if r['date']==day];tags=dict(date=day,test_id='OI_'+label,source='FROZEN_OI');daily.append(dict(**tags,scheduled=None,unresolved=None,**metrics(ts)));alltrades.extend(dict(t,test_id='OI_'+label,source='FROZEN_OI') for t in ts)
        assert math.isclose(float(metrics(tt)['modelled_net_pnl']),expected,abs_tol=.001)
    for key in list(CONFIGS)+['OI_'+p[0] for p in PACKAGES]:
        dd=[r for r in daily if r['test_id']==key];tt=sorted([r for r in alltrades if r['test_id']==key],key=lambda t:dt(t['exit_time']));assert len(dd)==5
        scheduled=sum(r['scheduled'] for r in dd) if key in CONFIGS else None
        if key in CONFIGS:assert scheduled==CONFIGS[key]
        unresolved=sum(r['unresolved'] for r in dd) if key in CONFIGS else None
        r=dict(test_id=key,source=dd[0]['source'],sessions=5,scheduled=scheduled,unresolved=unresolved,complete_valuation=(unresolved==0) if key in CONFIGS else None,**metrics(tt));ranked.append(r)
    opt.write(out/'execution_daily.csv',daily);opt.write(out/'execution_trades.csv',alltrades);opt.write(out/'execution_decisions.csv',decisions);opt.write(out/'execution_ranked.csv',ranked)
    (out/'input_hashes.json').write_text(json.dumps(input_hashes,indent=2));(out/'research_rules.json').write_text(json.dumps(dict(mode='fixed native signal schedule, not stateful causal engine replay',availability='prefix maximum of completed 1m acquisition times',entry='strictly next snapshot, <=30s, ATM tie lower, ask',exit='first valid bid at or after actual decision availability; final snapshot mark for EOD only',cost=100,quantity=65,unresolved='lock rest of session, exclude unresolved P&L and flag incomplete valuation',oi='frozen Phase13C results, not rerun'),indent=2))
    for r in ranked:print('AGGREGATE',json.dumps(r),flush=True)
    print('SCHEDULE_PROJECTION_COMPLETE',len([r for r in daily if r['test_id'] in CONFIGS]),'/20; frozen OI references 5; research only')
if __name__=='__main__':main()
