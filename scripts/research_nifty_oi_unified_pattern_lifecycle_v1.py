"""UPL01 frozen research specification and replay; no production or execution.

PAT01/02 retain bounce/rejection; PAT03/04 retain break subtype as observed at
birth. Weakness warnings are separate DEVELOPING episodes (9m validity).
All five frozen wall methods are retained but evaluated separately.
A pattern is born only on the existing causal PAT01-04 structural definition.
Its wall and direction are fixed. Every new observation checks continuity,
contract identity and both quote/close on the valid side. Gap/identity loss is
UNAVAILABLE, not a market failure. A recross is INVALIDATED even after
confirmation; no reversal or new entry is inferred. Observe for 15m from birth.
RECOGNIZED -> STRENGTHENING if price accepts >=10 points OR both quote/close
advance since birth, with at least one local+ladder PCR, Cricket or neighbor
9m OI alignment. Alternatively migrated defender+neighbor alignment suffices.
STRENGTHENING may revert to RECOGNIZED; unsupported context is not failure.
STRUCTURE_6/9 confirms only when post-birth side persisted 6/9m, the
relevant wall has >=10 lakh defending OI and causal wall age >=6/9m.
Break requires a post-birth directional retest within 20 points of the wall;
bounce/rejection already supplies its birth retest and must be >=20 points
from wall at confirmation. CONTEXT_6/9 additionally requires current
strengthening condition. Thresholds are exploratory and frozen, not optimized.
Once confirmed, remain confirmed until recross, continuity loss or 15m expiry.
Existing advisory flags remain separate, unchanged, and never gate recognition.
Outcomes computed AFTER each event replay, from each actual recognition or
confirmation quote; no future features or decisions. Historical research
cohorts reused, not independent qualification. No new trade/signal.
"""
import argparse,hashlib,json,sys
from collections import Counter,defaultdict
from contextlib import closing
from pathlib import Path
from statistics import median
sys.path.insert(0,str(Path(__file__).resolve().parent))
import research_nifty_oi_pat06_break_acceptance_v1 as a6
from research_nifty_oi_pat06_break_acceptance_v1 import q,b,p,m,w,core,need,safe_out,write_atomic
MODEL='UNIFIED_PATTERN_LIFECYCLE_RESEARCH_V1'
PIN='4d3bca0482190e80d76ad6ee28d151e68fded1bf8db9c02a2d513e7b1685d68c'
PROFILES={'STRUCTURE_6':(6,False),'STRUCTURE_9':(9,False),'CONTEXT_6':(6,True),'CONTEXT_9':(9,True)}
HORIZON=5
def sign(d):return 1 if d=='BULLISH' else -1
def match_advisory(r,e,variant):
    v=r['variants'][variant]
    return v['setup']==p.DISPLAY[e['pattern']] and v['wall']==e['wall'] and v['direction']==e['direction'] and v['action']==('BUY CALL (CE)' if e['direction']=='BULLISH' else 'BUY PUT (PE)')
def supportive(f):
    # Missing does not become positive support. It is retained in evidence.
    pf=f['price_flags'];oi=f['context_flags']
    price=pf['MIN_GE10'] or pf['FOLLOWTHROUGH_BOTH'] is True
    context=any(oi[k] is True for k in ('LOCAL_AND_LADDER','CRICKET_ALIGNED','NEIGHBOR_9M_NET_ALIGNED'))
    return bool((price and context) or oi['MIGRATION_AND_NEIGHBOR'] is True)
