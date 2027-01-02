"""PAT05 independent read-only transition quality research, fixed landmark risk sets."""
import argparse,hashlib,json,sys
from collections import Counter,defaultdict
from contextlib import closing
from pathlib import Path
from statistics import median
sys.path.insert(0,str(Path(__file__).resolve().parent))
import research_nifty_oi_pat03_04_break_subtypes_v1 as b
from research_nifty_oi_pat03_04_break_subtypes_v1 import p,m,need,safe_out,write_atomic
w=m.w;core=m.core;pcr=m.pcr;audit=m.audit
MODEL='PAT05_TRANSITION_QUALITY_RESEARCH_V1'
PIN='0cf6aa9d8429e04dae7eb00acd106436364e4305b0c44e6d6273d2d44237838d'
LANDMARKS=(0,1,2,3)
MODES=p.MODES
def read(path):
    raw=path.read_bytes()
    return json.loads(raw),hashlib.sha256(raw).hexdigest()
def connected(rs):
    return bool(rs) and all(w.cont(a,c) and m.ts(a['available_at'])<m.ts(c['available_at']) for a,c in zip(rs,rs[1:]))
def same(rs,ks):
    return connected(rs) and all(core.same_keys(rs,k) and all(all(core.num(r['legs'][k].get(x)) and r['legs'][k][x]>=0 for x in ('call_oi','put_oi')) for r in rs) for k in ks)
def moves(rs,ks,sign):
    if len(rs)<2 or not ks or not same(rs,ks):return None
    out=[]
    for k in ks:
        x,y=rs[0]['legs'][k],rs[-1]['legs'][k]
        dc=(y['call_oi']-x['call_oi'])/100000;dp=(y['put_oi']-x['put_oi'])/100000
        out.append(dict(strike=k,call_delta=dc,put_delta=dp,directional_net=sign*(dp-dc)))
    return dict(strikes=out,net=sum(x['directional_net'] for x in out),aligned_strikes=sum(x['directional_net']>0 for x in out))
def history(rows,j,n):
    return rows[max(0,j-n+1):j+1]
def movement(rows,j,n,ks,sign):
    h=history(rows,j,n)
    return moves(h,ks,sign) if len(h)==n else None
def align(f,d):
    return None if f['momentum']=='UNAVAILABLE' else f['momentum']==d
def migrated(old,new,sign):
    return None if old is None or new is None else sign*(new-old)>0
def across(r,k,sign):
    return sign*(r['quote_spot']-k)>0 and sign*(w.close(r)-k)>0
