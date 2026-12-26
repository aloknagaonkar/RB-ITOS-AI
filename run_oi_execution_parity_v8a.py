#!/usr/bin/env python3
"""Research only. Historical candle execution adapter + 41-session base-route pilot.
No orders/network/source changes. Reuse frozen candidate generation, not fake quotes.
Historical results are exploratory; not exact H04 parity or all 69 configurations.
"""
import argparse, csv, hashlib, json, math, traceback
from bisect import bisect_right
from collections import Counter, defaultdict
from datetime import datetime, date, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

IST=ZoneInfo('Asia/Kolkata')
ROOT=Path('data/research/hilega-oi-v1')
FREEZE=ROOT/'frozen-six-regression-v1-20261213T163931180089/freeze_manifest.json'
META=ROOT/'historical-metadata-v2-20261214T140823657574'
H04=ROOT/'historical-resolution-h04-v1-20261214T051341009913'
MIN=timedelta(minutes=1)
COST=100
MODELS={'HE01':(0,0.0),'HE02':(0,0.5),'HE03':(1,0.5)}
# (extra execution minutes, premium points per side). HE01 still deducts COST.
PILOT = [
    ('2025-12-30', '2025-12-29', '2025-12-30'),
    ('2026-01-01', '2025-12-31', '2026-01-06'),
    ('2026-01-05', '2026-01-02', '2026-01-06'),
    ('2026-01-30', '2026-01-29', '2026-02-03'),
    ('2026-03-20', '2026-03-19', '2026-03-24'),
    ('2026-04-17', '2026-04-16', '2026-04-21'),
    ('2026-04-27', '2026-04-24', '2026-04-28'),
    ('2026-05-05', '2026-05-04', '2026-05-05'),
    ('2026-05-07', '2026-05-06', '2026-05-12'),
    ('2026-05-15', '2026-05-14', '2026-05-19'),
    ('2026-05-19', '2026-05-18', '2026-05-19'),
    ('2026-05-21', '2026-05-20', '2026-05-26'),
    ('2026-05-22', '2026-05-21', '2026-05-26'),
    ('2026-06-01', '2026-05-29', '2026-06-02'),
    ('2026-06-02', '2026-06-01', '2026-06-02'),
    ('2026-06-04', '2026-06-03', '2026-06-09'),
    ('2026-06-05', '2026-06-04', '2026-06-09'),
    ('2026-06-11', '2026-06-10', '2026-06-16'),
    ('2026-06-16', '2026-06-15', '2026-06-16'),
    ('2026-06-18', '2026-06-17', '2026-06-23'),
    ('2026-06-22', '2026-06-19', '2026-06-23'),
    ('2026-06-25', '2026-06-24', '2026-06-30'),
    ('2026-06-29', '2026-06-25', '2026-06-30'),
    ('2026-06-30', '2026-06-29', '2026-06-30'),
    ('2026-07-09', '2026-07-08', '2026-07-14'),
    ('2026-07-14', '2026-07-13', '2026-07-14'),
    ('2026-07-16', '2026-07-15', '2026-07-21'),
    ('2026-07-20', '2026-07-17', '2026-07-21'),
    ('2026-07-21', '2026-07-20', '2026-07-21'),
    ('2026-07-28', '2026-07-27', '2026-07-28'),
    ('2026-07-30', '2026-07-29', '2026-08-04'),
    ('2026-08-06', '2026-08-05', '2026-08-11'),
    ('2026-08-10', '2026-08-07', '2026-08-11'),
    ('2026-08-13', '2026-08-12', '2026-08-18'),
    ('2026-08-14', '2026-08-13', '2026-08-18'),
    ('2026-08-17', '2026-08-14', '2026-08-18'),
    ('2026-08-21', '2026-08-20', '2026-08-25'),
    ('2026-08-25', '2026-08-24', '2026-08-25'),
    ('2026-08-27', '2026-08-26', '2026-09-01'),
    ('2026-08-28', '2026-08-27', '2026-09-01'),
    ('2026-09-04', '2026-09-03', '2026-09-08'),
]

def dt(x):
    t=datetime.fromisoformat(str(x).replace('Z','+00:00'))
    if t.tzinfo is None:raise ValueError('NAIVE_TIMESTAMP')
    return t.astimezone(IST)

def read(path):
    with Path(path).open(newline='') as f:return list(csv.DictReader(f))

def write(path,rows):
    rows=list(rows); fields=list(dict.fromkeys(k for r in rows for k in r))
    with Path(path).open('w',newline='') as f:
        if fields:
            w=csv.DictWriter(f,fieldnames=fields);w.writeheader();w.writerows(rows)

