"""Research-only dataset preparation. No broker calls, no database writes."""
import csv,json,hashlib,sqlite3,bisect,math
from pathlib import Path
from datetime import datetime,date,timedelta
from zoneinfo import ZoneInfo
from collections import Counter
IST=ZoneInfo('Asia/Kolkata')
VALIDATION='2026-10-22 2026-10-23 2026-10-26 2026-10-27 2026-10-28 2026-11-02 2026-11-03 2026-11-04 2026-11-05 2026-11-06 2026-11-09 2026-11-11 2026-11-12 2026-11-20 2026-11-23 2026-11-25 2026-11-26 2026-11-30 2026-12-02 2026-12-04'.split()
CONTROL=[f'2026-12-{i:02}' for i in range(7,12)]
FIELDS=('open','high','low','close')
def dt(s):
    t=datetime.fromisoformat(str(s).replace('Z','+00:00'))
    if t.tzinfo is None: raise ValueError('NAIVE_TIMESTAMP')
    return t.astimezone(IST)
def values(c):
    v=tuple(float(c[k]) for k in FIELDS);o,h,l,z=v
    if not all(map(math.isfinite,v)) or not 0<l<=min(o,z)<=max(o,z)<=h:raise ValueError('BAD_OHLC')
    return v
def digest(x):return hashlib.sha256(json.dumps(x,sort_keys=True,default=str,separators=(',',':')).encode()).hexdigest()
def write(p,rows):
    if not rows:raise ValueError('EMPTY '+str(p))
    with p.open('w',newline='') as f:
        w=csv.DictWriter(f,fieldnames=list(rows[0]));w.writeheader();w.writerows(rows)
def dump(p,x):p.write_text(json.dumps(x,indent=2,default=str)+'\n')
def extract(p,day,previous):
    start=dt(day+'T09:15:00+05:30');end=start+timedelta(minutes=375)
    live={};warm={};sha=hashlib.sha256()
    with p.open('rb') as f:
        for line in f:
            sha.update(line);r=json.loads(line)
            kind=r.get('kind')
            if kind not in ('underlying','warmup') or r.get('status')!='OK' or not isinstance(r.get('response'),list):continue
            a=dt(r['acquired_utc'])
            for c in r['response']:
                if not isinstance(c,dict) or c.get('instrument_key')!='NSE_INDEX|Nifty 50':continue
                t=dt(c['timestamp'])
                if t.second or t.microsecond or a<t+timedelta(minutes=1):continue
                if kind=='underlying' and start<=t<end: dest=live
                elif kind=='warmup' and str(t.date())==previous and '09:15'<=t.strftime('%H:%M')<='15:29':dest=warm
                else:continue
                v=values(c)
                if t not in dest or a<dest[t][0]:dest[t]=(a,v,c.get('volume',0),r.get('sequence'))
    return live,warm,sha.hexdigest()
def candle_rows(data):
    return [dict(timestamp=t.isoformat(),**dict(zip(FIELDS,v)),volume=vol,available_at=a.isoformat(),source_sequence=seq,source='DIRECT_EVIDENCE',decision_eligible=True) for t,(a,v,vol,seq) in sorted(data.items())]
