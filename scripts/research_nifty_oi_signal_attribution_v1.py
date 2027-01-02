"""UPL02: observation-only advisory attribution and opportunity qualification.

Existing advisory episode starts form denominator, including unmatched episodes.
At each start match exact wall, setup and direction to lifecycle facts available
at that observation, never its eventual outcome. Compare all starts and as-of
states for each wall method/profile separately. A later confirmation is not
retroactive validation. Independently evaluate first lifecycle confirmations,
deduplicated per exact wall/family/direction/observation within a mode/profile.
Classify existing advisory at confirmation, earlier in preceding continuous
15m, another same/opposite direction advisory, or none. Use original birth
blockers only as context, not inferred current gate failures.
Measure same-time spot response, birth-to-confirm movement and later response.
For premium research choose nearest strictly ITM contract at each starting
quote, keep that exact expiry and contract identity for next five samples.
This is a hypothetical reference, not necessarily the service-selected contract.
LTP only, no fills/spreads/fees, no actual P&L. Cost sensitivities 0/2/5 premium
points per round trip are illustrative only; missing contract/premium excluded
with explicit attrition. No broker, orders, production edits or promotion.
"""
import argparse,hashlib,json,math,sys
from collections import Counter,defaultdict
from contextlib import closing
from pathlib import Path
from statistics import median
sys.path.insert(0,str(Path(__file__).resolve().parent))
import research_nifty_oi_unified_pattern_lifecycle_v1 as u
from research_nifty_oi_unified_pattern_lifecycle_v1 import a6,q,b,p,m,w,core,need,safe_out,write_atomic
MODEL='UPL02_SIGNAL_ATTRIBUTION_RESEARCH_V1'
PIN='ad0f263e1f65defcef9fc74b2078f0011039a1dff72ac0ee8dd97d50523ee42a'
BUY=('BUY CALL (CE)','BUY PUT (PE)')
MODES=p.MODES
PROFILES=u.PROFILES
COSTS=(0,2,5)

def event_key(e):return (p.DISPLAY[e['pattern']],e['wall'],e['direction'])
def advisory_key(v):return (v['setup'],v['wall'],v['direction'])
def premium(rows,i,d):
    """LTP excursion, frozen nearest strictly ITM contract, five later samples."""
    r=rows[i];bull=d=='BULLISH';spot=r['quote_spot'];leg='call' if bull else 'put'
    # choose mathematical nearest ITM strike, do not silently skip missing to another.
    k=(math.ceil(spot/50)-1)*50 if bull else (math.floor(spot/50)+1)*50
    init=r['legs'].get(k);ltp=init and init.get(leg+'_ltp')
    if not init or not core.identity(init) or not core.num(ltp) or ltp<=0:
        return dict(status='ENTRY_UNAVAILABLE',strike=k)
    xs=[];reason='END_OR_GAP'
    for j in range(i+1,min(i+6,len(rows))):
        s=rows[j]
        if not q.connected(rows[j-1:j+1]):break
        if m.ts(s['time'])<=m.ts(r['available_at']):reason='AVAILABILITY_OVERLAP';break
        if not core.same_keys([r,s],k):reason='IDENTITY_UNAVAILABLE';break
        v=s['legs'][k].get(leg+'_ltp')
        if not core.num(v) or v<=0:reason='LTP_UNAVAILABLE';break
        xs.append(v-ltp)
    if len(xs)==5:reason='COMPLETE'
    return dict(status=reason,strike=k,expiry=r['expiry'],key=init['keys'][0 if bull else 1],entry_ltp=ltp,samples=len(xs),
                close5_delta=xs[4] if len(xs)==5 else None,max_favorable=max([0,*xs]),max_adverse=min([0,*xs]),
                cost_sensitivity={str(c):xs[4]-c for c in COSTS} if len(xs)==5 else {})
