#!/usr/bin/env python3
"""Phase 15F.3: shared chronological position controller, research only."""
import copy,json
from datetime import date,datetime,timedelta,timezone
from pathlib import Path
import run_oi_rsi_stateful_exit_replay as st
import run_oi_entry_rsi_exit_optimization as ox
ex,opt,cov,common,hy,screen=st.ex,st.opt,st.cov,st.common,st.hy,st.screen
comb,struct=ox.comb,ox.struct
ROOT=ex.ROOT
CASES={
 'J01':('A',None,'OI_FIRST'),'J02':('B',None,'OI_FIRST'),
 'J03':('A','S01','RSI_FIRST'),'J04':('A','S01','OI_FIRST'),
 'J05':('A','S01','BLOCK_CONFLICT'),'J06':('A','S07','OI_FIRST'),
 'J07':('A','S09','OI_FIRST'),'J08':('B','S07','OI_FIRST'),
 'J09':('B','S09','OI_FIRST'),'J10':('A','S01','WAIT_ONLY')}

def replay(engine, bars, minutes, av, ns, activation, distance, profile, scope, profiles, signals, mode, policy, enabled):
    market=ns['market'];times=ns['times'];quote=ns['valid_quote']
    assert len(market)==len(times) and times==sorted(times) and len(set(times))==len(times)
    events=[]
    for i,b in enumerate(bars):
        boundary=ex.dt(b['start'])+timedelta(minutes=3)
        events.append((av[boundary],1,i))
    events.extend((t,0,i) for i,t in enumerate(times))
    groups={}
    for s in sorted(signals,key=lambda s:(ex.dt(s['available_at']),ex.dt(s['signal_time']),comb.PRIORITY[comb.family(s)])):
        groups.setdefault(ex.dt(s['available_at']),[]).append(s)
    batches=list(groups.items());events.extend((t,2,i) for i,(t,ss) in enumerate(batches));events.sort()
    oi_lock=None;oi_unresolved=0
    trades=[];decisions=[];position=None;request=None;exit_request=None;last_spot=None;last_quote_time=None;last_close=None
    def log(at,status,**kw):decisions.append(dict(at=at.isoformat(),status=status,**kw))
    def reset():
        engine.active=None;engine.clear_pending()
    def close(at,m,bid,reason,marked=False):
        nonlocal position,exit_request,last_close
        p=position;assert p is not None
        gross=round((bid-p['entry_ask'])*65,2); sign=1 if p['side']=='CE' else -1
        movement=sign*(m['spot']-p['entry_spot']);p['mfe']=max(p['mfe'],movement);p['mae']=min(p['mae'],movement)
        p['peak']=max(p['peak'],(bid-p['entry_ask'])*65);p['worst']=min(p['worst'],(bid-p['entry_ask'])*65)
        delay=None if marked else (at-exit_request[0]).total_seconds()
        row={k:v for k,v in p.items() if k not in ('mfe','mae','peak','worst','flag')}
        row.update(exit_time=at.isoformat(),exit_spot=m['spot'],exit_bid=bid,exit_reason=reason,exit_delay_seconds=delay,nifty_points=round(movement,2),spot_mfe=round(p['mfe'],2),spot_mae=round(p['mae'],2),gross_pnl=gross,net_pnl=round(gross-100,2),peak_pnl=round(p['peak'],2),worst_pnl=round(p['worst'],2),giveback=round(p['peak']-gross,2),data_quality='GAP_OR_MISSING_QUOTE' if p['flag'] or (delay is not None and delay>30) else 'SNAPSHOT_REPLAY')
        trades.append(dict(row,owner="RSI"));log(at,'MARKED' if marked else 'EXIT_FILLED',trade_id=p['trade_id'],reason=reason)
        # Native trade list is used for sequential identifiers; record external closure only if not already closed by native advance.
        if engine.active is not None:
            t=copy.deepcopy(engine.active);t.update(exit_signal_time=at.isoformat(),exit_time=at.isoformat(),exit_price=m['spot'],points=movement,exit_reasons=[reason],peak_positive_points=p['mfe'],giveback_points=p['mfe']-movement);engine.trades.append(t)
        reset();position=None;exit_request=None;last_close=at
    for at,kind,i in events:
        if kind==2:
            ss=batches[i][1]
            if position is not None or exit_request is not None or (last_close is not None and at<=last_close) or (oi_lock is not None and at<=oi_lock):
                for s in ss:log(at,'OI_BLOCKED_ACTIVE',setup=s['setup'],side=s['side'],blocked_by='OI' if oi_lock is not None and at<=oi_lock else 'RSI')
                continue
            if request is not None:
                if request[0]!=at or policy=='RSI_FIRST':
                    for s in ss:log(at,'OI_BLOCKED_RSI_REQUEST',setup=s['setup'],side=s['side'])
                    continue
                if policy=='BLOCK_CONFLICT' and any(s['side']!=request[1]['side'] for s in ss):
                    log(at,'SIMULTANEOUS_CONFLICT_BLOCK',side=request[1]['side']);request=None;reset();continue
                log(at,'RSI_DISPLACED_OI_PRIORITY',trade_id=request[1]['trade_id']);request=None;reset()
            for s in ss:
                if oi_lock is not None and at<=oi_lock:
                    log(at,'OI_BLOCKED_ACTIVE',setup=s['setup'],side=s['side'],blocked_by='OI');continue
                tt,rr,dd=comb.replay(ns,[s],mode)
                if tt:
                    t=tt[0];oi_lock=ex.dt(t['exit_time']);trades.append(dict(t,owner='OI'));log(at,'OI_ACCEPTED',setup=s['setup'],side=s['side']);reset()
                else:
                    reason=next(iter(rr));log(at,'OI_REJECTED',setup=s['setup'],reason=reason)
                    if reason in ('NO_VALID_EXIT_QUOTE','MISSING_SESSION_CLOSE_QUOTE'):
                        oi_lock=times[-1];oi_unresolved+=1;reset()
            continue
        if kind==0:
            m=market[i];last_spot=m['spot'];gap=last_quote_time is not None and (at-last_quote_time).total_seconds()>30;last_quote_time=at
            if position is not None:
                p=position;p['flag']|=gap;sign=1 if p['side']=='CE' else -1;move=sign*(m['spot']-p['entry_spot']);p['mfe']=max(p['mfe'],move);p['mae']=min(p['mae'],move)
                q=quote(m,p['instrument_key']) if m['expiry']==p['expiry'] else None
                if q is None:p['flag']=True
                else:p['peak']=max(p['peak'],(q[0]-p['entry_ask'])*65);p['worst']=min(p['worst'],(q[0]-p['entry_ask'])*65)
                if exit_request is None and activation is not None and p['mfe']>=activation and move<=p['mfe']-distance:
                    exit_request=(at,'RESEARCH_NIFTY_TRAILING');log(at,'TRAIL_TRIGGER',trade_id=p['trade_id'],movement=move,peak=p['mfe'])
                if q is not None and exit_request is not None:close(at,m,q[0],exit_request[1])
                elif q is not None and i==len(times)-1:close(at,m,q[0],'SESSION_END_MARK',True)
            if request is not None and at>request[0]:
                ready,t=request;request=None;side=t['side'];reason=None
                strikes=[k for k,s in m['catalog'] if s==side]
                if position is not None or exit_request is not None:reason='POSITION_ALREADY_OPEN'
                elif i==len(times)-1:reason='NO_HOLDING_WINDOW'
                elif (at-ready).total_seconds()>30:reason='ENTRY_DATA_DELAY'
                elif not strikes:reason='NO_ATM_CONTRACT'
                else:
                    strike=min(strikes,key=lambda k:(abs(k-m['spot']),k));key=m['catalog'][strike,side];q=quote(m,key)
                    if q is None or m['lots'].get(key)!=65:reason='INVALID_ENTRY_QUOTE_OR_LOT'
                if reason:log(at,reason,trade_id=t['trade_id']);reset();continue
                assert engine.active is not None and engine.active['trade_id']==t['trade_id']
                position=dict(trade_id=t['trade_id'],route=t['route_name'],side=side,native_entry=t['entry_signal_time'],entry_available=ready.isoformat(),entry_time=at.isoformat(),entry_delay_seconds=(at-ready).total_seconds(),strike=strike,instrument_key=key,expiry=m['expiry'],quantity=65,entry_ask=q[1],entry_spot=m['spot'],mfe=0.,mae=0.,peak=(q[0]-q[1])*65,worst=(q[0]-q[1])*65,flag=False)
                engine.active['entry_price']=m['spot'] # actual observed spot, not next-minute reference open
                log(at,'ENTRY_FILLED',trade_id=t['trade_id'],side=side,route=t['route_name'])
            continue
        b=bars[i];boundary=ex.dt(b['start'])+timedelta(minutes=3);engine.boundary=boundary
        # If another completed bar arrives before an entry fill, cancel the unfilled intent.
        if request is not None:
            log(at,'ENTRY_SUPERSEDED',trade_id=request[1]['trade_id']);request=None;reset()
        catchup=i+1<len(bars) and av[ex.dt(bars[i+1]['start'])+timedelta(minutes=3)]==at
        blocked=not enabled or exit_request is not None or last_spot is None or at>=times[-1] or (oi_lock is not None and at<=oi_lock)
        if policy=='WAIT_ONLY' and profiles['T05'].get(boundary,'WAIT')!='WAIT' and position is None:blocked=True
        # Core requires next-minute open for its diagnostic/reference fill. Substitute only an already observed spot.
        # All indicator updates use the original completed bar. No next-minute OHLC used for decisions.
        if last_spot is None:raise ValueError('NO_CAUSAL_SPOT_FOR_NATIVE_ADVANCE')
        ready_minutes=[dict(r,open=last_spot) if ex.dt(r['timestamp'])==boundary else r for r in minutes]
        audit=engine.advance(b,ready_minutes,'RESEARCH_EXECUTION_BLOCKED' if blocked else None)
        evs=audit['events']; exits=[e for e in evs if e['event']=='EXIT'];entries=[e for e in evs if e['event']=='ENTRY']
        if exits:
            assert len(exits)==1 and position is not None and exits[0]['trade_id']==position['trade_id'] and exit_request is None
            exit_request=(at,'; '.join(exits[0]['reasons']));log(at,'NATIVE_EXIT_REQUEST',trade_id=position['trade_id'],reason=exit_request[1])
        if entries:
            assert len(entries)==1 and engine.active is not None
            t=copy.deepcopy(engine.active)
            if profile and (scope=='ALL' or t['route_name']=='Old Hilega in-zone'):
                assert hy.permitted(profiles[profile].get(boundary,'WAIT'),t['side']),('FINAL_GATE_BYPASS',boundary)
            if position is not None or exit_request is not None or catchup or blocked or (last_close is not None and at<=last_close):
                log(at,'ENTRY_SUPPRESSED',trade_id=t['trade_id'],reason='EXIT_PENDING_OR_CATCHUP_OR_SAME_EVENT');reset()
            else:request=(at,t);log(at,'ENTRY_REQUEST',trade_id=t['trade_id'],boundary=boundary.isoformat(),side=t['side'])
        if exit_request is not None:assert engine.active is None
        if position is not None and exit_request is None:assert engine.active is not None
    if request is not None:log(events[-1][0],'ENTRY_UNFILLED_EOD',trade_id=request[1]['trade_id']);reset()
    unresolved=int(position is not None)+oi_unresolved
    if position is not None:log(events[-1][0],'UNRESOLVED_EXIT',trade_id=position['trade_id'])
    trades.sort(key=lambda t:ex.dt(t["entry_time"]))
    assert len(engine.audits)==125
    assert all(ex.dt(t['entry_time'])<ex.dt(t['exit_time']) for t in trades)
    assert all(ex.dt(a['exit_time'])<ex.dt(b['entry_time']) for a,b in zip(trades,trades[1:]))
    return trades,decisions,unresolved

