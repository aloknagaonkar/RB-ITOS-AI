"""PAT06: read-only report replay of displacement, acceptance and follow-through."""
import argparse,hashlib,json,sys
from collections import Counter,defaultdict
from pathlib import Path
from statistics import mean
sys.path.insert(0,str(Path(__file__).resolve().parent))
import research_nifty_oi_pat05_transition_quality_v1 as q
from research_nifty_oi_pat05_transition_quality_v1 import b,p,m,w,core,need,safe_out,write_atomic
MODEL='PAT06_BREAK_ACCEPTANCE_RESEARCH_V1'
PIN='69fab9ac1c34d1128dd779811d7631df7a8ccf8489a80236067682021e43c415'
LANDMARKS=('0','3','6','9')
POINTS=(5,10,20)
NORMAL=(.25,.5,1)

def bucket(v,edges,names):
    if v is None:return 'UNAVAILABLE'
    for x,name in zip(edges,names):
        if v<x:return name
    return names[-1]
def point_bin(v):return bucket(v,POINTS,('0_TO_LT5','5_TO_LT10','10_TO_LT20','GE20'))
def vol_bin(v):return bucket(v,NORMAL,('LT_0.25ATR','0.25_TO_LT0.5ATR','0.5_TO_LT1ATR','GE1ATR'))
def atr_prior(rows,i,n=10):
    # Ten complete prior true ranges; prior close needed for first one; no event bar.
    h=rows[max(0,i-n-1):i]
    if len(h)!=n+1 or i>=len(rows) or not q.connected([*h,rows[i]]):return None
    tr=[max(y['body']['high']-y['body']['low'],abs(y['body']['high']-w.close(x)),abs(y['body']['low']-w.close(x))) for x,y in zip(h,h[1:])]
    a=mean(tr)
    return a if a>0 else None
def price_features(rows,i,j,k,d):
    s=1 if d=='BULLISH' else -1;r=rows[j];r0=rows[i];body=r['body']
    o,h,l,c=(body[z] for z in ('open','high','low','close'))
    need(l<=min(o,c)<=max(o,c)<=h,'OHLC_INVALID')
    qdist=s*(r['quote_spot']-k);cdist=s*(c-k)
    # Conservative displacement requires both observed quote and completed close beyond wall.
    accepted=min(qdist,cdist);a=atr_prior(rows,i)
    strength=(c-l)/(h-l) if s==1 and h>l else (h-c)/(h-l) if h>l else None
    far=s*((h if s==1 else l)-k);near=s*((l if s==1 else h)-k)
    favorable_body=s*(c-o)>0
    advance=None if j==i else s*(r['quote_spot']-r0['quote_spot'])
    close_advance=None if j==i else s*(c-w.close(r0))
    # Peak/retreat uses observed completed OHLC only; no intrabar ordering inferred.
    peak=max(s*((x['body']['high'] if s==1 else x['body']['low'])-k) for x in rows[i:j+1])
    return dict(quote_distance=qdist,close_distance=cdist,min_distance=accepted,quote_bin=point_bin(qdist),
                close_bin=point_bin(cdist),acceptance_bin=point_bin(accepted),prior_atr10=a,
                normalized=accepted/a if a is not None else None,normalized_bin=vol_bin(accepted/a if a is not None else None),
                close_strength=strength,favorable_body=favorable_body,near_wick_distance=near,far_wick_distance=far,
                whole_candle_across=near>0,advance_from_break=advance,close_advance_from_break=close_advance,
                retreat_from_peak=peak-accepted,peak_distance=peak,
                price_flags={'MIN_GE5':accepted>=5,'MIN_GE10':accepted>=10,'MIN_GE20':accepted>=20,
                  'MIN_GE_HALF_ATR':None if a is None else accepted>=.5*a,
                  'MIN_GE_ONE_ATR':None if a is None else accepted>=a,
                  'CLOSE_TOP_DIRECTIONAL_QUARTER':None if strength is None else strength>=.75,
                  'DIRECTIONAL_BODY':favorable_body,'WHOLE_CANDLE_ACROSS':near>0,
                  'FOLLOWTHROUGH_BOTH':None if advance is None else advance>0 and close_advance>0,
                  'FOLLOWTHROUGH_GE5_BOTH':None if advance is None else min(advance,close_advance)>=5,
                  'RETAIN_HALF_PEAK':None if peak<=0 else accepted>=.5*peak})
