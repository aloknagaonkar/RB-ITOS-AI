"""Research-only common-candle replay; no network, cache writes or orders."""
import csv, json, hashlib, statistics, sys
from pathlib import Path
from datetime import date, datetime, timezone
from collections import Counter

REPO=Path.cwd()
sys.path.insert(0,str(REPO/'backend'))
BASE=REPO/'data/research/hilega-oi-v1'
OLD=BASE/'rsi-native-recovered-v1-20261213T100035790279'
BATCH=BASE/'batch-20261207-20261211-20261213T062554209807'
DAYS=[date(2026,12,d) for d in range(7,12)]
CONFIGS={'R01':'LIVE','R01B':'PREVIOUS_V13','R01C':'NORMAL_BODY60','R01D':'NORMAL_BODY60_FOLLOWUP'}
OHLC=('open','high','low','close')

def sha(p): return hashlib.sha256(p.read_bytes()).hexdigest()
def ts(s):
    t=datetime.fromisoformat(s)
    if t.tzinfo is None: raise ValueError('NAIVE_TIMESTAMP')
    return t

def compare(a,b):
    aa={ts(r['timestamp']):r for r in a};bb={ts(r['timestamp']):r for r in b}
    if len(aa)!=len(a) or len(bb)!=len(b) or aa.keys()!=bb.keys(): raise ValueError('TIMESTAMP_MISMATCH')
    out=[]
    for t in sorted(aa):
        delta={k:float(bb[t][k])-float(aa[t][k]) for k in OHLC}
        if any(delta.values()):out.append(dict(timestamp=t.isoformat(),**{k+'_delta':v for k,v in delta.items()},max_abs=max(map(abs,delta.values()))))
    return out

def metrics(trades):
    pts=[float(t['points']) for t in trades]; peak=equity=dd=0
    for p in pts:
        equity+=p;peak=max(peak,equity);dd=max(dd,peak-equity)
    gains=sum(max(p,0) for p in pts);losses=sum(max(-p,0) for p in pts)
    mfe=sum(float(t['mfe_points']) for t in trades)
    return dict(trades=len(pts),wins=sum(p>0 for p in pts),losses=sum(p<0 for p in pts),win_rate_pct=round(100*sum(p>0 for p in pts)/len(pts),2) if pts else None,nifty_points=round(sum(pts),2),points_profit_factor=round(gains/losses,4) if losses else None,closed_drawdown_points=round(dd,2),sum_mfe_points=round(mfe,2),giveback_points=round(mfe-sum(pts),2),retention_pct=round(100*sum(pts)/mfe,2) if mfe else None)

