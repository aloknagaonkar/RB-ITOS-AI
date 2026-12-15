#!/usr/bin/env python3
"""Read-only phase 2: aggregate existing replay, explain daily winners, prior-only analogues.
No new execution simulation, no production writes. Requires phase 1 script and outputs.
"""
import argparse,json,math
from pathlib import Path
from collections import defaultdict,Counter
from datetime import datetime
from decimal import Decimal as D
import run_oi_daily_selectivity_v1 as p
ROOT=p.ROOT
SRC=ROOT/'daily-selectivity-v1-20261214T172906946930'
POL=('BASE','ST01','ST02','ST03','ST04','ST06')
def ident(t):
 return (t['model'],t['date'],t['entry_time'],t['exit_time'],t['side'],t.get('instrument_key',''),t.get('strike',''),t['net_pnl'])
def aggregate(ts,days):
 r=p.metrics(sorted(ts,key=lambda t:(p.dt(t['exit_time']),p.dt(t['entry_time'])))); n=r['trades']; active=len({t['date'] for t in ts})
 return dict(**r,sessions=len(days),active_days=active,no_trade_days=len(days)-active,net_win_pct=round(100*r['net_wins']/n,2) if n else '',net_per_trade=str(round(D(r['net_pnl'])/n,2)) if n else '')
def feature_distance(a,b):
 return math.sqrt(((float(a['opening_return_pct'])-float(b['opening_return_pct']))/.15)**2+((float(a['range_pct'])-float(b['range_pct']))/.2)**2+((float(a['close_location'])-float(b['close_location']))/.3)**2)/math.sqrt(3)
def selftest():
 t=dict(model='HE02',date='2026-01-01',entry_time='2026-01-01T09:20:00+05:30',exit_time='2026-01-01T09:30:00+05:30',side='PE',net_pnl='100',gross_pnl='200')
 assert ident(t)==ident(dict(t,test_id='X'))
 assert aggregate([t],{'2026-01-01','2026-01-02'})['no_trade_days']==1
 assert aggregate([t],{'2026-01-01'})['net_pnl']=='100'
 f=dict(opening_return_pct='.1',range_pct='.2',close_location='.5');assert feature_distance(f,f)==0
 assert len(p.prefix([t,t,t],'ST02'))==2
 print('PATTERN_SELFTEST_PASS 5',flush=True)
