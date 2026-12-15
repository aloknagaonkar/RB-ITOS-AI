#!/usr/bin/env python3
"""Research-only Phase 16: standalone A-E; strict development parity before validation."""
import ast, csv, json, hashlib, sqlite3, math, bisect
from pathlib import Path
from datetime import datetime, timedelta
from collections import Counter
from decimal import Decimal as D
import build_oi_extended_historical_dataset as ds
import run_oi_multitimeframe_integration as mtf
from market_lab.hilega_rsi_two_route_v1 import reference
opt,st,cov,comb,ex=mtf.opt,mtf.st,mtf.cov,mtf.comb,mtf.ex
ROOT=opt.ROOT
DATA=ROOT/'extended-dataset-v1-20261213T111342281184'
REF=ROOT/'oi-entry-rsi-exit-v1-20261213T103801644481'/'oi_rsi_exit_daily.csv'
IDS={'A':'F01','B':'F02','C':'F03','D':'F06','E':'F08'}
EVIDENCE=Path('data/live-observation/hilega-directional-market-evidence-v1')
FIELDS=('open','high','low','close')
def read(p):return opt.read(p)
def dt(v):return ds.dt(v)
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def dump(p,x):p.write_text(json.dumps(x,indent=2,default=str)+'\n')
def warmup(folder,m):
    day=m['date']; prev=m['previous_session']; opening=dt(day+'T09:15:00+05:30')
    p=folder/'one_session_recorded_warmup.csv'
    if m['recorded_warmup_rows']==375:
        rows=read(p); tag='RECORDED_WARMUP'; ready=max(dt(r['available_at']) for r in rows)
    else:
        native=json.loads((folder/'native_warmup.json').read_text()); assert len(native)==20 and native[-1]['date']==prev
        rows=native[-1]['rows']; assert ds.digest(native)==m['normalized_native_warmup_sha256']
        if day in ('2026-11-20','2026-11-23','2026-11-25'):
            found={}
            for d in (prev,day):
                p=EVIDENCE/f'{d}.jsonl'
                if not p.exists():continue
                with p.open() as f:
                    for line in f:
                        r=json.loads(line)
                        if r.get('status')!='OK' or not isinstance(r.get('response'),list):continue
                        a=dt(r['acquired_utc'])
                        if a>opening:continue
                        for c in r['response']:
                            if not isinstance(c,dict) or c.get('instrument_key')!='NSE_INDEX|Nifty 50' or 'timestamp' not in c:continue
                            t=dt(c['timestamp'])
                            if str(t.date())!=prev or t.second or t.microsecond or not '09:15'<=t.strftime('%H:%M')<='15:29' or a<t+timedelta(minutes=1):continue
                            if not all(k in c for k in FIELDS):continue
                            ds.values(c)
                            if t not in found or a<found[t][0]:found[t]=(a,c)
            assert len(found)==375,(day,len(found))
            rows=[dict(c,available_at=a.isoformat()) for t,(a,c) in sorted(found.items())];ready=max(a for a,c in found.values());tag='RECORDED_PREOPEN'
        else:
            # Historical data assumption, NOT a fabricated acquisition timestamp.
            ready=opening;tag='RETROSPECTIVE_CACHE_TIMING_UNVERIFIED'
            if day=='2026-11-09':tag='RETROSPECTIVE_SPECIAL_70_ROWS'
    ts=[dt(r['timestamp']) for r in rows]; assert ts==sorted(set(ts)) and all(str(t.date())==prev for t in ts)
    assert all(b-a==timedelta(minutes=1) for a,b in zip(ts,ts[1:]))
    for r in rows:ds.values(r)
    if tag=='RETROSPECTIVE_SPECIAL_70_ROWS':
        assert len(rows)==70 and ts[0].strftime('%H:%M')=='14:20' and ts[-1].strftime('%H:%M')=='15:29'
        # Native convention drops first incomplete 3m group; never pads session.
        rows=rows[1:]
    else:
        assert len(rows)==375 and ts[0].strftime('%H:%M')=='09:15' and ts[-1].strftime('%H:%M')=='15:29'
    return rows,ready,tag

