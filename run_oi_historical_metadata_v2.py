#!/usr/bin/env python3
"""Read-only historical metadata bridge audit; no trading, no network, no engine edits."""
import csv, gzip, hashlib, json, math, sqlite3, argparse, statistics
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from bisect import bisect_right
from zoneinfo import ZoneInfo

IST=ZoneInfo('Asia/Kolkata')
ROOT=Path('data/research/hilega-oi-v1')
FREEZE=ROOT/'frozen-six-regression-v1-20261213T163931180089/freeze_manifest.json'
def verify():
    hashes=json.loads(FREEZE.read_text())['sha256']; assert len(hashes)==88
    for name, expected in hashes.items():
        assert hashlib.sha256(Path(name).read_bytes()).hexdigest()==expected, name
    print('FROZEN_INTEGRITY_PASS 88',flush=True)
def dt(x):
    t=datetime.fromisoformat(str(x).replace('Z','+00:00'))
    return t.astimezone(IST) if t.tzinfo else t.replace(tzinfo=IST)
def num(x):
    try:
        v=float(x); return v if math.isfinite(v) and v>=0 else None
    except (ValueError,TypeError): return None
def lot(x):
    v=num(x); return int(v) if v and v.is_integer() else None
def side(x): return {'CALL':'CE','PUT':'PE','CE':'CE','PE':'PE'}.get(str(x).upper())
def write(path,rows):
    rows=list(rows)
    if not rows: path.write_text(''); return
    fields=list(dict.fromkeys(k for r in rows for k in r))
    with path.open('w',newline='') as f:
        w=csv.DictWriter(f,fieldnames=fields);w.writeheader();w.writerows(rows)
def selftest():
    assert lot(65)==65 and lot(75)==75 and lot(None) is None and lot(1.5) is None
    assert num('nan') is None and num(-1) is None and num(0)==0
    assert dt('2026-09-10T03:45:00Z').strftime('%H:%M')=='09:15'
    assert side('CALL')=='CE' and side('PUT')=='PE'
    assert identity('2026-09-15',24000,'CE','abc') != identity('2026-09-22',24000,'CE','abc')
    assert identity('2026-07-21',24000,'CE','NSE_FO|57334|21-07-2026')==identity('2026-07-21',24000,'CALL','NSE_FO|57334')
    assert identity('2026-07-22',24000,'CE','NSE_FO|57334|21-07-2026')!=identity('2026-07-22',24000,'CE','NSE_FO|57334')
    assert identity('2026-07-21',24000,'PE','NSE_FO|57334')!=identity('2026-07-21',24000,'CE','NSE_FO|57334')
    assert circular_lot('2025-12-30')==75 and circular_lot('2026-01-06')==65 and circular_lot('2027-01-01') is None
    print('SELFTEST_PASS 9')
def canonical_key(key, expiry):
    parts=str(key).split('|')
    if len(parts)==2 and parts[0]=='NSE_FO' and parts[1]: return str(key)
    if len(parts)==3 and parts[0]=='NSE_FO' and parts[1]:
        for fmt in ('%d-%m-%Y','%Y-%m-%d'):
            try: parsed=datetime.strptime(parts[2],fmt).date().isoformat()
            except ValueError: continue
            if parsed==str(expiry)[:10]: return '|'.join(parts[:2])
        # Never strip a conflicting or unknown expiry suffix.
    return str(key)
def identity(expiry,strike,s,key): return (str(expiry)[:10],float(strike),side(s),canonical_key(key,expiry))
def circular_lot(expiry):
    # Bounded to the known near-expiry NIFTY cohort; not a general lot resolver.
    if '2025-12-12'<=expiry<='2025-12-30':return 75
    if '2026-01-01'<=expiry<='2026-09-29':return 65
    return None
def walk(obj):
    if isinstance(obj,dict):
        yield obj
        for v in obj.values():
            if isinstance(v,(dict,list)): yield from walk(v)
    elif isinstance(obj,list):
        for v in obj:
            if isinstance(v,(dict,list)): yield from walk(v)
