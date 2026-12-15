#!/usr/bin/env python3
"""Phase 15F.1B: research-only quote-coupled native engine. No source edits or broker calls."""
import copy, json, math
from collections import Counter
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
import run_oi_rsi_hybrid_comparison as hy
import run_oi_rsi_hybrid_exit_optimization as screen
ex, opt, cov, common = hy.ex, hy.opt, hy.cov, hy.common
ROOT=ex.ROOT
CASES={'S01':('H01','X00'),'S02':('H01','X01'),'S03':('H01','X02'),'S04':('H01','X03'),'S05':('H04','X00'),'S06':('H04','X01'),'S07':('H04','X02'),'S08':('H04','X03'),'S09':('H04','X04'),'S10':('H10A','X03')}

def engine_class(base, profile, scope, profiles):
    class Gated(base):
        boundary=None
        def evaluate_entry(self,frame,side):
            ev=super().evaluate_entry(frame,side)
            if profile is None or self.boundary is None:return ev
            if scope=='OLD' and ev.get('selected_route')!='Old Hilega in-zone':
                # Match Phase15E's old-only masking even if an offer is not selected.
                if hy.permitted(profiles[profile].get(self.boundary,'WAIT'),side):return ev
                ev=copy.deepcopy(ev); name='Old Hilega in-zone'
                if name in ev['eligible_routes']:
                    ev['eligible_routes'][name]=False;ev['route_checks'][name]['research_oi_gate']=False;ev['route_blockers'][name].append('RESEARCH_OI_GATE')
                return ev
            return hy.gate_eval(ev,hy.permitted(profiles[profile].get(self.boundary,'WAIT'),side)) if scope!='OLD' else self.old_gate(ev,side)
        def old_gate(self,ev,side):
            if hy.permitted(profiles[profile].get(self.boundary,'WAIT'),side):return ev
            ev=copy.deepcopy(ev);name='Old Hilega in-zone'
            if name in ev['eligible_routes']:
                ev['eligible_routes'][name]=False;ev['route_checks'][name]['research_oi_gate']=False;ev['route_blockers'][name].append('RESEARCH_OI_GATE')
            if ev.get('selected_route')==name:ev['selected_route']=None;ev['blockers'].append('RESEARCH_OI_GATE')
            return ev
    return Gated

