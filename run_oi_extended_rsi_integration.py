#!/usr/bin/env python3
"""Phase 16D.3: frozen native RSI and shared OI controller; research only."""
import copy, inspect, json
from datetime import date, datetime, timedelta
from decimal import Decimal as D
from pathlib import Path
import run_oi_extended_primary as p
import run_oi_extended_primary_hybrid as h
import run_oi_rsi_stateful_exit_replay as st
import run_oi_rsi_independent_integration as ind
from market_lab.hilega_rsi_two_route_v1 import VERSION
from market_lab.hilega_rsi_two_route_v1.engine import Engine
from market_lab.hilega_rsi_two_route_v1.data import bars as native_bars, load, digest
from market_lab.hilega_rsi_two_route_v1.calendar import required_sessions, validate_rows
opt,ex,cov,common,hy,screen=st.opt,st.ex,st.cov,st.common,st.hy,st.screen
ROOT=p.ROOT; DATA=p.DATA
CASES={'F13':'J10','F15':'J06','F16':'S09','F17':'S07','F18':'S01'}
REFS={'J':(ROOT/'oi-rsi-independent-v1-20261213T104329969871','independent'),'S':(ROOT/'rsi-stateful-exit-v1-20261213T103204325979','stateful')}
EXPECTED={'F13':'15014.25','F15':'12503.25','F16':'1252.50','F17':'457.75','F18':'-4636.50'}
FIELDS=h.FIELDS
# Only change the full-day audit assertion to permit 124 directly recorded groups.
# No recovered target candle enters the controller.
def partial_replay(module):
    src=inspect.getsource(module.replay); old='assert len(engine.audits)==125'
    assert src.count(old)==1
    ns=dict(vars(module));exec(compile(src.replace(old,'assert len(engine.audits)==len(bars) and len(bars) in (124,125)'),'<partial-session-research>','exec'),ns)
    return ns['replay']

def projection(rows,keys):
    nums={'strike','quantity','entry_ask','exit_bid','entry_spot','exit_spot','nifty_points','spot_mfe','spot_mae','gross_pnl','peak_pnl','worst_pnl','giveback','net_pnl','entry_delay_seconds','exit_delay_seconds','stop','signal_spot','oi_momentum','initial_risk_spot','target_spot','premium_points'}
    def value(r,k):
        v=r.get(k);return '' if v is None or v=='' else str(D(str(v)).normalize()) if k in nums else str(v)
    return sorted(tuple(value(r,k) for k in keys) for r in rows)

