"""Read-only paired-snapshot OI advisory replay and locked wall ablation."""
import argparse, hashlib, json, math, sys
from collections import Counter, defaultdict
from contextlib import closing
from datetime import timedelta
from pathlib import Path
from statistics import median
sys.path.insert(0,str(Path(__file__).resolve().parent))
import research_nifty_oi_wall04_selection_v1 as w
from research_nifty_oi_wall04_selection_v1 import pcr, transitions, audit, core, candidate, dependencies, need, safe_out, write_atomic
MODEL='WALL_SIGNAL_LIFECYCLE_RESEARCH_V1'
WALL_PIN='7d943346a8fb155f7446c6372eee4938ce14e7aaa36687ddee8e072cfb4042ee'
VARIANTS={'LEGACY':('LEGACY','LADDER'), 'LEGACY_NO_PCR':('LEGACY','NONE'), 'LEGACY_MATCHED':('LEGACY_MATCHED','LADDER'),
          'EST6':('EST6','LADDER'),'EST9':('EST9','LADDER'),
          'HYBRID6':('HYBRID6','LADDER'),'HYBRID9':('HYBRID9','LADDER'),
          'HYBRID9_NO_PCR':('HYBRID9','NONE'),'HYBRID9_ATM':('HYBRID9','ATM'),
          'HYBRID9_FIXED':('HYBRID9','FIXED'),'HYBRID9_WALL':('HYBRID9','WALL')}
SIDES={'FARSH':'support','CHHAT':'resistance'}
DIRECTION={'FARSH':'BEARISH','CHHAT':'BULLISH'}
STEP=timedelta(minutes=3)
def load(p):return json.loads(p.read_text())
def ts(x):return candidate.stamp(x)
def elapsed(a,b):return (ts(b['time'])-ts(a['time'])).total_seconds()/60

def transition(prev,r,hist,chosen,lock,minutes):
    """Causal locked wall per side. Contract change/gap/recross invalidates. No new lock while active."""
    if prev is None or not w.cont(prev,r):lock=None
    if lock:
        k=lock['wall'];old=lock['old_role'];new='FARSH' if old=='CHHAT' else 'CHHAT'
        age=elapsed(lock,r)
        if not core.same_keys([prev,r],k) or w.dist(r,k,new)<=0 or w.sense(new)*(r['quote_spot']-k)<=0:
            return None,dict(lock,status='INVALIDATED',end=r['time'])
        if age>15:return None,dict(lock,status='EXPIRED',end=r['time'])
        lock=dict(lock)
        if age>0 and not lock['retest'] and w.sense(new)*(r['body']['open']-k)>=0 and 0<=w.near_distance(r,k,new)<=20 and w.sense(new)*(w.close(r)-r['body']['open'])>0:
            lock['retest']=r['time']
        streak,_=w.streak(hist,k,new,1000000)
        if lock['retest'] and streak is not None and streak>=minutes:
            return None,dict(lock,status='CONFIRMED',end=r['time'])
        return lock,None
    if prev is None or not w.cont(prev,r):return None,None
    for side,k in chosen.items():
        if k is None or not core.same_keys([prev,r],k):continue
        if w.sided(prev,k,side) and w.dist(r,k,side)<0 and w.sense(side)*(r['quote_spot']-k)<0:
            return dict(time=r['time'],available_at=r['available_at'],wall=k,old_role=side,direction=DIRECTION[side],retest=None),None
    return None,None

def wall_dict(row,k,side):
    if k is None:return []
    leg=w.leg(side);x=next((x for x in row['ladder'] if x['strike']==k),None)
    if x is None or x.get(leg+'_oi') is None:return []
    return [dict(strike=k,oi=x[leg+'_oi'],change=x.get(leg+'_chg'),distance=abs(row['spot']-k),role='TACTICAL')]

def select(s,mode):
    key='EST_10L_'+('6' if mode.endswith('6') else '9')+'M_NEAREST'
    return {side:s['selected'][side][key] for side in SIDES}

