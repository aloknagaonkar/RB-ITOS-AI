#!/usr/bin/env python3
"""Phase 14 research replay. Run in RB-ITOS-AI root. No broker calls."""
import ast, bisect, inspect, json, math, sqlite3, textwrap
from datetime import datetime, timedelta
from decimal import Decimal as D
from pathlib import Path
import run_oi_structure_optimization as st
cov=st.cov; opt=st.opt; comb=st.comb; ROOT=st.ROOT
PRIOR=ROOT/'oi-structure-optimization-v1-20261213T093909509565'
PACKAGES=[(*p,'L06' if p[0]=='U02' else 'L01') for p in st.PACKAGES]
# Keep the preceding 10L leader as an additional frozen control.
PACKAGES.append(('U06','M02','ATM10','T05','L03'))
CASES=[(3,'COUNT'),(1,'COUNT'),(1,'ELAPSED'),(5,'COUNT'),(5,'ELAPSED')]
EVIDENCE=Path('data/live-observation/hilega-directional-market-evidence-v1')

def confirmation(h,scale,tf,style):
    if not h or h[-1] is None or h[-1]==0:return 'WAIT'
    sign=1 if h[-1]>0 else -1
    for n,threshold,suffix in [(1,15,'STRONG_1'),(2,5,'MEDIUM_2'),(3,1,'PERSISTENT_3')]:
        count=n if style=='COUNT' else math.ceil(n*3/tf)
        if len(h)>=count and all(x is not None and sign*x>=threshold*scale for x in h[-count:]):
            return ('BULLISH' if sign>0 else 'BEARISH')+'_'+suffix
    return 'WAIT'

def read_minutes(ns,date):
    result={}; start=ns['dt'](date+'T09:15:00+05:30')
    with (EVIDENCE/f'{date}.jsonl').open() as f:
        for line in f:
            r=json.loads(line)
            if r.get('kind')!='underlying' or r.get('status')!='OK' or not isinstance(r.get('response'),list):continue
            a=ns['dt'](r['acquired_utc'])
            for c in r['response']:
                if not isinstance(c,dict) or c.get('instrument_key')!='NSE_INDEX|Nifty 50':continue
                t=ns['dt'](c['timestamp'])
                if not start<=t<start+timedelta(minutes=375) or t.second or t.microsecond or a<t+timedelta(minutes=1):continue
                o,h,l,v=[ns['number'](c.get(k)) for k in ('open','high','low','close')]
                if None in (o,h,l,v) or not 0<l<=min(o,v)<=max(o,v)<=h:continue
                if t not in result or a<result[t]['available']:result[t]=dict(open=o,high=h,low=l,close=v,available=a)
    assert all(start+timedelta(minutes=i) in result for i in range(375)), (date,'missing minute evidence',len(result))
    return start,result

def snapshots(ns,date):
    """As-of snapshots, validating same instrument, complete paired catalog and previous OI."""
    path=Path('data/lab.db').resolve(); result=[]
    with sqlite3.connect(path.as_uri()+'?mode=ro',uri=True) as c:
        c.execute('PRAGMA query_only=ON')
        for oid,recorded,raw in c.execute('SELECT id,recorded_at,snapshot FROM observations WHERE session_date=? ORDER BY id',(date,)):
            s=json.loads(raw)
            if s.get('expiry')!=ns['EXPECTED_EXPIRY'] or s.get('underlying')!='NSE_INDEX|Nifty 50':continue
            at=max(ns['dt'](recorded),ns['dt'](s['received_at'])); spot=ns['number'](s.get('spot'))
            chain=ns['levels'].get(oid,{}); quotes={q['key']:q for q in s['quotes']}; prev={}; catalog=set(); valid=spot is not None and spot>0
            for item in s['catalog']:
                side={'CALL':'CE','PUT':'PE','CE':'CE','PE':'PE'}.get(item['side'].upper()); k=float(item['strike']); key=(k,side)
                if side is None or key in catalog:valid=False;continue
                catalog.add(key); q=quotes.get(item['key'],{}); p=ns['number'](q.get('prev_oi'))
                if p is None or p<0:valid=False
                prev[key]=p
            valid=valid and bool(chain) and all(set(v)=={'CE','PE'} for v in chain.values()) and len(catalog)==2*len(chain) and len(quotes)==len(s['quotes']) and bool(s.get('oi_unit'))
            result.append(dict(at=at,oid=oid,spot=spot,chain=chain,prev=prev,unit=s.get('oi_unit'),valid=valid))
    return sorted(result,key=lambda x:x['at'])