def load_market(folder,day):
    index=read(folder/'snapshot_index.csv'); lookup={int(r['observation_id']):r for r in index};assert len(index)==len(lookup)
    market=[];levels={};snaps=[];db=Path('data/lab.db').resolve()
    with sqlite3.connect(db.as_uri()+'?mode=ro',uri=True) as con:
        con.execute('PRAGMA query_only=ON')
        for oid,recorded,raw in con.execute('SELECT id,recorded_at,snapshot FROM observations WHERE session_date=? ORDER BY id',(day,)):
            if oid not in lookup:continue
            r=lookup[oid];assert hashlib.sha256(raw.encode() if isinstance(raw,str) else raw).hexdigest()==r['snapshot_sha256'],('SNAPSHOT_HASH',day,oid)
            s=json.loads(raw);at=max(dt(recorded),dt(s['received_at']));assert at==dt(r['available_at'])
            quotes={q['key']:q for q in s['quotes']};catalog={};chain={};prev={}
            for c in s['catalog']:
                side={'CALL':'CE','PUT':'PE','CE':'CE','PE':'PE'}[c['side'].upper()];k=float(c['strike']);key=c['key'];catalog[k,side]=key;q=quotes.get(key,{})
                try:
                    oi=float(q['oi']);p=float(q['prev_oi'])
                    if math.isfinite(oi) and oi>=0:chain.setdefault(k,{})[side]=oi
                    if math.isfinite(p) and p>=0:prev[k,side]=p
                except (TypeError,ValueError,KeyError):pass
            lots={c['instrument_key']:c.get('lot_size') for c in s.get('raw',{}).get('catalog',{}).get('data',[])}
            spot=float(s['spot']);market.append(dict(time=at,spot=spot,quotes=quotes,catalog=catalog,lots=lots,expiry=s['expiry'],spot_feed_at=s.get('spot_feed_at')))
            levels[oid]=chain;snaps.append(dict(at=at,oid=oid,spot=spot,chain=chain,prev=prev,unit=s['oi_unit'],valid=r['valid_oi']=='True'))
    assert len(market)==len(index)
    market.sort(key=lambda m:m['time']);snaps.sort(key=lambda s:s['at'])
    return market,levels,snaps

def bars_for(folder,day,snaps,coverage,profile):
    start=dt(day+'T09:15:00+05:30');minutes={dt(r['timestamp']):r for r in read(folder/'direct_candles.csv')};assert len(minutes) in (374,375)
    clocks=[s['at'] for s in snaps];bars=[];history=[];last=None;lastkeys=None
    # No recovered final candle in executable 3m stream. Last incomplete group omitted.
    for i in range(0,len(minutes)-2,3):
        t=start+timedelta(minutes=i+3);g=[minutes[start+timedelta(minutes=j)] for j in range(i,i+3)];ca=max(dt(x['available_at']) for x in g)
        j=bisect.bisect_right(clocks,t)-1;assert j>=0;s=snaps[j];assert s['valid'] and (t-s['at']).total_seconds()<=30
        chain=s['chain'];atm=min(chain,key=lambda k:(abs(k-s['spot']),k));n=int(coverage[3:]);keys={atm+50*k for k in range(-n,n+1)};assert keys<=chain.keys()
        momentum=None
        if last and s['oid']!=last['oid'] and s['prev']==last['prev'] and s['unit']==last['unit'] and chain.keys()==last['chain'].keys():momentum=cov.matched_delta(last['chain'],chain,keys&lastkeys)
        history.append(momentum);confirmation=cov.confirmation(history,cov.PROFILES[profile]);last=s;lastkeys=keys
        bars.append(dict(time=t.isoformat(),at=t,available=max(t,ca),decision_available_at=max(t,ca).isoformat(),candle_available_at=ca.isoformat(),candle_open=float(g[0]['open']),candle_high=max(float(x['high']) for x in g),candle_low=min(float(x['low']) for x in g),candle_close=float(g[-1]['close']),observation_id=str(s['oid']),spot=str(s['spot']),momentum_3m_lakh=momentum,oi_confirmation=confirmation,nearest_support=None,nearest_resistance=None))
    assert len(bars)==(125 if len(minutes)==375 else 124)
    return bars