def dump(path,obj):Path(path).write_text(json.dumps(obj,indent=2,default=str,allow_nan=False)+'\n')

def sha(path):return hashlib.sha256(Path(path).read_bytes()).hexdigest()

def verify():
    hs=json.loads(FREEZE.read_text())['sha256'];assert len(hs)==88
    for p,h in hs.items():assert sha(p)==h,('FROZEN_DRIFT',p)
    print('FROZEN_INTEGRITY_PASS 88',flush=True)

def number(x,positive=False):
    if isinstance(x,bool):raise ValueError('BOOL_NUMBER')
    v=float(x)
    if not math.isfinite(v) or v<0 or (positive and v==0):raise ValueError('BAD_NUMBER')
    return v

def ohlc(r):
    o,h,l,c=(number(r[k],True) for k in ('open','high','low','close'))
    if not l<=min(o,c)<=max(o,c)<=h:raise ValueError('BAD_OHLC')
    return o,h,l,c

def option_open(frame,key,side):
    """Historical open only; no use of current-bar high/low/close or volume for fills."""
    return frame['opens'].get(key)

def simulate_one(signal,frames,clocks,lot_for,price,model='HE01',recorded=False):
    """E08 only. Trigger sampled spot stop/trail, fill on strictly later observation.
    Mandatory scheduled 15:14 exit uses the first available observation in that minute.
    For historical data that is a 15:14 open proxy, not the original subminute bid.
    Missing scheduled entry is rejected, missing exit stays pending until cutoff.
    """
    extra,slip=MODELS[model]; available=dt(signal['available_at']); side=signal['side']
    assert side in ('CE','PE') and len(frames)==len(clocks)
    direction=1 if side=='CE' else -1
    cutoff=available.replace(hour=15,minute=14,second=0,microsecond=0);deadline=cutoff+MIN
    opening=available.replace(hour=9,minute=45,second=0,microsecond=0)
    def reject(reason):return [],Counter({reason:1})
    # Strictly later than evidence availability, even on exact minute boundaries.
    earliest=available+extra*MIN;j=bisect_right(clocks,earliest)
    if j>=len(frames):return reject('NO_NEXT_OBSERVATION')
    e=frames[j];at=e['time']
    if at>=cutoff:return reject('W01_ENTRY_CUTOFF')
    if signal['setup'][3:5]=='05' and at>=opening:return reject('OPENING_CUTOFF')
    if at-earliest>timedelta(seconds=90 if recorded else 60):return reject('ENTRY_DATA_DELAY')
    strikes=[k for k,s in e['catalog'] if s==side]
    if not strikes:return reject('NO_ATM_CONTRACT')
    strike=min(strikes,key=lambda k:(abs(k-e['spot']),k));key=e['catalog'][strike,side]
    quantity=lot_for(e,key)
    if quantity not in (65,75):return reject('UNEXPECTED_LOT_SIZE')
    raw=price(e,key,'BUY')
    if raw is None or raw<=0:return reject('INVALID_ENTRY_QUOTE')
    entry=raw+slip;entry_spot=e['spot'];risk=direction*(entry_spot-float(signal['stop']))
    if risk<=0:return reject('STOP_ALREADY_BREACHED')
    mark=price(e,key,'SELL');peak=worst=(max(0.0,mark-slip)-entry) if mark is not None else 0.0
    mfe=mae=0.0;pending=None;trigger=None;quality=mark is None;last=at
    for m in frames[j+1:]:
        now=m['time']
        if now>=deadline:break
        if now-last>timedelta(seconds=90 if recorded else 60):quality=True
        last=now;move=direction*(m['spot']-entry_spot);mfe=max(mfe,move);mae=min(mae,move)
        mark=price(m,key,'SELL')
        if mark is None or mark<=0:quality=True;mark=None
        else:
            mark=max(0.0,mark-slip);peak=max(peak,mark-entry);worst=min(worst,mark-entry)
        mandatory=now>=cutoff
        if mandatory and pending is None:pending='W01_MANDATORY_EXIT';trigger=cutoff
        # At scheduled cutoff, liquidate even if a delayed stop/trail is pending.
        executable=mandatory or (pending is not None and now>trigger+extra*MIN)
        if executable and mark is not None:
            points=mark-entry;gross=round(points*quantity,2)
            return [dict(**signal,rr='E08',entry_time=at.isoformat(),entry_spot=entry_spot,
                strike=strike,expiry=e['expiry'],instrument_key=key[3] if isinstance(key,tuple) else key,
                quantity=quantity,entry_ask=round(entry,6),entry_price_model=round(entry,6),
                initial_risk_spot=round(risk,2),target_spot=None,exit_time=now.isoformat(),
                exit_spot=m['spot'],exit_bid=round(mark,6),exit_price_model=round(mark,6),
                exit_reason=pending,exit_trigger_at=trigger.isoformat(),nifty_points=round(move,2),
                spot_mfe=round(mfe,2),spot_mae=round(mae,2),premium_points=round(points,6),
                peak_pnl=round(peak*quantity,2),worst_pnl=round(worst*quantity,2),
                giveback=round((peak-points)*quantity,2),gross_pnl=gross,modelled_net_pnl=round(gross-COST,2),
                execution_model=model,entry_delay_seconds=(at-available).total_seconds(),
                exit_delay_seconds=(now-trigger).total_seconds(),
                data_quality='GAP_OR_MISSING_QUOTE' if quality else 'MINUTE_SAMPLED_EXECUTION',
                execution_source='RECORDED_QUOTE_DOWNSAMPLE' if recorded else 'HISTORICAL_CANDLE_OPEN_PROXY')],Counter()
        if pending is None:
            if move<=-risk:pending='STOP_LOSS';trigger=now
            elif mfe>=40 and move<=mfe-20:pending='E08_SPOT_TRAILING';trigger=now
    return reject('MISSING_SESSION_CLOSE_QUOTE')