def measure(rows,i,direction):
    """First +/-20 sampled close after availability, maximum five future bars; not fills."""
    a=rows[i];sign=1 if direction=='BULLISH' else -1;xs=[]; outcome=None
    for j in range(i+1,min(i+6,len(rows))):
        r=rows[j]
        if not w.cont(rows[j-1],r):break
        if ts(r['time'])<=ts(a['available_at']):continue
        delta=sign*(w.close(r)-a['quote_spot']);xs.append(delta)
        if outcome is None and abs(delta)>=20:outcome='FAVORABLE_20' if delta>=20 else 'ADVERSE_20'
    return dict(outcome=outcome or ('NO_20_MOVE' if len(xs)==5 else 'INCOMPLETE'),
                close3=xs[2] if len(xs)>=3 else None,close5=xs[4] if len(xs)==5 else None,
                max_favorable_close=max([0,*xs]),max_adverse_close=min([0,*xs]),sample_count=len(xs))

def replay(rows,snaps,selection,base,svc):
    history=[];rawhist=[];prior=None;prev_selection=None;locks={6:None,9:None};events=[];out=[]
    prev_variant={};previous_sig={}
    for i,(r,snap,s) in enumerate(zip(rows,snaps,selection)):
        if prior is None or not w.cont(prior,r):
            history=[];rawhist=[];prev_variant={};previous_sig={}
            for n,lock in locks.items():
                if lock:events.append(dict(lock,persistence=n,status='GAP',end=r['time']))
            locks={6:None,9:None};prev_selection=None;prior=None
        rawhist.append(r)
        orig=svc.make_row(snap,r['observation_id'],ts(r['time']),base,history)
        need(orig['spot']==r['quote_spot'] and orig['expiry']==r['expiry'] and ts(orig['time'])==ts(r['time']),'SERVICE_ROW_IDENTITY')
        rawsig=orig.get('signal');good=core.features(rawhist[-4:],base,svc.cricket)['signal']
        hit=svc.cricket_hit([orig.get('change'), *[x.get('change') for x in reversed(history[-2:])]])
        need(rawsig==svc.cricket([orig.get('change'),*[x.get('change') for x in reversed(history[-2:])]]),'CRICKET_REPLAY_IDENTITY')
        # Experimental comparisons reject changed basket identity; baseline native replay is preserved and separately flagged.
        if prev_selection:
            for n in locks:
                locks[n],end=transition(prior,r,rawhist,select(prev_selection,'EST'+str(n)),locks[n],n)
                if end:events.append(dict(end,persistence=n))
        dat=dict(time=r['time'],available_at=r['available_at'],spot=r['quote_spot'],close=w.close(r),expiry=r['expiry'],
                 cricket=rawsig,matched_cricket=good,signal_identity_agrees=rawsig==good,locks={str(n):locks[n] for n in locks},variants={})
        for name,(mode,pmode) in VARIANTS.items():
            q=dict(orig);prev=prev_variant.get(name);lock=locks[int(mode[-1])] if mode.startswith('HYBRID') else None
            if mode not in ('LEGACY','LEGACY_MATCHED'):
                for side,key in SIDES.items():q[key]=wall_dict(q,select(s,mode)[side],side)
                # Hybrid retains tactical walls for provisional range if no established candidate; break anchor requires prior established wall.
                if mode.startswith('HYBRID'):
                    for key in SIDES.values():q[key]=q[key] or orig[key]
            if lock and prev is not None:
                prev=dict(prev);side=lock['old_role'];key=SIDES[side];k=lock['wall'];anchor=wall_dict(q,k,side)
                if anchor:
                    prev[key]=anchor
                    prev['break_context']=dict(direction=lock['direction'],setup='Chhat Tooti' if side=='CHHAT' else 'Farsh Toota',wall=anchor[0])
            if mode!='LEGACY' and rawsig!=good:
                h=svc.cricket_hit([None]);q['signal']=None
            else:h=hit
            setup,ref,distance=svc.level_context(q,prev,h['direction'])
            if pmode=='NONE':q['pcr']=None
            elif pmode=='ATM':q['pcr']=pcr.ratio(r,pcr.basket(math.floor(r['quote_spot']/50+.5)*50))
            elif pmode=='FIXED':q['pcr']=pcr.ratio(r,(base,base+50,base+100))
            elif pmode=='WALL':
                anchor=lock['wall'] if lock and lock['direction']==h['direction'] else ref['strike'] if ref else None
                source=next((x for x in rawhist if lock and x['time']==lock['time']),None) if lock and anchor==lock['wall'] else r
                q['pcr']=pcr.ratio(r,pcr.basket(anchor)) if anchor is not None and source is not None and all(core.same_keys([source,r],k) for k in pcr.basket(anchor)) else None
            ctx=svc.commentary(q,prev,h,'ITM');action=ctx['recommendation']['action']
            q['break_context']=dict(direction=h['direction'],setup=setup,wall=ref) if setup in ('Farsh Toota','Chhat Tooti') else None
            if name=='LEGACY':need(ctx['recommendation']==orig['recommendations']['ITM'],'BASELINE_SERVICE_PARITY')
            direction=h['direction'];wall=ref['strike'] if ref else None
            buy=action in ('BUY CALL (CE)','BUY PUT (PE)')
            # New PCR baskets with absent required values are UNAVAILABLE, not a pass via legacy fail-open.
            unavailable=pmode in ('ATM','FIXED','WALL') and q['pcr'] is None
            ev=dict(action=action if not unavailable else 'PCR_UNAVAILABLE',raw_action=action,
                    setup=setup,wall=wall,direction=direction,pcr=q['pcr'],score=q['signal']['score'] if q.get('signal') else None,
                    gates=[ctx[k]['status'] for k in ('gate_1_level','gate_2_signal','gate_3_oi_reaction')],
                    locked=lock['wall'] if lock else None,confirmed_body=(w.close(r)>wall if direction=='BULLISH' else w.close(r)<wall) if wall is not None and direction else None)
            if buy and not unavailable:
                key=(direction,setup,wall);ev['episode_start']=previous_sig.get(name)!=key
                previous_sig[name]=key
                ev['response']=measure(rows,i,direction)
            else:previous_sig.pop(name,None)
            dat['variants'][name]=ev;prev_variant[name]=q
        if rawsig:dat['cricket_response']=measure(rows,i,rawsig['direction'])
        out.append(dat);history.append(orig);prior=r;prev_selection=s
    for n,lock in locks.items():
        if lock:events.append(dict(lock,persistence=n,status='SESSION_END',end=rows[-1]['time']))
    return out,events