def tri_and(*vs):
    return None if None in vs else all(vs)
def enrich(f,prior_flags):
    flags=dict(f['price_flags'])
    for name in ('LOCAL_PCR_ALIGNED','LADDER_PCR_ALIGNED','LOCAL_AND_LADDER','CRICKET_ALIGNED','DEFENDING_WALL_MIGRATED','BOTH_NEIGHBORS_9M_ALIGNED','MIGRATION_AND_NEIGHBOR','PCR_AND_CRICKET'):
        flags[name]=prior_flags[name]
    for a in ('MIN_GE10','MIN_GE_HALF_ATR','FOLLOWTHROUGH_BOTH'):
        for c in ('LOCAL_AND_LADDER','CRICKET_ALIGNED','MIGRATION_AND_NEIGHBOR','BOTH_NEIGHBORS_9M_ALIGNED'):
            flags[a+'__'+c]=tri_and(flags[a],flags[c])
    return flags
def replay(rows,sel,mr,hist,sub,label):
    index={r['time']:i for i,r in enumerate(rows)}
    need(len(index)==len(rows),'DUPLICATE_TIME')
    key=lambda e:(e['time'],e['mode'],e['side'],e['wall'])
    sr={key(e):e for e in sub['events']};hr={key(e):e for e in hist['events']}
    need(len(sr)==len(sub['events']) and len(hr)==len(hist['events']) and set(sr)==set(hr),'EVENT_PARITY')
    out=[]
    for k,e in hr.items():
        z=sr[k];i=index[e['time']];d=e['direction'];sign=1 if d=='BULLISH' else -1
        need(z['index']==i and z['direction']==d and e['context']==z['context'] and e['original_response']==z['response'] and e['original_outcome']==z['price_structure_outcome'],'SUBTYPE_PARITY')
        need(m.measure(rows,i,d)==e['original_response'] and m.recognition_outcome(rows,i,e)==e['original_outcome'],'OUTCOME_PARITY')
        lm={}
        for lag in LANDMARKS:
            j=i+int(lag)//3;prior=e['landmarks'][lag];status=prior['status']
            if status!='AT_RISK':
                if status=='ALREADY_RETURNED':
                    need(j<len(rows) and q.connected(rows[i:j+1]) and not all(q.across(r,e['wall'],sign) for r in rows[i:j+1]),'RETURN_PARITY')
                lm[lag]=dict(status=status);continue
            need(j<len(rows) and q.connected(rows[i:j+1]) and all(q.across(r,e['wall'],sign) for r in rows[i:j+1]),'RISK_PARITY')
            f=prior['features'];r=rows[j]
            need(f['time']==r['time'] and f['available_at']==r['available_at'] and f['spot']==r['quote_spot'] and f['close']==w.close(r),'LANDMARK_IDENTITY')
            need(prior['response']==m.measure(rows,j,d) and prior['future_hold']==m.recognition_outcome(rows,j,e),'LANDMARK_OUTCOME_PARITY')
            pf=price_features(rows,i,j,e['wall'],d)
            need(abs(pf['quote_distance']-f['distance'])<1e-8,'DISPLACEMENT_PARITY')
            lm[lag]=dict(status=status,price=pf,flags=enrich(pf,f['flags']),prior_features=f,response=prior['response'],future_hold=prior['future_hold'])
        out.append(dict(label=label,time=e['time'],mode=e['mode'],side=e['side'],wall=e['wall'],direction=d,subtype=e['context']['subtype'],original_outcome=e['original_outcome'],landmarks=lm))
    return out
