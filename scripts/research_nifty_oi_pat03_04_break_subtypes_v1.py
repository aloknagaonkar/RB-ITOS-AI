"""Read-only report replay: symmetric PAT03/04 break-flow subtypes, not trade rules."""
import argparse
import hashlib
import json
import sys
from collections import Counter, defaultdict
from pathlib import Path
from statistics import median
sys.path.insert(0,str(Path(__file__).resolve().parent))
import research_nifty_oi_pat01_04_refinement_v1 as p
from research_nifty_oi_pat01_04_refinement_v1 import m, need, safe_out, write_atomic

MODEL='PAT03_04_BREAK_SUBTYPES_RESEARCH_V1'
PAT_PIN='08583e34d7e24af024fc04caf22afe0cb2201aa102226d9f2da0d8a823e83aa6'
BREAKS={p.PAT[side,True]:side for side in p.SIDES}
PCRS=('WALL','LADDER','ATM','FIXED')

def classify(f,side):
    if not f:return 'UNAVAILABLE'
    q=f.get('call_quadrant' if side=='CHHAT' else 'put_quadrant')
    delta=f.get('delta3')
    if q is None or q=='UNAVAILABLE' or delta is None:return 'UNAVAILABLE'
    if q=='SHORT_COVERING' and delta<0:return 'UNWINDING_PROXY'
    if q=='LONG_BUILDUP' and delta>0:return 'DEMAND_PROXY'
    if q in ('LONG_UNWINDING','SHORT_BUILDUP','FLAT'):return q
    return 'INCONSISTENT_OR_OTHER'

def pcr_context(e,r):
    f=e['at_flow'] or {}
    cand=r['pcr_features'][e['mode']][e['direction']]
    return dict(WALL=f.get('local_pcr'),LADDER=f.get('ladder_pcr'),ATM=cand['ATM'],FIXED=cand['FIXED'])

def aligned(feature,d):
    if not feature or feature.get('momentum') in (None,'UNAVAILABLE'):return 'UNAVAILABLE'
    if feature['momentum']==d:return 'ALIGNED'
    if feature['momentum'] in m.DIRS:return 'OPPOSED'
    return 'MIXED_OR_FLAT'

def contexts(e,r):
    f=e['at_flow'] or {};d=e['direction']
    opposite=f.get('put_quadrant' if e['side']=='CHHAT' else 'call_quadrant')
    pc=pcr_context(e,r)
    return dict(subtype=classify(f,e['side']),prior_subtype=classify(e['prior_flow'],e['side']),
                opposite_quadrant=opposite,opposite_premium_down=opposite in ('SHORT_BUILDUP','LONG_UNWINDING'),
                pcr=pc,pcr_alignment={k:aligned(v,d) for k,v in pc.items()},
                cricket=r['cricket'],cricket_aligned=bool(r['cricket'] and r['cricket']['direction']==d),
                prior_weak=e['prior_flow_class']=='WEAK_2OF3',
                prior_warning='WEAK_2OF3' in e['warning_break_match'],
                phase=e['phase']['kind'],distance=abs(e['spot']-e['wall']))

def stats(events):
    n=len(events);holds=Counter(e['price_structure_outcome'] for e in events);resp=Counter(e['response']['outcome'] for e in events)
    complete=holds['HELD_9M']+holds['FAILED_RETURN'];resolved=resp['FAVORABLE_20']+resp['ADVERSE_20']+resp['NO_20_MOVE']
    return dict(n=n,structure=dict(holds),held_pct=round(100*holds['HELD_9M']/complete,2) if complete else None,
                response=dict(resp),favorable_pct=round(100*resp['FAVORABLE_20']/resolved,2) if resolved else None,
                median_close5=median([e['response']['close5'] for e in events if e['response']['close5'] is not None]) if any(e['response']['close5'] is not None for e in events) else None,
                existing_exact=sum(e['existing_same_entry'] for e in events),existing_directional=sum(e['existing_any_directional_entry'] for e in events),
                neutral_exact=sum(e['same_mode_neutral_entry'] for e in events),ladder_exact=sum(e['same_mode_ladder_entry'] for e in events),
                prior_weak=sum(e['context']['prior_weak'] for e in events),prior_warning=sum(e['context']['prior_warning'] for e in events),
                unique_sessions=len({e['label'] for e in events}))

def grouped(events,key):
    groups=defaultdict(list)
    for e in events:groups[key(e)].append(e)
    return {k:stats(v) for k,v in sorted(groups.items())}

def landmark_stats(events):
    groups=defaultdict(list)
    for e in events:
        f=e['followup_3m']
        if f is not None:groups[e['context']['subtype']+'|'+f['subtype']+'|'+('STILL_ACROSS' if f['still_across'] else 'RETURNED')].append(f['response'])
    return {k:dict(n=len(v),response=dict(Counter(x['outcome'] for x in v))) for k,v in sorted(groups.items())}