def match_refs(rows,reference):
    out={}
    for name in VARIANTS:
        hits=[]
        for kind,events in (('REGIME',reference['events']),('RANGE_BREAK',reference['breakouts'])):
            for e in events:
                direction=e.get('new') if kind=='REGIME' else e['direction']
                if direction not in ('BULLISH','BEARISH'):continue
                i=e['onset_index'] if kind=='REGIME' else e['index']
                picks=[]
                for j in range(max(0,i-2),min(len(rows),i+4)):
                    if any(not w.cont(rows[k-1],rows[k]) for k in range(min(i,j)+1,max(i,j)+1)):continue
                    x=rows[j]['variants'][name]
                    if x.get('episode_start') and x['direction']==direction:picks.append(j)
                j=min(picks,key=lambda j:(abs(j-i),j)) if picks else None
                hits.append(dict(kind=kind,direction=direction,time=rows[i]['time'],matched=j is not None,
                    lag_minutes=(ts(rows[j]['available_at'])-ts(rows[i]['time'])).total_seconds()/60 if j is not None else None,
                    reference_outcome=e.get('outcome')))
        out[name]=hits
    return out

def stats(sessions):
    result={};rows=[r for s in sessions for r in s['rows']]
    def summarize(xs):
        os=Counter(x['outcome'] for x in xs);vals=[x['close5'] for x in xs if x['close5'] is not None]
        return dict(count=len(xs),outcomes=dict(os),median_close5=median(vals) if vals else None)
    for name in VARIANTS:
        xs=[r['variants'][name] for r in rows];buys=[x for x in xs if 'response' in x];ep=[x for x in buys if x['episode_start']]
        refs=[x for s in sessions for x in s['reference_matches'][name]]
        refsummary={}
        for kind in ('REGIME','RANGE_BREAK'):
            ys=[x for x in refs if x['kind']==kind];matched=[x for x in ys if x['matched']]
            refsummary[kind]=dict(total=len(ys),matched=len(matched),median_lag=median([x['lag_minutes'] for x in matched]) if matched else None,by_outcome=dict(Counter(str(x['reference_outcome']) for x in matched)))
        result[name]=dict(price_reference=refsummary,actions=dict(Counter(x['action'] for x in xs)),all=summarize([x['response'] for x in buys]),episodes=summarize([x['response'] for x in ep]),
             body_confirmed=sum(x['confirmed_body'] is True for x in ep),by_setup={str(k):summarize([x['response'] for x in ep if x['setup']==k]) for k in sorted({x['setup'] for x in ep},key=str)},
             by_score={str(k):summarize([x['response'] for x in ep if x['score']==k]) for k in (1,4,6)},
             by_direction={k:summarize([x['response'] for x in ep if x['direction']==k]) for k in ('BULLISH','BEARISH')})
    result['CRICKET_RAW']={str(k):summarize([r['cricket_response'] for r in rows if r.get('cricket') and r['cricket']['score']==k]) for k in (1,4,6)}
    result['MATCHED_SIGNAL_DISAGREEMENTS']=sum(not r['signal_identity_agrees'] for r in rows)
    result['LOCK_OUTCOMES']={str(n):dict(Counter(e['status'] for s in sessions for e in s['locks'] if e['persistence']==n)) for n in (6,9)}
    return result

