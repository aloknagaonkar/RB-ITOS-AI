"""Read-only complete wall x PCR matrix, price phase attribution and independent recognition."""
import argparse, hashlib, json, math, sys
from collections import Counter, defaultdict
from contextlib import closing
from datetime import timedelta
from pathlib import Path
from statistics import median
sys.path.insert(0,str(Path(__file__).resolve().parent))
import research_nifty_oi_wall04_selection_v1 as w
from research_nifty_oi_wall04_selection_v1 import pcr, transitions, audit, core, candidate, dependencies, need, safe_out, write_atomic
MODEL='WALL_PCR_MATRIX_RESEARCH_V2'
PREVIOUS_MODEL='WALL_SIGNAL_LIFECYCLE_RESEARCH_V1'
PREVIOUS_PIN='670f53ac2ab858113e09cf2fe01f295fdb52a8720a63daee986caf794a51da96'
WALL_PIN='7d943346a8fb155f7446c6372eee4938ce14e7aaa36687ddee8e072cfb4042ee'
MODES=('LEGACY','EST6','EST9','HYBRID6','HYBRID9')
PCR_MODES=('LADDER','ATM','FIXED','WALL','NEUTRAL')
VARIANTS={mode+'_'+pmode:(mode,pmode) for mode in MODES for pmode in PCR_MODES}
PREVIOUS_MAP={mode+'_LADDER':mode for mode in MODES}
PREVIOUS_MAP.update({('HYBRID9_'+x):('HYBRID9_'+x) for x in ('ATM','FIXED','WALL')})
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

PHASES=('SIDEWAYS','BREAKOUT','RETEST','FAILED_BREAKOUT','REVERSAL','CONTINUATION','MIXED','UNAVAILABLE')
DIRS=('BULLISH','BEARISH')

def selected_walls(s,mode):
    if s is None:return {side:None for side in SIDES}
    if mode=='LEGACY':return {side:s['selected'][side]['LEGACY_TACTICAL'] for side in SIDES}
    chosen=select(s,mode)
    if mode.startswith('HYBRID'):
        return {side:k if k is not None else s['selected'][side]['LEGACY_TACTICAL'] for side,k in chosen.items()}
    return chosen

def feature(hist,strikes,anchor=None):
    if not strikes:return dict(ratio=None,momentum='UNAVAILABLE',strikes=[])
    r=hist[-1];keys=tuple(strikes)
    if anchor is not None and not all(core.same_keys([anchor,r],k) for k in keys):
        return dict(ratio=None,momentum='UNAVAILABLE',strikes=list(keys))
    level=pcr.ratio(r,keys)
    seq=hist[-4:]
    vals=[pcr.ratio(x,keys) for x in seq] if len(seq)==4 and all(w.cont(a,b) for a,b in zip(seq,seq[1:])) and all(core.same_keys(seq,k) for k in keys) else []
    return dict(ratio=level,momentum=transitions.momentum(vals),strikes=list(keys))

def recognition_and_features(prev,r,hist,s,ps,locks,base):
    recognition={};features={}
    for mode in MODES:
        current=selected_walls(s,mode);prior=selected_walls(ps,mode)
        lock=locks[int(mode[-1])] if mode.startswith('HYBRID') else None
        found=[]
        for side,k in prior.items():
            if prev is None or k is None or not w.cont(prev,r) or not core.same_keys([prev,r],k):continue
            if w.sided(prev,k,side) and w.dist(r,k,side)<0 and w.sense(side)*(r['quote_spot']-k)<0:
                found.append(dict(wall=k,direction=DIRECTION[side],old_role=side,provisional=mode.startswith('HYBRID') and select(ps,mode)[side]!=k))
        recognition[mode]=found;features[mode]={}
        for side,direction in DIRECTION.items():
            use_lock=lock is not None and lock['direction']==direction
            wall=lock['wall'] if use_lock else prior[side] if prior[side] is not None else current[side]
            anchor=next((x for x in hist if x['time']==lock['time']),None) if use_lock else None
            sets={'LADDER':tuple(sorted(core.near(r))), 'ATM':pcr.basket(math.floor(r['quote_spot']/50+.5)*50),
                  'FIXED':(base,base+50,base+100),'WALL':pcr.basket(wall) if wall is not None else ()}
            features[mode][direction]={k:feature(hist,ss,anchor if k=='WALL' and use_lock else None) for k,ss in sets.items()}
    return recognition,features

