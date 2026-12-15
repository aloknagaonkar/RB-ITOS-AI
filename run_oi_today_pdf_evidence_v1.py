#!/usr/bin/env python3
"""Read-only evidence audit of completed Dec14 replay. No new trades or tuning."""
import argparse, csv, json, math, hashlib
from pathlib import Path
from datetime import datetime, timedelta
from bisect import bisect_right
from collections import Counter
from decimal import Decimal

def dt(x): return datetime.fromisoformat(x)
def read(p):
    with p.open(newline='') as f:return list(csv.DictReader(f))
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def write(p,rows):
    keys=list(dict.fromkeys(k for r in rows for k in r))
    with p.open('w',newline='') as f:
        w=csv.DictWriter(f,fieldnames=keys);w.writeheader();w.writerows(rows)
def sample(raw,clocks,t):
    i=bisect_right(clocks,t)-1
    return raw[i] if i>=0 and raw[i]['valid'] and 0<=(t-clocks[i]).total_seconds()<=30 else None

def basket(s,wing):
    if not s:return []
    atm=min(s['chain'],key=lambda k:(abs(k-s['spot']),k))
    ks=[atm+50*k for k in range(-wing,wing+1)]
    return ks if all(set(s['chain'].get(k,{}))=={'CE','PE'} for k in ks) else []
def delta(a,b,ks):
    if not a or not b or not ks or a['unit']!=b['unit'] or a['prev']!=b['prev'] or a['oid']==b['oid']:return None
    if not all(set(s['chain'].get(k,{}))=={'CE','PE'} for s in (a,b) for k in ks):return None
    return sum((b['chain'][k]['PE']-a['chain'][k]['PE'])-(b['chain'][k]['CE']-a['chain'][k]['CE']) for k in ks)/100000

def confirm(vals,side):
    sign=1 if side=='CE' else -1
    for n,threshold in ((1,15),(2,5),(3,1)):
        if len(vals)>=n and all(v is not None and sign*v>=threshold for v in vals[-n:]):return f'PASS_{n}_AT_{threshold}'
    return 'UNKNOWN_INCOMPLETE' if any(v is None for v in vals) else 'FAIL'
def selftest():
    assert confirm([-15],'PE')=='PASS_1_AT_15'
    assert confirm([-5,-5],'PE')=='PASS_2_AT_5'
    assert confirm([-1,-1,-1],'PE')=='PASS_3_AT_1'
    assert confirm([-1,1,-1],'PE')=='FAIL'
    assert confirm([None,-1,-1],'PE')=='UNKNOWN_INCOMPLETE'
    assert confirm([15],'CE')=='PASS_1_AT_15'
    print('EVIDENCE_SELFTEST_PASS 6')