class Lifecycle:
    """Pure streaming state; caller supplies only as-of facts; no outcome inputs."""
    def __init__(self,minutes,require_context,broken):
        self.minutes=minutes;self.require_context=require_context;self.broken=broken
        self.state='RECOGNIZED';self.first_strength=None;self.first_confirm=None;self.trace=[]
    def step(self,f):
        age=f['age'];need(not self.trace or age>self.trace[-1]['age'],'NONMONOTONIC')
        if self.state in ('INVALIDATED','UNAVAILABLE','WINDOW_COMPLETE'):return self.state
        if not f['continuous'] or not f['identity']:state='UNAVAILABLE'
        elif not f['across']:state='INVALIDATED'
        elif age==0:state='RECOGNIZED'
        elif self.state=='CONFIRMED':state='CONFIRMED'
        else:
            strong=supportive(f)
            if strong and self.first_strength is None:self.first_strength=age
            structural=(age>=self.minutes and f['role_age'] is not None and f['role_age']>=self.minutes and
                        (f['retest_seen'] if self.broken else f['min_distance']>=20))
            if structural and (strong or not self.require_context):
                state='CONFIRMED';self.first_confirm=age
            else:state='STRENGTHENING' if strong else 'RECOGNIZED'
        self.state=state
        self.trace.append(dict(age=age,state=state,index=f['index'],time=f['time'],available_at=f['available_at']))
        return state
def warning_replay(rows,alerts,events):
    # Only the predeclared weak warning, once per rising condition. Match actual
    # later break on same mode, side, wall and continuous contract, never pre-label.
    breaks=defaultdict(set)
    for e in events:
        if e['pattern'] in b.BREAKS:breaks[e['mode'],e['side'],e['wall']].add(e['index'])
    out=[]
    for z in alerts:
        if z['rule']!='WEAK_2OF3':continue
        i=z['index'];k=z['wall'];key=(z['mode'],z['side'],k)
        status='INCOMPLETE';end=i
        for j in range(i+1,min(i+4,len(rows))):
            end=j
            if not q.connected(rows[i:j+1]) or not core.same_keys(rows[i:j+1],k):status='UNAVAILABLE';break
            if j in breaks[key]:status='RECOGNIZED';break
            # First raw wall crossing can happen even if no longer selected.
            if w.dist(rows[j],k,z['side'])<0 and w.sense(z['side'])*(rows[j]['quote_spot']-k)<0:
                status='CROSSED_NOT_RECOGNIZED';break
            if j==i+3:status='EXPIRED'
        out.append(dict(mode=z['mode'],side=z['side'],wall=k,start_state='DEVELOPING',start_time=z['time'],start_available_at=z['available_at'],status=status,end_time=rows[end]['time'],
            lead_minutes=(m.ts(rows[end]['available_at'])-m.ts(z['available_at'])).total_seconds()/60 if status=='RECOGNIZED' else None))
    return out
def asof_frames(rows,sel,mr,e,expected):
    i=e['index'];k=e['wall'];d=e['direction'];s=sign(d);broken=e['pattern'] in b.BREAKS;role='FARSH' if s==1 else 'CHHAT';ret=False
    out=[]
    for j in range(i,min(i+HORIZON+1,len(rows))):
        r=rows[j];age=3*(j-i);seg=rows[i:j+1]
        cont=q.connected(seg);ident=core.same_keys(seg,k);across=q.across(r,k,s)
        f=dict(index=j,time=r['time'],available_at=r['available_at'],age=age,continuous=cont,identity=ident,across=across)
        if not(cont and ident and across):
            if expected and str(age) in expected:
                want=expected[str(age)]['status'];need(want!='AT_RISK','PAT06_ATTRITION_PARITY')
            out.append(f);break
        if j>i and s*(r['body']['open']-k)>=0 and 0<=w.near_distance(r,k,role)<=20 and s*(w.close(r)-r['body']['open'])>0:ret=True
        pf=a6.price_features(rows,i,j,k,d);cf=q.features(rows,sel,mr,e,j)
        if expected and str(age) in expected:
            x=expected[str(age)];need(x['status']=='AT_RISK' and x['price']==pf and x['flags']==a6.enrich(pf,cf['flags']),'PAT06_FEATURE_PARITY')
        role_age,_=w.streak(rows[max(0,i-3):j+1],k,role,1000000)
        f.update(price_flags=pf['price_flags'],context_flags=cf['flags'],price=pf,context=cf,role_age=role_age,retest_seen=ret,min_distance=pf['min_distance'],
                 existing_exact=match_advisory(mr[j],e,'LEGACY_LADDER'),
                 same_mode_ladder=match_advisory(mr[j],e,e['mode']+'_LADDER'),
                 same_mode_neutral=match_advisory(mr[j],e,e['mode']+'_NEUTRAL'),
                 raw_legacy=mr[j]['variants']['LEGACY_LADDER'])
        out.append(f)
    return out