def features(rows,sel,mr,e,j):
    i=e['index'];k=e['wall'];d=e['direction'];sign=1 if d=='BULLISH' else -1
    anchor=rows[i];r=rows[j];h=history(rows,j,4);mode=e['mode']
    # All comparisons use the same broken-wall contracts and break-time ladder.
    local=pcr.basket(k);ladder=tuple(sorted(core.near(anchor)));neighbors=(k-50,k+50)
    ff={name:m.feature(h,ks,anchor) for name,ks in [('WALL',local),('LADDER_FIXED_AT_BREAK',ladder)]}
    # Current rolling ladder retained as a comparator, not substituted for fixed identity.
    ff['LADDER_ROLLING']=m.feature(h,tuple(sorted(core.near(r))))
    ff.update({x:mr[j]['pcr_features'][mode][d][x] for x in ('ATM','FIXED')})
    own='FARSH' if sign==1 else 'CHHAT';old=m.selected_walls(sel[i-1],mode);now=m.selected_walls(sel[j],mode)
    tactical_old=m.selected_walls(sel[i-1],'LEGACY');tactical_now=m.selected_walls(sel[j],'LEGACY')
    # Genuine migration is selected defending wall moving in break direction;
    # exact old-wall adoption is reported distinctly, selection alone is not a confirmed retest.
    migration=migrated(old[own],now[own],sign)
    selected_defender=now[own]
    net3=movement(rows,j,2,neighbors,sign);net9=movement(rows,j,4,neighbors,sign)
    wall3=movement(rows,j,2,(k,),sign);wall9=movement(rows,j,4,(k,),sign)
    prior9=movement(rows,i-1,4,neighbors,sign)
    seq=rows[i:j+1];local_path=[m.feature(history(rows,x,4),local,anchor) for x in range(i,j+1)]
    ladder_path=[m.feature(history(rows,x,4),ladder,anchor) for x in range(i,j+1)]
    def persists(path):
        a=[align(x,d) for x in path]
        return None if len(a)<2 or None in a[-2:] else all(a[-2:])
    ca=mr[j]['cricket'];cricket=bool(ca and ca['direction']==d)
    flags=dict(NEIGHBOR_3M_NET_ALIGNED=None if net3 is None else net3['net']>0,
               NEIGHBOR_9M_NET_ALIGNED=None if net9 is None else net9['net']>0,
               BOTH_NEIGHBORS_9M_ALIGNED=None if net9 is None else net9['aligned_strikes']==2,
               PRIOR_NEIGHBOR_9M_ALIGNED=None if prior9 is None else prior9['net']>0,
               DEFENDING_WALL_MIGRATED=migration,
               TACTICAL_DEFENDER_MIGRATED=migrated(tactical_old[own],tactical_now[own],sign),
               OLD_WALL_IS_SELECTED_DEFENDER=None if selected_defender is None else selected_defender==k,
               CRICKET_ALIGNED=cricket,
               LOCAL_PCR_ALIGNED=align(ff['WALL'],d),
               LADDER_PCR_ALIGNED=align(ff['LADDER_FIXED_AT_BREAK'],d),
               LOCAL_PCR_PERSISTENT_2=persists(local_path),
               LADDER_PCR_PERSISTENT_2=persists(ladder_path))
    def both(*names):
        vs=[flags[z] for z in names]
        return None if None in vs else all(vs)
    flags['LOCAL_AND_LADDER']=both('LOCAL_PCR_ALIGNED','LADDER_PCR_ALIGNED')
    flags['PERSISTENT_LOCAL_AND_LADDER']=both('LOCAL_PCR_PERSISTENT_2','LADDER_PCR_PERSISTENT_2')
    flags['PCR_AND_CRICKET']=both('LOCAL_AND_LADDER','CRICKET_ALIGNED')
    flags['MIGRATION_AND_NEIGHBOR']=both('DEFENDING_WALL_MIGRATED','NEIGHBOR_9M_NET_ALIGNED')
    return dict(time=r['time'],available_at=r['available_at'],spot=r['quote_spot'],close=w.close(r),
                distance=sign*(r['quote_spot']-k),subtype=b.classify(p.flow(h,k,e['side']),e['side']),
                wall_before=old,wall_now=now,tactical_before=tactical_old,tactical_now=tactical_now,
                neighbor3=net3,neighbor9=net9,prior_neighbor9=prior9,wall3=wall3,wall9=wall9,
                pcr=ff,local_path=local_path,ladder_path=ladder_path,cricket=ca,flags=flags)
def landmark(rows,sel,mr,e,lag):
    i=e['index'];j=i+lag;sign=1 if e['direction']=='BULLISH' else -1;k=e['wall']
    if j>=len(rows) or not connected(rows[i:j+1]) or not all(core.same_keys(rows[i:j+1],z) for z in (k,)):
        return dict(status='UNAVAILABLE')
    # At landmark, condition only on an observed uninterrupted hold since crossing.
    if not all(across(r,k,sign) for r in rows[i:j+1]):return dict(status='ALREADY_RETURNED')
    f=features(rows,sel,mr,e,j)
    return dict(status='AT_RISK',features=f,response=m.measure(rows,j,e['direction']),
                future_hold=m.recognition_outcome(rows,j,e))
