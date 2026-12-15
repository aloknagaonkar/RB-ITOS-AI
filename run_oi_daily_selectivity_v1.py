#!/usr/bin/env python3
"""Read-only phase 1: completed replay audit, fixed-route prefix policies, prior-day analogues.
Not a candidate-level replay; no cross-route execution or full 236-day coverage claim.
"""
import argparse,csv,json,hashlib,math
from pathlib import Path
from datetime import datetime,timedelta
from collections import defaultdict,Counter
from decimal import Decimal as D
ROOT=Path('data/research/hilega-oi-v1')
HIST=ROOT/'historical-selective-replay-180-v1-20261214T164039196641'
TODAY=ROOT/'today-recorded-validation-2026-12-14-20261214T170027826439'
FREEZE=ROOT/'frozen-six-regression-v1-20261213T163931180089/freeze_manifest.json'
MODELS=('HE01','HE02','HE03')
SCALES={'directional_oi_1m':20,'directional_oi_3m':30,'directional_oi_5m':50,'strike_agreement_3m':20,'strike_agreement_5m':20,'trend_efficiency_5m':.25,'directional_move_5m':20}
def read(p):
 with p.open(newline='') as f:return list(csv.DictReader(f))
def write(p,rows):
 rows=list(rows);keys=list(dict.fromkeys(k for r in rows for k in r))
 with p.open('w',newline='') as f:
  w=csv.DictWriter(f,fieldnames=keys);w.writeheader();w.writerows(rows)
def sha(p):
 h=hashlib.sha256()
 with open(p,'rb') as f:
  for b in iter(lambda:f.read(1048576),b''):h.update(b)
 return h.hexdigest()
def dt(s):
 x=datetime.fromisoformat(s);assert x.tzinfo is not None;return x
def net(r):return D(r['gross_pnl'])-D(100)
def key(r):return (r['date'],r.get('model') or 'RECORDED_H04',r['test_id'])
def sig(r):return (r['date'],r['setup'],r['side'],dt(r['signal_time']),dt(r['available_at']))
def prefix(ts,policy):
 out=[]
 for t in ts:
  if len(out)>= (1 if policy=='ST01' else 2):break
  out.append(t)
  if policy=='ST03' and net(t)>0:break
  if policy=='ST04' and net(t)<0:break
 return out
def metrics(ts):
 ps=[net(t) for t in ts];equity=peak=dd=D(0)
 for p in ps:
  equity+=p;peak=max(peak,equity);dd=max(dd,peak-equity)
 return dict(trades=len(ps),net_wins=sum(p>0 for p in ps),net_losses=sum(p<0 for p in ps),net_pnl=str(sum(ps,D(0))),net_drawdown=str(dd),worst_trade=str(min(ps)) if ps else '',net_pf=str(round(sum((p for p in ps if p>0),D(0))/-sum(p for p in ps if p<0),4)) if any(p<0 for p in ps) else '')
def vec(f):
 try:
  v=tuple(float(f[k])/s for k,s in SCALES.items());return v if all(math.isfinite(x) for x in v) else None
 except (KeyError,ValueError,TypeError):return None
def dist(a,b):return math.sqrt(sum((x-y)**2 for x,y in zip(a,b))/len(a))
def selftest():
 ts=[{'gross_pnl':str(v)} for v in (728,1712.75,152.75,-819,-500.5,-97.5)]
 assert metrics(ts)['net_pnl']=='576.50'
 assert metrics(prefix(ts,'ST02'))['net_pnl']=='2240.75'
 assert metrics(ts)['net_drawdown']=='1717.00'
 assert len(prefix(ts,'ST01'))==1
 assert len(prefix(ts,'ST03'))==1
 assert len(prefix([ts[3],ts[0]],'ST04'))==1
 assert vec({}) is None
 assert dist((1,2),(1,2))==0
 print('SELECTIVITY_SELFTEST_PASS 8',flush=True)
