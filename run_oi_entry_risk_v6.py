#!/usr/bin/env python3
"""Read-only recorded/historical executed-trade diagnostics, not candidate replay."""
import argparse,json
from collections import defaultdict,Counter
from datetime import datetime,timezone
from decimal import Decimal as D
import run_oi_recorded_dna_v4 as v
SRC=v.SRC/'enriched_trade_evidence.csv'
CAPS=(20,30,40,50,75)

def risk(r):
    e,s=v.num(r.get('entry_spot')),v.num(r.get('stop'))
    if e is None or s is None or r.get('side') not in ('PE','CE'):return None
    return round(s-e if r['side']=='PE' else e-s,6)

def eligible(r,cap):
    x=risk(r)
    return x is not None and 0<x<=cap and v.safe(r)

def select(rows,cap=None,n=2):
    # Filtering existing fills cannot recover previously blocked candidates.
    groups=defaultdict(list)
    for r in rows:
        if cap is None or eligible(r,cap):groups[r['date']].append(r)
    return [r for d in sorted(groups) for r in v.prefix(groups[d],n)]

def selftest():
    r=dict(side='PE',entry_spot='100',stop='125',date='2026-01-01',signal_time='2026-01-01T09:18:00+05:30',available_at='2026-01-01T09:19:00+05:30',entry_time='2026-01-01T09:20:00+05:30',exit_time='2026-01-01T09:21:00+05:30',feature_join='EXACT_ROUTE',net_pnl='10')
    assert risk(r)==25;assert risk(dict(r,side='CE'))==-25;assert not eligible(r,20);assert eligible(r,30);assert not eligible(dict(r,snapshot_at=r['exit_time']),30);assert len(select([r],30,1))==1;assert not select([r],20,1)
    print('ENTRY_RISK_SELFTEST_PASS 7')

def main():
    p=argparse.ArgumentParser();p.add_argument('--selftest',action='store_true');a=p.parse_args();selftest()
    if a.selftest:return
    frozen=json.loads(v.FREEZE.read_text())['sha256'];assert len(frozen)==88
    def verify():assert all(v.sha(v.Path(k))==h for k,h in frozen.items()),'FROZEN_DRIFT'
    verify();h=v.sha(SRC);rows=v.read(SRC);assert len(rows)==32728
    out=v.ROOT/('entry-risk-v6-'+datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%f'));out.mkdir()
    groups=defaultdict(list);details=[];ranks=[];buckets=defaultdict(list);daily=[]
    for r in rows:
        if r['model'] not in v.MODELS or r['test_id'] not in v.SHORT:continue
        groups[r['model'],r['test_id']].append(r)
        x=risk(r);sig=v.num(r.get('signal_initial_risk'));reported=v.num(r.get('initial_risk_spot'));mae=v.num(r.get('spot_mae'))
        details.append(dict(r,calculated_risk=x,risk_expansion=None if x is None or sig is None else x-sig,risk_matches_reported=None if x is None or reported is None else abs(x-reported)<.001,mae_exceeds_actual=None if x is None or mae is None else -mae>x+1e-6,timestamp_safe=v.safe(r)))
        if r['test_id'] in ('K13','P01','P07'):
            bucket='MISSING' if x is None else 'NONPOSITIVE' if x<=0 else next((str(c) for c in CAPS if x<=c),'GT75')
            buckets[r['model'],r['test_id'],r['setup'],bucket].append(r)
    for (m,s),rr in sorted(groups.items()):
        sessions=180 if m=='HE02' else 33
        for n in (1,2):
            for cap in (None,*CAPS):
                kept=select(rr,cap,n);z=dict(model=m,test_id=s,cap='NONE' if cap is None else cap,daily_limit=n,sessions=sessions,no_execution_days=sessions-len({r['date'] for r in kept}),**v.stats(kept));ranks.append(z)
                if s in ('K13','P01','P07') and n==2:print('RISK_POLICY',json.dumps(z))
                for r in kept:daily.append(dict(model=m,test_id=s,cap=z['cap'],daily_limit=n,date=r['date'],entry_time=r['entry_time'],exit_time=r['exit_time'],net_pnl=r['net_pnl'],calculated_risk=risk(r)))
    desc=[dict(model=m,test_id=s,setup=t,risk_bucket=b,**v.stats(rr)) for (m,s,t,b),rr in sorted(buckets.items())]
    for x in details:
        if x['model']=='RECORDED_H03' and x['test_id']=='K13':print('K13_ENTRY_RISK',json.dumps({k:x[k] for k in ('date','signal_initial_risk','calculated_risk','risk_expansion','risk_matches_reported','mae_exceeds_actual','net_pnl')}))
    v.write(out/'risk_policy_rank.csv',ranks);v.write(out/'entry_risk_evidence.csv',details);v.write(out/'setup_risk_buckets.csv',desc);v.write(out/'selected_trade_diagnostic.csv',daily)
    assert v.sha(SRC)==h;verify();print('FROZEN_INTEGRITY_PASS 88')
    z=dict(output=str(out),records=len(details),policy_rows=len(ranks),source_sha256=h,executed_fill_filter_only=True,candidate_replay=False,quote_path_audit=False,independent_oos=False,production_changes=False);(out/'summary.json').write_text(json.dumps(z,indent=2));print('ENTRY_RISK_PHASE6_COMPLETE',json.dumps(z))
if __name__=='__main__':main()