def event_replay(rows,sel,mr,e,expected,label):
    i=e['index'];broken=e['pattern'] in b.BREAKS
    need(e['time']==rows[i]['time'] and e['available_at']==rows[i]['available_at'] and e['spot']==rows[i]['quote_spot'],'EVENT_IDENTITY')
    need(m.measure(rows,i,e['direction'])==e['response'],'BIRTH_OUTCOME_PARITY')
    subtype=b.classify(e['at_flow'],e['side']) if broken else 'NOT_APPLICABLE'
    frames=asof_frames(rows,sel,mr,e,expected)
    need(frames and frames[0]['across'] and frames[0]['identity'] and frames[0]['continuous'],'BIRTH_GUARD')
    need(frames[0]['existing_exact']==e['existing_same_entry'],'ENTRY_PARITY')
    candidates={}
    for name,(n,ctx) in PROFILES.items():
        lc=Lifecycle(n,ctx,broken)
        for f in frames:lc.step(f)
        last=lc.state;end='WINDOW_COMPLETE' if frames[-1]['age']==15 else 'SESSION_END'
        if last in ('INVALIDATED','UNAVAILABLE'):end=last
        j=i+lc.first_confirm//3 if lc.first_confirm is not None else None
        # Retrospective metrics strictly separated from streaming decisions.
        candidates[name]=dict(first_strength=lc.first_strength,first_confirm=lc.first_confirm,terminal=end,
                              state_at_end=last,trace=lc.trace,confirmation_response=m.measure(rows,j,e['direction']) if j is not None else None,
                              confirmation_hold=m.recognition_outcome(rows,j,e) if j is not None else None,
                              confirm_available_at=rows[j]['available_at'] if j is not None else None)
    signals={}
    for name in ('existing_exact','same_mode_ladder','same_mode_neutral'):
        x=next((f for f in frames if f.get(name)),None);signals[name]=dict(age=x['age'],available_at=x['available_at'],response=m.measure(rows,x['index'],e['direction'])) if x else None
    return dict(label=label,mode=e['mode'],pattern=e['pattern'],side=e['side'],wall=e['wall'],direction=e['direction'],time=e['time'],available_at=e['available_at'],subtype=subtype,
                phase=e['phase'],prior_warnings=e['prior_warnings'],original_response=e['response'],original_hold=m.recognition_outcome(rows,i,e),
                existing_blockers=e['existing_blockers'],existing_signals=signals,profiles=candidates,frames=frames)
def stats(es):
    out={'births':len(es),'original_response':dict(Counter(e['original_response']['outcome'] for e in es)),'original_hold':dict(Counter(e['original_hold'] for e in es)),
         'recognition_with_exact_existing_at_birth':sum(e['existing_signals']['existing_exact'] is not None and e['existing_signals']['existing_exact']['age']==0 for e in es)}
    for name in PROFILES:
        z=[(e,e['profiles'][name]) for e in es];c=[(e,x) for e,x in z if x['first_confirm'] is not None];no=[(e,x) for e,x in z if x['first_confirm'] is None]
        earlier=later=same=missing=0
        for e,x in c:
            old=e['existing_signals']['existing_exact']
            if old is None:missing+=1
            elif x['first_confirm']<old['age']:earlier+=1
            elif x['first_confirm']>old['age']:later+=1
            else:same+=1
        # Any early recross before confirmation is distinct from missed original favorable movement.
        out[name]=dict(confirmed=len(c),not_confirmed=len(no),confirmation_age=dict(Counter(str(x['first_confirm']) for e,x in c)),
                       median_available_delay_seconds=median([(m.ts(x['confirm_available_at'])-m.ts(e['available_at'])).total_seconds() for e,x in c]) if c else None,
                       confirmation_response=dict(Counter(x['confirmation_response']['outcome'] for e,x in c)),
                       confirmation_hold=dict(Counter(x['confirmation_hold'] for e,x in c)),
                       post_confirmation_terminal=dict(Counter(x['terminal'] for e,x in c)),
                       not_confirmed_terminal=dict(Counter(x['terminal'] for e,x in no)),
                       not_confirmed_birth_response=dict(Counter(e['original_response']['outcome'] for e,x in no)),
                       compared_with_exact_existing=dict(earlier=earlier,later=later,same=same,no_existing=missing))
    return out