def phase_labels(rows,reference):
    by_index={b['index']:b for b in reference['breakouts']}
    confirmed={e['confirm_index']:e for e in reference['events']}
    active=None;out=[]
    for i,r in enumerate(rows):
        if i and not w.cont(rows[i-1],r):active=None
        state=reference['states'][i];stable=state['stable'];raw=state['raw']
        label='SIDEWAYS' if stable=='SIDEWAYS' else 'CONTINUATION' if stable in DIRS else 'MIXED' if raw=='MIXED' else 'UNAVAILABLE'
        direction=stable if stable in DIRS else None
        e=confirmed.get(i)
        if e and e['old'] in DIRS and e['new'] in DIRS and e['old']!=e['new']:
            label='REVERSAL';direction=e['new']
        if i in by_index:
            b=by_index[i];active=dict(index=i,direction=b['direction'],boundary=b['boundary'])
            label='BREAKOUT';direction=active['direction']
        elif active is not None:
            sign=1 if active['direction']=='BULLISH' else -1;k=active['boundary']
            if sign*(w.close(r)-k)<=0:
                label='FAILED_BREAKOUT';direction=active['direction'];active=None
            else:
                near=sign*(r['body']['low' if sign==1 else 'high']-k)
                if 0<=near<=10 and sign*(r['body']['open']-k)>=0:
                    label='RETEST';direction=active['direction']
                else:label='CONTINUATION';direction=active['direction']
                if i-active['index']>=3:active=None
        out.append(dict(kind=label,direction=direction,stable=stable,raw=raw))
    return out

def recognition_outcome(rows,i,e):
    k=e['wall'];sign=1 if e['direction']=='BULLISH' else -1
    for j in range(i+1,min(i+4,len(rows))):
        if not w.cont(rows[j-1],rows[j]):return 'INCOMPLETE'
        if sign*(w.close(rows[j])-k)<=0:return 'FAILED_RETURN'
        if j==i+3:return 'HELD_9M'
    return 'INCOMPLETE'

def attach_phases_and_outcomes(rows,replayed,ref):
    phases=phase_labels(rows,ref)
    for i,(r,phase) in enumerate(zip(replayed,phases)):
        r['phase']=phase
        for es in r['wall_recognition'].values():
            for e in es:e['outcome']=recognition_outcome(rows,i,e)

def pairwise(rows):
    out={}
    for mode in MODES:
        for i,a in enumerate(PCR_MODES[:-1]):
            for b in PCR_MODES[i+1:]:
                x=Counter()
                for r in rows:
                    av=r['variants'][mode+'_'+a];bv=r['variants'][mode+'_'+b]
                    aa='response' in av;bb='response' in bv
                    x['rows']+=1;x['both_buy']+=aa and bb;x['only_a']+=aa and not bb;x['only_b']+=bb and not aa
                    x['same_action']+=av['action']==bv['action']
                    if av['pcr'] is not None and bv['pcr'] is not None:
                        x['comparable_pcr']+=1;x['different_pcr']+=abs(av['pcr']-bv['pcr'])>1e-9
                    if aa and not bb:x['only_a_'+av['response']['outcome']]+=1
                    if bb and not aa:x['only_b_'+bv['response']['outcome']]+=1
                out[mode+'|'+a+'|'+b]=dict(x)
    return out

def recognition_stats(sessions):
    out={}
    for mode in MODES:
        cnt=Counter();lags=[];ref_out=Counter()
        for s in sessions:
            rows=s['rows']
            for r in rows:
                for e in r['wall_recognition'][mode]:
                    cnt[e['outcome']]+=1;cnt['total']+=1;cnt['provisional']+=e['provisional']
            for e in s['reference']['breakouts']:
                i=e['index'];cnt['independent_range_breaks']+=1;ref_out['total_'+e['outcome']]+=1
                picks=[]
                for j in range(max(0,i-2),min(len(rows),i+4)):
                    if any(not w.cont(rows[k-1],rows[k]) for k in range(min(i,j)+1,max(i,j)+1)):continue
                    if any(e['direction']==x['direction'] for x in rows[j]['wall_recognition'][mode]):picks.append(j)
                if picks:
                    j=min(picks,key=lambda j:(abs(j-i),j));cnt['matched_range_breaks']+=1
                    ref_out['matched_'+e['outcome']]+=1
                    lags.append((ts(rows[j]['available_at'])-ts(rows[i]['time'])).total_seconds()/60)
        out[mode]=dict(counts=dict(cnt),reference_outcomes=dict(ref_out),median_lag=median(lags) if lags else None)
    return out