def timeline_state(e,profile,j,rows):
    """Only trace entries available no later than current observation."""
    i=e['frames'][0]['index']
    if i>j or m.elapsed(rows[i],rows[j])>15:return None
    tr=[t for t in e['profiles'][profile]['trace'] if t['index']<=j and m.ts(t['available_at'])<=m.ts(rows[j]['available_at'])]
    if not tr:return None
    last=tr[-1]
    if last['index']!=j and last['state'] not in ('INVALIDATED','UNAVAILABLE'):return None
    return last['state']
def asof_match(index,mode,key,profile,j,rows):
    possible=[]
    for e in index.get((mode,key),[]):
        state=timeline_state(e,profile,j,rows)
        if state is not None:possible.append((e['frames'][0]['index'],state,e))
    if not possible:return 'NO_MATCHED_PATTERN',None,0
    possible.sort(key=lambda x:x[0],reverse=True)
    _,state,e=possible[0]
    return state,e,len(possible)
def prior_exact(rows,mr,j,key):
    for i in range(j,max(-1,j-6),-1):
        if not q.connected(rows[i:j+1]) or m.elapsed(rows[i],rows[j])>15:break
        v=mr[i]['variants']['LEGACY_LADDER']
        if v['action'] in BUY and advisory_key(v)==key:return i
    return None
def category(rows,mr,j,key):
    i=prior_exact(rows,mr,j,key);v=mr[j]['variants']['LEGACY_LADDER']
    if i==j:return 'EXACT_AT_CONFIRM',i
    if i is not None:return 'EXACT_EARLIER_15M',i
    if v['action'] in BUY:return ('OTHER_SAME_DIRECTION' if v['direction']==key[2] else 'OPPOSITE_DIRECTION'),None
    return 'NO_DIRECTIONAL_ADVISORY',None
def observation(rows,j,d,label,prem_cache):
    key=(j,d)
    if key not in prem_cache:prem_cache[key]=premium(rows,j,d)
    return dict(label=label,index=j,time=rows[j]['time'],available_at=rows[j]['available_at'],spot=rows[j]['quote_spot'],
                direction=d,response=m.measure(rows,j,d),premium=prem_cache[key])
def replay(rows,mr,events,label):
    idx=defaultdict(list);cache={};adv=[];conf=[]
    for e in events:
        need(e['label']==label and e['time']==rows[e['frames'][0]['index']]['time'],'EVENT_IDENTITY')
        idx[e['mode'],event_key(e)].append(e)
    for j,r in enumerate(mr):
        v=r['variants']['LEGACY_LADDER']
        if v['action'] not in BUY or not v.get('episode_start'):continue
        base=observation(rows,j,v['direction'],label,cache)
        need(base['response']==v['response'],'EXISTING_RESPONSE_PARITY')
        for mode in MODES:
            for profile in PROFILES:
                state,e,n=asof_match(idx,mode,advisory_key(v),profile,j,rows)
                adv.append(dict(base,mode=mode,profile=profile,category=state,setup=v['setup'],wall=v['wall'],score=v['score'],
                                gates=v['gates'],matched_count=n,birth_time=e and e['time'],subtype=e and e['subtype']))
    dedup={}
    for e in events:
        i=e['frames'][0]['index'];key=event_key(e);d=e['direction']
        for pr,x in e['profiles'].items():
            if x['first_confirm'] is None:continue
            j=i+x['first_confirm']//3
            need(j<len(rows) and x['confirm_available_at']==rows[j]['available_at'],'CONFIRM_IDENTITY')
            need(timeline_state(e,pr,j,rows)=='CONFIRMED','CONFIRM_ASOF')
            k=(e['mode'],pr,j,key)
            if k not in dedup:dedup[k]=[]
            dedup[k].append((i,e))
    for (mode,pr,j,key),items in sorted(dedup.items(),key=lambda kv:(kv[0][0],kv[0][1],kv[0][2],str(kv[0][3]))):
        i,e=max(items,key=lambda x:x[0]);x=e['profiles'][pr];d=e['direction']
        base=observation(rows,j,d,label,cache);need(base['response']==x['confirmation_response'],'CONFIRM_RESPONSE_PARITY')
        cat,old=category(rows,mr,j,key);birth=observation(rows,i,d,label,cache)
        s=u.sign(d);move=s*(rows[j]['quote_spot']-rows[i]['quote_spot'])
        # Only observed past closes relative to birth quote; not a future outcome.
        path=[s*(w.close(rows[t])-rows[i]['quote_spot']) for t in range(i+1,j+1) if m.ts(rows[t]['time'])>m.ts(rows[i]['available_at'])]
        oldv=mr[j]['variants']['LEGACY_LADDER']
        same_dir=oldv['action'] in BUY and oldv['direction']==d
        conf.append(dict(base,mode=mode,profile=pr,category=cat,setup=key[0],wall=key[1],subtype=e['subtype'],
                         duplicate_births=len(items)-1,birth_time=birth['time'],birth_index=i,birth_response=birth['response'],
                         birth_premium=birth['premium'],birth_blockers=e['existing_blockers'],delay_seconds=(m.ts(rows[j]['available_at'])-m.ts(rows[i]['available_at'])).total_seconds(),
                         observed_displacement=move,prior_favorable20=any(v>=20 for v in path),prior_adverse20=any(v<=-20 for v in path),
                         existing_at_confirm=dict(action=oldv['action'],setup=oldv['setup'],wall=oldv['wall'],direction=oldv['direction'],gates=oldv['gates'],score=oldv['score']),
                         earlier_exact_index=old,any_same_direction_at_confirm=same_dir,
                         future_hold=m.recognition_outcome(rows,j,e)))
    return adv,conf
