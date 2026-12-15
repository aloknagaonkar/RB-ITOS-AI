#!/usr/bin/env python3
"""Read-only structural evidence enrichment. Recorded and reconstructed sources separate.
No new trades, strategy edits, production changes, or certified PDF compliance.
"""
import argparse,csv,json,math,hashlib
from pathlib import Path
from datetime import datetime,timedelta
from collections import defaultdict,Counter
from bisect import bisect_right
from decimal import Decimal as D
ROOT=Path('data/research/hilega-oi-v1')
HIST=ROOT/'historical-selective-replay-180-v1-20261214T164039196641'
PHASE=ROOT/'daily-selectivity-v1-20261214T172906946930'
TODAY=ROOT/'today-recorded-validation-2026-12-14-20261214T170027826439'
REC={'H03':ROOT/'historical-resolution-h03-v1-20261214T050506328792','H04':ROOT/'historical-resolution-h04-v1-20261214T051341009913'}
FREEZE=ROOT/'frozen-six-regression-v1-20261213T163931180089/freeze_manifest.json'
MIN=timedelta(minutes=1)
SHORT={'K13','K02','K03','P01','P07','C03','C04','C06','C07','Q07','K12','K11','F12'}
def dt(s):
 x=datetime.fromisoformat(s);assert x.tzinfo is not None;return x
def num(x):
 try:
  v=float(x);return v if math.isfinite(v) else None
 except (ValueError,TypeError):return None
def read(p):
 with p.open(newline='') as f:return list(csv.DictReader(f))
def write(p,rs):
 keys=list(dict.fromkeys(k for r in rs for k in r))
 with p.open('w',newline='') as f:
  w=csv.DictWriter(f,fieldnames=keys);w.writeheader();w.writerows(rs)
def sha(p):
 h=hashlib.sha256()
 with open(p,'rb') as f:
  for b in iter(lambda:f.read(1048576),b''):h.update(b)
 return h.hexdigest()
def zone_diff(chain,z):
 q=chain.get(z,{});return (q['PE']-q['CE'])/100000 if set(q)=={'CE','PE'} else None
def basket(chain,spot,w):
 pairs=[k for k,v in chain.items() if set(v)=={'CE','PE'}]
 if not pairs:return []
 atm=min(pairs,key=lambda k:(abs(k-spot),k));ks=[atm+50*j for j in range(-w,w+1)]
 return ks if all(set(chain.get(k,{}))=={'CE','PE'} for k in ks) else []
def sums(chain,ks):
 if not ks or any(set(chain.get(k,{}))!={'CE','PE'} for k in ks):return {}
 ce=sum(chain[k]['CE'] for k in ks)/100000;pe=sum(chain[k]['PE'] for k in ks)/100000
 return dict(ce_lakh=ce,pe_lakh=pe,pw_minus_cw_lakh=pe-ce)
def levels(chain,spot):
 sup=[];res=[]
 for z in chain:
  d=zone_diff(chain,z)
  if d is None or z%100:continue
  if d>10 and z<=spot:sup.append(z)
  if d< -10 and z>=spot:res.append(z)
 return (max(sup) if sup else None,min(res) if res else None)
def sample(snaps,clocks,t,age=30):
 i=bisect_right(clocks,t)-1
 return snaps[i] if i>=0 and 0<=(t-clocks[i]).total_seconds()<=age else None
def strength(setup,d):
 if d is None:return None
 if 'RESISTANCE_REJECTION' in setup or 'BREAKOUT_RETEST' in setup:return -d
 if 'SUPPORT_REVERSAL' in setup or 'SUPPORT_BREAKDOWN' in setup or setup.startswith('OI-04'):return d
 return None