def aligned(ns,start,minutes,snaps,tf,coverage,profile,style):
    rows=[]; audit=[]; hist=[]; last=None; lastkeys=None; clocks=[s['at'] for s in snaps]; ready=start
    for i in range(0,375,tf):
        t=start+timedelta(minutes=i+tf); g=[minutes[start+timedelta(minutes=j)] for j in range(i,i+tf)]; ca=max(x['available'] for x in g)
        j=bisect.bisect_right(clocks,t)-1; s=snaps[j] if j>=0 else None
        valid=bool(s and s['valid'] and (t-s['at']).total_seconds()<=30)
        keys=None; m=None
        if valid:
            chain=s['chain']; atm=min(chain,key=lambda k:(abs(k-s['spot']),k)); n=int(coverage[3:]); keys={atm+50*k for k in range(-n,n+1)}
            valid=keys<=chain.keys()
        if valid and last and lastkeys and s['oid']!=last['oid'] and s['unit']==last['unit'] and s['prev']==last['prev'] and s['chain'].keys()==last['chain'].keys():m=cov.matched_delta(last['chain'],s['chain'],keys&lastkeys)
        hist.append(m); label=confirmation(hist,cov.PROFILES[profile],tf,style)
        ready=max(ready,ca,t)
        rows.append(dict(time=t.isoformat(),at=t,available=ready,decision_available_at=ready.isoformat(),candle_available_at=ca.isoformat(),candle_open=g[0]['open'],candle_high=max(x['high'] for x in g),candle_low=min(x['low'] for x in g),candle_close=g[-1]['close'],observation_id=str(s['oid']) if valid else '',spot=str(s['spot']) if valid else '',momentum_3m_lakh=m,oi_confirmation=label,nearest_support=None,nearest_resistance=None))
        audit.append(dict(time=t.isoformat(),valid=bool(valid),momentum=m,confirmation=label,observation_id=s['oid'] if s else '',snapshot_age=(t-s['at']).total_seconds() if s else None,candle_delay=(ca-t).total_seconds(),decision_delay=(ready-t).total_seconds()))
        last=s if valid else None;lastkeys=keys if valid else None
    return rows,audit

def adapt(fn,tf):
    src=textwrap.dedent(inspect.getsource(fn)); old='timedelta(minutes=3)'; assert src.count(old)==1,(fn.__name__,'cadence guard changed')
    env=dict(fn.__globals__);exec(compile(src.replace(old,f'timedelta(minutes={tf})'),'<timeframe candidate cadence>','exec'),env);return env[fn.__name__]

def install_indicators(ns,source,tf):
    a='from datetime import timedelta\nimport importlib.util'; b='print("===== LOADING HISTORICAL QUOTES =====")'
    assert source.count(a)==source.count(b)==1
    chunk=source[source.index(a):source.index(b)]
    for old,new in [('range(0,375,3)',f'range(0,375,{tf})'),('expected[i:i+3]',f'expected[i:i+{tf}]')]:
        assert chunk.count(old)==1;chunk=chunk.replace(old,new)
    exec(compile(chunk,'<timeframe warmup>','exec'),ns)

def candidates(ns,tf,combo,mode):
    if tf==3:orig,b50,b100,opening=cov.candidates(ns)
    else:
        ns['all_signals']=[s for interval in (50,100) for s in ns['find_signals'](interval)]
        ns['all_signals'].sort(key=lambda s:(opt.dt(s['available_at']),opt.dt(s['signal_time'])))
        orig=[s for s in ns['all_signals'] if s['interval']==50]
        make=adapt(st.brk.make_candidates,tf); b50,_=make(ns,50);b100,_=make(ns,100)
        opening=[dict(s,setup='OI-05E') for s in adapt(opt.make_candidates,tf)(ns)['OI-05B']]
    add=comb.COMBOS[combo];ss=[s for s in orig if comb.family(s) in (('01','02','03') if '01' in add else ('02','03'))]
    if '04' in add:ss.extend(b50['OI-04C'] if mode=='M01' else b100['OI-04D'])
    if '05' in add:ss.extend(opening)
    return ss

