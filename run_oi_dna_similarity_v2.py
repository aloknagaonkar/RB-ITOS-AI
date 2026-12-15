import csv,json,math
from pathlib import Path
from collections import defaultdict,Counter
from datetime import datetime,time
from decimal import Decimal as D
from zoneinfo import ZoneInfo
ROOT=Path('data/research/hilega-oi-v1')
SOURCE=ROOT/'winning-dna-features-v1-20261213T144049753603'/'signal_features.csv'
ORIGINAL={'F01','F02','F03','F06','F08'}
SCALES=dict(directional_oi_1m=20,directional_oi_3m=30,directional_oi_5m=50,strike_agreement_3m=20,strike_agreement_5m=20,trend_efficiency_5m=.25,directional_move_5m=20)
MODES={'S01_SAME_TF':True,'S02_CROSS_TF':False}
LIMITS=(.5,1.,1.5)
IST=ZoneInfo('Asia/Kolkata')
def normalize(r):
    fid=r['test_id']; raw=r['entry_tf'].strip()
    if fid in ORIGINAL|{'F12','F14'}:
        tf=1 if fid=='F12' else 5 if fid=='F14' else 3
        assert not raw or raw.rstrip('m')==str(tf),(fid,raw)
    else:
        assert fid in {'F10','F11'} and raw.rstrip('m') in {'1','3'},(fid,raw)
        tf=int(raw.rstrip('m')); assert fid!='F11' or tf==1
    return str(tf)+'m'
def clock(r):
    t=datetime.fromisoformat(r['available_at']); return (t.astimezone(IST) if t.tzinfo else t).time()
def eligible(r):
    t=clock(r)
    if t>=time(15,14): return 'AFTER_CUTOFF'
    if r['setup']=='OI-05E' and (t>=time(9,45) or r['decision']=='OPENING_CUTOFF'): return 'OPENING_CUTOFF'
    return 'ELIGIBLE'
def complete(r):
    try: return r['feature_status']=='OK' and all(math.isfinite(float(r[k])) for k in SCALES)
    except (ValueError,TypeError,KeyError): return False
def group(r,same): return (r['setup'],r['side'],r['actual_tf'] if same else '*')
def event(r): return tuple(r[k] for k in ('date','setup','side','actual_tf','signal_time','feature_snapshot_at','zone'))
def distance(a,b): return math.sqrt(sum(((float(a[k])-float(b[k]))/v)**2 for k,v in SCALES.items())/len(SCALES))
def stats(rows):
    t=[r for r in rows if r['outcome_label'] in {'WIN','NON_WIN'}]; w=sum(r['outcome_label']=='WIN' for r in t)
    return dict(signals=len(rows),trades=len(t),wins=w,nonwins=len(t)-w,win_rate=round(100*w/len(t),2) if t else None,net=str(sum((D(r['outcome_net']) for r in t),D(0))),signal_days=len({r['date'] for r in rows}),trade_days=len({r['date'] for r in t}))
def write(path,rows):
    fields=sorted(set().union(*(r.keys() for r in rows)))
    with path.open('w',newline='') as f:
        w=csv.DictWriter(f,fieldnames=fields);w.writeheader();w.writerows(rows)
def main():
    with SOURCE.open() as f: rows=list(csv.DictReader(f))
    assert len(rows)==2494
    for r in rows: r['actual_tf']=normalize(r);r['eligibility']=eligible(r)
    dev=[r for r in rows if r['cohort']=='development']; val=[r for r in rows if r['cohort']=='validation'];assert len(val)==1936
    print('NORMALIZED',dict(Counter((r['test_id'],r['actual_tf']) for r in val)))
    print('ELIGIBILITY',dict(Counter(r['eligibility'] for r in val)))
    out=ROOT/('winning-dna-similarity-v2-'+datetime.now().strftime('%Y%m%dT%H%M%S%f'));out.mkdir()
    summary=[];detail=[];dates=[]
    for refname in ('ORIGINAL_ONLY','EXPANDED_DEV'):
      refs={}
      for r in dev:
        if (refname=='ORIGINAL_ONLY' and r['test_id'] not in ORIGINAL) or r['outcome_label']!='WIN' or r['eligibility']!='ELIGIBLE' or not complete(r):continue
        refs.setdefault(event(r),r)
      print('REFERENCES',refname,len(refs),dict(Counter((r['setup'],r['side'],r['actual_tf']) for r in refs.values())))
      for mode,same in MODES.items():
        groups=defaultdict(list)
        for r in refs.values(): groups[group(r,same)].append(r)
        scored=[]
        for r in val:
          a=dict(r,reference_set=refname,mode=mode); g=groups[group(r,same)]
          status=r['eligibility']
          if status=='ELIGIBLE':
            if not complete(r):status='INCOMPLETE'
            elif not g:status='NO_TEMPLATE'
            else:
              n=min(g,key=lambda x:distance(r,x));status='COMPARABLE';a.update(dna_distance=distance(r,n),reference_date=n['date'],reference_signal=n['signal_time'],reference_tf=n['actual_tf'])
          a['similarity_status']=status;scored.append(a)
        detail.extend(scored);print('STATUS',refname,mode,dict(Counter(r['similarity_status'] for r in scored)))
        buckets=defaultdict(list)
        for r in scored:
          if r['eligibility']=='ELIGIBLE':buckets[r['test_id'],r['setup'],r['side'],r['actual_tf']].append(r)
        for key,base in sorted(buckets.items()):
          comp=[r for r in base if r['similarity_status']=='COMPARABLE']
          for label,subset in [('BASE',base),('COMPARABLE',comp)]+[(str(x),[r for r in comp if r['dna_distance']<=x]) for x in LIMITS]:
            a=dict(reference_set=refname,mode=mode,strategy=key[0],setup=key[1],side=key[2],tf=key[3],filter=label,**stats(subset));summary.append(a)
            print('DNA_V2',json.dumps(a))
            for day in sorted({r['date'] for r in val}):dates.append(dict(reference_set=refname,mode=mode,strategy=key[0],setup=key[1],side=key[2],tf=key[3],filter=label,date=day,**stats([r for r in subset if r['date']==day])))
    write(out/'summary.csv',summary);write(out/'similarity.csv',detail);write(out/'daily.csv',dates)
    (out/'rules.json').write_text(json.dumps(dict(source=str(SOURCE),scales=SCALES,limits=LIMITS,reference_cohort='development',comparison_cohort='validation',opening_cutoff='09:45 IST',session_cutoff='15:14 IST',full_replay=False,production_changes=False,notes='Eligible signal clock screen; actual entry quote eligibility requires full replay. F11 entry TF is 1m with 3m confirmation. Expanded references are exploratory.'),indent=2))
    print('OUTPUT',out);print('DNA_SIMILARITY_V2_COMPLETE')
if __name__=='__main__': main()