# Positive directional OI is not necessarily writer activity.
def enrich(t,snaps,clocks,recorded):
 available=dt(t['available_at']);entry=dt(t['entry_time']);assert dt(t['signal_time'])<=available<=entry
 boundary=available.replace(second=0,microsecond=0) if recorded else available
 cur=sample(snaps,clocks,boundary);z=num(t.get('zone'));sigspot=num(t.get('signal_spot'));stop=num(t.get('stop'))
 r=dict(t,source_boundary=boundary.isoformat(),structure_status='NO_FRESH_SNAPSHOT',pdf_exact_compliance='NOT_CERTIFIED',zone_grid_100=z%100==0 if z is not None else '',signal_zone_distance=abs(sigspot-z) if sigspot is not None and z is not None else '',signal_initial_risk=abs(sigspot-stop) if sigspot is not None and stop is not None else '')
 if not cur:return r
 r['snapshot_validity_note']='RAW_PAIRED_DIAGNOSTIC_NOT_ENGINE_ELIGIBILITY' if not recorded else 'RECORDED_SNAPSHOT_VALIDITY_RETAINED'
 chain=cur['chain'];spot=cur['spot'];d=zone_diff(chain,z);s=strength(t['setup'],d)
 r.update(structure_status='PAIRED_ZONE' if d is not None else 'ZONE_NOT_IN_CHAIN',snapshot_at=cur['at'].isoformat(),oi_unit=cur['unit'],source_valid=cur.get('valid',''),zone_pw_minus_cw_lakh=d,zone_role_strength_lakh=s,zone_abs_oi_lakh=abs(d) if d is not None else '',zone_abs_above_10=abs(d)>10 if d is not None else '',zone_signal_role_above_10=s>10 if s is not None else '')
 for w in (5,10):
  ks=basket(chain,spot,w);r[f'atm{w}_pairs']=len(ks)
  for k,v in sums(chain,ks).items():r[f'atm{w}_{k}']=v
  prev=cur.get('prev',{});matched=sum((k,side) in prev for k in ks for side in ('CE','PE'));r[f'atm{w}_previous_matched']=matched
  if ks and matched==2*len(ks):
   pc=sum(prev[k,'CE'] for k in ks)/100000;pp=sum(prev[k,'PE'] for k in ks)/100000
   r.update({f'atm{w}_previous_ce_lakh':pc,f'atm{w}_previous_pe_lakh':pp,f'atm{w}_day_diff_lakh':sums(chain,ks)['pw_minus_cw_lakh']-(pp-pc)})
 sup,res=levels(chain,spot);r.update(nearest_100_support=sup,nearest_100_resistance=res)
 for n in (1,3,5,10,15,30):
  old=sample(snaps,clocks,boundary-n*MIN)
  if not old or old['unit']!=cur['unit']:continue
  od=zone_diff(old['chain'],z);os=strength(t['setup'],od)
  if s is not None and os is not None and cur.get('identities',{}).get(z) and cur.get('identities',{}).get(z)==old.get('identities',{}).get(z):r[f'zone_strength_change_{n}m']=s-os
  a,b=levels(old['chain'],old['spot'])
  if sup is not None and a is not None:r[f'support_migration_{n}m']=sup-a
  if res is not None and b is not None:r[f'resistance_migration_{n}m']=res-b
 return r
def attach_context(r,fp):
 at=dt(r['available_at']);opening=dt(r['date']+'T09:15:00+05:30')
 for k,v in fp.items():
  if k in r or k in ('model','date'):continue
  if k.startswith('opening_') and k.split('_')[1].endswith('m'):
   n=int(k.split('_')[1][:-1])
   if at<opening+n*MIN:continue
  r[k]=v
 return r
def price_fingerprint(day,current,prior):
 r=dict(date=day,price_context_status='MISSING')
 if not current:return r
 o=num(current[0]['open']);r['opening_price']=o
 if not prior:return r
 # Prior rows are ordered trading sessions, supplied by native cache or contiguous manifest links.
 prev=prior[-1];rr=prev['rows'];close=num(rr[-1]['close']);r.update(price_context_status='AVAILABLE',previous_session=prev['date'],previous_close=close,opening_gap_pct=100*(o/close-1),previous_range_pct=100*(max(float(x['high']) for x in rr)-min(float(x['low']) for x in rr))/close)
 for n in (1,3,5):
  if len(prior)>=n:r[f'previous_{n}_session_return_pct']=100*(close/float(prior[-n]['rows'][0]['open'])-1)
 return r