def feature_stats(rows):
    out={}
    for mode in MODES:
        for pm in PCR_MODES[:-1]:
            groups={}
            for phase in PHASES:
                stat=Counter()
                for r in rows:
                    if r['phase']['kind']!=phase:continue
                    target=r['phase']['direction']
                    for direction in ([target] if target in DIRS else DIRS):
                        f=r['pcr_features'][mode][direction][pm]
                        stat['samples']+=1
                        if f['ratio'] is not None:
                            stat['level_available']+=1
                            if direction=='BULLISH' and f['ratio']>=.90 or direction=='BEARISH' and f['ratio']<=1.15:stat['legacy_threshold_pass']+=1
                        mom=f['momentum'];stat['momentum_'+mom]+=1
                        if target in DIRS:
                            stat['directional_samples']+=1
                            if mom==target:stat['momentum_agrees']+=1
                            if mom in DIRS and mom!=target:stat['momentum_opposes']+=1
                groups[phase]=dict(stat)
            out[mode+'_'+pm]=groups
    return out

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
            if pmode=='NEUTRAL':q['pcr']=1.0 # Explicit common-pass gate input, not missing data.
            elif pmode=='ATM':q['pcr']=pcr.ratio(r,pcr.basket(math.floor(r['quote_spot']/50+.5)*50))
            elif pmode=='FIXED':q['pcr']=pcr.ratio(r,(base,base+50,base+100))
            elif pmode=='WALL':
                anchor=lock['wall'] if lock and lock['direction']==h['direction'] else ref['strike'] if ref else None
                source=next((x for x in rawhist if lock and x['time']==lock['time']),None) if lock and anchor==lock['wall'] else r
                q['pcr']=pcr.ratio(r,pcr.basket(anchor)) if anchor is not None and source is not None and all(core.same_keys([source,r],k) for k in pcr.basket(anchor)) else None
            ctx=svc.commentary(q,prev,h,'ITM');action=ctx['recommendation']['action']
            q['break_context']=dict(direction=h['direction'],setup=setup,wall=ref) if setup in ('Farsh Toota','Chhat Tooti') else None
            if name=='LEGACY_LADDER':need(ctx['recommendation']==orig['recommendations']['ITM'],'BASELINE_SERVICE_PARITY')
            direction=h['direction'];wall=ref['strike'] if ref else None
            buy=action in ('BUY CALL (CE)','BUY PUT (PE)')
            # New PCR baskets with absent required values are UNAVAILABLE, not a pass via legacy fail-open.
            unavailable=pmode in ('ATM','FIXED','WALL') and q['pcr'] is None
            ev=dict(action=action if not unavailable else 'PCR_UNAVAILABLE',raw_action=action,
                    setup=setup,wall=wall,direction=direction,pcr=None if pmode=='NEUTRAL' else q['pcr'],gate_input=q['pcr'],score=q['signal']['score'] if q.get('signal') else None,
                    gates=[ctx[k]['status'] for k in ('gate_1_level','gate_2_signal','gate_3_oi_reaction')],
                    locked=lock['wall'] if lock else None,confirmed_body=(w.close(r)>wall if direction=='BULLISH' else w.close(r)<wall) if wall is not None and direction else None)
            if buy and not unavailable:
                key=(direction,setup,wall);ev['episode_start']=previous_sig.get(name)!=key
                previous_sig[name]=key
                ev['response']=measure(rows,i,direction)
            else:previous_sig.pop(name,None)
            dat['variants'][name]=ev;prev_variant[name]=q
        for mode in MODES:
            neutral=dat['variants'][mode+'_NEUTRAL']
            for pm in PCR_MODES[:-1]:
                v=dat['variants'][mode+'_'+pm]
                need((v['setup'],v['wall'],v['direction'],v['score'],v['gates'])==(neutral['setup'],neutral['wall'],neutral['direction'],neutral['score'],neutral['gates']), 'PCR_ALTERS_NONPCR_GATES')
                if 'response' in v:
                    need('response' in neutral and v['action']==neutral['action'],'NEUTRAL_NOT_SUPERSET:'+mode+':'+pm)
        dat['wall_recognition'],dat['pcr_features']=recognition_and_features(prior,r,rawhist,s,prev_selection,locks,base)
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
        phase_groups={}
        for phase in PHASES:
            ps=[r for r in rows if r['phase']['kind']==phase]
            vv=[r['variants'][name] for r in ps];pe=[v for v in vv if v.get('episode_start')]
            neutral_count=sum('response' in r['variants'][VARIANTS[name][0]+'_NEUTRAL'] for r in ps)
            phase_groups[phase]=dict(rows=len(ps),pcr_present=sum(v['pcr'] is not None for v in vv),
                neutral_candidates=neutral_count,advisory_rows=sum('response' in v for v in vv),
                episodes=summarize([v['response'] for v in pe]),
                up=sum(v['direction']=='BULLISH' for v in pe),down=sum(v['direction']=='BEARISH' for v in pe))
        result[name]=dict(by_phase=phase_groups,price_reference=refsummary,actions=dict(Counter(x['action'] for x in xs)),all=summarize([x['response'] for x in buys]),episodes=summarize([x['response'] for x in ep]),
             body_confirmed=sum(x['confirmed_body'] is True for x in ep),by_setup={str(k):summarize([x['response'] for x in ep if x['setup']==k]) for k in sorted({x['setup'] for x in ep},key=str)},
             by_score={str(k):summarize([x['response'] for x in ep if x['score']==k]) for k in (1,4,6)},
             by_direction={k:summarize([x['response'] for x in ep if x['direction']==k]) for k in ('BULLISH','BEARISH')})
    result['CRICKET_RAW']={str(k):summarize([r['cricket_response'] for r in rows if r.get('cricket') and r['cricket']['score']==k]) for k in (1,4,6)}
    result['MATCHED_SIGNAL_DISAGREEMENTS']=sum(not r['signal_identity_agrees'] for r in rows)
    result['LOCK_OUTCOMES']={str(n):dict(Counter(e['status'] for s in sessions for e in s['locks'] if e['persistence']==n)) for n in (6,9)}
    result['PAIRWISE']=pairwise(rows)
    result['RECOGNITION']=recognition_stats(sessions)
    result['PCR_FEATURES']=feature_stats(rows)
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
    print('WALL_PCR_MATRIX_SELF_TEST_PASS',flush=True)

