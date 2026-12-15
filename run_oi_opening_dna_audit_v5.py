#!/usr/bin/env python3
"""Read-only executed-trade diagnostic; no strategy or execution changes."""
import run_oi_recorded_dna_v4 as v
from collections import Counter,defaultdict
from datetime import datetime,timezone
from decimal import Decimal as D
import json,argparse
SRC=v.ROOT/'recorded-dna-v4-20261214T181639814874'
KEYS=('directional_oi_1m','directional_oi_3m','directional_oi_5m')
def flags(r):
 a,b,c=[v.num(r.get(k)) for k in KEYS]
 if None in (a,b,c):return None
 return {'BASE':True,'POSITIVE_135':min(a,b,c)>0,'ORDERED_135':0<a<b<c,'RATE_1_GE_3_GE_5':min(a,b,c)>0 and a>=b/3>=c/5,'POSITIVE_35':min(b,c)>0}
def audit(r):
 risk=v.num(r.get('initial_risk_spot'));mae=v.num(r.get('spot_mae')); entry=v.num(r.get('entry_spot'));stop=v.num(r.get('stop'))
 calc=None if None in (entry,stop) else (stop-entry if r['side']=='PE' else entry-stop)
 return dict(**{k:r.get(k,'') for k in ('model','test_id','date','setup','side','signal_time','available_at','entry_time','entry_spot','stop','signal_initial_risk','initial_risk_spot','exit_time','exit_spot','exit_reason','exit_trigger_at','spot_mfe','spot_mae','peak_pnl','worst_pnl','giveback','net_pnl','execution_source','source_route')},calculated_entry_risk=calc,mae_exceeds_entry_risk=None if None in (risk,mae) else -mae>risk+1e-6,interpretation='REQUIRES_QUOTE_PATH_AUDIT_NOT_STOP_FAILURE_PROOF')
def selftest():
 r=dict(zip(KEYS,['2','8','20']));assert flags(r)['ORDERED_135'];assert not flags(r)['RATE_1_GE_3_GE_5'];assert flags({}) is None
 r.update(dict(side='PE',entry_spot='100',stop='110',initial_risk_spot='10',spot_mae='-12'));assert audit(r)['mae_exceeds_entry_risk'];assert audit(r)['calculated_entry_risk']==10
 print('OPENING_DNA_SELFTEST_PASS 5')
def main():
 p=argparse.ArgumentParser();p.add_argument('--selftest',action='store_true');a=p.parse_args();selftest()
 if a.selftest:return
 frozen=json.loads(v.FREEZE.read_text())['sha256'];assert len(frozen)==88
 def verify():assert all(v.sha(v.Path(k))==h for k,h in frozen.items()),'FROZEN_DRIFT'
 verify();paths=[SRC/'priority_trade_evidence.csv',SRC/'feature_coverage.csv',SRC/'summary.json'];hashes={str(p):v.sha(p) for p in paths};rows=v.read(paths[0]);assert len(rows)==460
 out=v.ROOT/('opening-dna-audit-v5-'+datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%f'));out.mkdir()
 k13=[r for r in rows if r['test_id']=='K13'];assert len(k13)==37
 groups=defaultdict(list);details=[];pools=[];audits=[];rank=[]
 for r in k13:
  f=flags(r);safe=v.safe(r);details.append(dict(r,**(f or {}),timestamp_safe=safe,oi1_rate=v.num(r.get(KEYS[0])),oi3_rate=None if f is None else float(r[KEYS[1]])/3,oi5_rate=None if f is None else float(r[KEYS[2]])/5))
  groups[r['model'],r['data_cohort'] if r['model']=='HE02' else 'RECORDED'].append(r)
  prior=[x for x in k13 if x['model']==r['model'] and x['date']<r['date'] and x['setup']==r['setup'] and x['side']==r['side'] and x.get('actual_tf')==r.get('actual_tf') and (r['model']!='HE02' or x['data_cohort']==r['data_cohort']) and v.safe(x) and flags(x) is not None]
  pools.append(dict(model=r['model'],date=r['date'],entry_time=r['entry_time'],prior_records=len(prior),prior_wins=sum(v.net(x)>0 for x in prior),prior_losses=sum(v.net(x)<0 for x in prior),net_pnl=r['net_pnl']))
 for m in v.MODELS:
  groups[m,'ALL']=[r for r in k13 if r['model']==m]
 for (m,c),rr in sorted(groups.items()):
  for policy in ('BASE','POSITIVE_135','ORDERED_135','RATE_1_GE_3_GE_5','POSITIVE_35'):
   kept=[r for r in rr if policy=='BASE' or (v.safe(r) and flags(r) and flags(r)[policy])];z=dict(model=m,cohort=c,policy=policy,source_trades=len(rr),excluded=len(rr)-len(kept),**v.stats(kept));rank.append(z);print('K13_FILTER',json.dumps(z))
 for r in rows:
  x=audit(r);audits.append(x)
  if r['test_id']=='K13' and r['model']=='RECORDED_H03':print('K13_RISK',json.dumps(x))
 # Coverage for prior-only matching; no pooling of incompatible execution models.
 for m in v.MODELS:
  q=[r for r in pools if r['model']==m];print('K13_POOL',json.dumps(dict(model=m,records=len(q),both_classes_3=sum(r['prior_wins']>=3 and r['prior_losses']>=3 for r in q),zero_prior=sum(r['prior_records']==0 for r in q))))
 v.write(out/'k13_opening_evidence.csv',details);v.write(out/'k13_filter_diagnostic.csv',rank);v.write(out/'k13_prior_pool.csv',pools);v.write(out/'priority_risk_audit.csv',audits)
 assert all(v.sha(v.Path(k))==h for k,h in hashes.items());verify();print('FROZEN_INTEGRITY_PASS 88')
 summary=dict(output=str(out),k13_records=len(k13),priority_records=len(rows),source_hashes=hashes,executed_trade_filter_only=True,candidate_replay=False,quote_path_audit=False,independent_oos=False,production_changes=False);(out/'summary.json').write_text(json.dumps(summary,indent=2));print('OPENING_DNA_PHASE5_COMPLETE',json.dumps(summary))
if __name__=='__main__':main()