def main():
 ap=argparse.ArgumentParser();ap.add_argument('--source',type=Path,default=SRC);ap.add_argument('--selftest',action='store_true');a=ap.parse_args();selftest()
 if a.selftest:return
 frozen=json.loads(p.FREEZE.read_text())['sha256'];assert len(frozen)==88
 def verify():assert all(p.sha(k)==v for k,v in frozen.items()),'FROZEN_DRIFT'
 verify();print('FROZEN_INTEGRITY_PASS 88',flush=True)
 hashes={}
 def read(name):
  f=a.source/name;hashes[str(f)]=p.sha(f);return p.read(f)
 daily=read('daily_strategy_performance.csv');tr=read('trade_evidence.csv');fp=read('opening_price_fingerprint.csv');walk=read('prior_day_fixed_route_diagnostic.csv');anal=read('similar_trades_prior_only.csv');blocked=read('blocked_strategy_days.csv')
 assert len(daily)==35709 and len(tr)==29811 and len(blocked)==540
 out=ROOT/('daily-pattern-intelligence-v2-'+datetime.now().strftime('%Y%m%dT%H%M%S%f'));out.mkdir()
 tg=defaultdict(list)
 for t in tr:tg[p.key(t)].append(t)
 grouped=defaultdict(list);days=defaultdict(set);daily_rows=[];best=defaultdict(list)
 for r in daily:
  day,model,fid=p.key(r);ts=sorted(tg[day,model,fid],key=lambda t:p.dt(t['entry_time']));assert len(ts)==int(r['trades']);assert sum((p.net(t) for t in ts),D(0))==D(r['modelled_net_pnl'])
  for policy in POL:
   picked=ts if policy=='BASE' else p.prefix(ts,policy)
   k=(model,fid,policy);days[k].add(day);grouped[k].extend(picked)
   if policy in ('ST01','ST02'):
    row=dict(date=day,model=model,test_id=fid,cohort=r['data_cohort'],policy=policy,**p.metrics(picked));daily_rows.append(row);best[day,model,policy].append((row,picked))
 ranks=[dict(model=k[0],test_id=k[1],policy=k[2],**aggregate(grouped[k],ds)) for k,ds in days.items()]
 p.write(out/'all_cohort_policy_rank.csv',ranks);p.write(out/'daily_selective_performance.csv',daily_rows)
 winners=[];evidence=[]
 for (day,model,policy),items in sorted(best.items()):
  pos=[(r,ts) for r,ts in items if D(r['net_pnl'])>0];pos.sort(key=lambda x:(-D(x[0]['net_pnl']),x[0]['test_id']))
  row=dict(date=day,model=model,policy=policy,positive_routes=len(pos),loss_routes=sum(D(r['net_pnl'])<0 for r,_ in items),no_trade_routes=sum(r['trades']==0 for r,_ in items),best_route='',best_pnl='',tied_routes='',interpretation='HINDSIGHT_ONLY')
  if pos:
   r,ts=pos[0];row.update(best_route=r['test_id'],best_pnl=r['net_pnl'],tied_routes=';'.join(x['test_id'] for x,_ in pos if x['net_pnl']==r['net_pnl']))
   for t in ts:evidence.append(dict(t,policy=policy,daily_best_route=r['test_id'],interpretation='OBSERVED_FEATURES_NOT_CAUSAL_EXPLANATION'))
  winners.append(row)
 p.write(out/'daily_best_selective.csv',winners);p.write(out/'daily_best_trade_evidence.csv',evidence)
 # Unique trade observations per model; aliases not counted as independent.
 unique={}
 for t in tr:unique.setdefault(ident(t),t)
 stats=defaultdict(list)
 for t in unique.values():stats[t['model'],t['data_cohort'],t['setup'],t['side'],t.get('actual_tf',''),t.get('market_regime','')].append(t)
 rows=[]
 for k,ts in stats.items():
  row=dict(zip(('model','cohort','setup','side','tf','regime'),k));row.update(aggregate(ts,{t['date'] for t in ts}));row['interpretation']='DESCRIPTIVE_OVERLAPPING_TRADES_NOT_PORTFOLIO';rows.append(row)
 p.write(out/'setup_regime_descriptive.csv',rows)
 # Existing analogues are class-balanced retrieval, NOT calibrated win probabilities.
 # Compare nearest winning vs losing distance only when both are available.
 aa=defaultdict(list)
 for r in anal:
  assert r['prior_date']<r['date'];k=tuple(r[x] for x in ('model','cohort','setup','side','tf','date','entry_time','test_id','net_pnl'));aa[k].append(r)
 ar=[]
 for k,rs in aa.items():
  win=[float(r['distance']) for r in rs if r['prior_outcome']=='WIN'];loss=[float(r['distance']) for r in rs if r['prior_outcome']=='LOSS'];w=min(win) if win else None;l=min(loss) if loss else None
  ar.append(dict(zip(('model','cohort','setup','side','tf','date','entry_time','test_id','net_pnl'),k),nearest_win=w,nearest_loss=l,diagnostic='WIN_CLOSER' if w is not None and l is not None and w<l else 'LOSS_CLOSER' if w is not None and l is not None and l<w else 'TIE' if w is not None and l is not None else 'INSUFFICIENT_BOTH_CLASSES'))
 p.write(out/'prior_analogue_diagnostic.csv',ar)
 # Opening price analogues, same cohort and checkpoint; earlier dates only.
 # Full-day winners attached as retrospective labels, never an executable selection.
 lookup={(r['date'],r['model'],r['policy']):r for r in winners};fg=defaultdict(list);sr=[]
 for f in fp:
  if f['close_location']!='':fg[f['cohort'],f['minutes']].append(f)
 for k,fs in fg.items():
  fs.sort(key=lambda f:f['date'])
  for i,f in enumerate(fs):
   nearest=sorted(((feature_distance(f,g),g) for g in fs[:i]),key=lambda x:(x[0],x[1]['date']))[:5]
   for d,g in nearest:
    b=lookup[g['date'],'HE02','ST02'];sr.append(dict(date=f['date'],cohort=k[0],minutes=k[1],available_at=f['available_at'],prior_date=g['date'],distance=round(d,6),prior_best_route=b['best_route'],prior_best_pnl=b['best_pnl'],interpretation='PRICE_ONLY_HINDSIGHT_LABEL_NOT_EXECUTABLE'))
 p.write(out/'opening_session_analogues.csv',sr)
 wr=[]
 for model in sorted({r['model'] for r in walk}):
  rs=[r for r in walk if r['model']==model];ps=[D(r['net_pnl']) for r in sorted(rs,key=lambda r:r['date'])];eq=peak=dd=D(0)
  for v in ps:eq+=v;peak=max(peak,eq);dd=max(dd,peak-eq)
  wr.append(dict(model=model,sessions=len(rs),selected_days=sum(r['status']=='SELECTED' for r in rs),active_days=sum(int(r['trades'])>0 for r in rs),trades=sum(int(r['trades']) for r in rs),net_pnl=str(eq),daily_closed_drawdown=str(dd),interpretation='PRIOR_ONLY_FIXED_ROUTE_NOT_INDEPENDENT_OOS'))
 p.write(out/'prior_route_summary.csv',wr)
 assert all(p.sha(k)==v for k,v in hashes.items());verify();print('FROZEN_INTEGRITY_PASS 88',flush=True)
 summary=dict(output=str(out),daily_rank_rows=len(winners),unique_trade_records=len(unique),analogue_diagnostics=len(ar),opening_analogues=len(sr),previous_day_oi=False,exact_pdf_compliance=False,adaptive_candidate_replay=False,full_236_complete=False,source_hashes=hashes)
 (out/'summary.json').write_text(json.dumps(summary,indent=2));print('PATTERN_PHASE2_COMPLETE',json.dumps({k:v for k,v in summary.items() if k!='source_hashes'}))
 for pol in ('BASE','ST01','ST02'):
  for r in sorted((r for r in ranks if r['model']=='HE02' and r['policy']==pol),key=lambda r:D(r['net_pnl']),reverse=True)[:8]:print('ALL180_RANK',json.dumps(r))
 for r in wr:print('PRIOR_ROUTE_SUMMARY',json.dumps(r))
 for label in ('WIN_CLOSER','LOSS_CLOSER','TIE','INSUFFICIENT_BOTH_CLASSES'):
  xs=[r for r in ar if r['model']=='HE02' and r['diagnostic']==label];print('ANALOGUE_DIAGNOSTIC',json.dumps(dict(label=label,records=len(xs),positive=sum(D(r['net_pnl'])>0 for r in xs))))
if __name__=='__main__':main()