def summarize(events):
    result={}
    for mode in p.MODES:
        for side in p.SIDES:
            es=[e for e in events if e['mode']==mode and e['side']==side]
            sub=defaultdict(list)
            for e in es:sub[e['context']['subtype']].append(e)
            ans={}
            for k,items in sorted(sub.items()):
                c=lambda e:e['context']
                filters={'OPPOSITE_PREMIUM_DOWN':lambda e:c(e)['opposite_premium_down'],
                         'PRIOR_WEAK':lambda e:c(e)['prior_weak'],
                         'CRICKET_AGREES':lambda e:c(e)['cricket_aligned'],
                         'LOCAL_AND_LADDER_AGREE':lambda e:all(c(e)['pcr_alignment'][q]=='ALIGNED' for q in ('WALL','LADDER'))}
                for q in PCRS:filters[q+'_AGREES']=lambda e,q=q:c(e)['pcr_alignment'][q]=='ALIGNED'
                ans[k]=dict(baseline=stats(items),filters={name:stats([e for e in items if pred(e)]) for name,pred in filters.items()},
                            pcr_ablation={q:grouped(items,lambda e,q=q:c(e)['pcr_alignment'][q]) for q in PCRS},
                            phases=grouped(items,lambda e:c(e)['phase']),prior_flow=grouped(items,lambda e:e['prior_flow_class']),
                            opposite_leg=grouped(items,lambda e:str(c(e)['opposite_quadrant'])),
                            existing_entry=grouped(items,lambda e:'EXACT' if e['existing_same_entry'] else 'NOT_EXACT'),
                            lock_outcomes=dict(Counter(e['lock_outcome'] for e in items)))
            result[mode+'|'+side]=dict(total=stats(es),subtypes=ans,landmark_3m=landmark_stats(es),
                                      landmark_3m_unavailable=sum(e['followup_3m'] is None for e in es))
    return result

def replay(pa,ma,label):
    need(pa['label']==ma['label']==label and pa['mode']==ma['mode'],'SESSION_IDENTITY')
    rows=ma['rows']; timeline=pa['timeline']
    need(len(rows)==len(timeline),'ROW_COUNT')
    for r,t in zip(rows,timeline):
        need(all(r[k]==t[k] for k in ('time','available_at','spot','close','phase','cricket')),'TIMELINE_IDENTITY')
    q=[dict(time=r['time'],available_at=r['available_at'],expiry=r['expiry'],quote_spot=r['spot'],body={'close':r['close']}) for r in rows]
    expected=Counter((i,mode,a['old_role'],a['wall'],a['direction']) for i,r in enumerate(rows) for mode,aa in r['wall_recognition'].items() for a in aa)
    found=Counter();out=[]
    for e in pa['events']:
        if e['pattern'] not in BREAKS:continue
        i=e['index'];mode=e['mode'];side=e['side'];d=e['direction'];k=e['wall'];r=rows[i]
        need(BREAKS[e['pattern']]==side and m.DIRECTION[side]==d,'DIRECTION_IDENTITY')
        need(all(e[z]==r[z] for z in ('time','available_at','spot','close','phase')),'EVENT_IDENTITY')
        key=(i,mode,side,k,d);found[key]+=1
        rec=[a for a in r['wall_recognition'][mode] if a['wall']==k and a['old_role']==side and a['direction']==d]
        need(len(rec)==1 and rec[0]['outcome']==e['price_structure_outcome']==m.recognition_outcome(q,i,e),'STRUCTURE_PARITY')
        need(e['response']==m.measure(q,i,d),'RESPONSE_PARITY')
        for x,y in (('existing','LEGACY_LADDER'),('neutral',mode+'_NEUTRAL'),('ladder',mode+'_LADDER')):
            need(e[x]==r['variants'][y],'ADVISORY_PARITY')
        a=dict(e,label=label,context=contexts(e,r),followup_3m=None,lock_outcome='NOT_APPLICABLE' if not mode.startswith('HYBRID') else 'NO_MATCHED_LOCK')
        if mode.startswith('HYBRID'):
            ls=[l for l in ma['locks'] if l['time']==e['time'] and l['wall']==k and l['direction']==d and l['old_role']==side and l['persistence']==int(mode[-1])]
            need(len(ls)<=1,'LOCK_DUPLICATE')
            if ls:a['lock_outcome']=ls[0]['status']
        f=e['post_event_flow'].get('3')
        if f is not None:
            j=i+1;need(j<len(q) and m.w.cont(q[i],q[j]) and m.ts(q[j]['available_at'])>m.ts(q[i]['available_at']),'LANDMARK_CONTINUITY')
            sign=1 if d=='BULLISH' else -1
            a['followup_3m']=dict(time=q[j]['time'],available_at=q[j]['available_at'],subtype=classify(f,side),
                still_across=sign*(q[j]['quote_spot']-k)>0 and sign*(q[j]['body']['close']-k)>0,
                local_pcr=f['local_pcr'],ladder_pcr=f['ladder_pcr'],cricket=rows[j]['cricket'],response=m.measure(q,j,d))
        out.append(a)
    need(expected==found and all(n==1 for n in found.values()),'BREAK_EVENT_PARITY')
    return out