def main():
    out=ROOT/('oi-timeframe-v1-'+datetime.now().strftime('%Y%m%dT%H%M%S%f'));out.mkdir();print('Output:',out,flush=True)
    oldd=opt.read(PRIOR/'structure_daily.csv');oldt=opt.read(PRIOR/'structure_trades.csv');daily=[];trades=[];decisions=[];audit=[];checks=0;skipped=[]
    (out/'research_rules.json').write_text(json.dumps(dict(packages=PACKAGES,cases=CASES,structure='S01 full chain',elapsed='ceil(original readings * 3 / timeframe); thresholds per reading unchanged; price pattern candle counts and RSI periods unchanged',limitations='1m/5m fresh as-of raw snapshot alignment; not exact original scoreboard status provenance; provider OI units provisional; no forward fill; sessions with any invalid OI boundary skipped; snapshot quotes, not broker fills; in-sample only',cost=100),indent=2))
    for date in opt.DATES:
        folder=out/date;folder.mkdir();ns=opt.load_engine(date,folder);source=(folder/'frozen_engine_prefix.py').read_text();original=[dict(b) for b in ns['bars']];original_get=ns['get_levels'];patched,_=st.threshold_function(ns,source)
        start,minutes=read_minutes(ns,date);snaps=snapshots(ns,date)
        for tf,style in CASES:
            for combo,mode,c,p,l in PACKAGES:
                tags=dict(date=date,timeframe=tf,persistence=style,combination=combo,mode=mode,coverage=c,profile=p,strength=l,structure='S01')
                ns['get_levels']=original_get
                if tf==3:
                    ns['bars']=[dict(b) for b in original];ns['signal_bar_by_time']={b['at']:b for b in ns['bars']};cov.recalc(ns,original,c,{},cov.PROFILES[p])
                else:
                    rows,aa=aligned(ns,start,minutes,snaps,tf,c,p,style);audit.extend(dict(**tags,**a) for a in aa)
                    if any(not a['valid'] for a in aa):skipped.append(dict(**tags,reason='INVALID_OI_BOUNDARY'));continue
                    ns['bars']=rows;install_indicators(ns,source,tf)
                ns['_structure_min_diff']=st.STRENGTH[l];ns['get_levels']=patched
                ss=candidates(ns,tf,combo,mode);ts,rs,ds=comb.replay(ns,ss,mode)
                if tf==3:
                    base={k:v for k,v in tags.items() if k not in ('timeframe','persistence')};match=lambda r:all(r[k]==v for k,v in base.items())
                    ref=[r for r in oldd if match(r)];assert len(ref)==1 and int(ref[0]['signals'])==len(ss) and json.loads(ref[0]['rejected'])==dict(rs),(base,'summary parity')
                    assert opt.canonical([dict(**base,**t) for t in ts])==opt.canonical([t for t in oldt if match(t)]),(base,'trade parity');checks+=1
                first=min((t['entry_time'] for t in ts),default='');daily.append(dict(**tags,signals=len(ss),rejected=json.dumps(dict(rs)),first_entry=first,**opt.metrics(ts)))
                trades.extend(dict(**tags,**t,entry_delay_seconds=(opt.dt(t['entry_time'])-opt.dt(t['available_at'])).total_seconds()) for t in ts);decisions.extend(dict(**tags,**d) for d in ds)
        print('SESSION',date,'tests',len(daily),'parity',checks,'skipped',len(skipped),flush=True)
        for name,rr in [('daily',daily),('trades',trades),('decisions',decisions),('audit',audit),('skipped',skipped)]:opt.write(out/f'timeframe_{name}.csv',rr)
    assert checks==30,checks
    ranked=[]
    for tf,style in CASES:
        for combo,mode,c,p,l in PACKAGES:
            tags=dict(timeframe=tf,persistence=style,combination=combo,mode=mode,coverage=c,profile=p,strength=l,structure='S01');match=lambda r:all(r[k]==v for k,v in tags.items());dd=[r for r in daily if match(r)]
            if len(dd)!=5:continue
            tt=sorted([r for r in trades if match(r)],key=lambda t:opt.dt(t['exit_time']));r=dict(**tags,sessions=5,profitable_days=sum(D(x['modelled_net_pnl'])>0 for x in dd),losing_days=sum(D(x['modelled_net_pnl'])<0 for x in dd),no_trade_days=sum(x['trades']==0 for x in dd),**opt.metrics(tt));peak=D(r['peak_pnl']);r['peak_retention_pct']=str(round(100*D(r['gross_pnl'])/peak,2)) if peak>0 else 'N/A';ranked.append(r)
    ranked.sort(key=lambda r:D(r['modelled_net_pnl']),reverse=True);opt.write(out/'timeframe_ranked.csv',ranked)
    for r in ranked:opt.dump(r)
    print('PHASE 14 COMPLETE',len(daily),'day tests;',len(ranked),'complete aggregates;',checks,'3m parity PASS;',len(skipped),'skipped;',out)

if __name__=='__main__':main()
