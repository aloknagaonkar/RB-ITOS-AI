#!/usr/bin/env python3
"""Executed-trade diagnostic only. No broker, database or strategy mutation."""
import csv,json,hashlib,math,argparse
from pathlib import Path
from datetime import datetime,timedelta,timezone
from collections import defaultdict,Counter
from decimal import Decimal as D
ROOT=Path('data/research/hilega-oi-v1')
SRC=ROOT/'enhanced-fingerprint-v3-20261214T174436032090'
FREEZE=ROOT/'frozen-six-regression-v1-20261213T163931180089/freeze_manifest.json'
SHORT=('K13','P01','P07','C03','C04','C06','C07','Q07','K12','K11')
MODELS=('RECORDED_H03','RECORDED_H04','HE02')
BASE={'directional_oi_1m':20,'directional_oi_3m':30,'directional_oi_5m':50,'strike_agreement_3m':20,'strike_agreement_5m':20,'trend_efficiency_5m':.25,'directional_move_5m':20}
EXTRA={'signal_zone_distance':20,'signal_initial_risk':20,'opening_gap_pct':.5,'previous_1_session_return_pct':.5}
STRUCT={'zone_role_strength_lakh':30,'zone_strength_change_3m':20}
def read(p):
 with p.open(newline='') as f:return list(csv.DictReader(f))
def write(p,rows):
 fields=list(dict.fromkeys(k for r in rows for k in r)) or ['status']
 with p.open('w',newline='') as f:
  w=csv.DictWriter(f,fieldnames=fields);w.writeheader();w.writerows(rows)
def sha(p):
 h=hashlib.sha256()
 with p.open('rb') as f:
  for b in iter(lambda:f.read(1048576),b''):h.update(b)
 return h.hexdigest()
def dt(x):
 t=datetime.fromisoformat(x);assert t.tzinfo is not None;return t
def num(x):
 try:
  v=float(x);return v if math.isfinite(v) else None
 except (ValueError,TypeError):return None
def net(r):return D(r['net_pnl'])
def stats(rs):
 ps=[net(r) for r in sorted(rs,key=lambda r:dt(r['exit_time']))];eq=peak=dd=D(0)
 for p in ps:eq+=p;peak=max(peak,eq);dd=max(dd,peak-eq)
 return dict(trades=len(ps),wins=sum(p>0 for p in ps),losses=sum(p<0 for p in ps),net_pnl=str(eq),drawdown=str(dd),active_days=len({r['date'] for r in rs}))
def prefix(rs,cap):
 out=[];last=None
 for r in sorted(rs,key=lambda r:dt(r['entry_time'])):
  if len(out)>=cap:break
  if last is not None:assert dt(r['entry_time'])>=last,'OVERLAP_IN_FIXED_ROUTE'
  out.append(r);last=dt(r['exit_time'])
 return out
def vector(r,scales):
 vals=[num(r.get(k)) for k in scales]
 return None if any(v is None for v in vals) else tuple(v/s for v,s in zip(vals,scales.values()))
def distance(a,b):return math.sqrt(sum((x-y)**2 for x,y in zip(a,b))/len(a))
def safe(r):
 try:
  at=dt(r['available_at']);assert dt(r['signal_time'])<=at<=dt(r['entry_time'])<dt(r['exit_time'])
  for k in ('feature_snapshot_at','source_boundary','snapshot_at','oi_source_at','oi_sample_boundary','previous_oi_snapshot_at'):
   if r.get(k) and dt(r[k])>at:return False
  if r.get('previous_session') and r['previous_session']>=r['date']:return False
  return r.get('feature_join')=='EXACT_ROUTE'
 except (ValueError,KeyError,AssertionError):return False