def summarize(events,warnings):
    groups=defaultdict(list);ww=defaultdict(list)
    for e in events:groups['|'.join((e['mode'],e['pattern'],e['subtype']))].append(e)
    for z in warnings:ww[z['mode']+'|'+z['side']].append(z)
    return dict(patterns={k:stats(v) for k,v in sorted(groups.items())},
                warnings={k:dict(n=len(v),outcomes=dict(Counter(x['status'] for x in v))) for k,v in sorted(ww.items())})
def self_test():
    def f(age,across=True,identity=True,strong=True,retest=True,role_age=9):
        return dict(age=age,index=age//3,time=str(age),available_at=str(age),continuous=True,identity=identity,across=across,
                    role_age=role_age,retest_seen=retest,min_distance=22,price_flags=dict(MIN_GE10=strong,FOLLOWTHROUGH_BOTH=strong),
                    context_flags=dict(LOCAL_AND_LADDER=strong,CRICKET_ALIGNED=False,NEIGHBOR_9M_NET_ALIGNED=False,MIGRATION_AND_NEIGHBOR=False))
    x=Lifecycle(6,True,True)
    need(x.step(f(0))=='RECOGNIZED' and x.step(f(3))=='STRENGTHENING' and x.step(f(6,retest=False))=='STRENGTHENING' and x.step(f(9))=='CONFIRMED' and x.step(f(12,across=False))=='INVALIDATED','LIFECYCLE')
    y=Lifecycle(6,False,True);z=Lifecycle(6,True,True)
    for a in (0,3,6):y.step(f(a,strong=False));z.step(f(a,strong=False))
    need(y.state=='CONFIRMED' and z.state=='RECOGNIZED','STRUCTURE_CONTEXT_ABLATION')
    y=Lifecycle(6,False,False);y.step(f(0));need(y.step(f(3,identity=False))=='UNAVAILABLE','IDENTITY_GUARD')
    z=Lifecycle(6,False,False)
    for a in (0,3,6):z.step(f(a,retest=False))
    need(z.state=='CONFIRMED','BOUNCE_ROLE')
    a=Lifecycle(6,True,True);c=Lifecycle(6,True,True)
    for j in (0,3):a.step(f(j));c.step(f(j))
    before=list(a.trace);c.step(f(6,across=False));a.step(f(6))
    need(before==c.trace[:2]==a.trace[:2],'NO_FUTURE_LEAKAGE')
    from datetime import datetime,timedelta
    t=datetime.fromisoformat('2026-12-31T10:00:00+05:30')
    rr=[]
    for j,c in enumerate((70,80,90,112,118,125,130,135,140,145,150,155)):
        o=c-2
        rr.append(dict(time=(t+j*timedelta(minutes=3)).isoformat(),available_at=(t+j*timedelta(minutes=3,seconds=30)).isoformat(),
                       expiry='x',quote_spot=c,body=dict(open=o,close=c,low=o,high=c+1),
                       legs={k:dict(keys=[str(k)+'c',str(k)+'p'],call_oi=2000000-j*5000,put_oi=2000000+j*5000,call_ltp=100,put_ltp=100) for k in (50,100,150)}))
    ss=[dict(selected={side:{'LEGACY_TACTICAL':50 if side=='FARSH' else 100,'EST_10L_6M_NEAREST':50 if side=='FARSH' else 100,'EST_10L_9M_NEAREST':50 if side=='FARSH' else 100} for side in p.SIDES}) for r in rr]
    pc=dict(ratio=1,momentum='MIXED',strikes=[50,100,150]);v=dict(setup=None,wall=None,direction=None,action=None)
    mm=[dict(cricket=None,pcr_features={'HYBRID6':{'BULLISH':{'ATM':pc,'FIXED':pc}}},variants={k:v for k in ('LEGACY_LADDER','HYBRID6_LADDER','HYBRID6_NEUTRAL')}) for r in rr]
    i=3;r=rr[i];ev=dict(index=i,time=r['time'],available_at=r['available_at'],spot=r['quote_spot'],mode='HYBRID6',side='CHHAT',wall=100,direction='BULLISH',pattern=p.PAT['CHHAT',True],at_flow=p.flow(rr[:4],100,'CHHAT'),phase={},prior_warnings=[],existing_same_entry=False,existing_blockers=[],response=m.measure(rr,i,'BULLISH'))
    # Recreate frozen PAT06 features from the exact observed prefix to exercise parity.
    ex={}
    for lag in (0,3,6,9):
        j=i+lag//3;pf=a6.price_features(rr,i,j,100,'BULLISH');cf=q.features(rr,ss,mm,ev,j)
        ex[str(lag)]=dict(status='AT_RISK',price=pf,flags=a6.enrich(pf,cf['flags']))
    result=event_replay(rr,ss,mm,ev,ex,'fixture')
    need(result['profiles']['STRUCTURE_6']['first_confirm']==6 and stats([result])['STRUCTURE_6']['confirmed']==1,'EVENT_REPLAY_JOIN')
    print('UNIFIED_PATTERN_LIFECYCLE_SELF_TEST_PASS',flush=True)