def metrics(xs):
    res=Counter(x['response']['outcome'] for x in xs);holds=Counter(x['future_hold'] for x in xs)
    n=sum(res[k] for k in ('FAVORABLE_20','ADVERSE_20','NO_20_MOVE'));h=holds['HELD_9M']+holds['FAILED_RETURN']
    return dict(n=len(xs),response=dict(res),favorable_pct=round(100*res['FAVORABLE_20']/n,2) if n else None,
                future_hold=dict(holds),held_pct=round(100*holds['HELD_9M']/h,2) if h else None,
                sessions=len({x['label'] for x in xs}))
def summarize(events):
    by=defaultdict(list)
    for e in events:
        for lag,l in e['landmarks'].items():
            by[e['mode']+'|'+e['side']+'|'+e['context']['subtype']+'|'+lag].append(dict(l,label=e['label']))
    out={}
    for key,items in sorted(by.items()):
        risk=[x for x in items if x['status']=='AT_RISK']
        flags={}
        if risk:
            for name in risk[0]['features']['flags']:
                flags[name]={v:metrics([x for x in risk if x['features']['flags'][name] is value]) for v,value in [('YES',True),('NO',False),('UNAVAILABLE',None)]}
        out[key]=dict(initial=len(items),status=dict(Counter(x['status'] for x in items)),baseline=metrics(risk),flags=flags)
    return out
def session(rows,sel,mr,events,label):
    out=[]
    for e in events:
        i=e['index'];r=rows[i]
        need(e['label']==label and e['time']==r['time'] and e['available_at']==r['available_at'] and e['spot']==r['quote_spot'] and e['close']==w.close(r),'EVENT_IDENTITY')
        # Check fixed wall and flow against original frozen PAT evidence.
        need(p.flow(history(rows,i,4),e['wall'],e['side'])['delta3']==e['at_flow']['delta3'],'BROKEN_WALL_DELTA_PARITY')
        need(m.measure(rows,i,e['direction'])==e['response'] and m.recognition_outcome(rows,i,e)==e['price_structure_outcome'],'OUTCOME_PARITY')
        ls={str(lag*3):landmark(rows,sel,mr,e,lag) for lag in LANDMARKS}
        need(ls['0']['status']=='AT_RISK' and ls['0']['response']==e['response'] and ls['0']['features']['subtype']==e['context']['subtype'],'INITIAL_PARITY')
        out.append(dict(label=label,time=e['time'],mode=e['mode'],side=e['side'],wall=e['wall'],direction=e['direction'],
                        context=e['context'],original_outcome=e['price_structure_outcome'],original_response=e['response'],
                        original_lock_outcome=e['lock_outcome'],existing_blockers=e['existing_blockers'],landmarks=ls))
    return out
def self_test():
    from datetime import datetime,timedelta
    t=datetime.fromisoformat('2026-12-31T10:00:00+05:30')
    def row(i,c,put,call):
        return dict(time=(t+i*timedelta(minutes=3)).isoformat(),available_at=(t+i*timedelta(minutes=3,seconds=30)).isoformat(),
            expiry='x',quote_spot=c,body={'close':c},legs={k:dict(keys=[str(k)+'c',str(k)+'p'],call_oi=call,put_oi=put) for k in (50,100,150)})
    r=[row(0,90,1000000,1000000),row(1,110,1200000,900000)]
    need(moves(r,(50,150),1)['net']==6 and moves(r,(50,150),-1)['net']==-6,'SYMMETRIC_NET')
    need(moves([r[0],dict(r[1],expiry='y')],(50,150),1) is None,'GAP_GUARD')
    need(migrated(100,150,1) and migrated(150,100,-1) and migrated(None,100,1) is None,'MIGRATION')
    need(across(r[1],100,1) and not across(r[0],100,1),'RETURN_GUARD')
    need(metrics([])['favorable_pct'] is None,'EMPTY')
    # Full landmark feature path: changing later rows may change outcomes only.
    rr=[row(i,c,1000000+i*100000,1500000-i*50000) for i,c in enumerate((75,80,90,110,120,130,135,140,145,150))]
    for x in rr:
        for leg in x['legs'].values():leg.update(call_ltp=100,put_ltp=100)
    ss=[dict(selected={side:{'LEGACY_TACTICAL':50 if side=='FARSH' else 100,'EST_10L_6M_NEAREST':50 if side=='FARSH' else 100,'EST_10L_9M_NEAREST':50 if side=='FARSH' else 100} for side in p.SIDES}) for x in rr]
    pc=dict(ratio=1,momentum='MIXED',strikes=[50,100,150])
    mm=[dict(cricket=None,pcr_features={'HYBRID6':{'BULLISH':{'ATM':pc,'FIXED':pc}}}) for x in rr]
    e=dict(index=3,wall=100,side='CHHAT',direction='BULLISH',mode='HYBRID6')
    x=landmark(rr,ss,mm,e,0);need(x['status']=='AT_RISK','LANDMARK_JOIN')
    changed=rr[:4]+[row(i,90,1000000,1000000) for i in range(4,10)]
    y=landmark(changed,ss,mm,e,0)
    need(x['features']==y['features'] and x['response']!=y['response'],'NO_FUTURE_LEAKAGE')
    need(landmark(changed,ss,mm,e,1)['status']=='ALREADY_RETURNED','RISK_SET_RETURN')
    need(landmark(rr,ss,mm,e,1)['status']=='AT_RISK','RISK_SET_CONTINUATION')
    print('PAT05_TRANSITION_QUALITY_SELF_TEST_PASS',flush=True)