def selftest():
 a={'net_pnl':'10','date':'2026-01-01','entry_time':'2026-01-01T09:20:00+05:30','exit_time':'2026-01-01T09:21:00+05:30'};b=dict(a,net_pnl='-4',entry_time='2026-01-01T09:22:00+05:30',exit_time='2026-01-01T09:23:00+05:30')
 assert stats([a,b])['drawdown']=='4';assert stats(prefix([b,a],1))['net_pnl']=='10';assert vector({},BASE) is None;assert distance((1,2),(1,2))==0
 r=dict(a,signal_time=a['entry_time'],available_at=a['entry_time'],feature_join='EXACT_ROUTE',snapshot_at=a['exit_time']);assert not safe(r);r['snapshot_at']=a['entry_time'];assert safe(r)
 print('DNA_SELFTEST_PASS 6')
def main():
 p=argparse.ArgumentParser();p.add_argument('--selftest',action='store_true');a=p.parse_args();selftest()
 if a.selftest:return
 frozen=json.loads(FREEZE.read_text())['sha256'];assert len(frozen)==88
 def verify():assert all(sha(Path(k))==v for k,v in frozen.items()),'FROZEN_DRIFT'
 verify();print('FROZEN_INTEGRITY_PASS 88')
 paths=[SRC/x for x in ('enriched_trade_evidence.csv','recorded_benchmarks.csv','session_fingerprints.csv','summary.json')];hashes={str(p):sha(p) for p in paths};rows=read(paths[0]);assert len(rows)==32728
 benches=read(paths[1]);fp=read(paths[2]);assert len(fp)==214
 groups=defaultdict(list);zone=Counter();coverage=Counter();daily=[];detail=[];rank=[];analogs=[];scores=[]
 for r in rows:
  zone[r['model'],r['setup'],r['structure_status']]+=1
  if r['model'] in MODELS and r['test_id'] in SHORT:groups[r['model'],r['test_id'],r['date']].append(r)
 # Reconcile recorded benchmark totals before any filtering.
 for b in benches:
  m='RECORDED_'+b['variant'];s=b['test_id']
  if m not in MODELS or s not in SHORT:continue
  rr=[r for (mm,ss,d),g in groups.items() if (mm,ss)==(m,s) for r in g];z=stats(rr)
  assert z['trades']==int(b['trades']) and z['wins']==int(b['net_wins']) and D(z['net_pnl'])==D(b['net_pnl']) and D(z['drawdown'])==D(b['closed_drawdown']),('BENCHMARK_MISMATCH',m,s,z,b)
 for m in MODELS:
  dates=sorted({r['date'] for r in fp if r['model']==('HISTORICAL' if m=='HE02' else 'RECORDED') and (m=='HE02' or r['date']!='2026-12-14')})
  assert len(dates)==(180 if m=='HE02' else 33)
  for s in SHORT:
   if not any((m,s,d) in groups for d in dates):continue
   for cap in (999,1,2):
    allr=[];policy='BASE' if cap==999 else 'ST01' if cap==1 else 'ST02'
    for d in dates:
     rr=prefix(groups.get((m,s,d),[]),cap);allr.extend(rr);daily.append(dict(model=m,test_id=s,date=d,policy=policy,**stats(rr)))
    z=dict(model=m,test_id=s,policy=policy,sessions=len(dates),no_trade_days=len(dates)-len({r['date'] for r in allr}),**stats(allr));rank.append(z)
    if s in ('K13','P01','P07') or (m=='RECORDED_H04' and cap==2):print('DNA_POLICY',json.dumps(z),flush=True)
 # Keep route and execution model separate. No pooling across variants. Same-day excluded.
 for (m,s,d),rr in sorted(groups.items()):
  if s not in ('K13','P01','P07'):continue
  for r in rr:
   detail.append(r)
   if not safe(r):coverage[m,s,'TIMESTAMP_OR_JOIN_EXCLUDED']+=1;continue
   structural=r['setup'].startswith(('OI-01','OI-02','OI-03','OI-04'))
   scales={**BASE,**EXTRA,**(STRUCT if structural else {})}
   def valid(x):return safe(x) and (not structural or (x.get('structure_status')=='PAIRED_ZONE' and (m=='HE02' or x.get('source_valid','').lower()=='true')))
   v=vector(r,scales)
   if v is None or not valid(r):coverage[m,s,'MISSING_FEATURES']+=1;continue
   pool=[]
   for (mm,ss,dd),gg in groups.items():
    if (mm,ss)!=(m,s) or dd>=d:continue
    for x in gg:
     if x['setup']!=r['setup'] or x['side']!=r['side'] or x.get('actual_tf')!=r.get('actual_tf') or not valid(x):continue
     if m=='HE02' and x['data_cohort']!=r['data_cohort']:continue
     w=vector(x,scales)
     if w is not None:pool.append((x,w))
   # Matched complete-case pool for baseline and enhanced comparisons.
   for label,sc in [('BASE7',BASE),('ENHANCED',scales)]:
    q=vector(r,sc);near=sorted([(distance(q,vector(x,sc)),x) for x,w in pool],key=lambda a:(a[0],a[1]['date'],a[1]['entry_time']))
    wins=[a for a in near if net(a[1])>0][:3];loss=[a for a in near if net(a[1])<0][:3]
    if len(wins)<3 or len(loss)<3:status='INSUFFICIENT'
    else:status='WIN_CLOSER' if sum(a[0] for a in wins)<sum(a[0] for a in loss) else 'LOSS_CLOSER'
    scores.append(dict(model=m,test_id=s,date=d,entry_time=r['entry_time'],variant=label,status=status,net_pnl=r['net_pnl'],prior_pool=len(pool)))
    for a,x in wins+loss:analogs.append(dict(model=m,test_id=s,date=d,entry_time=r['entry_time'],variant=label,prior_date=x['date'],prior_entry=x['entry_time'],prior_net=x['net_pnl'],distance=a))
   coverage[m,s,'COMPLETE_FEATURES']+=1
 out=ROOT/('recorded-dna-v4-'+datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%f'));out.mkdir()
 write(out/'recorded_and_historical_prefix.csv',rank);write(out/'daily_prefix.csv',daily);write(out/'priority_trade_evidence.csv',detail);write(out/'prior_analogues.csv',analogs);write(out/'similarity_scores.csv',scores)
 write(out/'zone_coverage.csv',[dict(model=k[0],setup=k[1],status=k[2],records=v) for k,v in sorted(zone.items())]);write(out/'feature_coverage.csv',[dict(model=k[0],test_id=k[1],status=k[2],records=v) for k,v in sorted(coverage.items())])
 for k in sorted({(r['model'],r['test_id'],r['variant'],r['status']) for r in scores}):
  rr=[r for r in scores if (r['model'],r['test_id'],r['variant'],r['status'])==k];print('DNA_SIMILARITY',json.dumps(dict(model=k[0],test_id=k[1],variant=k[2],status=k[3],records=len(rr),wins=sum(net(r)>0 for r in rr),net_pnl=str(sum((net(r) for r in rr),D(0))))))
 for r in detail:
  if r['model']=='RECORDED_H03' and r['test_id']=='K13':print('K13_TRADE',json.dumps({k:r.get(k,'') for k in ('date','entry_time','net_pnl','market_regime','directional_oi_1m','directional_oi_3m','directional_oi_5m','opening_gap_pct','signal_initial_risk','structure_status','spot_mfe','spot_mae','giveback')}))
 assert all(sha(Path(k))==v for k,v in hashes.items());verify();print('FROZEN_INTEGRITY_PASS 88')
 summary=dict(output=str(out),source_records=len(rows),priority_trade_records=len(detail),similarity_scores=len(scores),source_hashes=hashes,full_candidate_replay=False,independent_oos=False,full_236_complete=False,production_changes=False)
 (out/'summary.json').write_text(json.dumps(summary,indent=2));print('DNA_PHASE4_COMPLETE',json.dumps(summary))
if __name__=='__main__':main()