def metrics(xs):
    r=Counter(x['response']['outcome'] for x in xs);n=sum(r[k] for k in ('FAVORABLE_20','ADVERSE_20','NO_20_MOVE'))
    pri=[x['premium'] for x in xs];valid=[x for x in pri if x['status']=='COMPLETE']
    med=lambda a:median(a) if a else None
    return dict(n=len(xs),sessions=len({x['label'] for x in xs}),response=dict(r),favorable_pct=round(100*r['FAVORABLE_20']/n,2) if n else None,
                median_close5=med([x['response']['close5'] for x in xs if x['response']['close5'] is not None]),
                median_max_favorable=med([x['response']['max_favorable_close'] for x in xs]),
                median_max_adverse=med([x['response']['max_adverse_close'] for x in xs]),
                premium_status=dict(Counter(x['status'] for x in pri)),premium_complete=len(valid),
                premium_median_close5=med([x['close5_delta'] for x in valid]),
                premium_positive_pct={str(c):round(100*sum(x['cost_sensitivity'][str(c)]>0 for x in valid)/len(valid),2) if valid else None for c in COSTS},
                premium_median_after_cost={str(c):med([x['cost_sensitivity'][str(c)] for x in valid]) for c in COSTS})
def summarize(adv,conf):
    out={}
    for mode in MODES:
        for pr in PROFILES:
            aa=[x for x in adv if x['mode']==mode and x['profile']==pr];cc=[x for x in conf if x['mode']==mode and x['profile']==pr]
            def groups(xs,field):
                g=defaultdict(list)
                for x in xs:g[x[field]].append(x)
                return {k:metrics(v) for k,v in sorted(g.items(),key=lambda z:str(z[0]))}
            def details(xs):
                return dict(baseline=metrics(xs),category=groups(xs,'category'),by_setup={
                    k:dict(baseline=metrics(v),category=groups(v,'category')) for k,v in sorted(group_lists(xs,'setup').items(),key=lambda z:str(z[0]))})
            out[mode+'|'+pr]=dict(existing=details(aa),confirmation=details(cc),
                confirmation_by_subtype={str(k):dict(baseline=metrics(v),category=groups(v,'category')) for k,v in group_lists(cc,'subtype').items()},
                confirmation_prior_move={str(k):metrics(v) for k,v in group_lists(cc,'prior_favorable20').items()},
                median_confirmation_delay=median([x['delay_seconds'] for x in cc]) if cc else None,
                duplicate_births=sum(x['duplicate_births'] for x in cc),ambiguous_existing_matches=sum(x['matched_count']>1 for x in aa),
                blockers_no_exact=dict(Counter(k for x in cc if x['category'] not in ('EXACT_AT_CONFIRM','EXACT_EARLIER_15M') for k in x['birth_blockers'])))
    return out
