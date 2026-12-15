#!/usr/bin/env python3
"""Phase 15F.2: frozen OI candidates, causal shared-position exit comparison.
Research only; no broker calls, source changes, or service restarts.
"""
import ast, copy, json, math
from bisect import bisect_left, bisect_right
from datetime import datetime, timezone, timedelta
from pathlib import Path
from decimal import Decimal as D
import run_oi_structure_optimization as struct
import run_oi_rsi_option_execution_comparison as ex
import run_oi_rsi_common_source_comparison as common
opt=struct.opt; cov=struct.cov; comb=struct.comb; ROOT=opt.ROOT
POLICIES={
 'P00':(True,None), 'P01':(False,'MOMENTUM'), 'P02':(False,'ALL_THREE'),
 'P03':(False,'MIDPOINT'), 'P04':(False,'OLD_STRUCTURAL'), 'P05':(False,'NORMAL'),
 'P06':(True,'MOMENTUM'), 'P07':(True,'ALL_THREE'), 'P08':(True,'MIDPOINT'), 'P09':(True,'OLD_STRUCTURAL')}
STATEFUL=ROOT/'rsi-stateful-exit-v1-20261213T103204325979'

def condition(kind,checks,frame,old,side,mid):
    momentum=bool(checks['momentum_exit']); all_three=bool(checks['all_three_exit'])
    midpoint=momentum and (frame['close']<mid if side=='CE' else frame['close']>mid)
    r,e,w=(old.get(k) for k in ('rsi9','ema3_rsi','wma21_rsi'))
    ready=all(isinstance(v,(float,int)) and not isinstance(v,bool) and math.isfinite(v) for v in (r,e,w))
    structural=ready and ((r<w and e<w) if side=='CE' else (r>w and e>w and w>40))
    return {'MOMENTUM':momentum,'ALL_THREE':all_three,'MIDPOINT':midpoint,'OLD_STRUCTURAL':structural,'NORMAL':momentum or all_three or midpoint}[kind]

def selftest():
    f={'close':90}; c={'momentum_exit':True,'all_three_exit':False}; old={'rsi9':30,'ema3_rsi':35,'wma21_rsi':45}
    assert condition('MIDPOINT',c,f,old,'CE',100)
    assert not condition('MIDPOINT',c,f,old,'PE',100)
    assert condition('OLD_STRUCTURAL',c,f,old,'CE',100)
    assert not condition('OLD_STRUCTURAL',c,f,{'rsi9':50,'ema3_rsi':45,'wma21_rsi':39},'PE',100)
    assert condition('NORMAL',c,f,old,'CE',100)
    assert not condition('ALL_THREE',c,f,old,'CE',100)

def install(ns,source,frames,av,exit_checks):
    # Preserve the frozen simulator, including stop precedence and bid/ask model.
    funcs=[n for n in ast.parse(source).body if isinstance(n,ast.FunctionDef) and n.name=='simulate']
    assert len(funcs)==1
    code=ast.get_source_segment(source,funcs[0]);marker='            q = valid_quote(m, key)'
    assert code.count(marker)==1
    hook='''            if pending_exit_reason is None and _research_exit_kind is not None:
                pending_exit_reason = _research_rsi_exit(s, entry, m, side, _research_exit_kind)

'''
    code=code.replace(marker,hook+marker,1)
    ordered=sorted((av[t],t,frame,old) for t,(frame,old) in frames.items())
    clock=[v[0] for v in ordered]
    def extra(s,entry,m,side,kind):
        signal=ex.dt(s['signal_time']); sf=frames[signal][0]; mid=(sf['high']+sf['low'])/2
        # Strictly earlier completed evidence, never the entry candle or pre-entry evidence.
        lo=bisect_right(clock,entry['time']); hi=bisect_left(clock,m['time'])
        for ready,boundary,frame,old in ordered[lo:hi]:
            if boundary<=signal or boundary<=entry['time']:continue
            if condition(kind,exit_checks(frame,side,'ALL_THREE'),frame,old,side,mid):
                return 'RESEARCH_RSI_'+kind
        return None
    ns['_research_rsi_exit']=extra;ns['_research_exit_kind']=None
    exec(compile(code,'<research-only OI simulator>','exec'),ns)
    return ns['simulate']