def replay(engine, bars, minutes, av, ns, activation, distance, profile, scope, profiles):
    market=ns['market'];times=ns['times'];quote=ns['valid_quote']
    assert len(market)==len(times) and times==sorted(times) and len(set(times))==len(times)
    events=[]
    for i,b in enumerate(bars):
        boundary=ex.dt(b['start'])+timedelta(minutes=3)
        events.append((av[boundary],1,i))
    events.extend((t,0,i) for i,t in enumerate(times));events.sort()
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
        trades.append(row);log(at,'MARKED' if marked else 'EXIT_FILLED',trade_id=p['trade_id'],reason=reason)
        # Native trade list is used for sequential identifiers; record external closure only if not already closed by native advance.
        if engine.active is not None:
            t=copy.deepcopy(engine.active);t.update(exit_signal_time=at.isoformat(),exit_time=at.isoformat(),exit_price=m['spot'],points=movement,exit_reasons=[reason],peak_positive_points=p['mfe'],giveback_points=p['mfe']-movement);engine.trades.append(t)
        reset();position=None;exit_request=None;last_close=at
    for at,kind,i in events:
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
        blocked=exit_request is not None or last_spot is None or at>=times[-1]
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
    unresolved=int(position is not None)
    if unresolved:log(events[-1][0],'UNRESOLVED_EXIT',trade_id=position['trade_id'])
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
    out=ROOT/('rsi-stateful-exit-v1-'+datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%f'));out.mkdir();print('OUTPUT',out,flush=True)
    daily=[];trades=[];decisions=[];ranked=[];parity=0
    for day in days:
        d=str(day);folder=out/d;folder.mkdir();ns=opt.load_engine(d,folder);av=ex.availability(opt.read(ex.BATCH/d/'nifty_1m_verified.csv'),d)
        original=[dict(b) for b in ns['bars']];profiles={}
        for profile in ('T01','T05'):
            aa=cov.recalc(ns,original,'ATM10',{},cov.PROFILES[profile]);profiles[profile]={ex.dt(r['time']):r['confirmation'] for r in aa};assert set(profiles[profile])==set(av);assert all(r['panel_resolved'] for r in aa if r['full_momentum'] is not None)
        seed=[b for w in required_sessions(day) for b in bars(cache[w],w)];target=cache[day];bb=bars(target,day)
        for entry in sorted({e for e,x in CASES.values()}):
            profile,scope=hy.CASES[entry];cls=engine_class(Engine,profile,scope,profiles);eng=cls(d,copy.deepcopy(seed))
            for b in bb:eng.boundary=ex.dt(b['start'])+timedelta(minutes=3);eng.advance(b,target)
            prior=json.loads((screen.PRIOR/d/f'{entry}_native.json').read_text())['trades'];now=[dict(t,exit_reason='; '.join(t['exit_reasons'])) for t in eng.trades]
            assert now==prior,('NATIVE_GATE_PARITY_FAIL',d,entry);parity+=1;print('NATIVE_GATE_PARITY_PASS',d,entry,flush=True)
        for case,(entry,x) in CASES.items():
            profile,scope=hy.CASES[entry];cls=engine_class(Engine,profile,scope,profiles);eng=cls(d,copy.deepcopy(seed));a,b=screen.EXITS[x]
            ts,ds,u=replay(eng,bb,target,av,ns,a,b,profile,scope,profiles)
            tags=dict(date=d,test_id=case,entry_id=entry,exit_id=x);m=dict(**tags,unresolved=u,trailing_exits=sum(t['exit_reason']=='RESEARCH_NIFTY_TRAILING' for t in ts),**ex.metrics(ts));daily.append(m);trades.extend(dict(**tags,**t) for t in ts);decisions.extend(dict(**tags,**r) for r in ds);print('DAILY',json.dumps(m),flush=True)
            (folder/f'{case}_audit.json').write_text(json.dumps(eng.audits,default=str,allow_nan=False))
        del ns
    for case,(entry,x) in CASES.items():
        dd=[r for r in daily if r['test_id']==case];tt=sorted([t for t in trades if t['test_id']==case],key=lambda t:ex.dt(t['exit_time']));assert len(dd)==5
        r=dict(test_id=case,entry_id=entry,exit_id=x,sessions=5,unresolved=sum(r['unresolved'] for r in dd),trailing_exits=sum(r['trailing_exits'] for r in dd),profitable_days=sum(float(r['modelled_net_pnl'])>0 for r in dd),losing_days=sum(float(r['modelled_net_pnl'])<0 for r in dd),**ex.metrics(tt));ranked.append(r)
    ranked.sort(key=lambda r:(r['unresolved']==0,float(r['modelled_net_pnl'])),reverse=True)
    for name,rows in [('daily',daily),('trades',trades),('decisions',decisions),('ranked',ranked)]:opt.write(out/f'stateful_{name}.csv',rows)
    (out/'research_rules.json').write_text(json.dumps(dict(cases=CASES,mode='quote-coupled fresh native evaluations at actual prefix candle availability',entry='next snapshot strictly after decision <=30s; suppress simultaneous reversal and catchup entries',exit='native route-owned request or observed spot trailing; pending until valid bid; last snapshot mark',reset='clear_pending after fill or entry rejection; no same-event reentry',native_diagnostics='native advance uses observed spot in place of future minute open; internal excursion is diagnostic only, never used for decisions or P&L',controls='native unmodified reference schedule parity checked separately; stateful X00 is a new control, not required to match prior fixed projection',cost=100,quantity=65),indent=2))
    for r in ranked:print('AGGREGATE',json.dumps(r),flush=True)
    print('STATEFUL_STAGE',len(daily),'/50;',len(ranked),'/10; NATIVE_GATE_PARITY',parity,'/15; unresolved',sum(r['unresolved'] for r in daily),'research only',flush=True)
    assert len(daily)==50 and len(ranked)==10 and parity==15
if __name__=='__main__':main()