def group_lists(xs,field):
    g=defaultdict(list)
    for x in xs:g[x[field]].append(x)
    return g
def self_test():
    from datetime import datetime,timedelta
    t=datetime.fromisoformat('2026-12-31T10:00:00+05:30')
    rows=[]
    for i in range(9):
        a=t+i*timedelta(minutes=3)
        rows.append(dict(time=a.isoformat(),available_at=(a+timedelta(seconds=30)).isoformat(),expiry='x',quote_spot=110,body={'close':110+i*5},
                         legs={100:dict(keys=['c100','p100'],call_ltp=10+i,put_ltp=20-i),150:dict(keys=['c150','p150'],call_ltp=20+i,put_ltp=30+i)}))
    need(premium(rows,0,'BULLISH')['close5_delta']==5 and premium(rows,0,'BEARISH')['strike']==150,'PREMIUM_IDENTITY')
    changed=[dict(r) for r in rows];changed[2]=dict(rows[2],expiry='y')
    need(premium(changed,0,'BULLISH')['status']!='COMPLETE','EXPIRY_GUARD')
    tr=[dict(index=i,available_at=rows[i]['available_at'],state=s) for i,s in [(0,'RECOGNIZED'),(1,'STRENGTHENING'),(2,'CONFIRMED')]]
    e=dict(frames=[{'index':0}],profiles={'CONTEXT_6':{'trace':tr}})
    need(timeline_state(e,'CONTEXT_6',0,rows)=='RECOGNIZED' and timeline_state(e,'CONTEXT_6',1,rows)=='STRENGTHENING','NO_RETROACTIVE_CONFIRM')
    need(timeline_state(e,'CONTEXT_6',2,rows)=='CONFIRMED','ASOF_CONFIRM')
    need(timeline_state(e,'CONTEXT_6',6,rows) is None,'EXPIRY_WINDOW')
    key=('Chhat Tooti',100,'BULLISH');v=dict(setup=key[0],wall=100,direction='BULLISH',action=BUY[0],score=6,gates=['PASS']*3)
    mr=[dict(variants={'LEGACY_LADDER':v if i==0 else dict(v,action='WAIT')}) for i in range(9)]
    need(category(rows,mr,1,key)==('EXACT_EARLIER_15M',0) and category(rows,mr,6,key)==('NO_DIRECTIONAL_ADVISORY',None),'MATCH_WINDOW')
    need(metrics([])['favorable_pct'] is None,'EMPTY_METRICS')
    # Complete event join: a future confirmation cannot classify the original advisory as confirmed.
    v=dict(v,episode_start=True,response=m.measure(rows,0,'BULLISH'),score=6,gates=['PASS']*3)
    mr[0]['variants']['LEGACY_LADDER']=v
    ev=dict(label='fixture',time=rows[0]['time'],mode='HYBRID6',pattern=p.PAT['CHHAT',True],side='CHHAT',wall=100,direction='BULLISH',
            subtype='DEMAND_PROXY',frames=[{'index':0}],existing_blockers=[])
    ev['profiles']={k:dict(trace=tr,first_confirm=6,confirm_available_at=rows[2]['available_at'],confirmation_response=m.measure(rows,2,'BULLISH')) for k in PROFILES}
    aa,cc=replay(rows,mr,[ev],'fixture')
    need(len(aa)==20 and len(cc)==4,'EPISODE_DENOMINATOR')
    need(all(x['category']=='RECOGNIZED' for x in aa if x['mode']=='HYBRID6'),'NO_FUTURE_CLASSIFICATION')
    need(all(x['category']=='EXACT_EARLIER_15M' for x in cc),'CONFIRM_ATTRIBUTION')
    need(summarize(aa,cc)['HYBRID6|CONTEXT_6']['existing']['baseline']['n']==1,'SUMMARY')
    print('UPL02_SIGNAL_ATTRIBUTION_SELF_TEST_PASS',flush=True)