def indicators(bars,rows,ready):
    tracker=reference.Indicators();ema=None
    def update(o,h,l,c):
        nonlocal ema
        frame=dict(open=o,high=h,low=l,close=c);v=tracker.update(frame);ema=c if ema is None else .2*c+.8*ema;return v
    assert len(rows)%3==0
    for i in range(0,len(rows),3):
        g=rows[i:i+3];update(float(g[0]['open']),max(float(r['high']) for r in g),min(float(r['low']) for r in g),float(g[-1]['close']))
    for b in bars:
        ready=max(ready,b['available']);v=update(*(b['candle_'+k] for k in FIELDS));b.update(ema9=ema,rsi5=v['rsi5'],rsi9=v['rsi9'],indicator_available=ready);assert v['rsi5'] is not None and v['rsi9'] is not None

def replay(ns,source,bars,mode,combo,lid):
    ns['bars']=bars;ns['signal_bar_by_time']={b['at']:b for b in bars};ns['get_levels']=ns['_original_levels']
    opening=[dict(s,setup='OI-05E') for s in opt.make_candidates(ns)['OI-05B']]
    ns['get_levels']=ns['_patched_levels'];ns['_structure_min_diff']=st.STRENGTH[lid]
    orig,b50,b100,_=cov.candidates(ns);add=comb.COMBOS[combo]
    ss=[s for s in orig if comb.family(s) in (('01','02','03') if '01' in add else ('02','03'))]
    if '04' in add:ss.extend(b50['OI-04C'] if mode=='M01' else b100['OI-04D'])
    if '05' in add:ss.extend(opening)
    last=None;ready={}
    for b in bars:
        last=max(b['available'],b['indicator_available'],last or b['available']);b['available']=last;ready[b['at']]=last
    newest={v:k for k,v in sorted(ready.items())};selected=[dict(s,available_at=max(ready[dt(s['signal_time'])],dt(s['available_at'])).isoformat()) for s in ss if newest[ready[dt(s['signal_time'])]]==dt(s['signal_time'])]
    ts,rs,dec=comb.replay(ns,selected,mode);assert all(dt(a['exit_time'])<dt(b['entry_time']) for a,b in zip(ts,ts[1:]))
    return ts,rs,dec,len(ss),len(ss)-len(selected)