def summarize(events):
    groups=defaultdict(list)
    for e in events:
        for lag,l in e['landmarks'].items():groups['|'.join((e['mode'],e['side'],e['subtype'],lag))].append(dict(l,label=e['label']))
    out={}
    for key,ls in sorted(groups.items()):
        risk=[x for x in ls if x['status']=='AT_RISK'];flags={};bins={}
        for field in ('quote_bin','close_bin','acceptance_bin','normalized_bin'):
            gg=defaultdict(list)
            for x in risk:gg[x['price'][field]].append(x)
            bins[field]={k:q.metrics(v) for k,v in sorted(gg.items())}
        if risk:
            for name in risk[0]['flags']:
                flags[name]={z:q.metrics([x for x in risk if x['flags'][name] is val]) for z,val in [('YES',True),('NO',False),('UNAVAILABLE',None)]}
        out[key]=dict(initial=len(ls),status=dict(Counter(x['status'] for x in ls)),baseline=q.metrics(risk),bins=bins,flags=flags)
    return out
def self_test():
    from datetime import datetime,timedelta
    t=datetime.fromisoformat('2026-12-31T10:00:00+05:30')
    def row(i,o,h,l,c,spot):
        return dict(time=(t+i*timedelta(minutes=3)).isoformat(),available_at=(t+i*timedelta(minutes=3,seconds=30)).isoformat(),expiry='x',quote_spot=spot,body=dict(open=o,high=h,low=l,close=c))
    rs=[row(i,90,95,85,90,90) for i in range(11)]+[row(11,90,120,89,115,112),row(12,115,129,111,125,123)]
    a=price_features(rs,11,11,100,'BULLISH')
    need(a['min_distance']==12 and a['prior_atr10']==10 and a['normalized']==1.2 and a['acceptance_bin']=='10_TO_LT20','ACCEPTANCE_TEST')
    mirror=[dict(r,quote_spot=200-r['quote_spot'],body=dict(open=200-r['body']['open'],high=200-r['body']['low'],low=200-r['body']['high'],close=200-r['body']['close'])) for r in rs]
    need(price_features(mirror,11,11,100,'BEARISH')==a,'SYMMETRY')
    need(price_features(rs[:12],11,11,100,'BULLISH')==a,'NO_FUTURE_LEAKAGE')
    need(price_features(rs,11,12,100,'BULLISH')['price_flags']['FOLLOWTHROUGH_GE5_BOTH'],'FOLLOWTHROUGH')
    need(atr_prior(rs,5) is None and atr_prior(rs[:8]+[dict(rs[8],expiry='y')]+rs[9:],11) is None,'ATR_MISSING_GAP')
    need([point_bin(x) for x in (0,5,10,20)]==['0_TO_LT5','5_TO_LT10','10_TO_LT20','GE20'],'BIN_BOUNDARY')
    need(tri_and(None,True) is None,'MISSING_GUARD')
    # Exercise report join and aggregation on a complete synthetic break.
    e=dict(label='fixture',time=rs[11]['time'],mode='HYBRID6',side='CHHAT',wall=100,direction='BULLISH',context={'subtype':'DEMAND_PROXY'})
    ev=dict(e,index=11,response=m.measure(rs,11,'BULLISH'),price_structure_outcome=m.recognition_outcome(rs,11,e))
    prior_flags={k:True for k in ('LOCAL_PCR_ALIGNED','LADDER_PCR_ALIGNED','LOCAL_AND_LADDER','CRICKET_ALIGNED','DEFENDING_WALL_MIGRATED','BOTH_NEIGHBORS_9M_ALIGNED','MIGRATION_AND_NEIGHBOR','PCR_AND_CRICKET')}
    ls={}
    for lag,j in [('0',11),('3',12)]:
        r=rs[j];f=dict(time=r['time'],available_at=r['available_at'],spot=r['quote_spot'],close=w.close(r),distance=r['quote_spot']-100,flags=prior_flags)
        ls[lag]=dict(status='AT_RISK',features=f,response=m.measure(rs,j,'BULLISH'),future_hold=m.recognition_outcome(rs,j,e))
    ls.update({'6':{'status':'UNAVAILABLE'},'9':{'status':'UNAVAILABLE'}})
    hi=dict(events=[dict(e,original_response=ev['response'],original_outcome=ev['price_structure_outcome'],landmarks=ls)])
    result=replay(rs,[],[],hi,dict(events=[ev]),'fixture')
    need(summarize(result)['HYBRID6|CHHAT|DEMAND_PROXY|0']['bins']['acceptance_bin']['10_TO_LT20']['n']==1,'REPORT_JOIN')
    need(result[0]['landmarks']['3']['flags']['FOLLOWTHROUGH_BOTH__CRICKET_ALIGNED'],'COMBINED_FEATURE')
    print('PAT06_BREAK_ACCEPTANCE_SELF_TEST_PASS',flush=True)