def self_test():
    from datetime import datetime
    t=datetime.fromisoformat('2026-12-31T10:00:00+05:30')
    def row(i,c,o=None,lo=None):
        o=c if o is None else o;lo=min(c,o) if lo is None else lo
        return dict(time=(t+i*STEP).isoformat(),available_at=(t+i*STEP+timedelta(seconds=30)).isoformat(),expiry='x',quote_spot=c,
                    body=dict(open=o,close=c,low=lo,high=max(c,o)),legs={100:dict(keys=['c','p'],put_oi=2000000,call_oi=2000000)})
    a,b=row(0,90),row(1,110);lock,_=transition(a,b,[a,b],{'CHHAT':100},None,9)
    need(lock and lock['wall']==100,'LOCK_BREAK')
    c=row(2,112,106,100);lock,_=transition(b,c,[a,b,c],{},lock,9)
    need(lock['retest']==c['time'],'LOCK_RETEST')
    d=row(3,115);lock,_=transition(c,d,[a,b,c,d],{},lock,9)
    e=row(4,120);lock,end=transition(d,e,[a,b,c,d,e],{},lock,9)
    need(lock is None and end['status']=='CONFIRMED','LOCK_CONFIRM')
    lock,_=transition(a,b,[a,b],{'CHHAT':100},None,9)
    _,end=transition(b,row(2,99),[a,b,row(2,99)],{},lock,9);need(end['status']=='INVALIDATED','LOCK_INVALIDATE')
    need(measure([a,b,c,d,e],0,'BULLISH')['outcome']=='FAVORABLE_20','CLOSE_RESPONSE')
    print('WALL_SIGNAL_LIFECYCLE_SELF_TEST_PASS',flush=True)

