#!/usr/bin/env python3
"""Phase 15E first pass: stateful native RSI evaluation gate, fixed-schedule quote projection.
Not a fully execution-coupled engine. Fail closed if final confirmation bypasses gate.
"""
import csv,json,hashlib,inspect,copy
from datetime import date,datetime,timedelta,timezone
from collections import Counter
from pathlib import Path
import run_oi_rsi_option_execution_comparison as ex
import run_oi_coverage_optimization as cov
import run_oi_rsi_common_source_comparison as common
opt=ex.opt
ROOT=ex.ROOT
OLD=common.OLD
PRIOR=ROOT/'rsi-option-execution-v1-20261213T101048430068'
CASES={'H01':(None,None),'H03':('T01','ALL'),'H04':('T05','ALL'),'H10A':('T01','OLD'),'H10B':('T05','OLD')}

def permitted(label,side):
    return str(label).startswith('BULLISH_' if side=='CE' else 'BEARISH_')

def gate_eval(ev,allow):
    if allow:return ev
    ev=copy.deepcopy(ev)
    ev['selected_route']=None
    for name in ev['eligible_routes']:
        ev['eligible_routes'][name]=False
        ev['route_checks'][name]['research_oi_gate']=False
        ev['route_blockers'][name].append('RESEARCH_OI_GATE')
    ev['blockers'].append('RESEARCH_OI_GATE')
    return ev