def main():
    ap=argparse.ArgumentParser(description=__doc__);ap.add_argument('--self-test',action='store_true')
    for name in ('repo','upl-report','pat06-report','pat05-report','subtype-report','pat-report','matrix-report','wall-report','report'):ap.add_argument('--'+name,type=Path)
    a=ap.parse_args()
    for mod,h in ((u,PIN),(a6,u.PIN),(q,a6.PIN),(b,q.PIN),(p,b.PAT_PIN),(m,p.MATRIX_PIN),(w,m.WALL_PIN),(m.transitions,w.TRANSITION_PIN)):
        need(hashlib.sha256(Path(mod.__file__).read_bytes()).hexdigest()==h,'SOURCE_PIN:'+mod.__name__)
    m.pcr.verify();self_test()
    if a.self_test:return
    need(all(getattr(a,k) for k in ('repo','upl_report','pat06_report','pat05_report','subtype_report','pat_report','matrix_report','wall_report','report')),'ARGS')
    repo=a.repo.resolve();out=a.report.resolve();safe_out(repo,out)
    root=p.load(a.upl_report/'summary.json');labels=root['qualified'];days=[x for x in labels if x<='2026-12-30']
    need(len(labels)==54 and len(days)==50 and days==sorted(set(days)) and days[-2:]==['2026-12-29','2026-12-30'] and set(labels)==set(days)|{'2026-12-31',*[f'2027-01-01_LATENCY_{n}' for n in (0,30,45)]},'COHORT')
    parents=[(a.pat_report,p.MODEL),(a.matrix_report,m.MODEL),(a.wall_report,w.MODEL),(a.subtype_report,b.MODEL),(a.pat05_report,q.MODEL),(a.pat06_report,a6.MODEL),(a.upl_report,u.MODEL)]
    for dr,model in parents:
        s=p.load(dr/'summary.json');need(s['model']==model and s['qualified']==labels and s['observation_only'] is True and s['engine_changed'] is False and s['broker_execution_enabled'] is False,'PROVENANCE')
    common,svc,*_=m.dependencies(repo);out.mkdir(parents=True,exist_ok=False);res={};pins={}
    with closing(common.connect(repo/'data/lab.db')) as db:
        need(db.execute('PRAGMA query_only').fetchone()[0]==1,'READ_ONLY');db.execute('BEGIN')
        for label in labels:
            loaded=[q.read(dr/(label+'.json')) for dr,model in parents];(pa,ma,wa,su,hi,ac,up)=[x[0] for x in loaded];hs=[x[1] for x in loaded]
            need(root['input_session_sha256'][label]==hs[:6],'UPL_PARENT_HASH')
            need(all(x['label']==label for x in (pa,ma,wa,su,hi,ac,up)),'SESSION_IDENTITY')
            sel=wa['selection'];mr=ma['rows'];need(len(sel)==len(mr),'ROW_COUNT');rows=[]
            for s,r in zip(sel,mr):
                need(all(s[k]==r[k] for k in ('time','available_at','expiry','spot')) and s['body']['close']==r['close'],'ROW_IDENTITY')
                rec=db.execute('SELECT snapshot FROM observations WHERE session_date=? AND id=?',(label[:10],s['observation_id'])).fetchone();need(rec is not None,'SNAPSHOT_MISSING')
                snap=json.loads(rec[0]);spot,strikes=svc.unpack(snap);need(spot==s['spot'] and snap['expiry']==s['expiry'],'SNAPSHOT_IDENTITY')
                row=dict(time=s['time'],available_at=s['available_at'],expiry=s['expiry'],quote_spot=spot,body=s['body'],legs=m.audit.legs(snap,strikes))
                need(m.pcr.ratio(row,tuple(sorted(core.near(row))))==r['pcr_features']['LEGACY']['BULLISH']['LADDER']['ratio'],'LADDER_PARITY');rows.append(row)
            # Reconcile every event and every stored lifecycle profile using the causal frames.
            key=lambda e:(e['time'],e['mode'],e['pattern'],e['wall'])
            original={key(e):e for e in pa['events']};frozen={key(e):e for e in up['events']}
            need(len(original)==len(pa['events']) and len(frozen)==len(up['events']) and set(original)==set(frozen),'BIRTH_PARITY')
            for k,e in frozen.items():
                src=original[k];need(e['available_at']==src['available_at'] and e['original_response']==src['response'],'ORIGINAL_PARITY')
                for pr,(n,ctx) in PROFILES.items():
                    lc=u.Lifecycle(n,ctx,src['pattern'] in b.BREAKS)
                    for f in e['frames']:lc.step(f)
                    z=e['profiles'][pr];need(lc.trace==z['trace'] and lc.first_confirm==z['first_confirm'],'STATE_PARITY')
            adv,conf=replay(rows,mr,up['events'],label);res[label]=(adv,conf);pins[label]=hs
            write_atomic(out/(label+'.json'),dict(label=label,existing=adv,confirmations=conf))
            n=sum(v['variants']['LEGACY_LADDER'].get('episode_start',False) for v in mr)
            need(len(adv)==n*len(MODES)*len(PROFILES),'EPISODE_DENOMINATOR')
            print('UPL02_SESSION',label,n,len(conf),flush=True)
    splits=dict(HISTORICAL_48=days[:-2],EARLY_24=days[:24],LATE_24=days[24:-2],REFERENCE_29_30=days[-2:])
    splits.update({k:[k] for k in labels if k not in days})
    cohorts={k:summarize([x for day in ds for x in res[day][0]],[x for day in ds for x in res[day][1]]) for k,ds in splits.items()}
    write_atomic(out/'summary.json',dict(model=MODEL,qualified=labels,cohorts=cohorts,input_session_sha256=pins,observation_only=True,engine_changed=False,broker_execution_enabled=False,auto_promotion=False,specification=__doc__))
    def compact(v):
        return {k:dict(n=x['n'],response=x['response'],favorable_pct=x['favorable_pct'],median_close5=x['median_close5'],premium_status=x['premium_status'],premium_median_after_cost=x['premium_median_after_cost'],premium_positive_pct=x['premium_positive_pct']) for k,x in v.items()}
    for co in ('HISTORICAL_48','EARLY_24','LATE_24'):
        for k,v in cohorts[co].items():
            if k.startswith(('HYBRID6','HYBRID9')):
                print('UPL02_COMPARE',co,k,json.dumps(dict(existing=compact({'ALL':v['existing']['baseline'],**v['existing']['category']}),confirmation=compact({'ALL':v['confirmation']['baseline'],**v['confirmation']['category']}),prior_move=compact(v['confirmation_prior_move']),duplicate_births=v['duplicate_births'],ambiguous_existing_matches=v['ambiguous_existing_matches'],blockers=v['blockers_no_exact']),separators=(',',':')),flush=True)
                if co=='HISTORICAL_48':
                    for sub,z in v['confirmation_by_subtype'].items():print('UPL02_SUBTYPE',co,k,sub,json.dumps(compact({'ALL':z['baseline'],**z['category']}),separators=(',',':')),flush=True)
    for day,lo,hi in [('2026-12-31','12:24','13:30'),('2027-01-01_LATENCY_30','09:30','10:30')]:
        for x in res[day][0]+res[day][1]:
            if x['mode']=='HYBRID6' and x['profile']=='CONTEXT_6' and lo<=x['time'][11:16]<=hi:print('UPL02_FOCUS',day,json.dumps(x,separators=(',',':')),flush=True)
    print('UPL02_SIGNAL_ATTRIBUTION_RESEARCH_COMPLETE',out,flush=True)
if __name__=='__main__':main()