def main():
    selftest();verify();base=Path('data');targets=defaultdict(set); evidence=defaultdict(set); units=Counter(); errors=[]; hist=defaultdict(dict); files=[]
    # Contract identity includes expiry, strike and side. Key alone is insufficient.
    for p in sorted(base.glob('historical-option-ohlc-cache*/*.json')):
        obj=json.loads(p.read_text());day=obj['session_date'];exp=obj['expiry'];files.append(str(p))
        for r in obj['rows']:
            if r.get('expiry')!=exp or r.get('session_date')!=day or not r.get('instrument_key') or side(r.get('side')) is None or num(r.get('strike')) is None: continue
            k=identity(exp,r['strike'],r['side'],r['instrument_key']); targets[day].add(k)
            if day>='2026-09-09':
                oi=num(r.get('open_interest'))
                if oi is not None: hist[day][(dt(r['timestamp'])+timedelta(minutes=1),k)]=oi
    # Wider positioning overlap, without selecting a different expiry or mixing conflicting values.
    conflicts=set()
    for p in sorted((base/'historical-evidence/historical-oi-build').glob('2026-09-*/positioning*.csv')):
        with p.open(newline='') as f:
            for r in csv.DictReader(f):
                day=r.get('session_date','');exp=r.get('expiry','')
                if not day or not exp or num(r.get('strike')) is None:continue
                try: boundary=dt(r['timestamp'])+timedelta(minutes=1)
                except (ValueError,KeyError,TypeError):continue
                for s,pre in [('CE','ce'),('PE','pe')]:
                    key=r.get(pre+'_instrument_key');oi=num(r.get(pre+'_open_interest'))
                    if not key or oi is None:continue
                    k=identity(exp,r['strike'],s,key); token=(boundary,k)
                    if token in hist[day] and hist[day][token]!=oi:conflicts.add((day,token))
                    else:hist[day][token]=oi
    allkeys=set().union(*targets.values());keyindex=defaultdict(set)
    for k in allkeys:keyindex[k[3]].add(k)
    def catalog(rows,source,default_exp=None):
        for r in rows:
            if not isinstance(r,dict):continue
            key=r.get('instrument_key') or r.get('key');q=lot(r.get('lot_size'))
            if not key or not q:continue
            e=r.get('expiry') or default_exp;strike=num(r.get('strike_price',r.get('strike')));s=side(r.get('instrument_type',r.get('side',r.get('option_type'))))
            # Require all identity fields, never infer from key alone.
            if not e or strike is None or s is None:continue
            k=identity(e,strike,s,key)
            if k in allkeys:evidence[k].add((q,source))
    print('HISTORICAL_CONTRACTS',len(allkeys),'SESSION_FILES',len(files),flush=True)
    # Search only explicitly named local metadata files, not arbitrary credentials or logs.
    scanned=0
    for p in sorted(base.rglob('*')):
        if not p.is_file() or not (p.name.endswith(('.json','.json.gz','.csv','.csv.gz'))):continue
        name=p.name.lower()
        if not any(x in name for x in ('instrument','catalog','contract','lot-size','lot_size','nse_fo','complete','expired')):continue
        if p.stat().st_size>100_000_000: errors.append({'source':str(p),'reason':'SIZE_LIMIT'});continue
        try:
            op=gzip.open if name.endswith('.gz') else open
            with op(p,'rt',encoding='utf-8') as f:
                if '.csv' in name:catalog(csv.DictReader(f),str(p))
                else:catalog(walk(json.load(f)),str(p))
            scanned+=1
        except (ValueError,OSError,TypeError) as e:errors.append({'source':str(p),'reason':type(e).__name__})
    print('LOCAL_METADATA_FILES_SCANNED',scanned,flush=True)
    con=sqlite3.connect(Path('data/lab.db').resolve().as_uri()+'?mode=ro',uri=True);con.execute('PRAGMA query_only=ON')
    days=[r[0] for r in con.execute('SELECT DISTINCT session_date FROM observations ORDER BY session_date')]; summaries=[];comparisons=[]
    for day in days:
        overlap=day in hist; snaps=[];daily_lots=Counter();daily_units=Counter();count=0
        sql='SELECT id,recorded_at,snapshot FROM observations WHERE session_date=? ORDER BY id'
        if not overlap:sql='SELECT id,recorded_at,snapshot FROM observations WHERE session_date=? AND id IN (SELECT MIN(id) FROM observations WHERE session_date=? UNION SELECT MAX(id) FROM observations WHERE session_date=?) ORDER BY id'
        for oid,recorded,raw in con.execute(sql,(day,) if overlap else (day,day,day)):
            s=json.loads(raw);exp=s.get('expiry');unit=str(s.get('oi_unit'));daily_units[unit]+=1;units[unit]+=1;count+=1
            rawcat=s.get('raw',{}).get('catalog',{}).get('data',[]);catalog(rawcat,f'lab.db:{day}:{oid}',exp)
            lm={c.get('instrument_key'):lot(c.get('lot_size')) for c in rawcat if isinstance(c,dict)}
            for q in set(lm.values())- {None}:daily_lots[q]+=1
            if not overlap or not exp:continue
            at=max(dt(recorded),dt(s['received_at']));quotes={q['key']:q for q in s.get('quotes',[]) if 'key' in q}; panel={}
            for c in s.get('catalog',[]):
                if not c.get('key') or num(c.get('strike')) is None or side(c.get('side')) is None:continue
                k=identity(exp,c['strike'],c['side'],c['key']);oi=num(quotes.get(c['key'],{}).get('oi'))
                if oi is not None:panel[k]=oi
                q=lm.get(c['key'])
                if q and k in allkeys:evidence[k].add((q,f'lab.db:{day}:{oid}'))
            snaps.append((at,unit,panel))
        sums=Counter();ratios=[]
        if overlap:
            snaps.sort(key=lambda s:s[0]);clocks=[s[0] for s in snaps]
            for (boundary,k),oi in hist[day].items():
                if (day,(boundary,k)) in conflicts:sums['SOURCE_CONFLICT']+=1;continue
                j=bisect_right(clocks,boundary)-1
                if j<0 or (boundary-clocks[j]).total_seconds()>30:sums['NO_FRESH_SNAPSHOT']+=1;continue
                at,unit,panel=snaps[j]
                if unit!='provider_reported':sums['NON_PROVIDER_OI']+=1;continue
                if k not in panel:sums['CONTRACT_NOT_MATCHED']+=1;continue
                v=panel[k];sums['MATCHED']+=1;sums['EXACT']+=int(v==oi)
                if oi>0 and v>0:ratios.append(v/oi)
                comparisons.append(dict(date=day,boundary=boundary.isoformat(),snapshot=at.isoformat(),expiry=k[0],strike=k[1],side=k[2],instrument_key=k[3],historical_oi=oi,recorded_oi=v,recorded_unit=unit))
        ratios.sort();row=dict(date=day,snapshots_inspected=count,recorded_units=json.dumps(daily_units),recorded_lots=json.dumps(daily_lots),**sums,median_recorded_over_historical=statistics.median(ratios) if ratios else None)
        summaries.append(row);print('RECORDED_METADATA',json.dumps(row),flush=True)
    con.close();session_rows=[];contract_rows=[]
    for k in sorted(allkeys):
        ev=evidence[k];values=sorted({q for q,_ in ev});contract_rows.append(dict(expiry=k[0],strike=k[1],side=k[2],instrument_key=k[3],lot_values=json.dumps(values),status='EXACT_METADATA_MATCH' if len(values)==1 else 'CONFLICT' if values else 'MISSING',sources=json.dumps(sorted({src for _,src in ev})[:10])))
    for r in contract_rows:
        expected=circular_lot(r['expiry']); observed=json.loads(r['lot_values'])
        r['circular_lot']=expected
        r['circular_reference']='NSE/FAOP/70616 (2025-10-03)' if expected else ''
        r['resolved_lot']=expected if expected and (not observed or observed==[expected]) else None
        r['resolution_status']='DIRECT_AND_CIRCULAR' if r['resolved_lot'] and observed else 'CIRCULAR_ONLY' if r['resolved_lot'] else 'CONFLICT_OR_UNREVIEWED'
    resolved={ (r['expiry'],r['strike'],r['side'],r['instrument_key']):r['resolved_lot'] for r in contract_rows }
    for day,ks in sorted(targets.items()):
        counts=Counter('matched' if len({q for q,_ in evidence[k]})==1 else 'conflict' if evidence[k] else 'missing' for k in ks)
        lots={resolved[k] for k in ks}
        session_rows.append(dict(date=day,contracts=len(ks),**{k:counts[k] for k in ('matched','conflict','missing')},resolved_lots=json.dumps(sorted(x for x in lots if x is not None)),lot_status='CIRCULAR_COMPATIBLE' if len(lots)==1 and None not in lots else 'BLOCKED',oi_unit_status='OVERLAP_EVIDENCE_REQUIRED',execution_status='NOT_IMPLEMENTED'))
    out=ROOT/('historical-metadata-v2-'+datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%f'));out.mkdir(parents=True,exist_ok=False)
    for name,rows in [('contract_metadata',contract_rows),('session_metadata',session_rows),('recorded_metadata',summaries),('oi_overlap',comparisons),('scan_errors',errors)]:write(out/(name+'.csv'),rows)
    summary=dict(historical_files=len(files),historical_dates=len(targets),unique_contract_identities=len(allkeys),exact_metadata_contracts=sum(r['status']=='EXACT_METADATA_MATCH' for r in contract_rows),fully_matched_sessions=sum(r['missing']==r['conflict']==0 for r in session_rows),recorded_units=dict(units),oi_overlap_matches=len(comparisons),oi_overlap_exact=sum(r['historical_oi']==r['recorded_oi'] for r in comparisons),local_metadata_files_scanned=scanned,scan_errors=len(errors),historical_oi_unit_status='UNVERIFIED_ACROSS_FULL_COHORT',historical_execution_status='NOT_IMPLEMENTED',output=str(out))
    summary['circular_compatible_sessions']=sum(r['lot_status']=='CIRCULAR_COMPATIBLE' for r in session_rows)
    summary['overlap_by_day']={r['date']:{k:r.get(k,0) for k in ('MATCHED','EXACT','CONTRACT_NOT_MATCHED','SOURCE_CONFLICT','NON_PROVIDER_OI')} for r in summaries if r['date'] in hist}
    write(out/'session_eligibility.csv',session_rows)
    (out/'summary.json').write_text(json.dumps(summary,indent=2));verify();print('FINAL_METADATA_SUMMARY',json.dumps(summary));print('HISTORICAL_METADATA_V2_AUDIT_COMPLETE')
if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--self-test',action='store_true');args=parser.parse_args()
    if args.self_test:selftest()
    else:main()