def resolve_anchor(chain,spot,stored):
    """Accept only exact midpoint ties; never alter spot or stored source."""
    nearest=min(chain,key=lambda k:(abs(k-spot),k))
    if nearest==stored:return nearest,'EXACT'
    if stored in chain and stored-nearest==50 and abs(stored-spot)==abs(nearest-spot)==25:
        return nearest,'MIDPOINT_TIE_LOWER'
    raise ValueError(('NON_TIE_ATM_MISMATCH',spot,stored,nearest))

def selftest():
    start=dt('2026-01-05T09:15:00+05:30');key=('2026-01-06',24000.0,'CE','NSE_FO|1')
    def frames(spots,prices=None,base=start):
        return [dict(time=base+i*MIN,spot=s,catalog={(24000.0,'CE'):key},opens={key:(prices or [100]*len(spots))[i]} if (prices or [100]*len(spots))[i] is not None else {},expiry=key[0]) for i,s in enumerate(spots)]
    def run(fs,signal=None,model='HE01',q=65):
        s=signal or dict(available_at=fs[0]['time'].isoformat(),setup='OI-03_BREAKOUT_RETEST',side='CE',stop=23990)
        return simulate_one(s,fs,[f['time'] for f in fs],lambda f,k:q,option_open,model)
    f=frames([24000,24000,24045,24024,24020]);t,r=run(f);assert not r and t[0]['exit_reason']=='E08_SPOT_TRAILING' and t[0]['entry_time']==f[1]['time'].isoformat() and t[0]['exit_time']==f[4]['time'].isoformat()
    assert t[0]['exit_trigger_at']==f[3]['time'].isoformat() and t[0]['spot_mfe']==45
    t,r=run(frames([24000,24000,23989,23987]),q=75);assert t[0]['quantity']==75 and t[0]['exit_reason']=='STOP_LOSS'
    t,r=run(f,model='HE02');assert t[0]['gross_pnl']==-65 and t[0]['modelled_net_pnl']==-165
    t,r=run(frames([24000,24000,24000,24045,24024,24022,24021]),model='HE03');assert t[0]['entry_delay_seconds']==120 and t[0]['exit_delay_seconds']==120
    t,r=run(frames([24000,24000,23989,23987,23985],[100,100,100,None,95]));assert t[0]['exit_delay_seconds']==120 and t[0]['data_quality']=='GAP_OR_MISSING_QUOTE'
    t,r=run(frames([24000,24000,23989,23987],[100,100,100,None]));assert not t and r['MISSING_SESSION_CLOSE_QUOTE']==1
    t,r=run(f,q=50);assert not t and r['UNEXPECTED_LOT_SIZE']==1
    t,r=run(frames([24000,24000,24000],base=dt('2026-01-05T15:12:00+05:30')));assert t[0]['exit_reason']=='W01_MANDATORY_EXIT' and t[0]['exit_time'].endswith('15:14:00+05:30')
    t,r=run(frames([24000,24000],base=dt('2026-01-05T15:13:00+05:30')));assert r['W01_ENTRY_CUTOFF']==1
    f=frames([24000,24000,24000],base=dt('2026-01-05T09:44:00+05:30'));t,r=run(f,dict(available_at=f[0]['time'].isoformat(),setup='OI-05E',side='CE',stop=23990));assert r['OPENING_CUTOFF']==1
    f=frames([24000,24000,24000],[100,None,100]);t,r=run(f);assert r['INVALID_ENTRY_QUOTE']==1
    assert resolve_anchor({24000:{},24050:{}},24025,24050)==(24000,'MIDPOINT_TIE_LOWER')
    assert resolve_anchor({24000:{},24050:{}},24025,24000)==(24000,'EXACT')
    assert resolve_anchor({24000:{},24050:{}},24026,24050)==(24050,'EXACT')
    for spot,stored in [(24024,24050),(24026,24000),(24025,24100)]:
        try:resolve_anchor({24000:{},24050:{}},spot,stored)
        except ValueError:pass
        else:raise AssertionError('NON_TIE_ACCEPTED')
    print('SELFTEST_PASS 17',flush=True)