def snapshot_index(con,day):
    start=dt(day+'T09:15:00+05:30');end=start+timedelta(minutes=375); rows=[]; expiries=set();units=set();lots=set();prev0=None;invalid=0;outside=0;invalid_atm=0;missing_lot=0
    for oid,recorded,raw in con.execute('SELECT id,recorded_at,snapshot FROM observations WHERE session_date=? ORDER BY id',(day,)):
        s=json.loads(raw);a=max(dt(recorded),dt(s['received_at']))
        if not start<=a<=end:outside+=1;continue
        assert s['underlying']=='NSE_INDEX|Nifty 50';expiry=str(s['expiry']);unit=str(s['oi_unit']);expiries.add(expiry);units.add(unit)
        assert expiry>=day and unit not in ('None','');spot=float(s['spot']);assert math.isfinite(spot) and spot>0
        q={x['key']:x for x in s['quotes']};assert len(q)==len(s['quotes']);pair={};previous={};valid=True
        rawcat=s.get('raw',{}).get('catalog',{}).get('data',[]);lm={c.get('instrument_key'):c.get('lot_size') for c in rawcat if isinstance(c,dict)}
        for c in s['catalog']:
            k=(float(c['strike']),{'CALL':'CE','PUT':'PE','CE':'CE','PE':'PE'}[c['side'].upper()]);assert k not in pair
            quote=q.get(c['key'],{});pair[k]=quote
            try:
                oi=float(quote['oi']);p=float(quote['prev_oi']);assert math.isfinite(oi) and math.isfinite(p) and oi>=0 and p>=0;previous[k]=p
            except (ValueError,TypeError,KeyError,AssertionError):valid=False
            lot=lm.get(c['key'])
            if lot is None:missing_lot+=1
            else:lots.add(float(lot))
        strikes=sorted({k for k,_ in pair});assert strikes;atm=min(strikes,key=lambda k:(abs(k-spot),k))
        valid=valid and all((k,side) in pair for k in strikes for side in ('CE','PE')) and all((atm+50*i,side) in pair for i in range(-10,11) for side in ('CE','PE'))
        def good(q):
            try:b=float(q['bid']);a=float(q['ask']);return math.isfinite(b) and math.isfinite(a) and 0<b<=a
            except (KeyError,TypeError,ValueError):return False
        atm_ok=all(good(pair.get((atm,side),{})) for side in ('CE','PE'));invalid_atm+=not atm_ok;invalid+=not valid
        sig=digest(sorted((k[0],k[1],p) for k,p in previous.items()))
        rows.append(dict(observation_id=oid,available_at=a.isoformat(),recorded_at=recorded,received_at=s['received_at'],expiry=expiry,oi_unit=unit,spot=spot,strikes=len(strikes),atm=atm,valid_oi=valid,atm_bidask_valid=atm_ok,previous_map_sha256=sig,snapshot_sha256=hashlib.sha256(raw.encode() if isinstance(raw,str) else raw).hexdigest()))
    rows.sort(key=lambda r:(dt(r['available_at']),r['observation_id']));assert rows and len(expiries)==len(units)==1 and lots=={65.0} and not missing_lot,(day,expiries,units,lots,missing_lot)
    times=[dt(r['available_at']) for r in rows]; audits=[]
    for tf in (1,3,5):
        prior=None
        for i in range(tf,376,tf):
            t=start+timedelta(minutes=i);j=bisect.bisect_right(times,t)-1;r=rows[j] if j>=0 else None;age=(t-times[j]).total_seconds() if r else None
            ok=bool(r and age<=30 and r['valid_oi']);continuous=bool(ok and prior and r['previous_map_sha256']==prior['previous_map_sha256'] and r['observation_id']!=prior['observation_id'])
            audits.append(dict(timeframe=tf,boundary=t.isoformat(),observation_id=r['observation_id'] if r else '',age_seconds=age,valid=ok,continuous=continuous));prior=r if ok else None
    return rows,audits,dict(expiry=next(iter(expiries)),oi_unit=next(iter(units)),lot_size=65,observations=len(rows),outside=outside,invalid_oi_snapshots=invalid,invalid_atm_snapshots=invalid_atm,missing_1m=sum(not r['valid'] for r in audits if r['timeframe']==1),missing_3m=sum(not r['valid'] for r in audits if r['timeframe']==3),missing_5m=sum(not r['valid'] for r in audits if r['timeframe']==5),discontinuities_3m=sum(r['valid'] and not r['continuous'] for r in audits if r['timeframe']==3)-1)