def runtime_self_test(svc):
    from datetime import datetime
    t=datetime.fromisoformat('2026-12-31T10:00:00+05:30')
    for direction in DIRS:
        sign=1 if direction=='BULLISH' else -1
        spots=[25080,25085,25082,25086,25110,25112,25116,25120,25130,25134,25140,25144]
        if sign<0:spots=[50200-x for x in spots]
        rows=[];snaps=[]
        for i,spot in enumerate(spots):
            at=t+i*STEP
            snap=dict(spot=spot,expiry='2027-01-05',received_at=(at+timedelta(seconds=20)).isoformat(),catalog=[],quotes=[])
            for k in range(24900,25401,50):
                for side in ('CE','PE'):
                    key=f'{k}-{side}';snap['catalog'].append(dict(key=key,strike=k,side=side))
                    rising=side==('PE' if sign==1 else 'CE')
                    snap['quotes'].append(dict(key=key,oi=10000000+i*600000 if rising else 10000000,prev_oi=10000000,ltp=100,volume=10))
            _,strikes=svc.unpack(snap)
            rows.append(dict(time=at.isoformat(),available_at=(at+timedelta(seconds=30)).isoformat(),quote_spot=spot,
                expiry=snap['expiry'],observation_id=i,body=dict(open=spot-2*sign,close=spot,low=spot-4,high=spot+4),legs=audit.legs(snap,strikes)))
            snaps.append(snap)
        tl,_,_=audit.timeline(rows,25000,svc.cricket)
        wall=w.session('2026-12-31','SYNTHETIC',rows,tl,svc)
        out,locks=replay(rows,snaps,wall['selection'],25000,svc)
        need(len(VARIANTS)==25 and any(x['variants']['LEGACY_NEUTRAL'].get('response') and x['variants']['LEGACY_NEUTRAL']['direction']==direction for x in out),'NEUTRAL_RUNTIME_TEST:'+direction)
        st,e,b=transitions.price_reference(rows,transitions.PRICE_PROFILES['PRIMARY'])
        ref=dict(states=st,events=e,breakouts=b)
        attach_phases_and_outcomes(rows,out,ref)
        stats([dict(rows=out,locks=locks,reference=ref,reference_matches=match_refs(out,ref))])
        for i in range(1,len(rows)):
            part,_=replay(rows[:i],snaps[:i],wall['selection'][:i],25000,svc)
            need(phase_labels(rows[:i],dict(states=st[:i],events=[x for x in e if x['confirm_index']<i],breakouts=[x for x in b if x['index']<i]))==phase_labels(rows,ref)[:i],'PHASE_PREFIX')
            for a,b2 in zip(part,out):
                need(a['pcr_features']==b2['pcr_features'] and a['wall_recognition']=={k:[{kk:vv for kk,vv in x.items() if kk!='outcome'} for x in es] for k,es in b2['wall_recognition'].items()},'FEATURE_PREFIX')
                for v in VARIANTS:
                    need({k:x for k,x in a['variants'][v].items() if k!='response'}=={k:x for k,x in b2['variants'][v].items() if k!='response'},'DECISION_PREFIX')
    print('WALL_PCR_MATRIX_RUNTIME_SYNTHETIC_PASS',flush=True)