def main():
    ap=argparse.ArgumentParser();ap.add_argument('--source',default='data/research/hilega-oi-v1/today-recorded-validation-2026-12-14-20261214T170027826439');ap.add_argument('--selftest',action='store_true');args=ap.parse_args();selftest()
    if args.selftest:return
    import run_oi_today_recorded_validation_v1 as original
    from decimal import Decimal as D
    a,p=original.a,original.p
    day='2026-12-14';src=Path(args.source);folder=src/day
    freeze=a.read_json(a.BASE/'freeze_manifest.json');a.verify(freeze)
    names=['trades.csv','signal_features.csv','daily.csv','decisions.csv','similarity.csv','session_manifest.json',day+'/snapshot_index.csv',day+'/direct_candles.csv'];hashes={n:sha(src/n) for n in names}
    trades=read(src/'trades.csv');features=read(src/'signal_features.csv');daily=read(src/'daily.csv');assert len(daily)==69 and all(r['date']==day for r in daily)
    market,levels,raw=p.load_market(folder,day);clocks=[s['at'] for s in raw];assert len(raw)==1461 and clocks==sorted(clocks)
    f12=[r for r in trades if r['test_id']=='F12'];assert len(f12)==6 and sum(D(r['gross_pnl'])-100 for r in f12)==D('576.50')
    # Preserve each strategy's signal provenance; do not count aliases as independent trades.
    targets=[r for r in trades if r['test_id'] in ('F12','F14','F11','F01','Q02')]
    start=dt(day+'T09:15:00+05:30');rows=[];snaprows=[]
    for tr in targets:
        fid=tr['test_id'];signal=dt(tr['signal_time']);available=dt(tr['available_at']);entry=dt(tr['entry_time']);assert signal<=available<=entry
        matches=[r for r in features if r['test_id']==fid and r['setup']==tr['setup'] and r['side']==tr['side'] and dt(r['signal_time'])==signal and dt(r['available_at'])==available]
        # Selective Q02 inherits F14's signal features, not a separate signal generation pass.
        if not matches and fid=='Q02':matches=[r for r in features if r['test_id']=='F14' and r['setup']==tr['setup'] and r['side']==tr['side'] and dt(r['signal_time'])==signal and dt(r['available_at'])==available]
        assert len(matches)==1,('FEATURE_JOIN',fid,tr['signal_time'],len(matches))
        f=matches[0];boundary=available.replace(second=0,microsecond=0);cur=sample(raw,clocks,boundary)
        z=tr.get('zone') or f.get('zone');zone=float(z) if z not in ('',None) else None
        r=dict(test_id=fid,feature_source=f['test_id'],setup=tr['setup'],side=tr['side'],signal_time=signal.isoformat(),available_at=available.isoformat(),entry_time=tr['entry_time'],exit_time=tr['exit_time'],net_pnl=str(D(tr['gross_pnl'])-100),spot_mfe=tr['spot_mfe'],spot_mae=tr['spot_mae'],exit_reason=tr['exit_reason'],zone=zone,stop=tr.get('stop'),entry_spot=tr.get('entry_spot'),market_regime=f.get('market_regime'),eligible_routes=f.get('eligible_routes'),feature_status=f.get('feature_status'),oi_unit=cur['unit'] if cur else None,zone_grid_100=zone%100==0 if zone is not None else None,exact_pdf_compliance='NOT_CERTIFIED',pdf_notes='PDF basket unspecified; ATM5 and ATM10 diagnostics; original zone selection snapshot not asserted; OI units provider-reported; candle pattern compliance not asserted.')
        for n in (1,3,5,10,15,30):
            for k in ('directional_oi','strike_agreement','directional_move','trend_efficiency','price_range','status','oi_status'):
                r[f'{k}_{n}m']=f.get(f'{k}_{n}m','')
        if cur and zone in cur['chain'] and set(cur['chain'][zone])=={'CE','PE'}:
            ce,pe=cur['chain'][zone]['CE'],cur['chain'][zone]['PE'];diff=(pe-ce)/100000
            r.update(zone_ce_oi_lakh=ce/100000,zone_pe_oi_lakh=pe/100000,zone_pw_minus_cw_lakh=diff,zone_strength_at_signal_boundary='PASS' if (diff>10 if tr['side']=='CE' and 'SUPPORT_REVERSAL' in tr['setup'] else diff < -10 if 'RESISTANCE_REJECTION' in tr['setup'] else abs(diff)>10) else 'FAIL',zone_snapshot_at=cur['at'].isoformat())
        # Use latest fully elapsed 3m boundary, never a future completed bar.
        end=start+timedelta(minutes=3*int((available-start).total_seconds()//180));assert end<=available
        for wing in (5,10):
            ks=basket(cur,wing);prefix=f'atm{wing}_';r[prefix+'count']=len(ks)
            if ks:
                ce=sum(cur['chain'][k]['CE'] for k in ks);pe=sum(cur['chain'][k]['PE'] for k in ks)
                r.update({prefix+'ce_total_lakh':ce/100000,prefix+'pe_total_lakh':pe/100000,prefix+'total_diff_lakh':(pe-ce)/100000})
                if all((k,s) in cur['prev'] for k in ks for s in ('CE','PE')):
                    dc=ce-sum(cur['prev'][k,'CE'] for k in ks);dp=pe-sum(cur['prev'][k,'PE'] for k in ks)
                    r.update({prefix+'ce_day_change_lakh':dc/100000,prefix+'pe_day_change_lakh':dp/100000,prefix+'day_diff_lakh':(dp-dc)/100000})
            # Fixed basket selected at latest completed 3m boundary; no future anchor.
            anchor=sample(raw,clocks,end);keys=basket(anchor,wing);vals=[]
            for j in (2,1,0):
                b=end-timedelta(minutes=3*j);aa=sample(raw,clocks,b-timedelta(minutes=3));bb=sample(raw,clocks,b);v=delta(aa,bb,keys);vals.append(v)
                snaprows.append(dict(test_id=fid,signal_time=signal.isoformat(),wing=wing,boundary=b.isoformat(),old_snapshot=aa['at'].isoformat() if aa else '',new_snapshot=bb['at'].isoformat() if bb else '',pw_minus_cw_change_lakh=v,matched_strikes=len(keys),anchor_at=anchor['at'].isoformat() if anchor else ''))
            r[prefix+'last_three_3m_signed_lakh']=json.dumps(vals);r[prefix+'pdf_momentum_diagnostic']=confirm(vals,tr['side']);r[prefix+'3m_boundary']=end.isoformat()
        rows.append(r);print('TRADE_OI_EVIDENCE',json.dumps(r,default=str),flush=True)
    out=src.parent/('today-pdf-evidence-v1-'+datetime.now().strftime('%Y%m%dT%H%M%S%f'));out.mkdir()
    write(out/'trade_evidence.csv',rows);write(out/'three_minute_readings.csv',snaprows)
    # All original signal features (including rejected candidates) remain available for later similarity analysis.
    write(out/'all_signal_features.csv',features)
    summary=dict(date=day,source=str(src),output=str(out),audited_trades=len(rows),f12_trades=6,f12_net='576.50',configurations=69,exact_pdf_compliance_certified=False,standalone_pdf_replayed=False,premarket_selection_validated=False,source_hashes=hashes)
    assert all(sha(src/n)==v for n,v in hashes.items()),'SOURCE_DRIFT';a.verify(freeze)
    (out/'summary.json').write_text(json.dumps(summary,indent=2));print('TODAY_PDF_EVIDENCE_COMPLETE',json.dumps(summary),flush=True)
if __name__=='__main__':main()