def main():
    from market_lab.hilega_rsi_two_route_v1 import VERSION
    from market_lab.hilega_rsi_two_route_v1.engine import Engine
    from market_lab.hilega_rsi_two_route_v1.data import load,digest,bars
    from market_lab.hilega_rsi_two_route_v1.calendar import required_sessions,validate_rows
    assert VERSION=='rsi-two-route-1.4.0-3m-body60-zone-followup-old-directional'
    for p,h in json.loads((common.OLD/'source_hashes.json').read_text()).items():assert ex.sha(Path(p))==h,('SOURCE_CHANGED',p)
    hashes=json.loads((ex.COMMON/'input_hashes.json').read_text());audit={r['date']:r for r in opt.read(ex.COMMON/'candle_audit.csv')}
    days=[date.fromisoformat(d) for d in opt.DATES];cache={}
    for d in sorted({w for day in days for w in [day,*required_sessions(day)]}):
        if d in days:
            p=ex.BATCH/str(d)/'nifty_1m_verified.csv';assert ex.sha(p)==audit[str(d)]['file_sha256']
            rows=validate_rows([dict(timestamp=r['timestamp'],**{k:float(r[k]) for k in common.OHLC},volume=float(r.get('volume') or 0)) for r in opt.read(p)],d)
        else:rows=load(Path.cwd(),d,source=None)
        assert digest(rows)==hashes[str(d)]['common'];cache[d]=rows
    prior=ROOT/'oi-entry-rsi-exit-v1-20261213T103801644481'
    ref=opt.read(prior/'oi_rsi_exit_trades.csv'); refdaily=opt.read(prior/'oi_rsi_exit_daily.csv')
    out=ROOT/('oi-rsi-independent-v1-'+datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%f'));out.mkdir();print('OUTPUT',out,flush=True)
    daily=[];trades=[];decisions=[];ranked=[];parity=0
    for day in days:
        d=str(day);folder=out/d;folder.mkdir();ns=opt.load_engine(d,folder);av=ex.availability(opt.read(ex.BATCH/d/'nifty_1m_verified.csv'),d)
        original=[dict(b) for b in ns['bars']];profiles={}
        for profile in ('T01','T05'):
            aa=cov.recalc(ns,original,'ATM10',{},cov.PROFILES[profile]);profiles[profile]={ex.dt(r['time']):r['confirmation'] for r in aa};assert set(profiles[profile])==set(av);assert all(r['panel_resolved'] for r in aa if r['full_momentum'] is not None)
        seed=[b for w in required_sessions(day) for b in bars(cache[w],w)];target=cache[day];bb=bars(target,day)
        source=(folder/'frozen_engine_prefix.py').read_text();patched,_=struct.threshold_function(ns,source);original_get=ns['get_levels']
        for label,combo,mode,coverage,profile,lid,_ in ex.PACKAGES[:2]:
            ns['get_levels']=original_get;ns['bars'][:]=[dict(b) for b in original]
            aa=cov.recalc(ns,original,coverage,{},cov.PROFILES[profile]);assert all(r['panel_resolved'] for r in aa if r['full_momentum'] is not None)
            opening=[dict(s,setup='OI-05E') for s in opt.make_candidates(ns)['OI-05B']]
            ns['get_levels']=patched;ns['_structure_min_diff']=struct.STRENGTH[lid]
            orig,b50,b100,_=cov.candidates(ns);ss=[s for s in orig if comb.family(s) in ('02','03')];ss.extend(b100['OI-04D']);ss.extend(opening)
            ready={};last=None
            for b in ns['bars']:
                last=max(b['available'],av[b['at']],last or b['available']);ready[b['at']]=last;b['available']=last;b['indicator_available']=max(b['indicator_available'],last)
            newest={v:k for k,v in sorted(ready.items())};causal=[]
            for s in ss:
                t=ex.dt(s['signal_time']);r=max(ready[t],ex.dt(s['available_at']))
                if newest[ready[t]]==t:causal.append(dict(s,available_at=r.isoformat()))
            expected=[r for r in ref if r['date']==d and r['candidate']==label and r['policy']=='P00']
            baseline,_,_=comb.replay(ns,causal,mode)
            assert opt.canonical(baseline)==opt.canonical([{k:v for k,v in r.items() if k not in ('date','candidate','policy')} for r in expected]),('OI_P00_PARITY',d,label)
            for case,(which,sid,policy) in CASES.items():
                if which!=label:continue
                e,x=st.CASES[sid or 'S01'];p,scope=hy.CASES[e];cls=st.engine_class(Engine,p,scope,profiles);eng=cls(d,copy.deepcopy(seed));a,b=screen.EXITS[x]
                ts,ds,u=replay(eng,bb,target,av,ns,a,b,p,scope,profiles,causal,mode,policy,sid is not None)
                if sid is None:
                    assert opt.canonical([{k:v for k,v in t.items() if k!='owner'} for t in ts])==opt.canonical(baseline),('SHARED_CONTROL_PARITY',d,case);parity+=1;print('CONTROL_PARITY_PASS',d,case,flush=True)
                tags=dict(date=d,test_id=case,oi_candidate=label,rsi_case=sid or 'DISABLED',priority=policy)
                row=dict(**tags,unresolved=u,oi_trades=sum(t['owner']=='OI' for t in ts),rsi_trades=sum(t['owner']=='RSI' for t in ts),oi_net_pnl=round(sum(float(t['gross_pnl'])-100 for t in ts if t['owner']=='OI'),2),rsi_net_pnl=round(sum(float(t['gross_pnl'])-100 for t in ts if t['owner']=='RSI'),2),**ex.metrics(ts));daily.append(row);trades.extend(dict(**tags,**t) for t in ts);decisions.extend(dict(**tags,**r) for r in ds);print('DAILY',json.dumps(row),flush=True)
                (folder/f'{case}_audit.json').write_text(json.dumps(eng.audits,default=str,allow_nan=False))
        del ns
    for case,(label,sid,policy) in CASES.items():
        dd=[r for r in daily if r['test_id']==case];tt=sorted([t for t in trades if t['test_id']==case],key=lambda t:ex.dt(t['exit_time']));assert len(dd)==5
        r=dict(test_id=case,oi_candidate=label,rsi_case=sid or 'DISABLED',priority=policy,sessions=5,unresolved=sum(r['unresolved'] for r in dd),oi_trades=sum(r['oi_trades'] for r in dd),rsi_trades=sum(r['rsi_trades'] for r in dd),oi_net_pnl=round(sum(r['oi_net_pnl'] for r in dd),2),rsi_net_pnl=round(sum(r['rsi_net_pnl'] for r in dd),2),profitable_days=sum(float(r['modelled_net_pnl'])>0 for r in dd),losing_days=sum(float(r['modelled_net_pnl'])<0 for r in dd),**ex.metrics(tt));ranked.append(r)
    ranked.sort(key=lambda r:(r['unresolved']==0,float(r['modelled_net_pnl'])),reverse=True)
    for name,rows in [('daily',daily),('trades',trades),('decisions',decisions),('ranked',ranked)]:opt.write(out/f'independent_{name}.csv',rows)
    (out/'research_rules.json').write_text(json.dumps(dict(cases=CASES,cost=100,quantity=65,priority='earliest readiness; J03 RSI wins exact ties, J04/J06-J09 OI wins exact ties, J05 rejects conflicting exact ties otherwise OI priority; J10 RSI only T05 WAIT at boundary',limitations='OI single-signal simulator computes exit path offline; controller locks until exit and never chooses using future P&L. RSI is blocked and pending cleared during OI ownership. OI entry rejects use frozen immediate rejection convention; not identical to RSI fill timing. No preemption. In-sample, no live orders.'),indent=2))
    for r in ranked:print('AGGREGATE',json.dumps(r),flush=True)
    assert len(daily)==50 and len(ranked)==10 and parity==10
    print('INDEPENDENT_STAGE 50 /50; 10 /10; CONTROL_PARITY 10 /10; unresolved',sum(r['unresolved'] for r in daily),'research only',flush=True)
if __name__=='__main__':main()