def main():
    ap=argparse.ArgumentParser(description=__doc__);ap.add_argument('--self-test',action='store_true')
    for name in ('repo','pat05-report','subtype-report','pat-report','matrix-report','wall-report','report'):ap.add_argument('--'+name,type=Path)
    a=ap.parse_args()
    for mod,pin in ((q,PIN),(b,q.PIN),(p,b.PAT_PIN),(m,p.MATRIX_PIN),(w,m.WALL_PIN),(m.transitions,w.TRANSITION_PIN)):
        need(hashlib.sha256(Path(mod.__file__).read_bytes()).hexdigest()==pin,'SOURCE_PIN:'+mod.__name__)
    self_test()
    if a.self_test:return
    need(all((a.repo,a.pat05_report,a.subtype_report,a.pat_report,a.matrix_report,a.wall_report,a.report)),'ARGS')
    out=a.report.resolve();safe_out(a.repo.resolve(),out)
    root=p.load(a.pat05_report/'summary.json');labels=root['qualified'];days=[x for x in labels if x<='2026-12-30']
    need(len(labels)==54 and len(days)==50 and days==sorted(set(days)) and days[-2:]==['2026-12-29','2026-12-30'] and set(labels)==set(days)|{'2026-12-31',*[f'2027-01-01_LATENCY_{n}' for n in (0,30,45)]},'COHORT')
    for dr,model in ((a.pat05_report,q.MODEL),(a.subtype_report,b.MODEL),(a.pat_report,p.MODEL),(a.matrix_report,m.MODEL),(a.wall_report,w.MODEL)):
        s=p.load(dr/'summary.json')
        need(s['model']==model and s['qualified']==labels and s['observation_only'] is True and s['engine_changed'] is False and s['broker_execution_enabled'] is False,'PROVENANCE')
    out.mkdir(parents=True,exist_ok=False);results={};pins={}
    for label in labels:
        paths=[d/(label+'.json') for d in (a.pat_report,a.matrix_report,a.wall_report,a.subtype_report,a.pat05_report)]
        (pa,ph),(ma,mh),(wa,wh),(su,sh),(hi,hh)=[q.read(x) for x in paths]
        need(root['input_session_sha256'][label]==[ph,mh,wh,sh],'PAT05_PARENT_HASH')
        need(all(x['label']==label for x in (pa,ma,wa,su,hi)) and wa['mode']==ma['mode']==pa['mode'],'SESSION_IDENTITY')
        need(b.replay(pa,ma,label)==su['events'],'SUBTYPE_PARENT_PARITY')
        sel=wa['selection'];mr=ma['rows'];need(len(sel)==len(mr),'ROW_COUNT')
        rows=[]
        for s,r in zip(sel,mr):
            need(all(s[k]==r[k] for k in ('time','available_at','expiry','spot')) and s['body']['close']==r['close'],'ROW_IDENTITY')
            rows.append(dict(time=s['time'],available_at=s['available_at'],expiry=s['expiry'],quote_spot=s['spot'],body=s['body']))
        es=replay(rows,sel,mr,hi,su,label);results[label]=es;pins[label]=[ph,mh,wh,sh,hh]
        write_atomic(out/(label+'.json'),dict(label=label,events=es))
        print('PAT06_SESSION',label,len(es),flush=True)
    splits=dict(HISTORICAL_48=days[:-2],EARLY_24=days[:24],LATE_24=days[24:-2],REFERENCE_29_30=days[-2:])
    splits.update({k:[k] for k in labels if k not in days})
    cohorts={k:summarize([e for day in ds for e in results[day]]) for k,ds in splits.items()}
    write_atomic(out/'summary.json',dict(model=MODEL,qualified=labels,cohorts=cohorts,input_session_sha256=pins,observation_only=True,engine_changed=False,broker_execution_enabled=False,auto_promotion=False,
        notes=['Report-only; fixed point bins [0,5),[5,10),[10,20),>=20; min signed quote and close displacement; quote/close separately. Prior ATR10 arithmetic mean of ten completed true ranges before event (requires eleven prior rows); frozen at event, missing separately. No threshold tuning.',
               'Directional candle close strength >=75% of range, whole candle beyond wall, signed price advance since break, retreat from observed high/low peak. Intrabar ordering unavailable. Followthrough only at later landmarks. Existing PAT05 flags preserved. All outcomes measured from the landmark quote; no trading inference.',
               'Compare within subtype, mode, landmark and cohort; survivor attrition explicit; Jan1 scenarios non-independent; exploratory historical halves, independent forward validation required.']))
    def small(x):return [x['n'],x['favorable_pct'],x['held_pct']]
    for co in ('HISTORICAL_48','EARLY_24','LATE_24'):
        for k,v in cohorts[co].items():
            if k.startswith(('HYBRID6','HYBRID9')) and ('DEMAND_PROXY' in k or 'UNWINDING_PROXY' in k):
                fs={z:{s:small(x) for s,x in ff.items()} for z,ff in v['flags'].items() if z in ('MIN_GE10','MIN_GE20','MIN_GE_HALF_ATR','CLOSE_TOP_DIRECTIONAL_QUARTER','WHOLE_CANDLE_ACROSS','FOLLOWTHROUGH_BOTH','FOLLOWTHROUGH_GE5_BOTH','RETAIN_HALF_PEAK','MIN_GE10__LOCAL_AND_LADDER','MIN_GE_HALF_ATR__MIGRATION_AND_NEIGHBOR','FOLLOWTHROUGH_BOTH__CRICKET_ALIGNED')}
                print('PAT06_COMPARE',co,k,json.dumps(dict(status=v['status'],baseline=small(v['baseline']),bins={name:{z:small(x) for z,x in vals.items()} for name,vals in v['bins'].items()},flags=fs),separators=(',',':')),flush=True)
    for day,lo,hi in [('2026-12-31','12:24','13:15'),('2027-01-01_LATENCY_30','09:30','10:15')]:
        for e in results[day]:
            if e['mode']=='HYBRID6' and lo<=e['time'][11:16]<=hi:
                focus={k:v for k,v in e.items() if k!='landmarks'}
                focus['landmarks']={l:{k:v for k,v in z.items() if k!='prior_features'} for l,z in e['landmarks'].items()}
                print('PAT06_FOCUS',day,json.dumps(focus,separators=(',',':')),flush=True)
    print('PAT06_BREAK_ACCEPTANCE_RESEARCH_COMPLETE',out,flush=True)
if __name__=='__main__':main()