def selftest():
 c={100:{'CE':2000000,'PE':0},200:{'CE':0,'PE':3000000}}
 assert zone_diff(c,100)==-20
 assert strength('OI-02_RESISTANCE_REJECTION',-20)==20
 assert strength('OI-04C',20)==20
 assert strength('OI-05E',20) is None
 assert levels(c,100)==(None,100)
 assert sums(c,[100,200])['pw_minus_cw_lakh']==10
 t=dt('2026-12-14T09:16:00+05:30');assert sample([{'at':t}],[t],t-MIN) is None
 assert sample([{'at':t}],[t],t+MIN) is None
 assert 'opening_3m_atm5_ce_lakh' not in attach_context({'date':'2026-12-14','available_at':t.isoformat()},{'opening_3m_atm5_ce_lakh':1})
 print('FINGERPRINT_SELFTEST_PASS 9',flush=True)
def main():
 ap=argparse.ArgumentParser();ap.add_argument('--selftest',action='store_true');a=ap.parse_args();selftest()
 if a.selftest:return
 import run_oi_historical_metadata_v2 as md
 import run_oi_expanded_frozen_six_v1 as rec
 hashes={}
 def track(p):
  p=Path(p)
  if str(p) not in hashes:hashes[str(p)]=sha(p)
  return p
 freeze=json.loads(track(FREEZE).read_text());rec.verify(freeze)
 manifest=read(track(HIST/'cohort_manifest.csv'));assert len(manifest)==180
 byday={r['date']:r for r in manifest};rawfiles=defaultdict(list)
 for p in Path('data').glob('historical-option-ohlc-cache*/*.json'):
  b=p.stem.split('__')
  if len(b)==4:rawfiles[b[1],b[2]].append(p)
 def raw_panel(day,expiry,closing=False):
  paths=rawfiles[day,expiry];out=defaultdict(dict);conflicts=set()
  if not closing:assert len(paths)==1,('RAW_SOURCE_NOT_UNIQUE',day,expiry,paths)
  def add(at,k,val):
   if (at,k) in conflicts:return
   if k in out[at] and out[at][k]!=val:out[at].pop(k);conflicts.add((at,k))
   else:out[at][k]=val
  for p in paths:
   obj=json.loads(track(p).read_text());obj=obj.get('session',obj);assert obj['session_date']==day and obj['expiry']==expiry
   for r in obj['rows']:
    if r.get('session_date')!=day or r.get('expiry')!=expiry:continue
    at=dt(r['timestamp']);v=num(r.get('open_interest'))
    if str(at.date())!=day or at.second or at.microsecond or not '09:15'<=at.strftime('%H:%M')<='15:29' or v is None or v<0:continue
    if closing and at.strftime('%H:%M')!='15:29':continue
    k=md.identity(expiry,r['strike'],r['side'],r['instrument_key'])
    if k[2] in ('CE','PE') and k[3].startswith('NSE_FO|') and len(k[3].split('|'))==2:add(at,k,v)
  if closing:
   for p in Path('data/historical-evidence/historical-oi-build',day).glob('positioning*.csv'):
    for r in read(track(p)):
     if r.get('session_date')!=day or r.get('expiry')!=expiry:continue
     at=dt(r['timestamp'])
     if str(at.date())!=day or at.strftime('%H:%M:%S')!='15:29:00':continue
     for side,pre in [('CE','ce'),('PE','pe')]:
      v=num(r.get(pre+'_open_interest'));key=r.get(pre+'_instrument_key')
      if key and v is not None and v>=0:
       k=md.identity(expiry,r['strike'],side,key)
       if k[3].startswith('NSE_FO|') and len(k[3].split('|'))==2:add(at,k,v)
  return out
 def pairs(panel):
  chain=defaultdict(dict);ids=defaultdict(dict);bad=set()
  for k,v in panel.items():
   _,z,s,ident=k
   if s in ids[z] and ids[z][s]!=ident:bad.add(z)
   chain[z][s]=v;ids[z][s]=ident
  return {z:v for z,v in chain.items() if z not in bad and set(v)=={'CE','PE'}},{z:v for z,v in ids.items() if z not in bad and set(v)=={'CE','PE'}}
 def history(day,expiry,previous,rows):
  raw=raw_panel(day,expiry);assert len(raw)==375,('RAW_COVERAGE',day,len(raw));prior=raw_panel(previous,expiry,True).get(dt(previous+'T15:29:00+05:30'),{})
  price={dt(r['timestamp']):float(r['close']) for r in rows};snaps=[]
  for at,panel in sorted(raw.items()):
   chain,ids=pairs(panel);prev={(k[1],k[2]):prior[k] for k in panel if k in prior}
   snaps.append(dict(at=at+MIN,chain=chain,identities=ids,prev=prev,spot=price[at],unit='HISTORICAL_RAW_UNSCALED_PROVISIONAL'))
  return snaps,prior
 alltr=read(track(PHASE/'trade_evidence.csv'));groups=defaultdict(list)
 for t in alltr:
  if t['model'] in ('HE01','HE02','HE03'):groups[t['date']].append(t)
 out=ROOT/('enhanced-fingerprint-v3-'+datetime.now().strftime('%Y%m%dT%H%M%S%f'));out.mkdir()
 evidence=[];days=[];prices={};bench=[];recgroups=defaultdict(list)
 for day in sorted(byday):
  x=json.loads(track(HIST/day/'normalized_price_input.json').read_text());prices[day]=x['current'];prices.setdefault(byday[day]['previous_session'],x['previous'])
 for i,(day,m) in enumerate(sorted(byday.items()),1):
  prev=m['previous_session'];prior=[];cursor=prev
  while cursor in prices and len(prior)<5:
   prior.insert(0,dict(date=cursor,rows=prices[cursor]));cursor=byday.get(cursor,{}).get('previous_session')
  fp=price_fingerprint(day,prices[day],prior);snaps,prior_panel=history(day,m['expiry'],prev,prices[day]);clocks=[s['at'] for s in snaps]
  # Previous-day same-expiry OI anchored to previous close, not today's opening ATM.
  chain,_=pairs(prior_panel);prevclose=fp.get('previous_close');fp.update(model='HISTORICAL',cohort=m['cohort'],expiry=m['expiry'],previous_oi_status=m['prior_coverage'],previous_same_expiry_paired_strikes=len(chain),previous_oi_anchor='PREVIOUS_CLOSE',previous_oi_unit='HISTORICAL_RAW_UNSCALED_PROVISIONAL')
  if prevclose:
   for w in (5,10):
    ks=basket(chain,prevclose,w);fp[f'previous_atm{w}_pairs']=len(ks)
    for k,v in sums(chain,ks).items():fp[f'previous_atm{w}_{k}']=v
  for n in (1,3,5,10,15,30):
   s=snaps[n-1];ks=basket(s['chain'],s['spot'],5)
   for k,v in sums(s['chain'],ks).items():fp[f'opening_{n}m_atm5_{k}']=v
  days.append(fp)
  for t in groups[day]:evidence.append(attach_context(enrich(t,snaps,clocks,False),fp))
  if i%20==0:print('HIST_FINGERPRINT_PROGRESS',i,len(evidence),flush=True)
 # Earlier recorded benchmarks are separate variants; no summing overlapping H03/H04 trades.
 for row in read(track(FREEZE.parent/'ranked.csv')):
  if row['cohort']=='validation' and row['test_id'] in SHORT:
   bench.append(dict(variant='FROZEN_ORIGINAL_20',test_id=row['test_id'],sessions=row['sessions'],trades=row['trades'],net_wins=row['net_wins'],net_pnl=row['modelled_net_pnl'],closed_drawdown=row['modelled_net_drawdown']))
 for variant,folder in REC.items():
  daily=read(track(folder/'daily.csv'));trades=read(track(folder/'trades.csv'));features=read(track(folder/'signal_features.csv'));fs=defaultdict(list)
  assert len({r['date'] for r in daily})==33
  for row in daily:recgroups.setdefault(row['date'],[])
  for f in features:fs[f['date'],f['setup'],f['side'],f['signal_time'],f['available_at']].append(f)
  for t in trades:
   r=dict(t,model='RECORDED_'+variant,net_pnl=str(D(t['gross_pnl'])-100));cand=fs[t['date'],t['setup'],t['side'],t['signal_time'],t['available_at']];own=[f for f in cand if f['test_id']==t['test_id']];route=t.get('source_route','');inherit=[f for f in cand if route and route in json.loads(f.get('eligible_routes') or '[]')];match=own or inherit or cand
   r['feature_join']='EXACT_ROUTE' if len(match)==1 and (own or inherit) else 'UNIQUE_SIGNAL_ONLY' if len(match)==1 else 'AMBIGUOUS_OR_MISSING'
   if len(match)==1:
    for k,v in match[0].items():
     if k not in r:r[k]=v
   recgroups[t['date']].append(r)
  for fid in sorted(SHORT):
   rr=[r for r in daily if r['test_id']==fid]
   if not rr:continue
   assert len(rr)==33,(variant,fid,len(rr))
   tt=sorted([t for t in trades if t['test_id']==fid],key=lambda t:dt(t['exit_time']));ps=[D(t['gross_pnl'])-100 for t in tt];eq=peak=dd=D(0)
   for p in ps:eq+=p;peak=max(peak,eq);dd=max(dd,peak-eq)
   assert sum((D(r['modelled_net_pnl']) for r in rr),D(0))==eq,(variant,fid)
   bench.append(dict(variant=variant,test_id=fid,sessions=len(rr),trades=len(tt),net_wins=sum(p>0 for p in ps),net_pnl=str(eq),closed_drawdown=str(dd)))
 for t in alltr:
  if t['model']=='RECORDED_H04':recgroups[t['date']].append(dict(t,model='RECORDED_H04_TODAY'))
 recgroups.setdefault('2026-12-14',[])
 assert len(recgroups)==34
 source_folders={}
 for base in (rec.p.DATA,rec.NEW,TODAY):
  for child in base.iterdir():
   if child.is_dir() and (child/'snapshot_index.csv').is_file():source_folders[child.name]=child
 closing_cache={}
 def recorded_close(day):
  if day not in closing_cache:
   folder=source_folders.get(day);val=None
   if folder:
    track(folder/'snapshot_index.csv');mm,_,ss=rec.p.load_market(folder,day);close=dt(day+'T15:30:00+05:30')
    last=sample(ss,[s['at'] for s in ss],close)
    if last and last['valid']:
     j=bisect_right([s['at'] for s in ss],close)-1;val=(last,mm[j]['expiry'])
   closing_cache[day]=val
  return closing_cache[day]
 for i,(day,ts) in enumerate(sorted(recgroups.items()),1):
  folder=(TODAY if day=='2026-12-14' else rec.p.DATA if day in rec.OLD_DAYS else rec.NEW)/day
  for name in ('snapshot_index.csv','direct_candles.csv','native_warmup.json'):track(folder/name)
  market,_,snaps=rec.p.load_market(folder,day);assert len(market)==len(snaps)
  for s,m in zip(snaps,market):
   assert s['at']==m['time'];s['identities']={z:{side:key for (k,side),key in m['catalog'].items() if k==z} for z in s['chain']}
  clocks=[s['at'] for s in snaps];prior=json.loads((folder/'native_warmup.json').read_text());current=read(folder/'direct_candles.csv');fp=price_fingerprint(day,current,prior);fp.update(model='RECORDED',previous_oi_status='NO_VERIFIED_PRIOR_CLOSE_SNAPSHOT',previous_oi_anchor='PREVIOUS_CLOSE',expiry=market[0]['expiry'])
  close=dt(day+'T15:30:00+05:30');last=sample(snaps,clocks,close)
  if last and last['valid']:closing_cache[day]=(last,market[bisect_right(clocks,close)-1]['expiry'])
  prev=recorded_close(fp['previous_session']) if fp.get('previous_session') else None
  if prev:
   snap,expiry=prev;fp.update(previous_oi_status='RECORDED_LAST_30S_SAME_EXPIRY' if expiry==fp['expiry'] else 'PREVIOUS_EXPIRY_DIFFERENT',previous_oi_snapshot_at=snap['at'].isoformat(),previous_oi_expiry=expiry,previous_oi_unit=snap['unit'])
   if expiry==fp['expiry']:
    for w in (5,10):
     ks=basket(snap['chain'],fp['previous_close'],w);fp[f'previous_atm{w}_pairs']=len(ks)
     for k,v in sums(snap['chain'],ks).items():fp[f'previous_atm{w}_{k}']=v
  for n in (1,3,5,10,15,30):
   at=dt(day+'T09:15:00+05:30')+n*MIN;s=sample(snaps,clocks,at)
   if s and s['valid']:
    ks=basket(s['chain'],s['spot'],5)
    for k,v in sums(s['chain'],ks).items():fp[f'opening_{n}m_atm5_{k}']=v
  days.append(fp)
  for t in ts:evidence.append(attach_context(enrich(t,snaps,clocks,True),fp))
  if i%10==0:print('RECORDED_FINGERPRINT_PROGRESS',i,len(evidence),flush=True)
 write(out/'enriched_trade_evidence.csv',evidence);write(out/'session_fingerprints.csv',days);write(out/'recorded_benchmarks.csv',bench)
 # Setup-specific descriptive buckets, dedup same model/fill/contract/setup. No prediction claim.
 unique={}
 for r in evidence:unique.setdefault((r['model'],r['date'],r['entry_time'],r['exit_time'],r['setup'],r['side'],r.get('instrument_key'),r['net_pnl']),r)
 bins=defaultdict(list)
 for r in unique.values():
  v=num(r.get('zone_role_strength_lakh'));bucket='UNKNOWN' if v is None else 'LE10' if v<=10 else '10_20' if v<=20 else '20_30' if v<=30 else '30_40' if v<=40 else '40_50' if v<=50 else 'GT50';bins[r['model'],r['setup'],r['side'],bucket].append(D(r['net_pnl']))
 stats=[dict(model=k[0],setup=k[1],side=k[2],strength_bucket=k[3],trades=len(ps),wins=sum(p>0 for p in ps),net_pnl=str(sum(ps,D(0))),mean_net=str(round(sum(ps,D(0))/len(ps),2))) for k,ps in sorted(bins.items())];write(out/'structure_strength_descriptive.csv',stats)
 for r in bench:
  if r['test_id'] in ('K13','P01','P07','C03','C06','C07'):print('RECORDED_BENCHMARK',json.dumps(r),flush=True)
 for r in stats:
  if r['model'] in ('HE02','RECORDED_H03','RECORDED_H04') and r['setup']=='OI-02_RESISTANCE_REJECTION' and r['side']=='PE':print('RESISTANCE_BUCKET',json.dumps(r),flush=True)
 assert all(sha(p)==v for p,v in hashes.items()),'SOURCE_DRIFT';rec.verify(freeze)
 summary=dict(output=str(out),historical_days=len(manifest),recorded_days=len(recgroups),trade_evidence=len(evidence),unique_trade_evidence=len(unique),structure_status=dict(Counter(r['structure_status'] for r in evidence)),recorded_benchmark_rows=len(bench),historical_oi_units_verified=False,exact_pdf_compliance=False,full_236_complete=False,enhanced_similarity_validated=False,adaptive_candidate_replay=False,production_changes=False,source_hashes=hashes)
 (out/'summary.json').write_text(json.dumps(summary,indent=2));print('FINGERPRINT_PHASE3_COMPLETE',json.dumps({k:v for k,v in summary.items() if k!='source_hashes'}),flush=True)
if __name__=='__main__':main()