def main():
    assert VERSION=='rsi-two-route-1.4.0-3m-body60-zone-followup-old-directional'
    for path,v in json.loads((common.OLD/'source_hashes.json').read_text()).items():assert ex.sha(Path(path))==v,('SOURCE_CHANGED',path)
    manifest={r['date']:r for r in json.loads((DATA/'session_manifest.json').read_text())}; assert set(manifest)==set(p.ds.CONTROL+p.ds.VALIDATION)
    hashes=json.loads((ex.COMMON/'input_hashes.json').read_text());audit={r['date']:r for r in opt.read(ex.COMMON/'candle_audit.csv')}
    refs={}; expected={}; keys={}
    for fid,c in CASES.items():
        base,prefix=REFS[c[0]];refs[fid]=[r for r in p.read(base/f'{prefix}_daily.csv') if r['test_id']==c];expected[fid]=[r for r in p.read(base/f'{prefix}_trades.csv') if r['test_id']==c]
        assert len(refs[fid])==5 and sum(D(r['modelled_net_pnl']) for r in refs[fid])==D(EXPECTED[fid])
        keys[fid]=tuple(k for k in expected[fid][0] if k not in ('date','test_id','entry_id','exit_id','oi_candidate','rsi_case','priority'))
    out=ROOT/('extended-rsi-integration-v1-'+datetime.now().strftime('%Y%m%dT%H%M%S%f'));out.mkdir();print('OUTPUT',out,flush=True)
    daily=[];trades=[];decisions=[];parity=[];provenance=[]
    def persist():
        for n,r in [('daily',daily),('trades',trades),('decisions',decisions),('control_parity',parity)]:opt.write(out/(n+'.csv'),r)
        p.dump(out/'warmup_provenance.json',provenance)
    p.dump(out/'rules.json',dict(cases=CASES,cost=100,limitations='Original controller unchanged except partial-session audit count. Development original alignment and common source; validation reconstructed direct candles and snapshot availability. Prior overlapping sessions use direct candles plus cached final minute when required; other warmups native cache, acquisition timing unverified. No recovered target candle. Original WAIT boundary semantics and OI lock/rejection semantics retained. Session end marks not fills.'))
    sr=partial_replay(st);ir=partial_replay(ind)
    for day in p.ds.CONTROL+p.ds.VALIDATION:
        d=date.fromisoformat(day);control=day in p.ds.CONTROL;m=manifest[day];folder=DATA/day;dest=out/day;dest.mkdir()
        ns=opt.load_engine(day if control else p.ds.CONTROL[0],dest);source=(dest/'frozen_engine_prefix.py').read_text();ns['_original_levels']=ns['get_levels'];ns['_patched_levels'],_=p.st.threshold_function(ns,source)
        native=json.loads((folder/'native_warmup.json').read_text());assert p.ds.digest(native)==m['normalized_native_warmup_sha256'];assert [r['date'] for r in native]==[str(w) for w in required_sessions(d)] and len(native)==20
        seed=[];pv=[]
        for item in native:
            w=item['date'];wd=date.fromisoformat(w);rr=item['rows'];tag='NATIVE_CACHE_TIMING_UNVERIFIED'
            if control:
                if w in p.ds.CONTROL:
                    cp=ex.BATCH/w/'nifty_1m_verified.csv';assert ex.sha(cp)==audit[w]['file_sha256'];rr=h.normalized(p.read(cp));tag='ORIGINAL_COMMON'
                else:rr=load(Path.cwd(),wd,source=None)
                rr=validate_rows(rr,wd);assert digest(rr)==hashes[w]['common']
            elif w in manifest:
                direct=h.normalized(p.read(DATA/w/'direct_candles.csv'));tag='COMMON_PRIOR_DAY'
                if len(direct)==374:
                    assert len(rr)==375 and direct[-1]['timestamp'][:16]==w+'T15:28';direct.append(h.normalized([rr[-1]])[0]);tag='COMMON_PLUS_CACHE_FINAL_PRIOR_DAY'
                rr=direct
            rr=validate_rows(rr,wd);seed.extend(native_bars(rr,wd));pv.append(dict(date=w,source=tag,sha256=p.ds.digest(rr)))
        profiles={}
        if control:
            cp=ex.BATCH/day/'nifty_1m_verified.csv';assert ex.sha(cp)==audit[day]['file_sha256'];raw=p.read(cp);target=validate_rows(h.normalized(raw),d);assert digest(target)==hashes[day]['common'];bb=native_bars(target,d);av=ex.availability(raw,day);original=[dict(b) for b in ns['bars']]
            for profile in ('T01','T05'):
                aa=cov.recalc(ns,original,'ATM10',{},cov.PROFILES[profile]);profiles[profile]={ex.dt(r['time']):r['confirmation'] for r in aa};assert set(profiles[profile])==set(av);assert all(r['panel_resolved'] for r in aa if r['full_momentum'] is not None)
            ns['bars'][:]=[dict(b) for b in original];cov.recalc(ns,original,'ATM10',{},cov.PROFILES['T05']);opening=[dict(s,setup='OI-05E') for s in opt.make_candidates(ns)['OI-05B']];ns['get_levels']=ns['_patched_levels'];ns['_structure_min_diff']=p.st.STRENGTH['L01'];orig,b50,b100,_=cov.candidates(ns);ss=[s for s in orig if p.comb.family(s) in ('02','03')]+b100['OI-04D']+opening
            ready={};last=None
            for b in ns['bars']:
                last=max(b['available'],av[b['at']],last or b['available']);ready[b['at']]=last;b['available']=last;b['indicator_available']=max(b['indicator_available'],last)
            newest={v:k for k,v in sorted(ready.items())};signals=[dict(s,available_at=max(ready[p.dt(s['signal_time'])],p.dt(s['available_at'])).isoformat()) for s in ss if newest[ready[p.dt(s['signal_time'])]]==p.dt(s['signal_time'])];tag='RECORDED_WARMUP'
        else:
            raw=p.read(folder/'direct_candles.csv');target=h.normalized(raw);rows,ready,tag=p.warmup(folder,m);market,levels,snaps=p.load_market(folder,day);ns.update(DATE=day,PREV_DATE=m['previous_session'],EXPECTED_EXPIRY=m['expiry'],market=market,levels=levels,times=[x['time'] for x in market]);av={};last=p.dt(day+'T09:15:00+05:30')
            for i in range(0,len(raw)-2,3):
                g=raw[i:i+3];boundary=p.dt(g[-1]['timestamp'])+timedelta(minutes=1);last=max(last,boundary,*(p.dt(r['available_at']) for r in g));av[boundary]=last
            for profile in ('T01','T05'):
                b=p.bars_for(folder,day,snaps,'ATM10',profile);profiles[profile]={r['at']:r['oi_confirmation'] for r in b};assert set(profiles[profile])==set(av)
            bb=[dict(start=(r['at']-timedelta(minutes=3)).isoformat(),**{k:r['candle_'+k] for k in p.FIELDS}) for r in b];p.indicators(b,rows,ready);signals,_=h.signals(ns,b,'U06','M02','L01')
        provenance.append(dict(date=day,warmup=tag,prior_sessions=pv,target_minutes=len(target),target_bars=len(bb)))
        for fid,c in CASES.items():
            sid=ind.CASES[c][1] if c.startswith('J') else c;entry,x=st.CASES[sid];profile,scope=hy.CASES[entry];eng=st.engine_class(Engine,profile,scope,profiles)(day,copy.deepcopy(seed));a,b=screen.EXITS[x]
            if c.startswith('J'):ts,dd,u=ir(eng,bb,target,av,ns,a,b,profile,scope,profiles,signals,'M02',ind.CASES[c][2],True)
            else:ts,dd,u=sr(eng,bb,target,av,ns,a,b,profile,scope,profiles)
            metrics=ex.metrics(ts);tags=dict(date=day,cohort='development' if control else 'validation',test_id=fid,original_case=c,warmup=tag)
            if control:
                ref=next(r for r in refs[fid] if r['date']==day);tt=[r for r in expected[fid] if r['date']==day];tp=projection(ts,keys[fid])==projection(tt,keys[fid]);mm=[k for k in FIELDS if D(str(metrics[k]))!=D(ref[k])];passed=tp and not mm and u==int(ref['unresolved']);parity.append(dict(date=day,test_id=fid,passed=passed,trade_parity=tp,mismatch=';'.join(mm)));print('CONTROL_PARITY',day,fid,passed,flush=True)
            row=dict(**tags,unresolved=u,**metrics);daily.append(row);trades.extend(dict(**tags,**t) for t in ts);decisions.extend(dict(**tags,**r) for r in dd);p.dump(dest/f'{fid}_audit.json',eng.audits);print('DAILY',json.dumps(row),flush=True);persist()
        if day==p.ds.CONTROL[-1]:
            assert len(parity)==25 and all(r['passed'] for r in parity),'CONTROL_GATE_FAIL';print('CONTROL_GATE_PASS 25/25',flush=True)
    ranked=[]
    for cohort in ('development','validation'):
        for fid in CASES:
            for stratum in ('ALL','RECORDED_ONLY','RETROSPECTIVE_REGULAR','SPECIAL'):
                def eligible(r):return r['cohort']==cohort and r['test_id']==fid and (stratum=='ALL' or stratum=='RECORDED_ONLY' and r['warmup'].startswith('RECORDED') or stratum=='RETROSPECTIVE_REGULAR' and r['warmup']=='RETROSPECTIVE_CACHE_TIMING_UNVERIFIED' or stratum=='SPECIAL' and r['warmup']=='RETROSPECTIVE_SPECIAL_70_ROWS')
                dd=[r for r in daily if eligible(r)];tt=sorted([r for r in trades if eligible(r)],key=lambda r:p.dt(r['exit_time']))
                if not dd:continue
                row=dict(cohort=cohort,test_id=fid,stratum=stratum,sessions=len(dd),unresolved=sum(r['unresolved'] for r in dd),profitable_days=sum(D(str(r['modelled_net_pnl']))>0 for r in dd),losing_days=sum(D(str(r['modelled_net_pnl']))<0 for r in dd),**ex.metrics(tt));ranked.append(row);print('AGGREGATE',json.dumps(row),flush=True)
    opt.write(out/'ranked.csv',ranked);n=sum(r['cohort']=='validation' for r in daily);assert n==100;print(f'EXTENDED_RSI_STAGE validation {n}/100; control 25/25; unresolved {sum(r["unresolved"] for r in daily)} research only',flush=True)
if __name__=='__main__':main()