def main():
    from market_lab.hilega_rsi_two_route_v1 import VERSION
    from market_lab.hilega_rsi_two_route_v1.data import load,digest
    from market_lab.hilega_rsi_two_route_v1.calendar import required_sessions,validate_rows
    from market_lab.hilega_rsi_two_route_v1.native_replay import build_session
    from market_lab.hilega_rsi_two_route_v1.previous_v13.native_replay import build_session as previous
    assert VERSION=='rsi-two-route-1.4.0-3m-body60-zone-followup-old-directional'
    for p,h in json.loads((OLD/'source_hashes.json').read_text()).items():
        if sha(REPO/p)!=h:raise ValueError('SOURCE_CHANGED:'+p)
    inventory={r['date']:r for r in json.loads((OLD/'input_inventory.json').read_text())}
    out=BASE/('rsi-common-source-v1-'+datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%f'));out.mkdir()
    def write(name,x): (out/name).write_text(json.dumps(x,indent=2,allow_nan=False,default=str))
    def table(name,rows):
        if rows:
            with (out/name).open('w',newline='') as f:
                w=csv.DictWriter(f,fieldnames=list(dict.fromkeys(k for r in rows for k in r)));w.writeheader();w.writerows(rows)
    print('OUTPUT',out,flush=True)
    native={};common={};audit=[];deltas=[];availability=[]
    for d in sorted({d for day in DAYS for d in [day,*required_sessions(day)]}):
        inv=inventory[str(d)]
        if inv['source']=='NATIVE_CACHE': rows=load(REPO,d,source=None)
        else: rows=validate_rows(json.loads((OLD/f'{d}_recovered_candles.json').read_text()),d)
        if digest(rows)!=inv['sha256']:raise ValueError('NATIVE_INPUT_CHANGED:'+str(d))
        native[d]=rows;common[d]=rows
        if d not in DAYS:continue
        p=BATCH/str(d)/'nifty_1m_verified.csv'
        # Use exact frozen batch inputs for all target days, including Dec 11.
        if not p.is_file():raise FileNotFoundError(p)
        if d.day!=11 and sha(p)!=inv['verified_file_sha256']:raise ValueError('VERIFIED_INPUT_CHANGED:'+str(d))
        raw=[];times=[]
        with p.open() as f:
            for r in csv.DictReader(f):
                t=ts(r['timestamp']);a=ts(r['available_at'])
                from datetime import timedelta
                if a<t+timedelta(minutes=1):raise ValueError('PREMATURE_CANDLE:'+str(t))
                raw.append(dict(timestamp=r['timestamp'],**{k:float(r[k]) for k in OHLC},volume=float(r.get('volume') or 0)))
                times.append(dict(date=str(d),timestamp=t.isoformat(),available_at=a.isoformat()))
        common[d]=validate_rows(raw,d)
        if len(common[d])!=375:raise ValueError('INCOMPLETE_TARGET')
        if d.day==11 and compare(native[d],common[d]):raise ValueError('DEC11_BATCH_FALLBACK_MISMATCH')
        diff=compare(native[d],common[d]);deltas.extend(dict(date=str(d),**r) for r in diff);availability.extend(times)
        rec=dict(date=str(d),source=str(p.relative_to(REPO)),file_sha256=sha(p),native_sha256=digest(native[d]),common_sha256=digest(common[d]),differing_minutes=len(diff),max_abs_ohlc_delta=max((r['max_abs'] for r in diff),default=0),mean_abs_close_delta_all_minutes=sum(abs(r['close_delta']) for r in diff)/375,close_differences=sum(r['close_delta']!=0 for r in diff),differences_ge_1_point=sum(r['max_abs']>=1 for r in diff),differences_ge_5_points=sum(r['max_abs']>=5 for r in diff));audit.append(rec);print('CANDLE_AUDIT',json.dumps(rec),flush=True)
    table('candle_audit.csv',audit);table('candle_differences.csv',deltas);table('candle_availability.csv',availability)
    write('input_hashes.json',{str(d):dict(native=digest(native[d]),common=digest(common[d])) for d in native})
    daily=[];all_trades=[];aggregate=[]
    for key,config in CONFIGS.items():
        accum={'native':[],'common':[]}
        for day in DAYS:
            ref=json.loads((OLD/f'{day}_{key}_replay.json').read_text())
            warm=[(str(d),common[d]) for d in required_sessions(day)]
            assert len(warm)==20
            meta=dict(research_only=True,target_sha256=digest(common[day]),warmup_sha256={d:digest(r) for d,r in warm})
            # Replay original input too, to verify unchanged native behavior.
            nw=[(str(d),native[d]) for d in required_sessions(day)]
            def run(rows,warmup,metadata):
                return previous(str(day),rows,warmup,metadata) if key=='R01B' else build_session(str(day),rows,warmup,metadata,configuration=config)
            check=run(native[day],nw,{})
            if check['trades']!=ref['trades'] or check['performance_summary']!=ref['performance_summary']:raise ValueError(f'NATIVE_PARITY_FAIL:{day}:{key}')
            result=run(common[day],warm,meta)
            assert result['observation_only'] is True and result['execution_enabled'] is False
            assert len(result['audit'])==125
            write(f'{day}_{key}_common_replay.json',result)
            for mode,r in [('native',ref),('common',result)]:
                trades=r['trades'];accum[mode].extend(trades)
                row=dict(date=str(day),test_id=key,configuration=config,source=mode,**metrics(trades));daily.append(row)
                all_trades.extend(dict(t,research_date=str(day),research_test_id=key,research_source=mode) for t in trades)
                print('DAILY',json.dumps(row),flush=True)
            print('NATIVE_PARITY_PASS',day,key,flush=True)
        for mode,trades in accum.items():
            aggregate.append(dict(test_id=key,configuration=config,source=mode,**metrics(trades)))
    table('rsi_common_daily.csv',daily);table('rsi_common_ranked.csv',sorted(aggregate,key=lambda r:r['nifty_points'],reverse=True));write('rsi_common_all_trades.json',all_trades)
    write('research_rules.json',dict(target_source=str(BATCH),native_reference=str(OLD),warmup='exact previous 20 sessions; common source replaces target-window days also when used for later warmup; earlier sessions retain native cache',execution='native reference points only; availability exported, not yet enforced by decision engine',source_hashes_verified=True))
    for r in aggregate:print('AGGREGATE',json.dumps(r))
    print('COMMON_REPLAY_PASS 20/20; NATIVE_PARITY_PASS 20/20; research only')

if __name__=='__main__':main()