def main():
    ap=argparse.ArgumentParser(description=__doc__);ap.add_argument('--self-test',action='store_true');ap.add_argument('--repo',type=Path);ap.add_argument('--wall-report',type=Path);ap.add_argument('--transition-report',type=Path);ap.add_argument('--report',type=Path);a=ap.parse_args()
    need(hashlib.sha256(Path(w.__file__).read_bytes()).hexdigest()==WALL_PIN,'WALL_SOURCE_PIN');pcr.verify();self_test()
    if a.self_test:return
    need(all((a.repo,a.wall_report,a.transition_report,a.report)),'ARGS');repo=a.repo.resolve();out=a.report.resolve();safe_out(repo,out)
    ws=load(a.wall_report/'summary.json');tr=load(a.transition_report/'summary.json')
    for s,model in ((ws,w.MODEL),(tr,transitions.MODEL)):
        need(s['model']==model and s['engine_changed'] is False and s['broker_execution_enabled'] is False and s['observation_only'] is True,'PROVENANCE')
    labels=ws['qualified'];days=[x for x in labels if x<='2026-12-30'];need(labels==tr['qualified'] and len(labels)==54 and len(days)==50 and days==sorted(set(days)) and days[-2:]==['2026-12-29','2026-12-30'] and set(labels)==set(days)|{'2026-12-31',*[f'2027-01-01_LATENCY_{n}' for n in (0,30,45)]},'COHORT')
    common,svc,*_=dependencies(repo);out.mkdir(parents=True,exist_ok=False);results={}
    with closing(common.connect(repo/'data/lab.db')) as db:
        need(db.execute('PRAGMA query_only').fetchone()[0]==1,'READ_ONLY');db.execute('BEGIN')
        for label in labels:
            old=load(a.transition_report/(label+'.json'));wall=load(a.wall_report/(label+'.json'));rows=[];snaps=[];ss=wall['selection']
            need(old['label']==wall['label']==label and old['mode']==wall['mode'] and len(old['rows'])==len(ss),'REPORT_IDENTITY')
            for r,s in zip(old['rows'],ss):
                need(all(r[k]==s[k] for k in ('time','expiry','observation_id','available_at','spot','body')),'ROW_IDENTITY')
                rec=db.execute('SELECT snapshot FROM observations WHERE session_date=? AND id=?',(label[:10],r['observation_id'])).fetchone();need(rec is not None,'SNAPSHOT_MISSING')
                snap=json.loads(rec[0]);spot,strikes=svc.unpack(snap);need(spot==r['spot'] and snap['expiry']==r['expiry'],'SNAPSHOT_IDENTITY')
                q=dict(time=r['time'],available_at=r['available_at'],expiry=r['expiry'],observation_id=r['observation_id'],quote_spot=spot,body=r['body'],legs=audit.legs(snap,strikes))
                need(pcr.ratio(q,tuple(core.near(q)))==r['features']['LADDER']['ratio'],'LADDER_IDENTITY');rows.append(q);snaps.append(snap)
            replay_rows,locks=replay(rows,snaps,ss,old['base'],svc)
            result=dict(label=label,mode=old['mode'],rows=replay_rows,locks=locks,reference_matches=match_refs(replay_rows,old['profiles']['PRIMARY']));write_atomic(out/(label+'.json'),result);results[label]=result
            print('WALL_SIGNAL_SESSION',label,len(rows),flush=True)
    splits=dict(HISTORICAL_48=days[:-2],EARLY_24=days[:24],LATE_24=days[24:-2],REFERENCE_29_30=days[-2:]);splits.update({k:[k] for k in labels if k not in days})
    cohorts={k:stats([results[x] for x in ds]) for k,ds in splits.items()}
    write_atomic(out/'summary.json',dict(model=MODEL,qualified=labels,cohorts=cohorts,observation_only=True,engine_changed=False,broker_execution_enabled=False,auto_promotion=False,
        notes=['Paired-snapshot replay of service advisory rules, not recorded live service signals or fills; no opening unpaired snapshot. Native legacy cricket and PCR behavior retained, experimental walls guard against mismatched basket cricket.','Hybrid uses established wall with tactical fallback and fixed transition anchor; gap/contract change/recross/15m expiry invalidates; retest plus new persistence confirms.','PCR level uses same existing thresholds; unavailable experimental PCR blocks candidate; no-PCR isolates gate. No P&L. Outcomes first +/-20 future sampled closes relative to quote spot after availability; no execution inference.','Independent price-reference match: same-direction advisory episode within -6 to +9 minutes of reference onset, contiguous rows only; descriptive association, not true-positive labels.','Episodes are consecutive identical direction/setup/strike advisories. Early/late retrospective splits not untouched holdout; Jan1 latency alternatives not independent.']))
    for label,groups in cohorts.items():
        for name,x in groups.items():print('WALL_SIGNAL_COMPARISON',label,name,json.dumps(x,separators=(',',':')),flush=True)
    for label,lo,hi in [('2026-12-31','12:24','13:15'),('2027-01-01_LATENCY_30','09:30','10:15')]:
        for r in results[label]['rows']:
            if lo<=r['time'][11:16]<=hi:print('WALL_SIGNAL_FOCUS',label,json.dumps(r,separators=(',',':')),flush=True)
    print('WALL_SIGNAL_LIFECYCLE_RESEARCH_COMPLETE',out,flush=True)
if __name__=='__main__':main()
