#!/usr/bin/env python3
"""Phase 15F.1 screening only: preserve native schedule, add snapshot trailing.
No new native entries generated after earlier exits. Not stateful engine validation.
"""
import json, bisect
from datetime import datetime, timezone
from pathlib import Path
import run_oi_rsi_option_execution_comparison as ex
from run_oi_rsi_option_execution_comparison import dt
opt=ex.opt
ROOT=ex.ROOT
PRIOR=ROOT/'rsi-hybrid-entry-v1-20261213T101614020863'
CASES=('H01','H03','H04','H10A','H10B')
EXITS={'X00':(None,None),'X01':(20,10),'X02':(30,15),'X03':(40,20),'X04':(50,25),'X05':(60,30),'X06':(75,30),'X07':(100,40)}
def project_trailing(ns, native, avail, activation, distance):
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
        ask=q[1]; peak=worst=q[0]-ask; mfe=mae=0; flag=False; final=None; trail_pending=False; trailing_exit=False; trail_trigger=None
        for k in range(j+1,len(market)):
            z=market[k]; at=times[k]; movement=sign*(z['spot']-m['spot']);mfe=max(mfe,movement);mae=min(mae,movement)
            if (at-times[k-1]).total_seconds()>30:flag=True
            if not trail_pending and activation is not None and mfe>=activation and movement<=mfe-distance and at<xa:
                trail_pending=True; trail_trigger=at
            q=quote(z,key) if z['expiry']==m['expiry'] else None
            if q is None:flag=True;continue
            bid=q[0];peak=max(peak,bid-ask);worst=min(worst,bid-ask)
            if trail_pending or (end and k==len(market)-1) or (not end and at>=xa):
                trailing_exit=trail_pending
                final=(z,bid);break
        if final is None:
            lock=times[-1];decisions.append(dict(**record,status='UNRESOLVED_EXIT',entry_time=times[j].isoformat(),entry_ask=ask,instrument_key=key));continue
        z,bid=final;lock=z['time'];gross=round((bid-ask)*65,2)
        if trailing_exit:
            end=False; xa=trail_trigger
            record['exit_available']=xa.isoformat()
        if not end and (lock-xa).total_seconds()>30:flag=True
        trades.append(dict(**record,entry_time=times[j].isoformat(),exit_time=lock.isoformat(),entry_delay_seconds=(times[j]-ea).total_seconds(),exit_delay_seconds=None if end else (lock-xa).total_seconds(),strike=strike,instrument_key=key,expiry=m['expiry'],quantity=65,entry_ask=ask,exit_bid=bid,entry_spot=m['spot'],exit_spot=z['spot'],nifty_points=round(sign*(z['spot']-m['spot']),2),spot_mfe=round(mfe,2),spot_mae=round(mae,2),gross_pnl=gross,net_pnl=round(gross-100,2),peak_pnl=round(peak*65,2),worst_pnl=round(worst*65,2),giveback=round(peak*65-gross,2),exit_reason='SESSION_END_MARK' if end else 'RESEARCH_NIFTY_TRAILING' if trailing_exit else t['exit_reason'],data_quality='GAP_OR_MISSING_QUOTE' if flag else 'SNAPSHOT_REPLAY'))
        decisions.append(dict(**record,status='MARKED' if end else 'EXECUTED',entry_time=times[j].isoformat(),exit_time=lock.isoformat()))
    return trades,decisions