def main():
    selftest()
    from market_lab.hilega_rsi_two_route_v1 import VERSION
    from market_lab.hilega_rsi_two_route_v1.reference import exit_checks
    assert VERSION=='rsi-two-route-1.4.0-3m-body60-zone-followup-old-directional'
    for p,h in json.loads((common.OLD/'source_hashes.json').read_text()).items():assert ex.sha(Path(p))==h,('SOURCE_CHANGED',p)
    audit={r['date']:r for r in opt.read(ex.COMMON/'candle_audit.csv')}
    old=opt.read(ex.STRUCT/'structure_trades.csv'); olddaily=opt.read(ex.STRUCT/'structure_daily.csv')
    out=ROOT/('oi-entry-rsi-exit-v1-'+datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%f'));out.mkdir();print('OUTPUT',out,flush=True)
    daily=[];trades=[];decisions=[];parity=[];hashes={};ranked=[]
    for day in opt.DATES:
        folder=out/day;folder.mkdir();ns=opt.load_engine(day,folder);original=[dict(b) for b in ns['bars']]
        frozen=ns['simulate'];source=(folder/'frozen_engine_prefix.py').read_text()
        patched,_=struct.threshold_function(ns,source);original_get=ns['get_levels']
        p=ex.BATCH/day/'nifty_1m_verified.csv';assert ex.sha(p)==audit[day]['file_sha256'];hashes[str(p)]=ex.sha(p)
        av=ex.availability(opt.read(p),day)
        p=STATEFUL/day/'S01_audit.json';hashes[str(p)]=ex.sha(p);aa=json.loads(p.read_text());assert len(aa)==125
        frames={ex.dt(a['decision_time']):(a['frame'],a['old_hilega_audit']['old_frame']) for a in aa}
        assert set(frames)==set(av)
        for b in original:
            f=frames[b['at']][0]
            for k in ('open','high','low','close'):assert abs(float(f[k])-float(b['candle_'+k]))<1e-8,('COMMON_CANDLE_MISMATCH',day,b['at'],k)
        research=install(ns,source,frames,av,exit_checks)
        for label,combo,mode,coverage,profile,lid,_ in ex.PACKAGES:
            ns['simulate']=frozen;ns['get_levels']=original_get
            ns['bars'][:]=[dict(b) for b in original]
            a=cov.recalc(ns,original,coverage,{},cov.PROFILES[profile]);assert all(r['panel_resolved'] for r in a if r['full_momentum'] is not None)
            opening=[dict(s,setup='OI-05E') for s in opt.make_candidates(ns)['OI-05B']]
            ns['get_levels']=patched;ns['_structure_min_diff']=struct.STRENGTH[lid]
            orig,b50,b100,_=cov.candidates(ns)
            add=comb.COMBOS[combo];ss=[s for s in orig if comb.family(s) in (('01','02','03') if '01' in add else ('02','03'))]
            if '04' in add:ss.extend(b50['OI-04C'] if mode=='M01' else b100['OI-04D'])
            if '05' in add:ss.extend(opening)
            tags=dict(date=day,coverage=coverage,profile=profile,combination=combo,mode=mode,structure='S01',strength=lid)
            match=lambda r:all(r[k]==v for k,v in tags.items())
            ts,rs,ds=comb.replay(ns,ss,mode); ref=[r for r in olddaily if match(r)];assert len(ref)==1
            assert len(ss)==int(ref[0]['signals']) and dict(rs)==json.loads(ref[0]['rejected']),('FROZEN_SUMMARY_PARITY',day,label)
            assert opt.canonical([dict(**tags,**t) for t in ts])==opt.canonical([t for t in old if match(t)]),('FROZEN_TRADE_PARITY',day,label)
            parity.append(dict(date=day,candidate=label,**ex.metrics(ts)));print('FROZEN_PARITY_PASS',day,label,flush=True)
            # Common execution control: cumulative candle readiness; delayed catch-up entries suppressed.
            ready={};last=None
            for b in ns['bars']:
                last=max(b['available'],av[b['at']],last or b['available']);ready[b['at']]=last;b['available']=last;b['indicator_available']=max(b['indicator_available'],last)
            newest={v:k for k,v in sorted(ready.items())}
            causal=[];skipped=[]
            for s in ss:
                t=ex.dt(s['signal_time']);r=max(ready[t],ex.dt(s['available_at']));z=dict(s,available_at=r.isoformat())
                if newest[ready[t]]!=t:skipped.append(z)
                else:causal.append(z)
            for pid,(retain,kind) in POLICIES.items():
                ns['_research_exit_kind']=kind
                def sim(signals,rr):return research(signals,rr if retain else 'RESEARCH_RSI_ONLY')
                ns['simulate']=sim
                ts,rs,ds=comb.replay(ns,causal,mode)
                for x in ds:
                    x['selected_exit']=x['selected_exit'] if retain else 'RESEARCH_RSI_ONLY'
                u=rs['NO_VALID_EXIT_QUOTE']+rs['MISSING_SESSION_CLOSE_QUOTE']
                key=dict(date=day,candidate=label,policy=pid)
                m=dict(**key,signals=len(ss),catchup_suppressed=len(skipped),unresolved=u,research_exits=sum(t['exit_reason'].startswith('RESEARCH_RSI_') for t in ts),**ex.metrics(ts));daily.append(m)
                trades.extend(dict(**key,**t) for t in ts);decisions.extend(dict(**key,**d) for d in ds);decisions.extend(dict(**key,**s,decision='CATCHUP_SUPPRESSED') for s in skipped)
                print('DAILY',json.dumps(m),flush=True)
            ns['simulate']=frozen
        del ns
    for label,*_ in ex.PACKAGES:
        for pid in POLICIES:
            dd=[r for r in daily if r['candidate']==label and r['policy']==pid];tt=sorted([t for t in trades if t['candidate']==label and t['policy']==pid],key=lambda t:ex.dt(t['exit_time']));assert len(dd)==5
            r=dict(candidate=label,policy=pid,sessions=5,unresolved=sum(d['unresolved'] for d in dd),research_exits=sum(d['research_exits'] for d in dd),catchup_suppressed=sum(d['catchup_suppressed'] for d in dd),profitable_days=sum(D(d['modelled_net_pnl'])>0 for d in dd),losing_days=sum(D(d['modelled_net_pnl'])<0 for d in dd),inactive_days=sum(d['trades']==0 for d in dd),**ex.metrics(tt));ranked.append(r)
    controls={r['candidate']:D(r['modelled_net_pnl']) for r in ranked if r['policy']=='P00'}
    for r in ranked:r['delta_vs_P00']=str(D(r['modelled_net_pnl'])-controls[r['candidate']])
    ranked.sort(key=lambda r:(r['unresolved']==0,D(r['modelled_net_pnl'])),reverse=True)
    for name,rows in [('daily',daily),('trades',trades),('decisions',decisions),('ranked',ranked),('frozen_parity',parity)]:opt.write(out/f'oi_rsi_exit_{name}.csv',rows)
    (out/'input_hashes.json').write_text(json.dumps(hashes,indent=2));(out/'research_rules.json').write_text(json.dumps(dict(policies=POLICIES,quantity=65,cost=100,stop='original structural stop in every variant',native_frames='S01 audit from exact 20-session warmup; common OHLC cross-check; audit hashes recorded',P05='normal momentum/all-three/midpoint only; no qualified opposite entry because OI trades have no native RSI route',P04='old structural only; no PE bullish exception',execution='frozen OI simulator plus prefix readiness and catchup suppression; next snapshot entry; RSI evidence strictly before exit snapshot; independent OI candidates reselected after each exit',limitations='not identical to native RSI stateful engine; same-snapshot observed stop/trailing execution; E11 retains original one-session RSI warmup; new RSI checks use 20 sessions; in-sample; no actual fills'),indent=2))
    for r in ranked:print('AGGREGATE',json.dumps(r),flush=True)
    assert len(daily)==250 and len(ranked)==50 and len(parity)==25
    print('OI_RSI_EXIT_STAGE 250 /250; 50 /50; FROZEN_PARITY 25 /25; unresolved',sum(r['unresolved'] for r in daily),'research only',flush=True)
if __name__=='__main__':main()