def main():
    from market_lab.hilega_rsi_two_route_v1.calendar import required_sessions
    from market_lab.hilega_rsi_two_route_v1.data import load
    repo=Path.cwd();root=repo/'data/research/hilega-oi-v1';out=root/('extended-dataset-v1-'+datetime.now().strftime('%Y%m%dT%H%M%S%f'));out.mkdir(parents=True);print('OUTPUT',out,flush=True)
    db=(repo/'data/lab.db').resolve();evidence=repo/'data/live-observation/hilega-directional-market-evidence-v1';results=[];warm_cache={}
    dump(out/'cohort.json',dict(validation=VALIDATION,development=CONTROL,selection='most recent preliminary eligible dates; no outcome selection',recovered_final='diagnostic only, no assumed acquisition time, never eligible for same-session decision',source='earliest completed direct evidence',quote_limitation='snapshot receipt proxy; exchange timestamps absent; provider OI units unverified'))
    with sqlite3.connect(db.as_uri()+'?mode=ro',uri=True) as con:
        con.execute('PRAGMA query_only=ON');con.execute('BEGIN')
        dump(out/'database_schema.json',[dict(name=n,sql=s) for n,s in con.execute("SELECT name,sql FROM sqlite_master WHERE type='table' AND (name='observations' OR name LIKE '%pcr%')")])
        for day in VALIDATION+CONTROL:
            folder=out/day;folder.mkdir();result=dict(date=day,cohort='validation' if day in VALIDATION else 'development')
            try:
                needed=list(required_sessions(date.fromisoformat(day)));assert len(needed)==20;previous=str(needed[-1]);live,warm,sha=extract(evidence/f'{day}.jsonl',day,previous)
                start=dt(day+'T09:15:00+05:30');expected={start+timedelta(minutes=i) for i in range(375)};missing=expected-set(live);final=start+timedelta(minutes=374);assert missing in (set(),{final}), (day,missing)
                direct=candle_rows(live);write(folder/'direct_candles.csv',direct)
                if missing:
                    cached=load(repo,date.fromisoformat(day),source=None);cm={dt(c['timestamp']):c for c in cached};assert len(cached)==len(cm)==375 and set(cm)==expected
                    c=cm[final];dump(folder/'recovered_final_diagnostic.json',dict(timestamp=final.isoformat(),**dict(zip(FIELDS,values(c))),available_at=None,decision_eligible=False,normalized_cache_sha256=digest(cached)))
                if warm:write(folder/'one_session_recorded_warmup.csv',candle_rows(warm))
                twenty=[]
                for d in needed:
                    k=str(d)
                    if k not in warm_cache:
                        try: rows=load(repo,d,source=None);assert rows;warm_cache[k]=rows
                        except Exception:
                            # Previously recovered Dec 11 is not needed by this cohort.
                            raise
                    twenty.append(dict(date=k,rows=warm_cache[k],normalized_sha256=digest(warm_cache[k])))
                dump(folder/'native_warmup.json',twenty)
                sr,ba,meta=snapshot_index(con,day);write(folder/'snapshot_index.csv',sr);write(folder/'boundary_audit.csv',ba)
                assert meta['missing_3m']==0 and meta['discontinuities_3m']==0,(day,meta)
                result.update(meta,direct_candles=len(live),recovered_final=bool(missing),recorded_warmup_rows=len(warm),previous_session=previous,live_evidence_sha256=sha,normalized_native_warmup_sha256=digest(twenty),status='PREPARED' if len(warm)==375 else 'PREPARED_WARMUP_REVIEW')
            except Exception as e:result.update(status='BLOCKED',error=repr(e))
            results.append(result);dump(out/'session_manifest.json',results);print('SESSION',json.dumps(result),flush=True)
    print('DATASET_STAGE',sum(r['status'].startswith('PREPARED') for r in results),'/25; validation',sum(r['status'].startswith('PREPARED') and r['cohort']=='validation' for r in results),'/20; recorded_warmup_review',sum(r['status']=='PREPARED_WARMUP_REVIEW' for r in results),'control parity PENDING; research only',flush=True)
if __name__=='__main__':main()
