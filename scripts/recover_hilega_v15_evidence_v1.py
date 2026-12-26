"""Recover completed NIFTY minutes from local hash-chained evidence.
Optional explicit historical-data GET for 24 December only; no orders or live writes.
"""
from argparse import ArgumentParser
from datetime import date, datetime, time, timedelta
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'backend'))
from market_lab.hilega_rsi_two_route_v1.calendar import (
    IST, UNDERLYING, read_session, validate_rows, session_day, required_sessions)
from market_lab.hilega_rsi_two_route_v1.data import candidates, digest

MODEL = 'HILEGA_MARKET_EVIDENCE_V1'
RECOVER = {date(2026,12,23), date(2026,12,24)}
MAX_LINE = 8*1024*1024

def need(ok, reason):
    if not ok:
        raise ValueError(reason)

def stamp(value):
    t = datetime.fromisoformat(value)
    need(t.tzinfo is not None, 'NAIVE_EVIDENCE_CLOCK')
    return t.astimezone(IST)

def prices(rows, d):
    return validate_rows([dict(timestamp=r['timestamp'],open=r['open'],high=r['high'],
                               low=r['low'],close=r['close'],volume=None) for r in rows], d)

def extract_market(path, d):
    """Replicate E08 completed-boundary selection, checking the full tape chain."""
    start = datetime.combine(d,time(9,15),IST)
    end = datetime.combine(d,time(15,30),IST)
    boundary = start+timedelta(minutes=3)
    previous = '0'*64
    count = 0
    last_clock = None
    refs = {}
    selected = []
    last_rows = []
    forming_open = None
    raw_digest = hashlib.sha256()
    fd = os.open(path,os.O_RDONLY|os.O_NOFOLLOW)
    with os.fdopen(fd,'rb') as f:
        before = os.fstat(f.fileno())
        for raw in iter(lambda:f.readline(MAX_LINE+1),b''):
            need(len(raw)<=MAX_LINE and raw.endswith(b'\n'),'INCOMPLETE_OR_OVERSIZE_EVIDENCE_RECORD')
            raw_digest.update(raw)
            row = json.loads(raw)
            h = row['record_hash']
            body = {k:v for k,v in row.items() if k!='record_hash'}
            count += 1
            need(row['model']==MODEL and row['sequence']==count and
                 row['previous_hash']==previous and digest(body)==h,'MARKET_EVIDENCE_CHAIN_INVALID')
            previous = h
            acquired = stamp(row['acquired_utc'])
            need(last_clock is None or acquired>=last_clock,'MARKET_EVIDENCE_CLOCK_REGRESSION')
            last_clock = acquired
            kind = row['kind']
            if kind=='process_start' or row['status']!='OK' or kind not in ('underlying','option','warmup','contracts'):
                continue
            ref = row.get('response_ref')
            if ref is not None:
                need(ref in refs,'UNSEEN_RESPONSE_REFERENCE')
                response=refs[ref]
                if kind!='underlying':
                    continue
                need(response is not None,'NONUNDERLYING_RESPONSE_REFERENCE')
            else:
                response=row['response']
                ref=digest(response)
                if kind=='underlying':
                    refs[ref]=response
                else:
                    refs.setdefault(ref,None)
            if kind!='underlying' or boundary>end:
                continue
            clock=row['args'].get('now')
            if clock is None:
                continue
            observed=stamp(clock)
            if observed.date()!=d:
                continue
            need(observed<=acquired,'CANDLE_CLOCK_INVALID')
            rows={}
            for r in response:
                t=stamp(r['timestamp'])
                if start<=t<end and t<=observed:
                    need(t not in rows and not t.second and not t.microsecond,'DUPLICATE_OR_UNALIGNED_MINUTE')
                    rows[t]=r
            while boundary<=end and boundary<=observed:
                n=int((boundary-start).total_seconds()//60)
                expected=[start+timedelta(minutes=i) for i in range(n)]
                if not all(t in rows for t in expected) or (boundary<end and boundary not in rows):
                    break
                prefix=[dict(timestamp=t.isoformat(),open=rows[t]['open'],high=rows[t]['high'],
                             low=rows[t]['low'],close=rows[t]['close'],volume=None) for t in expected]
                need(prefix[:len(last_rows)]==last_rows,'COMPLETED_MINUTE_CHANGED_ACROSS_BOUNDARIES')
                if forming_open is not None:
                    need(prefix[len(last_rows)]['open']==forming_open,'FORMING_OPEN_CHANGED_AT_COMPLETION')
                forming_open=rows[boundary]['open'] if boundary<end else None
                last_rows=prefix
                selected.append(dict(boundary=boundary.isoformat(),sequence=count,record_hash=h))
                boundary+=timedelta(minutes=3)
        after=os.fstat(f.fileno())
    current=path.stat()
    need((before.st_dev,before.st_ino,before.st_size,before.st_mtime_ns)==
         (after.st_dev,after.st_ino,after.st_size,after.st_mtime_ns)==
         (current.st_dev,current.st_ino,current.st_size,current.st_mtime_ns),'MARKET_EVIDENCE_CHANGED')
    need(len(selected)==125 and len(last_rows)==375,
         f'MARKET_EVIDENCE_INCOMPLETE:{d}:boundaries={len(selected)}:minutes={len(last_rows)}')
    return prices(last_rows,d), dict(source=str(path),record_count=count,chain_tip=previous,
                                    file_sha256=raw_digest.hexdigest(),boundaries=selected)

def historical_rows(raw, d):
    body = json.loads(raw)
    need(body.get('status') == 'success', 'HISTORICAL_RESPONSE_NOT_SUCCESS')
    candles = body['data']['candles']
    need(isinstance(candles, list) and all(isinstance(r, list) and len(r) == 7
         for r in candles), 'HISTORICAL_CANDLE_FORMAT_INVALID')
    # Upstox returned nine post-close minutes for this specific date.
    # Discard only that reviewed extension, never pad or repair the trading grid.
    end = datetime.combine(d,time(15,30),IST)
    allowed_extra = {end+timedelta(minutes=i) for i in range(9)} if d==date(2026,12,24) else set()
    seen = set()
    regular = []
    for r in candles:
        t = stamp(r[0])
        need(t not in seen, 'HISTORICAL_DUPLICATE_TIMESTAMP')
        seen.add(t)
        if t in allowed_extra:
            continue
        regular.append(dict(zip(('timestamp','open','high','low','close','volume'),r[:6])))
    return validate_rows(regular, d)

def fetch_dec24(live, d):
    import httpx
    from dotenv import dotenv_values
    from urllib.parse import quote
    need(d == date(2026,12,24), 'HISTORICAL_DATE_NOT_APPROVED')
    token = os.getenv('UPSTOX_ACCESS_TOKEN') or dotenv_values(live/'.env').get('UPSTOX_ACCESS_TOKEN')
    need(bool(token), 'UPSTOX_ACCESS_TOKEN_MISSING')
    url = 'https://api.upstox.com/v3/historical-candle/'+quote(UNDERLYING,safe='')+'/minutes/1/'+str(d)+'/'+str(d)
    try:
        with httpx.Client(timeout=30, follow_redirects=False, trust_env=False) as client:
            response = client.get(url, headers={'Authorization':'Bearer '+token,'Accept':'application/json'})
    except httpx.HTTPError as exc:
        raise ValueError('HISTORICAL_GET_FAILED:'+type(exc).__name__) from None
    need(response.status_code == 200, 'HISTORICAL_HTTP_'+str(response.status_code))
    raw = response.content
    rows = historical_rows(raw,d)
    return rows, dict(source='UPSTOX_HISTORICAL_V3', endpoint=url, fetched_at=datetime.now(IST).isoformat(),
                      file_sha256=hashlib.sha256(raw).hexdigest(),
                      causal_live_continuity=False, candle_count=len(rows),
                      provider_candle_count=len(json.loads(raw)['data']['candles']),
                      excluded_postclose_count=len(json.loads(raw)['data']['candles'])-len(rows)), raw


def verify_ledger(report, d, expected):
    """Validate completed ledger identity, chain and final candle prefix."""
    status=json.loads((report/'STATUS.json').read_text())
    need(status['session']==str(d) and status['status']=='SESSION_REVIEW_COMPLETE' and
         status.get('all_boundaries_observed') is True and status.get('observation_only') is True and
         status.get('broker_execution_enabled') is False,'E08_REPORT_NOT_FINAL_SAFE')
    model=status['models']['combined-20-20']
    path=report/'combined-20-20/e08-independent-review.sqlite3'
    need(path.is_file() and not path.is_symlink(),'E08_LEDGER_MISSING')
    with sqlite3.connect(path.resolve().as_uri()+'?mode=ro',uri=True) as db:
        db.execute('PRAGMA query_only=ON')
        db.execute('BEGIN')
        need(db.execute('PRAGMA application_id').fetchone()[0]==0x45303843,'E08_LEDGER_ID_INVALID')
        meta=json.loads(db.execute('SELECT value FROM review_meta WHERE id=1').fetchone()[0])
        need(meta['session']==str(d) and meta['model']=='HILEGA_E08_INDEPENDENT_COMBINED_REVIEW_V1','E08_LEDGER_SESSION_INVALID')
        tip=digest(meta)
        count=0
        boundaries=[]
        final=None
        for n,body,h in db.execute('SELECT seq,body,hash FROM review_events ORDER BY seq'):
            row=json.loads(body)
            count+=1
            need(n==count==row['seq'] and row['previous_hash']==tip and digest(row)==h,'E08_LEDGER_CHAIN_INVALID')
            tip=h
            inp=row['input']
            if inp['kind']=='BOUNDARY':
                boundaries.append(stamp(inp['boundary']))
                final=inp['minutes']
        need(count==model['ledger_sequence'] and tip==model['ledger_hash'],'E08_LEDGER_STATUS_TIP_MISMATCH')
    start=datetime.combine(d,time(9,15),IST)
    need(boundaries==[start+timedelta(minutes=i*3) for i in range(1,126)],'E08_LEDGER_BOUNDARY_GRID_INVALID')
    need(prices(final,d)==expected,'E08_LEDGER_MARKET_CANDLES_DIVERGE')
    return dict(report=str(report),records=count,chain_tip=tip,candle_parity=375)

def main():
    p=ArgumentParser(description=__doc__)
    p.add_argument('--repo',type=Path,required=True)
    p.add_argument('--output-root',type=Path,required=True)
    p.add_argument('--e08-dec23-report',type=Path,required=True)
    p.add_argument('--fetch-dec24-historical',action='store_true',help='Allow one read-only Upstox historical candles GET if local tape has no completed boundaries')
    a=p.parse_args()
    live=a.repo.resolve();out=a.output_root.resolve()
    need(out!=live and live not in out.parents and not out.exists(),'OUTPUT_MUST_BE_NEW_AND_OUTSIDE_LIVE')
    start,end=date(2026,11,1),date(2026,12,24)
    sessions=[start+timedelta(days=i) for i in range((end-start).days+1)
              if session_day(start+timedelta(days=i))]
    need(len(sessions)==38,'SESSION_COUNT_INVALID')
    days=sorted(set(sessions).union(*(required_sessions(d) for d in sessions)))
    recovered={}
    provider_raw=None
    # Fail before writing a partial qualification root.
    for d in days:
        if d in RECOVER:
            source=live/'data/live-observation/hilega-directional-market-evidence-v1'/(str(d)+'.jsonl')
            try:
                rows,proof=extract_market(source,d)
            except ValueError as exc:
                if (not a.fetch_dec24_historical or d!=date(2026,12,24) or
                    str(exc)!=f'MARKET_EVIDENCE_INCOMPLETE:{d}:boundaries=0:minutes=0'):
                    raise
                rows,proof,provider_raw=fetch_dec24(live,d)
                proof['local_tape_sha256']=hashlib.sha256(source.read_bytes()).hexdigest()
                proof['local_tape_completed_boundaries']=0
            if d==date(2026,12,23):
                proof['e08_ledger']=verify_ledger(a.e08_dec23_report.resolve(),d,rows)
            print('RECOVERED_VERIFIED_SESSION',d,len(rows),proof.get('chain_tip',proof['file_sha256']),flush=True)
        else:
            for path in candidates(live,d):
                try:
                    rows=read_session(path,d)
                except (ValueError,KeyError,TypeError,OSError):
                    continue
                proof=dict(source=str(path),file_sha256=hashlib.sha256(path.read_bytes()).hexdigest())
                break
            else:
                raise ValueError('ADDITIONAL_MISSING_VERIFIED_SESSION:'+str(d))
        recovered[d]=(rows,proof)
    out.mkdir(mode=0o700)
    target=out/'data/historical-evidence/hilega-rsi-two-route-v1/inputs'
    target.mkdir(parents=True)
    manifest={}
    for d,(rows,proof) in recovered.items():
        manifest[str(d)]=dict(proof,rows_sha256=digest(rows))
        (target/(str(d)+'.json')).write_text(json.dumps(dict(model='HILEGA_ISOLATED_EVIDENCE_COPY_V1',
            session_date=str(d),underlying=UNDERLYING,candles=rows),allow_nan=False))
        need(read_session(target/(str(d)+'.json'),d)==rows,'STAGED_EVIDENCE_PARITY_FAILED')
    if provider_raw is not None:
        (out/'UPSTOX-2026-12-24-response.json').write_bytes(provider_raw)
    (out/'RECOVERY-MANIFEST.json').write_text(json.dumps(manifest,indent=2,allow_nan=False))
    print('ALL_38_SESSIONS_AND_WARMUP_READY',len(days),'input_days',digest(manifest),flush=True)

if __name__=='__main__':
    main()