def main():
 ap=argparse.ArgumentParser();ap.add_argument('--selftest',action='store_true');ap.add_argument('--historical',type=Path,default=HIST);ap.add_argument('--today',type=Path,default=TODAY);a=ap.parse_args();selftest()
 if a.selftest:return
 hashes={}
 def track(p):hashes[str(p)]=sha(p);return p
 frozen=json.loads(track(FREEZE).read_text())['sha256'];assert len(frozen)==88
 def verify():
  assert all(sha(p)==h for p,h in frozen.items()),'FROZEN_DRIFT'
 verify();print('FROZEN_INTEGRITY_PASS 88',flush=True)
 hsum=json.loads(track(a.historical/'summary.json').read_text());assert hsum['completed_cases']==35640 and hsum['unresolved_cases']==0 and hsum['prior_98_parity']=={'EXACT':19404}
 manifest=read(track(a.historical/'cohort_manifest.csv'));cohort={r['date']:r['cohort'] for r in manifest};assert len(cohort)==180
 daily=[];tradegroups=defaultdict(list);features=defaultdict(list);blocked=[];alltr=[]
 for src in (a.historical,a.today):
  for r in read(track(src/'daily.csv')):
   r['model']=key(r)[1];r['data_cohort']=cohort.get(r['date'],'RECORDED_H04');daily.append(r)
  for t in read(track(src/'trades.csv')):
   t['model']=key(t)[1];t['data_cohort']=cohort.get(t['date'],'RECORDED_H04');tradegroups[key(t)].append(t);alltr.append(t)
  for f in read(track(src/'signal_features.csv')):features[(str(src),sig(f))].append(f)
 for r in read(track(a.historical/'blocked.csv')):
  blocked.append(dict(**r,coverage_status='BLOCKED_NOT_NO_TRADE'))
 assert len(daily)==35640+69 and len({key(r) for r in daily})==len(daily)
 assert len(blocked)==540 and len([t for t in alltr if t['model'] in MODELS])==29769
 out=ROOT/('daily-selectivity-v1-'+datetime.now().strftime('%Y%m%dT%H%M%S%f'));out.mkdir()
 daygroups=defaultdict(list);policyrows=[];policytrades=defaultdict(list);evidence=[];joins=Counter()
 for r in daily:
  k=key(r);ts=sorted(tradegroups[k],key=lambda t:dt(t['entry_time']));assert len(ts)==int(r['trades'])
  assert all(dt(t['signal_time'])<=dt(t['available_at'])<=dt(t['entry_time'])<dt(t['exit_time']) for t in ts)
  assert all(dt(x['exit_time'])<dt(y['entry_time']) for x,y in zip(ts,ts[1:]))
  assert D(r['modelled_net_pnl'])==sum((net(t) for t in ts),D(0)),k
  r['outcome']='NO_TRADE' if not ts else 'PROFIT' if D(r['modelled_net_pnl'])>0 else 'LOSS' if D(r['modelled_net_pnl'])<0 else 'BREAKEVEN'
  daygroups[k[:2]].append(r)
  for p in ('BASE','ST01','ST02','ST03','ST04','ST06'):
   picked=ts if p=='BASE' else prefix(ts,p)
   tags=dict(date=k[0],model=k[1],test_id=k[2],data_cohort=r['data_cohort'],policy=p)
   policyrows.append(dict(**tags,**metrics(picked)))
   policytrades[(k[1],k[2],r['data_cohort'],p)].extend(picked)
  for t in ts:
   fs=features[(str(a.historical if k[1] in MODELS else a.today),sig(t))]
   own=[f for f in fs if f['test_id']==k[2]]
   route=t.get('source_route',''); inherited=[f for f in fs if route and route in json.loads(f.get('eligible_routes') or '[]')]
   matches=own or inherited or fs
   f=matches[0] if len(matches)==1 else {};status='EXACT_ROUTE' if f and (own or inherited) else 'UNIQUE_SIGNAL_ONLY' if f else 'AMBIGUOUS' if matches else 'MISSING'
   joins[status]+=1
   e=dict(t,net_pnl=str(net(t)),feature_join=status,feature_source=f.get('test_id',''),market_regime=f.get('market_regime',''),pdf_exact_compliance='NOT_CERTIFIED')
   for name in SCALES:e[name]=f.get(name,'')
   e['feature_snapshot_at']=f.get('feature_snapshot_at','');e['actual_tf']=f.get('actual_tf','')
   evidence.append(e)
 best=[]
 for (day,model),rs in sorted(daygroups.items()):
  positive=sorted([r for r in rs if r['outcome']=='PROFIT'],key=lambda r:(-D(r['modelled_net_pnl']),r['test_id']))
  best.append(dict(date=day,model=model,data_cohort=rs[0]['data_cohort'],profitable_configs=len(positive),losing_configs=sum(r['outcome']=='LOSS' for r in rs),no_trade_configs=sum(r['outcome']=='NO_TRADE' for r in rs),best_profitable_strategy=positive[0]['test_id'] if positive else '',best_net_pnl=positive[0]['modelled_net_pnl'] if positive else '',all_tied_best=';'.join(r['test_id'] for r in positive if r['modelled_net_pnl']==positive[0]['modelled_net_pnl']) if positive else '',interpretation='RETROSPECTIVE_NOT_SELECTION'))
 write(out/'daily_strategy_performance.csv',daily);write(out/'daily_best_strategy.csv',best);write(out/'blocked_strategy_days.csv',blocked);write(out/'daily_prefix_policies.csv',policyrows)
 ranks=[dict(model=k[0],test_id=k[1],data_cohort=k[2],policy=k[3],**metrics(sorted(ts,key=lambda t:dt(t['exit_time'])))) for k,ts in policytrades.items()]
 write(out/'prefix_policy_ranked.csv',ranks);write(out/'trade_evidence.csv',evidence)
 write(out/'winning_trade_evidence.csv',(e for e in evidence if D(e['net_pnl'])>0));write(out/'losing_trade_evidence.csv',(e for e in evidence if D(e['net_pnl'])<0))
 # Same-model/cohort/setup/side/TF prior-day analogues. Deduplicate route aliases by entry/exit and contract identity.
 groups=defaultdict(dict)
 for e in evidence:
  if e['feature_join'] not in ('EXACT_ROUTE','UNIQUE_SIGNAL_ONLY') or not e['actual_tf']:continue
  v=vec(e)
  if v is None:continue
  g=(e['model'],e['data_cohort'],e['setup'],e['side'],e['actual_tf'])
  ident=(e['entry_time'],e['exit_time'],e.get('instrument_key',''),e.get('strike',''),e['net_pnl'],v)
  groups[g].setdefault(ident,(e,v))
 analogues=[]
 for g,items in groups.items():
  xs=sorted(items.values(),key=lambda ev:ev[0]['date'])
  for e,v in xs:
   # Nearest five earlier wins and losses separately, diagnostic only, no claim of calibrated probability.
   for label,sign in [('WIN',1),('LOSS',-1)]:
    candidates=[(dist(v,w),old) for old,w in xs if old['date']<e['date'] and D(old['net_pnl'])*sign>0]
    for distance,old in sorted(candidates,key=lambda x:(x[0],x[1]['entry_time']))[:5]:
     analogues.append(dict(model=g[0],cohort=g[1],setup=g[2],side=g[3],tf=g[4],date=e['date'],entry_time=e['entry_time'],test_id=e['test_id'],net_pnl=e['net_pnl'],prior_date=old['date'],prior_entry=old['entry_time'],prior_test_id=old['test_id'],prior_net_pnl=old['net_pnl'],prior_outcome=label,distance=round(distance,6)))
 write(out/'similar_trades_prior_only.csv',analogues)
 # Prior-day selection of ONE fixed route, evaluated with max two entries. Separate models/cohorts, fixed research rule.
 history=defaultdict(lambda:defaultdict(list));walk=[]; pr=defaultdict(list)
 for r in policyrows:
  if r['policy']=='ST02':pr[(r['date'],r['model'],r['data_cohort'])].append(r)
 for (day,model,c),rs in sorted(pr.items()):
  h=history[model,c];eligible=[]
  for fid,old in h.items():
   n=sum(int(r['trades']) for r in old);p=sum(D(r['net_pnl']) for r in old);wins=sum(int(r['net_wins']) for r in old)
   if len(old)>=20 and n>=10 and p>0 and wins/n>=.55:eligible.append((p/n,fid))
  fid=sorted(eligible,key=lambda x:(-x[0],x[1]))[0][1] if eligible else ''
  chosen=next((r for r in rs if r['test_id']==fid),None)
  walk.append(dict(date=day,model=model,data_cohort=c,selected_strategy=fid,status='SELECTED' if chosen else 'NO_QUALIFIED_PRIOR_ROUTE',trades=chosen['trades'] if chosen else 0,net_pnl=chosen['net_pnl'] if chosen else '0',rule='PRIOR_20_SESSIONS_MIN_10_TRADES_55_PERCENT_NET_WIN_POSITIVE_NET_MEAN',strict_oos=False))
  for r in rs:h[r['test_id']].append(r)
 write(out/'prior_day_fixed_route_diagnostic.csv',walk)
 # Price-only opening fingerprints: do not replace missing previous-session OI or infer premarket prices.
 fingerprints=[]
 for day in sorted(cohort):
  candles=read(track(a.historical/day/'direct_candles.csv'));assert len(candles)==375
  candles.sort(key=lambda r:dt(r['timestamp']));start=dt(day+'T09:15:00+05:30')
  assert all(dt(r['timestamp'])==start+timedelta(minutes=i) for i,r in enumerate(candles))
  for n in (1,3,5,10,15,30):
   chunk=candles[:n];o=float(chunk[0]['open']);cl=float(chunk[-1]['close']);hi=max(float(r['high']) for r in chunk);lo=min(float(r['low']) for r in chunk)
   fingerprints.append(dict(date=day,cohort=cohort[day],minutes=n,available_at=max(dt(r['available_at']) for r in chunk).isoformat(),opening_return_pct=100*(cl/o-1),range_pct=100*(hi-lo)/o,close_location=(cl-lo)/(hi-lo) if hi>lo else '',previous_day_oi_status='NOT_EXTRACTED'))
 write(out/'opening_price_fingerprint.csv',fingerprints)
 assert all(sha(p)==h for p,h in hashes.items()),'SOURCE_DRIFT';verify()
 summary=dict(output=str(out),historical_sessions=180,additional_today=1,case_rows=len(daily),blocked_strategy_day_records=len(blocked),trade_rows=len(evidence),feature_joins=dict(joins),prior_trade_analogues=len(analogues),opening_fingerprints=len(fingerprints),candidate_cohort_target=236,full_236_complete=False,full_candidate_replay=False,exact_pdf_compliance=False,chronological_independent_oos=False,production_changes=False,source_hashes=hashes)
 (out/'summary.json').write_text(json.dumps(summary,indent=2));print('DAILY_SELECTIVITY_PHASE1_COMPLETE',json.dumps({k:v for k,v in summary.items() if k!='source_hashes'}),flush=True)
 for r in policyrows:
  if r['date']=='2026-12-14' and r['test_id']=='F12':print('TODAY_POLICY',json.dumps(r),flush=True)
 for r in sorted((r for r in ranks if r['model']=='HE02' and r['policy']=='ST02'),key=lambda r:D(r['net_pnl']),reverse=True)[:15]:print('PREFIX_RANK',json.dumps(r),flush=True)
if __name__=='__main__':main()