def main():
    ap=argparse.ArgumentParser(description=__doc__);ap.add_argument('--self-test',action='store_true')
    for name in ('repo','subtype-report','pat-report','matrix-report','wall-report','report'):ap.add_argument('--'+name,type=Path)
    a=ap.parse_args()
    for mod,pin in ((b,PIN),(p,b.PAT_PIN),(m,p.MATRIX_PIN),(w,m.WALL_PIN),(m.transitions,w.TRANSITION_PIN)):
        need(hashlib.sha256(Path(mod.__file__).read_bytes()).hexdigest()==pin,'SOURCE_PIN:'+mod.__name__)
    pcr.verify();self_test()
    if a.self_test:return
    need(all((a.repo,a.subtype_report,a.pat_report,a.matrix_report,a.wall_report,a.report)),'ARGS')
    repo=a.repo.resolve();out=a.report.resolve();safe_out(repo,out)
    sub=p.load(a.subtype_report/'summary.json');labels=sub['qualified']
    for path,model in ((a.subtype_report,b.MODEL),(a.pat_report,p.MODEL),(a.matrix_report,m.MODEL),(a.wall_report,w.MODEL)):
        s=p.load(path/'summary.json')
        need(s['model']==model and s['qualified']==labels and s['observation_only'] is True and s['engine_changed'] is False and s['broker_execution_enabled'] is False,'REPORT_PROVENANCE')
    days=[x for x in labels if x<='2026-12-30']
    need(len(labels)==54 and len(days)==50 and days==sorted(set(days)) and days[-2:]==['2026-12-29','2026-12-30'] and set(labels)==set(days)|{'2026-12-31',*[f'2027-01-01_LATENCY_{n}' for n in (0,30,45)]},'COHORT')
    common,svc,*_=m.dependencies(repo)
    out.mkdir(parents=True,exist_ok=False);results={};pins={}
    with closing(common.connect(repo/'data/lab.db')) as db:
        need(db.execute('PRAGMA query_only').fetchone()[0]==1,'READ_ONLY');db.execute('BEGIN')
        for label in labels:
            paths=[d/(label+'.json') for d in (a.pat_report,a.matrix_report,a.wall_report,a.subtype_report)]
            (pa,ph),(ma,mh),(wa,wh),(su,sh)=[read(x) for x in paths]
            need(sub['input_session_sha256'][label]==[ph,mh],'PARENT_REPORT_HASH')
            need(wa['label']==su['label']==label and wa['mode']==ma['mode'],'SESSION_IDENTITY')
            need(b.replay(pa,ma,label)==su['events'],'SUBTYPE_REPLAY_PARITY')
            sel=wa['selection'];mr=ma['rows'];need(len(sel)==len(mr),'ROW_COUNT');rows=[]
            for s,r in zip(sel,mr):
                need(all(s[k]==r[k] for k in ('time','available_at','expiry','spot')) and s['body']['close']==r['close'],'ROW_IDENTITY')
                rec=db.execute('SELECT snapshot FROM observations WHERE session_date=? AND id=?',(label[:10],s['observation_id'])).fetchone();need(rec is not None,'SNAPSHOT_MISSING')
                snap=json.loads(rec[0]);spot,strikes=svc.unpack(snap);need(spot==s['spot'] and snap['expiry']==s['expiry'],'SNAPSHOT_IDENTITY')
                q=dict(time=s['time'],available_at=s['available_at'],expiry=s['expiry'],quote_spot=spot,body=s['body'],legs=audit.legs(snap,strikes))
                # Validate raw ladder PCR versus frozen matrix.
                ref=r['pcr_features']['LEGACY']['BULLISH']['LADDER']['ratio']
                need(pcr.ratio(q,tuple(sorted(core.near(q))))==ref,'LADDER_PARITY')
                rows.append(q)
            es=session(rows,sel,mr,su['events'],label);results[label]=es;pins[label]=[ph,mh,wh,sh]
            write_atomic(out/(label+'.json'),dict(label=label,events=es))
            print('PAT05_SESSION',label,len(es),flush=True)
    splits=dict(HISTORICAL_48=days[:-2],EARLY_24=days[:24],LATE_24=days[24:-2],REFERENCE_29_30=days[-2:])
    splits.update({k:[k] for k in labels if k not in days})
    cohorts={k:summarize([e for day in ds for e in results[day]]) for k,ds in splits.items()}
    write_atomic(out/'summary.json',dict(model=MODEL,qualified=labels,cohorts=cohorts,input_session_sha256=pins,observation_only=True,engine_changed=False,broker_execution_enabled=False,auto_promotion=False,
        notes=['Compare first break and +3/+6/+9m landmarks separately; only uninterrupted original-side holds with same wall identity are at risk. All subsequently measured outcomes start at landmark quote, no original held9m used as prediction target at +9m. Attrition and missing data explicit.',
               'Adjacent strike net signed put OI change minus call OI change with fixed k-50 and k+50, same-contract continuity; not participant intent. Compare prior 9m and current 3/9m. Selected defending wall migration versus pre-cross reference; not itself a confirmed retest. Locked outcomes retrospective only.',
               'PCR fixed broken-wall basket and break-time ladder, rolling ladder separately, existing ATM/fixed and Cricket unchanged. Persistence = last two observed momentum states aligned. No optimization; compare yes/no/unavailable, early/late, directions and modes without pooling. Jan1 recovered scenarios not independent. No trades/P&L.']))
    for co in ('HISTORICAL_48','EARLY_24','LATE_24'):
        for key,v in cohorts[co].items():
            if key.startswith(('HYBRID6','HYBRID9')) and ('DEMAND_PROXY' in key or 'UNWINDING_PROXY' in key):
                # compact output: report retains all yes/no/missing metrics.
                compact={k:{z:(x['n'],x['favorable_pct'],x['held_pct']) for z,x in vv.items()} for k,vv in v['flags'].items()}
                print('PAT05_COMPARE',co,key,json.dumps(dict(status=v['status'],baseline=v['baseline'],flags=compact),separators=(',',':')),flush=True)
    for day,lo,hi in [('2026-12-31','12:24','13:15'),('2027-01-01_LATENCY_30','09:30','10:15')]:
        for e in results[day]:
            if e['mode']=='HYBRID6' and lo<=e['time'][11:16]<=hi:
                print('PAT05_FOCUS',day,json.dumps(e,separators=(',',':')),flush=True)
    print('PAT05_TRANSITION_QUALITY_RESEARCH_COMPLETE',out,flush=True)
if __name__=='__main__':main()