def main():
    manifest=json.loads((DATA/'session_manifest.json').read_text()); byday={r['date']:r for r in manifest};assert set(byday)==set(ds.CONTROL+ds.VALIDATION)
    out=ROOT/('extended-primary-v1-'+datetime.now().strftime('%Y%m%dT%H%M%S%f'));out.mkdir();print('OUTPUT',out,flush=True)
    refs=read(REF);daily=[];trades=[];decisions=[];parity=[];warm=[]
    # Load frozen source once. Rebind function definitions to its own namespace; no production edits.
    controlfolder=out/'frozen_template';controlfolder.mkdir();ns=opt.load_engine(ds.CONTROL[0],controlfolder);source=(controlfolder/'frozen_engine_prefix.py').read_text();ns['_original_levels']=ns['get_levels'];ns['_patched_levels'],_=st.threshold_function(ns,source)
    dump(out/'rules.json',dict(dataset=str(DATA),source_sha256=sha(controlfolder/'frozen_engine_prefix.py'),controls_sha256=sha(REF),candidates=IDS,cost=100,assumptions='Retrospective prior-session cache permitted only with provenance labels. No fabricated acquisition times. Special warmup drops first incomplete 3m group, separate sensitivity stratum. Current-session final recovered candle not used. 124 bars on recovery dates. Session-end marks are not fills. Snapshot quote freshness unverified.'))
    for day in ds.CONTROL+ds.VALIDATION:
        m=byday[day];folder=DATA/day;rows,ready,tag=warmup(folder,m);warm.append(dict(date=day,source=tag,rows=len(rows),actual_availability=ready.isoformat() if tag.startswith('RECORDED') else None,assumed_ready=ready.isoformat() if tag.startswith('RETROSPECTIVE') else None,sha256=ds.digest(rows)))
        market,levels,snaps=load_market(folder,day);ns.update(DATE=day,PREV_DATE=m['previous_session'],EXPECTED_EXPIRY=m['expiry'],market=market,levels=levels,times=[x['time'] for x in market])
        for label,combo,mode,coverage,profile,lid,_ in ex.PACKAGES:
            bars=bars_for(folder,day,snaps,coverage,profile);indicators(bars,rows,ready)
            ts,rs,dd,signals,suppressed=replay(ns,source,bars,mode,combo,lid);metrics=ex.metrics(ts);unresolved=rs['NO_VALID_EXIT_QUOTE']+rs['MISSING_SESSION_CLOSE_QUOTE'];key=dict(date=day,cohort=m['cohort'],candidate=label,test_id=IDS[label],warmup=tag)
            row=dict(**key,signals=signals,catchup_suppressed=suppressed,unresolved=unresolved,rejected=json.dumps(dict(rs)),**metrics);daily.append(row);trades.extend(dict(**key,**t) for t in ts);decisions.extend(dict(**key,**d) for d in dd)
            if day in ds.CONTROL:
                expected=[r for r in refs if r['date']==day and r['candidate']==label and r['policy']=='P00'];assert len(expected)==1
                fields=('trades','net_wins','gross_pnl','modelled_net_pnl','nifty_points','peak_pnl','giveback','modelled_net_drawdown','quality_flagged_trades')
                mismatch={k:[metrics[k],expected[0][k]] for k in fields if D(str(metrics[k]))!=D(expected[0][k])}
                parity.append(dict(date=day,candidate=label,passed=not mismatch,mismatch=json.dumps(mismatch)));opt.write(out/'control_parity.csv',parity)
                if mismatch:
                    opt.write(out/'daily.csv',daily);opt.write(out/'trades.csv',trades);print('CONTROL_PARITY_FAIL',day,label,json.dumps(mismatch),flush=True);raise SystemExit('Adapter parity failed; validation not started')
                print('CONTROL_PARITY_PASS',day,label,flush=True)
            print('DAILY',json.dumps(row),flush=True)
        dump(out/'warmup_provenance.json',warm);opt.write(out/'daily.csv',daily);opt.write(out/'trades.csv',trades);opt.write(out/'decisions.csv',decisions)
        if day==ds.CONTROL[-1]:assert len(parity)==25 and all(r['passed'] for r in parity);print('CONTROL_GATE_PASS 25/25',flush=True)
    ranked=[]
    for cohort in ('development','validation'):
        for label in IDS:
            for stratum in ('ALL','RECORDED_ONLY','RETROSPECTIVE_REGULAR','SPECIAL'):
                def match(r):return r['cohort']==cohort and r['candidate']==label and (stratum=='ALL' or stratum=='RECORDED_ONLY' and r['warmup'].startswith('RECORDED') or stratum=='RETROSPECTIVE_REGULAR' and r['warmup']=='RETROSPECTIVE_CACHE_TIMING_UNVERIFIED' or stratum=='SPECIAL' and r['warmup']=='RETROSPECTIVE_SPECIAL_70_ROWS')
                dr=[r for r in daily if match(r)];tt=[r for r in trades if match(r)]
                if not dr:continue
                r=dict(cohort=cohort,candidate=label,test_id=IDS[label],stratum=stratum,sessions=len(dr),unresolved=sum(r['unresolved'] for r in dr),profitable_days=sum(D(r['modelled_net_pnl'])>0 for r in dr),losing_days=sum(D(r['modelled_net_pnl'])<0 for r in dr),**ex.metrics(tt));ranked.append(r);print('AGGREGATE',json.dumps(r),flush=True)
    opt.write(out/'ranked.csv',ranked);assert len(daily)==125
    print('EXTENDED_PRIMARY_STAGE validation 100/100; control 25/25; unresolved',sum(r['unresolved'] for r in daily),'research only',flush=True)
if __name__=='__main__':main()