def self_test():
    for side,leg in [('CHHAT','call'),('FARSH','put')]:
        for quadrant,delta,expected in [('SHORT_COVERING',-1,'UNWINDING_PROXY'),('LONG_BUILDUP',1,'DEMAND_PROXY'),('LONG_BUILDUP',-1,'INCONSISTENT_OR_OTHER'),('UNAVAILABLE',None,'UNAVAILABLE')]:
            need(classify({leg+'_quadrant':quadrant,'delta3':delta},side)==expected,'SYMMETRY')
        need(classify(None,side)=='UNAVAILABLE','MISSING')
    need(aligned({'momentum':'BEARISH'},'BULLISH')=='OPPOSED','PCR_CONFLICT')
    need(aligned(None,'BULLISH')=='UNAVAILABLE','MISSING_PCR')
    need(aligned({'momentum':'MIXED'},'BULLISH')=='MIXED_OR_FLAT','PCR_MIXED')
    need(stats([])['held_pct'] is None,'EMPTY_STATS')
    # Exercise complete report join, outcome recomputation and future isolation.
    from datetime import datetime,timedelta
    t=datetime.fromisoformat('2026-12-31T10:00:00+05:30')
    pc=dict(ratio=1.1,momentum='BULLISH',strikes=[50,100,150])
    f=dict(call_quadrant='LONG_BUILDUP',put_quadrant='LONG_UNWINDING',delta3=1,local_pcr=pc,ladder_pcr=pc)
    r=[]
    for i,spot in enumerate((90,110,115,125,130,135,140,145)):
        at=t+timedelta(minutes=3*i)
        r.append(dict(time=at.isoformat(),available_at=(at+timedelta(seconds=30)).isoformat(),spot=spot,close=spot,expiry='x',
            phase={'kind':'CONTINUATION'},cricket=None,variants={'LEGACY_LADDER':{},'HYBRID6_LADDER':{},'HYBRID6_NEUTRAL':{}},
            pcr_features={'HYBRID6':{'BULLISH':{k:pc for k in PCRS}}},wall_recognition={k:[] for k in p.MODES}))
    r[1]['wall_recognition']['HYBRID6']=[dict(wall=100,old_role='CHHAT',direction='BULLISH',outcome='HELD_9M')]
    q=[dict(x,quote_spot=x['spot'],body={'close':x['close']}) for x in r]
    ev={k:r[1][k] for k in ('time','available_at','spot','close','phase')}
    ev.update(index=1,mode='HYBRID6',side='CHHAT',direction='BULLISH',wall=100,pattern=p.PAT['CHHAT',True],prior_flow=None,
              at_flow=f,prior_flow_class='UNAVAILABLE',warning_break_match=[],existing={},neutral={},ladder={},
              existing_same_entry=False,existing_any_directional_entry=False,same_mode_neutral_entry=False,same_mode_ladder_entry=False,
              price_structure_outcome='HELD_9M',response=m.measure(q,1,'BULLISH'),post_event_flow={'3':f})
    pa=dict(label='fixture',mode='fixture',timeline=r,events=[ev]);ma=dict(label='fixture',mode='fixture',rows=r,locks=[])
    a=replay(pa,ma,'fixture')[0]
    need(a['context']['subtype']=='DEMAND_PROXY' and a['followup_3m']['still_across'],'REPORT_JOIN')
    need(summarize([a])['HYBRID6|CHHAT']['subtypes']['DEMAND_PROXY']['baseline']['n']==1,'SUMMARY_JOIN')
    ev['post_event_flow']={'3':dict(f,call_quadrant='SHORT_COVERING',delta3=-1)}
    b=replay(pa,ma,'fixture')[0]
    need(a['context']==b['context'] and b['followup_3m']['subtype']=='UNWINDING_PROXY','NO_FUTURE_LEAKAGE')
    print('PAT_BREAK_SUBTYPES_SELF_TEST_PASS',flush=True)