def main():
    ap=argparse.ArgumentParser(description=__doc__);ap.add_argument('--self-test',action='store_true')
    for name in ('repo','pat06-report','pat05-report','subtype-report','pat-report','matrix-report','wall-report','report'):ap.add_argument('--'+name,type=Path)
    a=ap.parse_args()
    for mod,h in ((a6,PIN),(q,a6.PIN),(b,q.PIN),(p,b.PAT_PIN),(m,p.MATRIX_PIN),(w,m.WALL_PIN),(m.transitions,w.TRANSITION_PIN)):
        need(hashlib.sha256(Path(mod.__file__).read_bytes()).hexdigest()==h,'SOURCE_PIN:'+mod.__name__)
    m.pcr.verify();self_test()
    if a.self_test:return
    need(all((a.repo,a.pat06_report,a.pat05_report,a.subtype_report,a.pat_report,a.matrix_report,a.wall_report,a.report)),'ARGS')
    repo=a.repo.resolve();out=a.report.resolve();safe_out(repo,out)
    parents=[(a.pat_report,p.MODEL),(a.matrix_report,m.MODEL),(a.wall_report,w.MODEL),(a.subtype_report,b.MODEL),(a.pat05_report,q.MODEL),(a.pat06_report,a6.MODEL)]
    root=p.load(a.pat06_report/'summary.json');labels=root['qualified'];days=[x for x in labels if x<='2026-12-30']
    need(len(labels)==54 and len(days)==50 and days==sorted(set(days)) and days[-2:]==['2026-12-29','2026-12-30'] and set(labels)==set(days)|{'2026-12-31',*[f'2027-01-01_LATENCY_{n}' for n in (0,30,45)]},'COHORT')
    for dr,model in parents:
        s=p.load(dr/'summary.json')
        need(s['model']==model and s['qualified']==labels and s['observation_only'] is True and s['engine_changed'] is False and s['broker_execution_enabled'] is False,'PROVENANCE')
    common,svc,*_=m.dependencies(repo);out.mkdir(parents=True,exist_ok=False);results={};pins={}
    with closing(common.connect(repo/'data/lab.db')) as db:
        need(db.execute('PRAGMA query_only').fetchone()[0]==1,'READ_ONLY');db.execute('BEGIN')
        for label in labels:
            loaded=[q.read(dr/(label+'.json')) for dr,model in parents]
            (pa,ma,wa,su,hi,ac)=[x[0] for x in loaded];hs=[x[1] for x in loaded]
            need(root['input_session_sha256'][label]==hs[:5],'PAT06_PARENT_HASH')
            need(all(x['label']==label for x in (pa,ma,wa,su,hi,ac)),'SESSION_IDENTITY')
            sel=wa['selection'];mr=ma['rows'];need(len(sel)==len(mr),'ROW_COUNT');rows=[]
            for s,r in zip(sel,mr):
                need(all(s[k]==r[k] for k in ('time','available_at','expiry','spot')) and s['body']['close']==r['close'],'ROW_IDENTITY')
                rec=db.execute('SELECT snapshot FROM observations WHERE session_date=? AND id=?',(label[:10],s['observation_id'])).fetchone();need(rec is not None,'SNAPSHOT_MISSING')
                snap=json.loads(rec[0]);spot,strikes=svc.unpack(snap);need(spot==s['spot'] and snap['expiry']==s['expiry'],'SNAPSHOT_IDENTITY')
                row=dict(time=s['time'],available_at=s['available_at'],expiry=s['expiry'],quote_spot=spot,body=s['body'],legs=m.audit.legs(snap,strikes))
                need(m.pcr.ratio(row,tuple(sorted(core.near(row))))==r['pcr_features']['LEGACY']['BULLISH']['LADDER']['ratio'],'LADDER_PARITY')
                rows.append(row)
            # Reconstruct every birth from the raw chronological structural condition, not only prior report events.
            found=Counter()
            for i in range(1,len(rows)):
                for mode in p.MODES:
                    for side,k in m.selected_walls(sel[i-1],mode).items():
                        pat=p.structural(rows[i-1],rows[i],k,side)
                        if pat:found[i,mode,side,k,pat]+=1
            expected=Counter((e['index'],e['mode'],e['side'],e['wall'],e['pattern']) for e in pa['events'])
            need(found==expected,'ALL_PATTERN_BIRTH_PARITY')
            key=lambda e:(e['time'],e['mode'],e['side'],e['wall'])
            acs={key(e):e for e in ac['events']}
            need(len(acs)==len(ac['events']) and set(acs)=={key(e) for e in pa['events'] if e['pattern'] in b.BREAKS},'BREAK_SET_PARITY')
            es=[]
            for e in pa['events']:
                z=acs.get(key(e)) if e['pattern'] in b.BREAKS else None
                es.append(event_replay(rows,sel,mr,e,z['landmarks'] if z else None,label))
            ws=warning_replay(rows,pa['alerts'],pa['events']);results[label]=(es,ws);pins[label]=hs
            write_atomic(out/(label+'.json'),dict(label=label,events=es,warnings=ws))
            print('UPL_SESSION',label,len(es),len(ws),flush=True)
    splits=dict(HISTORICAL_48=days[:-2],EARLY_24=days[:24],LATE_24=days[24:-2],REFERENCE_29_30=days[-2:])
    splits.update({k:[k] for k in labels if k not in days})
    cohorts={k:summarize([e for day in ds for e in results[day][0]],[e for day in ds for e in results[day][1]]) for k,ds in splits.items()}
    write_atomic(out/'summary.json',dict(model=MODEL,qualified=labels,cohorts=cohorts,input_session_sha256=pins,specification=__doc__,profiles=PROFILES,observation_only=True,engine_changed=False,broker_execution_enabled=False,auto_promotion=False))
    for co in ('HISTORICAL_48','EARLY_24','LATE_24'):
        for k,v in cohorts[co]['patterns'].items():
            if k.startswith(('HYBRID6','HYBRID9')):
                print('UPL_COMPARE',co,k,json.dumps(v,separators=(',',':')),flush=True)
        print('UPL_WARNINGS',co,json.dumps(cohorts[co]['warnings'],separators=(',',':')),flush=True)
    for day,lo,hi in [('2026-12-31','12:24','13:15'),('2027-01-01_LATENCY_30','09:30','10:15')]:
        for e in results[day][0]:
            if e['mode']=='HYBRID6' and lo<=e['time'][11:16]<=hi:
                print('UPL_FOCUS',day,json.dumps({k:v for k,v in e.items() if k!='frames'},separators=(',',':')),flush=True)
    print('UNIFIED_PATTERN_LIFECYCLE_RESEARCH_COMPLETE',out,flush=True)
if __name__=='__main__':main()