def main(args):
    # Imports only after standalone tests; use installed research files as-is.
    import run_oi_historical_metadata_v2 as md
    import run_oi_expanded_frozen_six_v1 as a
    from market_lab.hilega_rsi_two_route_v1 import calendar
    from market_lab.hilega_rsi_two_route_v1.data import load
    p,t,v,comb=a.p,a.t,a.v,a.comb
    verify(); assert len(PILOT)==41 and len({x[0] for x in PILOT})==41
    out=ROOT/('execution-parity-v8a-'+datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%f'));out.mkdir()
    print('OUTPUT',out,flush=True)
    inputs={}
    def track(path):
        path=Path(path);key=str(path)
        if key not in inputs:inputs[key]=sha(path)
        return path
    for path in (Path(__file__),FREEZE,META/'contract_metadata.csv',META/'session_eligibility.csv',META/'summary.json',Path(md.__file__),Path(t.__file__),Path(p.__file__),Path(v.__file__),Path(comb.__file__),Path(t.tf.__file__),Path(t.h.__file__),Path(t.mtf.__file__),Path(t.cov.__file__),Path(t.st.__file__),Path(t.opt.__file__),Path(a.w2.__file__),Path(calendar.__file__)):
        track(path)
    meta=json.loads((META/'summary.json').read_text());assert meta['oi_overlap_matches']==62236 and meta['circular_compatible_sessions']==186
    lots={};lot_sources={}
    for r in read(META/'contract_metadata.csv'):
        k=md.identity(r['expiry'],r['strike'],r['side'],r['instrument_key'])
        if r['resolved_lot'] and r['resolution_status'] in ('DIRECT_AND_CIRCULAR','CIRCULAR_ONLY'):
            q=int(r['resolved_lot']);assert q==md.circular_lot(k[0]);lots[k]=q;lot_sources[k]=r['resolution_status']
    eligible={r['date'] for r in read(META/'session_eligibility.csv') if r['lot_status']=='CIRCULAR_COMPATIBLE'}
    rawfiles=defaultdict(list);posfiles=defaultdict(list)
    for f in Path('data').glob('historical-option-ohlc-cache*/*.json'):
        bits=f.stem.split('__')
        if len(bits)==4:rawfiles[bits[1],bits[2]].append(f)
    for f in Path('data').glob('historical-positioning-cache*/*.json'):
        bits=f.stem.split('__')
        if len(bits)==4:posfiles[bits[1],bits[2]].append(f)
    def locate(files,day,expiry):
        found=files[day,expiry];assert len(found)==1,('SOURCE_NOT_UNIQUE',day,expiry,[str(f) for f in found]);return track(found[0])
    def payload(path,day,expiry):
        obj=json.loads(path.read_text());obj=obj.get('session',obj)
        assert obj['session_date']==day and obj['expiry']==expiry,('SOURCE_IDENTITY',path)
        return obj['rows']
    def option_panel(day,expiry):
        path=locate(rawfiles,day,expiry);bytime=defaultdict(dict);invalid=0
        for r in payload(path,day,expiry):
            try:
                at=dt(r['timestamp']);assert r['session_date']==day and r['expiry']==expiry
                if str(at.date())!=day or at.second or at.microsecond or not '09:15'<=at.strftime('%H:%M')<='15:29':raise ValueError('OUTSIDE')
                k=md.identity(expiry,r['strike'],r['side'],r['instrument_key']);assert k[2] in ('CE','PE') and k[3].startswith('NSE_FO|') and len(k[3].split('|'))==2
                value=(*ohlc(r),number(r['open_interest']))
            except (ValueError,TypeError,KeyError):invalid+=1;continue
            if k in bytime[at] and bytime[at][k]!=value:raise ValueError(('OPTION_SOURCE_CONFLICT',day,at,k))
            bytime[at][k]=value
        return bytime,invalid
    def previous_panel(day,expiry):
        result={};conflict=set()
        def add(k,v):
            if k in result and result[k]!=v:conflict.add(k)
            else:result[k]=v
        for f in rawfiles[day,expiry]:
            for r in payload(track(f),day,expiry):
                try:
                    if dt(r['timestamp'])!=dt(day+'T15:29:00+05:30') or r['session_date']!=day or r['expiry']!=expiry:continue
                    k=md.identity(expiry,r['strike'],r['side'],r['instrument_key']);v=number(r['open_interest'])
                    if k[2] not in ('CE','PE') or len(k[3].split('|'))!=2:continue
                    add(k,v)
                except (ValueError,TypeError,KeyError):continue
        for f in sorted(Path('data/historical-evidence/historical-oi-build',day).glob('positioning*.csv')):
            for r in read(track(f)):
                if r.get('session_date')!=day or r.get('expiry')!=expiry:continue
                try:
                    if dt(r['timestamp'])!=dt(day+'T15:29:00+05:30'):continue
                    for s,pre in [('CE','ce'),('PE','pe')]:
                        if not r.get(pre+'_instrument_key'):continue
                        k=md.identity(expiry,r['strike'],s,r[pre+'_instrument_key'])
                        if len(k[3].split('|'))!=2:continue
                        try:add(k,number(r[pre+'_open_interest']))
                        except (ValueError,TypeError):pass
                except (ValueError,TypeError,KeyError):continue
        for k in conflict:result.pop(k,None)
        return result,len(conflict)
    def price_rows(day):
        d=date.fromisoformat(day);rr=calendar.validate_rows(load(Path.cwd(),d,source=None),d)
        assert len(rr)==375 and all(str(dt(r['timestamp']).date())==day for r in rr)
        # Hash exact normalized inputs actually consumed, independent of loader path.
        return rr
    def prepare(day,previous,expiry,folder):
        assert day in eligible
        start=dt(day+'T09:15:00+05:30');clock=[start+i*MIN for i in range(375)]
        native=price_rows(day);warm0=price_rows(previous);warm=a.w2.trim(warm0)
        assert [dt(r['timestamp']) for r in native]==clock
        dump(folder/'normalized_price_input.json',dict(current=native,previous=warm0,used_previous=warm))
        write(folder/'direct_candles.csv',[dict(r,available_at=(dt(r['timestamp'])+MIN).isoformat()) for r in native])
        raw,invalid=option_panel(day,expiry);prev,conflicts=previous_panel(previous,expiry)
        position=defaultdict(list)
        for r in payload(locate(posfiles,day,expiry),day,expiry):position[dt(r['timestamp'])].append(r)
        assert set(position)==set(clock) and set(raw)==set(clock)
        snaps=[];levels={};frames=[];coverage=[];last_catalog={};anchor_audit=[]
        for i,(at,bar) in enumerate(zip(clock,native)):
            rr=position[at];assert len(rr)==11
            spot=number(rr[0]['spot'],True);atm=number(rr[0]['moving_atm'],True)
            panel=raw[at];bystrike=defaultdict(dict);identities={};prior={}
            for k,values in panel.items():
                pair=(k[1],k[2]);assert pair not in identities,('MULTIPLE_CONTRACTS',day,at,pair)
                identities[pair]=k;bystrike[k[1]][k[2]]=values[4]
            chain={k:dict(pair) for k,pair in bystrike.items() if set(pair)=={'CE','PE'}}
            current={};matched=0
            for r in rr:
                assert r['expiry']==expiry and r['session_date']==day and number(r['spot'],True)==spot and number(r['moving_atm'],True)==atm
                strike=number(r['strike'],True)
                for s,pre in [('CE','ce'),('PE','pe')]:
                    k=md.identity(expiry,strike,s,r[pre+'_instrument_key']);assert k in panel,('ATM5_RAW_MISSING',day,at,k)
                    assert panel[k][4]==number(r[pre+'_open_interest']) and panel[k][3]==number(r[pre+'_close'],True),('ATM5_SOURCE_PARITY',day,at,k)
                    current[strike,s]=k;matched+=int(k in prev)
            assert len(current)==22 and {k for k,s in current}=={atm+50*j for j in range(-5,6)}
            try:canonical,anchor_status=resolve_anchor(chain,spot,atm)
            except ValueError as err:
                anchor_audit.append(dict(date=day,timestamp=at.isoformat(),spot=spot,stored_atm=atm,engine_atm=min(chain,key=lambda k:(abs(k-spot),k)),status='NON_TIE_BLOCKED'))
                write(folder/'anchor_audit.csv',anchor_audit)
                raise ValueError((day,at.isoformat(),str(err))) from err
            if anchor_status!='EXACT':
                anchor_audit.append(dict(date=day,timestamp=at.isoformat(),spot=spot,stored_atm=atm,engine_atm=canonical,status=anchor_status))
                write(folder/'anchor_audit.csv',anchor_audit)
            required={canonical+50*j for j in range(-5,6)}
            canonical_complete=required<=chain.keys()
            canonical_prior=sum(identities.get((strike,side)) in prev for strike in required for side in ('CE','PE'))
            if not canonical_complete or canonical_prior!=22:
                raise ValueError(('CANONICAL_ATM5_INCOMPLETE',day,at.isoformat(),canonical,canonical_prior))
            for pair,k in identities.items():
                if pair[0] in chain and k in prev:prior[pair]=(k[3],prev[k])
            # Full available paired raw chain for structure; continuity retains actual
            # previous OI/identity and chain-key equality, never zero-fills missing OI.
            # ATM5 is required here; wider coverage differences remain explicit.
            valid=matched==22 and canonical_complete and canonical_prior==22
            oid=i+1;levels[oid]=chain;snaps.append(dict(at=at+MIN,oid=oid,spot=spot,chain=chain,prev=prior,unit='HISTORICAL_RAW_UNSCALED_PROVISIONAL',valid=valid))
            frames.append(dict(time=at,spot=float(bar['open']),catalog=last_catalog,opens={k:x[0] for k,x in panel.items()},expiry=expiry))
            # Only contracts known from completed previous minute may be selected.
            last_catalog={pair:k for pair,k in identities.items() if pair[0] in chain}
            coverage.append(dict(date=day,boundary=(at+MIN).isoformat(),atm=canonical,stored_atm=atm,anchor_status=anchor_status,canonical_atm5_prior_matched=canonical_prior,paired_strikes=len(chain),prior_contracts=len(prior),atm5_prior_matched=matched,valid=valid,full_atm10=all(canonical+50*j in chain for j in range(-10,11))))
        write(folder/'coverage.csv',coverage)
        return frames,levels,snaps,warm,start,dict(date=day,expiry=expiry,previous_session=previous,raw_invalid_rows=invalid,previous_conflicts=conflicts,valid_atm5_minutes=sum(x['valid'] for x in coverage),full_atm10_minutes=sum(x['full_atm10'] for x in coverage),warmup_rows=len(warm),midpoint_ties=sum(x['anchor_status']!='EXACT' for x in coverage),price_input_sha256=sha(folder/'normalized_price_input.json'))
    # Initialize the exact existing frozen candidate engine in a NEW output folder.
    # No original script/source file is rewritten. Its original simulator is not used
    # in the historical branch; combined lifecycle delegates to the adapter.
    ns,source,original=v.init_engine(out,p.ds.CONTROL[0],'frozen-pilot-template')
    template=out/('frozen-pilot-template-'+p.ds.CONTROL[0])/'frozen_engine_prefix.py'
    track(template)
    cases=[(*c[:4],'ATM5',*c[5:]) for c in t.CASES if c[0] in ('F11','F12','F14')]
    assert len(cases)==3 and all(c[3]=='M01' for c in cases)
    dump(out/'rules.json',dict(scope='41-session historical adapter pilot, existing H04 ATM5 base F11/F12/F14 only; not final K/Q/P/C strategy backtest or exact H04 parity',pilot=PILOT,cases=cases,models=MODELS,cost_per_round_trip=COST,signal_availability='historical candle timestamp + 60 seconds assumed; no acquisition proof',oi_unit='raw unscaled provisional; seven September overlaps support scale only',structure='all available current paired raw strikes, not guaranteed recorded ATM10 equivalence',continuity='existing chain-key/previous-OI equality, actual matched previous OI only, require ATM5; no imputation',execution='strictly later candle open, previous completed candle catalog; spot open sampled stop/trail; exit strictly later open; mandatory 15:14 open proxy; no actual bid/ask or intraminute order path',HE03='additional one minute on entry and triggered exits, mandatory cutoff overrides',anchor_policy='exact midpoint ties only; lower strike; full canonical ATM5 and prior coverage required',production_changes=False))
    old=ROOT/'historical-execution-adapter-v1-20261214T150831814439'
    baseline=read(track(old/'daily.csv'))
    assert len(baseline)==270
    original_replay=comb.replay;daily=[];trades=[];decisions=[];preflight=[];blocked=[];cal=[]
    def save():
        for name,rr in [('daily',daily),('trades',trades),('decisions',decisions),('preflight',preflight),('blocked',blocked),('recorded_execution_comparison',cal)]:write(out/(name+'.csv'),rr)
    selected=PILOT[:args.limit] if args.limit else PILOT
    for day,previous,expiry in selected:
        folder=out/day;folder.mkdir()
        try:
            frames,levels,snaps,warm,ready,audit=prepare(day,previous,expiry,folder);preflight.append(audit)
        except (AssertionError,ValueError,KeyError,TypeError,OSError) as err:
            blocked.append(dict(date=day,test_id='ALL',reason=repr(err),trace=traceback.format_exc(limit=4)));print('PILOT_DAY_BLOCKED',day,repr(err),flush=True);save();continue
        clocks=[x['time'] for x in frames]
        ns.update(DATE=day,PREV_DATE=previous,EXPECTED_EXPIRY=expiry,market=frames,levels=levels,times=clocks)
        for case in cases:
            fid=case[0]; captured=[]
            def capture(env,signals,mode):
                assert mode=='M01';captured.append(len(signals));first=None
                for model in MODELS:
                    def sim(ss,rr):
                        assert len(ss)==1 and rr=='E08'
                        tt,rs=simulate_one(ss[0],frames,clocks,lambda frame,key:lots.get(key),option_open,model)
                        for tr in tt:
                            kk=md.identity(tr['expiry'],tr['strike'],tr['side'],tr['instrument_key']);tr['lot_source']=lot_sources[kk]
                        return tt,rs
                    tt,rs,dd=original_replay(dict(times=clocks,simulate=sim),signals,mode)
                    assert all(dt(x['exit_time'])<dt(y['entry_time']) for x,y in zip(tt,tt[1:]))
                    tags=dict(date=day,test_id=fid+'_H04_BASE_HISTORICAL',model=model)
                    daily.append(dict(**tags,signals=len(signals),unresolved=rs.get('MISSING_SESSION_CLOSE_QUOTE',0)+rs.get('NO_VALID_EXIT_QUOTE',0),rejected=json.dumps(dict(rs)),**t.opt.metrics(tt)))
                    trades.extend(dict(**tags,**tr) for tr in tt);decisions.extend(dict(**tags,**d) for d in dd)
                    if first is None:first=(tt,rs,dd)
                return first
            checkpoint=(len(daily),len(trades),len(decisions))
            comb.replay=capture
            try:
                t.run_case(ns,source,case,day,folder,{'date':day},frames,levels,snaps,warm,ready,False,original)
                assert len(captured)==1,('CAPTURE_COUNT',captured)
            except (AssertionError,ValueError,KeyError,TypeError,IndexError,RuntimeError) as err:
                del daily[checkpoint[0]:];del trades[checkpoint[1]:];del decisions[checkpoint[2]:]
                blocked.append(dict(date=day,test_id=fid,reason=repr(err),trace=traceback.format_exc(limit=5)));print('PILOT_CASE_BLOCKED',day,fid,repr(err),flush=True)
            finally:comb.replay=original_replay
        print('PILOT_DAY',json.dumps(audit),'completed_cases',sum(r['date']==day for r in daily),flush=True);save()
    # Diagnostic: original executed E08 signals from H04, independently replayed
    # on downsampled actual recorded bid/ask, not hypothetical historical OHLC.
    # No claim of strategy parity: selection is conditional on original execution.
    if not args.skip_recorded:
        refs=[r for r in read(track(H04/'trades.csv')) if r['test_id'] in ('K13','P01','P07','C06') and r['rr']=='E08']
        groups=defaultdict(list)
        for r in refs:groups[r['date']].append(r)
        manifests={r['date']:r for root in (p.DATA,a.NEW) for r in read_json(track(root/'session_manifest.json'))}
        for day,rr in sorted(groups.items()):
            try:
                folder=(p.DATA if day in a.OLD_DAYS else a.NEW)/day;track(folder/'snapshot_index.csv')
                market,_,_=p.load_market(folder,day);m=manifests[day];ns.update(DATE=day,PREV_DATE=m['previous_session'],EXPECTED_EXPIRY=m['expiry'],market=market,times=[x['time'] for x in market])
                byminute={}
                for frame in market:
                    at=frame['time'];boundary=at.replace(second=0,microsecond=0)
                    if at-boundary<=timedelta(seconds=30):byminute.setdefault(boundary,frame)
                frames=list(byminute.values());clocks=[f['time'] for f in frames];assert clocks==sorted(set(clocks))
                def quote(frame,key,side):
                    q=ns['valid_quote'](frame,key)
                    return None if q is None else q[1 if side=='BUY' else 0]
                for r in rr:
                    s={k:r[k] for k in ('setup','side','signal_time','available_at','stop','zone','signal_spot')}
                    tt,rs=simulate_one(s,frames,clocks,lambda frame,key:frame['lots'].get(key),quote,'HE01',recorded=True)
                    result=tt[0] if tt else {};old=float(r['gross_pnl'])
                    cal.append(dict(date=day,test_id=r['test_id'],setup=r['setup'],side=r['side'],signal_time=r['signal_time'],recorded_entry=r['entry_time'],recorded_exit=r['exit_time'],recorded_gross_pnl=old,recorded_exit_reason=r['exit_reason'],sampled_entry=result.get('entry_time',''),sampled_exit=result.get('exit_time',''),sampled_gross_pnl=result.get('gross_pnl',''),sampled_exit_reason=result.get('exit_reason',''),gross_difference=round(result['gross_pnl']-old,2) if result else '',status='COMPARED' if result else next(iter(rs)),same_strike=bool(result and float(r['strike'])==result['strike'])))
                print('RECORDED_COMPARISON',day,len(rr),flush=True)
            except (AssertionError,ValueError,KeyError,TypeError,IndexError,RuntimeError,OSError) as err:
                blocked.append(dict(date=day,test_id='RECORDED_COMPARISON',reason=repr(err),trace=traceback.format_exc(limit=5)));print('RECORDED_COMPARISON_BLOCKED',day,repr(err),flush=True)
            save()
    summary=dict(pilot_sessions_requested=len(selected),preflight_sessions=len(preflight),potential_base_model_cases=len(selected)*len(cases)*len(MODELS),completed_base_model_cases=len(daily),blocked_records=len(blocked),unresolved_cases=sum(r['unresolved']>0 for r in daily),historical_trades=len(trades),recorded_conditional_comparisons=sum(r['status']=='COMPARED' for r in cal),recorded_conditional_attempts=len(cal),full_69_strategy_replay=False,exact_execution_parity=False,output=str(out))
    ranks=[]
    for fid in sorted({r['test_id'] for r in daily}):
        for model in MODELS:
            dr=[r for r in daily if r['test_id']==fid and r['model']==model];tt=[r for r in trades if r['test_id']==fid and r['model']==model]
            ranks.append(dict(test_id=fid,model=model,sessions=len(dr),unresolved=sum(r['unresolved'] for r in dr),**t.opt.metrics(tt)))
    write(out/'ranked.csv',ranks);save();
    # Compare every previously completed daily record, including rejected reasons.
    key=lambda r:(r['date'],r['test_id'],r['model'])
    current={key(r):r for r in read(out/'daily.csv')} if daily else {}
    parity=[]
    for r in baseline:
        q=current.get(key(r));diff=[] if q is None else sorted(k for k in set(r)|set(q) if r.get(k)!=q.get(k))
        parity.append(dict(date=r['date'],test_id=r['test_id'],model=r['model'],status='NOT_RUN_OR_BLOCKED' if q is None else 'CHANGED' if diff else 'EXACT',changed_fields=';'.join(diff)))
    write(out/'v1_daily_parity.csv',parity)
    summary['v1_daily_parity']=dict(Counter(r['status'] for r in parity))
    print('V1_DAILY_PARITY',json.dumps(summary['v1_daily_parity']),flush=True)
    for r in ranks:print('RANKED',json.dumps(r,default=str),flush=True)
    # Conditional comparison statistics, not execution parity.
    comparable=[r for r in cal if r['status']=='COMPARED']
    if comparable:
        diffs=[float(r['gross_difference']) for r in comparable]
        summary['recorded_comparison_diagnostics']=dict(count=len(diffs),same_strike=sum(r['same_strike'] for r in comparable),mean_absolute_gross_difference=sum(abs(x) for x in diffs)/len(diffs),total_gross_difference=sum(diffs))
    dump(out/'source_sha256.json',inputs)
    assert all(sha(q)==h for q,h in inputs.items()),'INPUT_DRIFT';verify();dump(out/'summary.json',summary)
    print('FINAL_ADAPTER_SUMMARY',json.dumps(summary),flush=True)
    print('HISTORICAL_EXECUTION_ADAPTER_V2_PILOT_COMPLETE',flush=True)

def read_json(path):return json.loads(Path(path).read_text())
if __name__=='__main__':
    ap=argparse.ArgumentParser();ap.add_argument('--self-test',action='store_true');ap.add_argument('--limit',type=int,default=0,choices=range(42));ap.add_argument('--skip-recorded',action='store_true');args=ap.parse_args()
    selftest()
    if not args.self_test:main(args)