def main():
    ap=argparse.ArgumentParser(description=__doc__);ap.add_argument('--self-test',action='store_true')
    for k in ('repo','pat-report','matrix-report','report'):ap.add_argument('--'+k,type=Path)
    a=ap.parse_args()
    for mod,pin in ((p,PAT_PIN),(m,p.MATRIX_PIN),(m.w,m.WALL_PIN),(m.transitions,m.w.TRANSITION_PIN)):
        need(hashlib.sha256(Path(mod.__file__).read_bytes()).hexdigest()==pin,'SOURCE_PIN:'+mod.__name__)
    self_test()
    if a.self_test:return
    need(all((a.repo,a.pat_report,a.matrix_report,a.report)),'ARGS')
    out=a.report.resolve();safe_out(a.repo.resolve(),out)
    for d,model in ((a.pat_report,p.MODEL),(a.matrix_report,m.MODEL)):
        s=p.load(d/'summary.json')
        need(s['model']==model and s['observation_only'] is True and s['engine_changed'] is False and s['broker_execution_enabled'] is False and s['auto_promotion'] is False,'REPORT_PROVENANCE')
        if model==p.MODEL:labels=s['qualified']
        else:need(labels==s['qualified'],'COHORT_PARITY')
    days=[x for x in labels if x<='2026-12-30']
    need(len(labels)==54 and len(days)==50 and days==sorted(set(days)) and days[-2:]==['2026-12-29','2026-12-30'] and set(labels)==set(days)|{'2026-12-31',*[f'2027-01-01_LATENCY_{n}' for n in (0,30,45)]},'COHORT')
    out.mkdir(parents=True,exist_ok=False);results={};hashes={}
    for label in labels:
        paths=[d/(label+'.json') for d in (a.pat_report,a.matrix_report)]
        raw=[x.read_bytes() for x in paths];hashes[label]=[hashlib.sha256(x).hexdigest() for x in raw]
        es=replay(*(json.loads(x) for x in raw),label);results[label]=es
        write_atomic(out/(label+'.json'),dict(label=label,events=es))
        print('PAT_BREAK_SUBTYPES_SESSION',label,len(es),flush=True)
    splits=dict(HISTORICAL_48=days[:-2],EARLY_24=days[:24],LATE_24=days[24:-2],REFERENCE_29_30=days[-2:])
    splits.update({k:[k] for k in labels if k not in days})
    cohorts={k:summarize([e for day in ds for e in results[day]]) for k,ds in splits.items()}
    write_atomic(out/'summary.json',dict(model=MODEL,qualified=labels,cohorts=cohorts,input_session_sha256=hashes,observation_only=True,engine_changed=False,broker_execution_enabled=False,auto_promotion=False,
        notes=['Subtypes at observed break only: relevant broken-wall CE for bullish/PAT04, PE for bearish/PAT03. Premium rise plus OI decline = unwinding proxy; premium rise plus OI increase = demand proxy. These are descriptive price/OI quadrants, not participant intent.',
               'Prior weakening/alerts are separate, not prerequisites. Compare exact broken-wall three-strike and ladder PCR, ATM and fixed PCR from matrix, raw Cricket and exact existing entry. No new thresholds or signals. Same events overlap across wall modes; never pool modes or Jan1 latency scenarios.',
               'Held9m and +/-20 responses are sampled-price outcomes, not execution. Three-minute landmark uses evidence then available and measures subsequent response from the landmark quote; it is not an initial break feature. Missing landmark retained separately. Lock outcome only retrospective.',
               'Historical halves descriptive, not independent holdout after prior research. No trade P&L, promotion or live modifications. Independent forward validation needed.']))
    for co,groups in cohorts.items():
        for key,v in groups.items():
            print('PAT_BREAK_SUBTYPES_COMPARISON',co,key,json.dumps({k:x['baseline'] for k,x in v['subtypes'].items()},separators=(',',':')),flush=True)
            if co in ('HISTORICAL_48','EARLY_24','LATE_24') and key.startswith(('HYBRID6','HYBRID9')):
                for k,x in v['subtypes'].items():
                    if k in ('UNWINDING_PROXY','DEMAND_PROXY'):
                        print('PAT_BREAK_SUBTYPES_ABLATION',co,key,k,json.dumps(x['filters'],separators=(',',':')),flush=True)
    for label,lo,hi in [('2026-12-31','12:24','13:15'),('2027-01-01_LATENCY_30','09:30','10:15')]:
        for e in results[label]:
            if lo<=e['time'][11:16]<=hi and e['mode'] in ('LEGACY','HYBRID6','HYBRID9'):
                fields=('time','mode','side','wall','spot','context','prior_flow','at_flow','existing_blockers','price_structure_outcome','response','followup_3m','lock_outcome')
                print('PAT_BREAK_SUBTYPES_FOCUS',label,json.dumps({k:e[k] for k in fields},separators=(',',':')),flush=True)
    print('PAT03_04_BREAK_SUBTYPES_RESEARCH_COMPLETE',out,flush=True)
if __name__=='__main__':main()