def main():
    from market_lab.hilega_rsi_two_route_v1 import VERSION
    from market_lab.hilega_rsi_two_route_v1.engine import Engine
    from market_lab.hilega_rsi_two_route_v1.data import load,digest,bars
    from market_lab.hilega_rsi_two_route_v1.calendar import required_sessions,validate_rows
    assert VERSION=='rsi-two-route-1.4.0-3m-body60-zone-followup-old-directional'
    for p,h in json.loads((OLD/'source_hashes.json').read_text()).items():
        assert ex.sha(Path(p))==h,('SOURCE_CHANGED',p)
    hashes=json.loads((ex.COMMON/'input_hashes.json').read_text())
    audit={r['date']:r for r in opt.read(ex.COMMON/'candle_audit.csv')}
    days=[date.fromisoformat(d) for d in opt.DATES]; cache={}
    for d in sorted({d for day in days for d in [day,*required_sessions(day)]}):
        if d in days:
            p=ex.BATCH/str(d)/'nifty_1m_verified.csv';assert ex.sha(p)==audit[str(d)]['file_sha256']
            rows=validate_rows([dict(timestamp=r['timestamp'],**{k:float(r[k]) for k in common.OHLC},volume=float(r.get('volume') or 0)) for r in opt.read(p)],d)
        else:rows=load(Path.cwd(),d,source=None)
        assert digest(rows)==hashes[str(d)]['common'],('INPUT_CHANGED',d)
        cache[d]=rows
    out=ROOT/('rsi-hybrid-entry-v1-'+datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%f'));out.mkdir()
    print('OUTPUT',out,flush=True)
    # Capture the exact implementation for further final-entry hook review if required.
    with (out/'engine_hook_source.txt').open('w') as f:
        for cls in Engine.__mro__:
            if cls is object:continue
            f.write('\n'+str(cls)+'\n')
            for name,method in vars(cls).items():
                if callable(method) and any(s in name.lower() for s in ('entry','advance','confirm','pending','exit','open','close')):
                    try:f.write(inspect.getsource(method)+'\n')
                    except (OSError,TypeError):pass
    daily=[];trades=[];decisions=[];blocked=[];gates=[];refs=opt.read(PRIOR/'execution_daily.csv')
    for day in days:
        d=str(day);folder=out/d;folder.mkdir();ns=opt.load_engine(d,folder)
        av=ex.availability(opt.read(ex.BATCH/d/'nifty_1m_verified.csv'),d)
        original=[dict(b) for b in ns['bars']];profiles={}
        for profile in ('T01','T05'):
            a=cov.recalc(ns,original,'ATM10',{},cov.PROFILES[profile]);profiles[profile]={ex.dt(r['time']):r['confirmation'] for r in a}
            assert len(profiles[profile])==125 and set(profiles[profile])==set(av)
            assert all(r['panel_resolved'] for r in a if r['full_momentum'] is not None)
        seed=[b for w in required_sessions(day) for b in bars(cache[w],w)]
        target=cache[day]; reference=json.loads((ex.COMMON/f'{d}_R01_common_replay.json').read_text())['trades']
        for key,(profile,scope) in CASES.items():
            current=[None]; calls=[]
            class Gated(Engine):
                def evaluate_entry(self,frame,side):
                    ev=super().evaluate_entry(frame,side)
                    if profile is None or current[0] is None:return ev
                    route=ev.get('selected_route');label=profiles[profile].get(current[0],'WAIT')
                    if scope=='OLD':
                        # Gate only old-route eligibility, leaving normal offers intact.
                        if permitted(label,side):return ev
                        ev=copy.deepcopy(ev); name='Old Hilega in-zone'
                        if name in ev['eligible_routes']:
                            ev['eligible_routes'][name]=False;ev['route_checks'][name]['research_oi_gate']=False;ev['route_blockers'][name].append('RESEARCH_OI_GATE')
                        if route==name:ev['selected_route']=None;ev['blockers'].append('RESEARCH_OI_GATE')
                    else:ev=gate_eval(ev,permitted(label,side))
                    calls.append(dict(date=d,test_id=key,boundary=current[0].isoformat(),side=side,confirmation=label,original_route=route,selected_route=ev.get('selected_route')))
                    return ev
            engine=Gated(d,copy.deepcopy(seed))
            for b in bars(target,day):
                current[0]=ex.dt(b['start'])+timedelta(minutes=3)
                assert current[0] in av
                engine.advance(b,target)
            assert not engine.active,('SESSION_EXIT_MISSING',d,key)
            native=[dict(t,exit_reason='; '.join(t['exit_reasons'])) for t in engine.trades]
            gates.extend(calls)
            (folder/f'{key}_native.json').write_text(json.dumps(dict(trades=native,audits=engine.audits),default=str,allow_nan=False))
            if key=='H01':
                fields=('side','route_name','entry_signal_time','entry_time','exit_signal_time','exit_time','entry_price','exit_price','points','exit_reason')
                assert [[t[f] for f in fields] for t in native]==[[t[f] for f in fields] for t in reference],('NATIVE_CONTROL_PARITY_FAIL',d)
            else:
                violations=[t for t in native if (scope=='ALL' or t['route_name']=='Old Hilega in-zone') and not permitted(profiles[profile].get(ex.dt(t['entry_signal_time']),'WAIT'),t['side'])]
                if violations:
                    blocked.append(dict(date=d,test_id=key,reason='FINAL_CONFIRMATION_GATE_BYPASS',violations=len(violations)))
                    print('BLOCKED',blocked[-1],flush=True);continue
            ts,ds=ex.project(ns,native,av);m=ex.metrics(ts)
            if key=='H01':
                ref=next(r for r in refs if r['date']==d and r['test_id']=='R01')
                for f in ('trades','net_wins','modelled_net_pnl','modelled_net_drawdown'):
                    assert abs(float(m[f])-float(ref[f]))<.001,('QUOTE_CONTROL_PARITY_FAIL',d,f)
                print('CONTROL_PARITY_PASS',d,flush=True)
            tags=dict(date=d,test_id=key);row=dict(**tags,scheduled=len(ds),unresolved=sum(x['status']=='UNRESOLVED_EXIT' for x in ds),**m);daily.append(row);trades.extend(dict(**tags,**t) for t in ts);decisions.extend(dict(**tags,**x) for x in ds);print('DAILY',json.dumps(row),flush=True)
        del ns
    ranked=[]
    for key in CASES:
        dd=[r for r in daily if r['test_id']==key];tt=sorted([t for t in trades if t['test_id']==key],key=lambda t:ex.dt(t['exit_time']))
        if len(dd)!=5 or any(r['unresolved'] for r in dd):continue
        r=dict(test_id=key,sessions=5,scheduled=sum(r['scheduled'] for r in dd),**ex.metrics(tt));ranked.append(r);print('AGGREGATE',json.dumps(r),flush=True)
    for name,rows in [('daily',daily),('trades',trades),('decisions',decisions),('gate_audit',gates),('blocked',blocked),('ranked',ranked)]:opt.write(out/f'hybrid_{name}.csv',rows)
    (out/'research_rules.json').write_text(json.dumps(dict(cases=CASES,gate='native evaluate_entry override at current reference boundary; final confirmed entries independently validated; failed variants excluded',availability='quote projection uses prefix maximum acquisition; native state still reference-clock driven',exit='unchanged native route-owned logic; E08 and OI-owned entries deferred',cost=100,quantity=65,limitations='native position state responds to entry gate but not simulated quote rejection; not execution-coupled replay; old-route gate can change reversal eligibility'),indent=2))
    print('HYBRID_ENTRY_STAGE',len(daily),'/25 day tests;',len(ranked),'/5 aggregates;',len(blocked),'blocked; output',out,flush=True)
if __name__=='__main__':main()