def main():
    out=ROOT/('rsi-hybrid-exit-screen-v1-'+datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%f'));out.mkdir()
    print('OUTPUT',out,flush=True)
    # Export only local strategy code, no credentials or environment files.
    hook=PRIOR/'engine_hook_source.txt'
    if hook.is_file():
        (out/'engine_hook_source.txt').write_bytes(hook.read_bytes())
    source=Path('backend/market_lab/hilega_rsi_two_route_v1')
    with (out/'native_exit_source.txt').open('w') as fp:
        for name in ('engine_core.py','combined_base.py','zone_clearance.py','owned_exit.py','engine.py'):
            p=source/name
            if p.is_file():fp.write('\n===== '+name+' =====\n'+p.read_text())
    audit={r['date']:r for r in opt.read(ex.COMMON/'candle_audit.csv')}
    refs={(r['date'],r['test_id']):r for r in opt.read(PRIOR/'hybrid_daily.csv')}
    daily=[];trades=[];decisions=[];ranked=[];parity=0;hashes={}
    for day in opt.DATES:
        folder=out/day;folder.mkdir();p=ex.BATCH/day/'nifty_1m_verified.csv'
        assert ex.sha(p)==audit[day]['file_sha256']
        av=ex.availability(opt.read(p),day);ns=opt.load_engine(day,folder)
        for entry in CASES:
            p=PRIOR/day/f'{entry}_native.json';hashes[str(p)]=ex.sha(p)
            native=json.loads(p.read_text())['trades']
            for exit_id,(a,b) in EXITS.items():
                ts,ds=project_trailing(ns,native,av,a,b);m=ex.metrics(ts)
                tags=dict(date=day,test_id=entry,exit_id=exit_id)
                unresolved=sum(x['status']=='UNRESOLVED_EXIT' for x in ds)
                if exit_id=='X00':
                    ref=refs[day,entry];orig,origd=ex.project(ns,native,av)
                    assert ts==orig and ds==origd,('PROJECT_PARITY',day,entry)
                    for k in ('trades','net_wins','modelled_net_pnl','modelled_net_drawdown','nifty_points','peak_pnl','giveback'):
                        assert abs(float(m[k])-float(ref[k]))<.001,('CONTROL_PARITY',day,entry,k)
                    parity+=1
                row=dict(**tags,scheduled=len(ds),unresolved=unresolved,trailing_exits=sum(t['exit_reason']=='RESEARCH_NIFTY_TRAILING' for t in ts),**m)
                daily.append(row);trades.extend(dict(**tags,**t) for t in ts);decisions.extend(dict(**tags,**d) for d in ds)
                print('DAILY',json.dumps(row),flush=True)
        del ns
    for entry in CASES:
        for exit_id in EXITS:
            dd=[r for r in daily if r['test_id']==entry and r['exit_id']==exit_id]
            tt=sorted([r for r in trades if r['test_id']==entry and r['exit_id']==exit_id],key=lambda t:dt(t['exit_time']))
            assert len(dd)==5
            unresolved=sum(r['unresolved'] for r in dd)
            r=dict(test_id=entry,exit_id=exit_id,sessions=5,scheduled=sum(r['scheduled'] for r in dd),unresolved=unresolved,complete_valuation=unresolved==0,trailing_exits=sum(r['trailing_exits'] for r in dd),profitable_days=sum(float(r['modelled_net_pnl'])>0 for r in dd),losing_days=sum(float(r['modelled_net_pnl'])<0 for r in dd),**ex.metrics(tt));ranked.append(r)
    ranked.sort(key=lambda r:(r['complete_valuation'],float(r['modelled_net_pnl'])),reverse=True)
    for r in ranked:print('AGGREGATE',json.dumps(r),flush=True)
    for name,rows in [('daily',daily),('trades',trades),('decisions',decisions),('ranked',ranked)]:opt.write(out/f'exit_screen_{name}.csv',rows)
    (out/'input_hashes.json').write_text(json.dumps(hashes,indent=2))
    (out/'research_rules.json').write_text(json.dumps(dict(exits=EXITS,mode='FIXED_NATIVE_SCHEDULE_SCREEN_ONLY',entry='prior gated native schedules; same quote projection',exit='earliest native exit or trailing trigger on observed spot, pending until valid bid; session-end final snapshot mark if no earlier exit',cost=100,quantity=65,limitations='native entry/exit state not recalculated after trailing; earlier exit can free later scheduled entry but cannot create new native signals; original native exit may depend on changed state; no execution-coupled replay'),indent=2))
    print('SCREEN_COMPLETE',len(daily),'/200;',len(ranked),'/40; X00_PARITY',parity,'/25; STATEFUL_REPLAY_PENDING; output',out,flush=True)
    print('UPLOAD_EXIT_HOOKS',out/'native_exit_source.txt',flush=True)
    assert len(daily)==200 and len(ranked)==40 and parity==25
if __name__=='__main__':main()