def main():
    ap=argparse.ArgumentParser(description=__doc__);ap.add_argument('--self-test',action='store_true');ap.add_argument('--repo',type=Path);ap.add_argument('--wall-report',type=Path);ap.add_argument('--transition-report',type=Path);ap.add_argument('--report',type=Path);ap.add_argument('--previous-report',type=Path);a=ap.parse_args()
    need(hashlib.sha256(Path(w.__file__).read_bytes()).hexdigest()==WALL_PIN,'WALL_SOURCE_PIN');need(hashlib.sha256((Path(__file__).parent/'research_nifty_oi_wall_signal_lifecycle_v1.py').read_bytes()).hexdigest()==PREVIOUS_PIN,'PREVIOUS_SOURCE_PIN');pcr.verify();self_test()
    if a.self_test:return
    need(all((a.repo,a.wall_report,a.transition_report,a.previous_report,a.report)),'ARGS');repo=a.repo.resolve();out=a.report.resolve();safe_out(repo,out)
    ws=load(a.wall_report/'summary.json');tr=load(a.transition_report/'summary.json')
    prev_summary=load(a.previous_report/'summary.json')
    for s,model in ((ws,w.MODEL),(tr,transitions.MODEL),(prev_summary,PREVIOUS_MODEL)):
        need(s['model']==model and s['engine_changed'] is False and s['broker_execution_enabled'] is False and s['observation_only'] is True,'PROVENANCE')
    labels=ws['qualified'];days=[x for x in labels if x<='2026-12-30'];need(labels==tr['qualified']==prev_summary['qualified'] and len(labels)==54 and len(days)==50 and days==sorted(set(days)) and days[-2:]==['2026-12-29','2026-12-30'] and set(labels)==set(days)|{'2026-12-31',*[f'2027-01-01_LATENCY_{n}' for n in (0,30,45)]},'COHORT')
    common,svc,*_=dependencies(repo)
    import inspect
    print('PCR_RUNTIME_GATE_SOURCE',json.dumps([line.strip() for line in inspect.getsource(svc.commentary).splitlines() if 'pcr' in line.lower()]),flush=True)
    runtime_self_test(svc)
    out.mkdir(parents=True,exist_ok=False);results={}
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
            reference=old['profiles']['PRIMARY']
            st,e,b=transitions.price_reference(rows,transitions.PRICE_PROFILES['PRIMARY'])
            need(st==reference['states'] and e==reference['events'] and b==reference['breakouts'],'PRICE_REFERENCE_PARITY')
            attach_phases_and_outcomes(rows,replay_rows,reference)
            previous=load(a.previous_report/(label+'.json'))
            need(previous['label']==label and len(previous['rows'])==len(replay_rows),'V1_SESSION')
            for x,y in zip(replay_rows,previous['rows']):
                need(all(x[k]==y[k] for k in ('time','available_at','spot','expiry')),'V1_ROW')
                for new,oldname in PREVIOUS_MAP.items():
                    v=x['variants'][new];u=y['variants'][oldname]
                    need(all(v.get(k)==u.get(k) for k in ('action','setup','wall','direction','pcr','score','gates','episode_start','response')),'V1_BASELINE_DRIFT:'+new)
            result=dict(label=label,mode=old['mode'],rows=replay_rows,locks=locks,reference_matches=match_refs(replay_rows,reference),reference=reference);write_atomic(out/(label+'.json'),result);results[label]=result
            print('WALL_PCR_MATRIX_SESSION',label,len(rows),flush=True)
    splits=dict(HISTORICAL_48=days[:-2],EARLY_24=days[:24],LATE_24=days[24:-2],REFERENCE_29_30=days[-2:]);splits.update({k:[k] for k in labels if k not in days})
    cohorts={k:stats([results[x] for x in ds]) for k,ds in splits.items()}
    need(all(cohorts['HISTORICAL_48'][m+'_NEUTRAL']['all']['count']>0 for m in MODES),'NEUTRAL_NO_ADVISORIES')
    write_atomic(out/'summary.json',dict(model=MODEL,qualified=labels,cohorts=cohorts,observation_only=True,engine_changed=False,broker_execution_enabled=False,auto_promotion=False,
        notes=['25 variants: 5 wall methods x 4 actual PCRs plus neutral control. 8 original variants reconciled row-for-row to v1. Fixed/ATM/wall PCR are current aggregate put/call; missing experimental PCR blocks, not a pass. Neutral is explicit numeric 1.0 common-pass input verified by per-row monotonicity and non-PCR gate equality; not observed PCR.',
               'Phase labels price-only causal: confirmed sideways/continuation, range break, retest within next three bars, failed recross, direct confirmed reversal, mixed/unavailable. No future outcome used to label decisions.',
               'Recognition independently checks prior selected opposing wall crossing using close and quote on new side with matching contract. Three future closes for hold/invalidation; no timing or P&L inference. Hybrid can use provisional tactical fallback where established selection unavailable; the existing locked transition context remains unchanged.',
               'Direction-specific PCR feature uses prior selected wall, or active matching lock; if prior absent current wall. 9m momentum compares same contract basket across four contiguous rows, not rolling membership. Features use price phase direction for retrospective comparison only, not entry decisions.',
               'Advisory episode outcomes first +/-20 sampled closes relative to observed quote within five future closes. No trade fills/P&L. Separate historical halves and reference days; Jan1 recovered variants not independent.']))
    for label,groups in cohorts.items():
        for name in VARIANTS:
            x=groups[name]
            print('WALL_PCR_MATRIX_COMPARISON',label,name,json.dumps(dict(episodes=x['episodes'],price_reference=x['price_reference'],actions=x['actions']),separators=(',',':')),flush=True)
            if label=='HISTORICAL_48':print('WALL_PCR_PHASE',name,json.dumps(x['by_phase'],separators=(',',':')),flush=True)
        for k in ('RECOGNITION','PAIRWISE','PCR_FEATURES'):
            if k=='PCR_FEATURES' and label not in ('HISTORICAL_48','2026-12-31','2027-01-01_LATENCY_30'):continue
            print('WALL_PCR_'+k,label,json.dumps(groups[k],separators=(',',':')),flush=True)
    for label,lo,hi in [('2026-12-31','12:24','13:15'),('2027-01-01_LATENCY_30','09:30','10:15')]:
        for r in results[label]['rows']:
            if lo<=r['time'][11:16]<=hi:
                print('WALL_PCR_FOCUS',label,json.dumps(dict(time=r['time'],spot=r['spot'],close=r['close'],phase=r['phase'],cricket=r['cricket'],locks=r['locks'],recognition=r['wall_recognition'],variants={k:dict(action=v['action'],wall=v['wall'],setup=v['setup'],pcr=v['pcr'],gates=v['gates']) for k,v in r['variants'].items()}),separators=(',',':')),flush=True)
    print('WALL_PCR_MATRIX_RESEARCH_COMPLETE',out,flush=True)
if __name__=='__main__':main()
