"""Read-only PAT01-04 causal structure/weakening research, independent of entries."""
import argparse, hashlib, json, sys
from collections import Counter, defaultdict
from contextlib import closing
from pathlib import Path
from statistics import median
from datetime import timedelta
sys.path.insert(0,str(Path(__file__).resolve().parent))
import research_nifty_oi_wall_pcr_matrix_v2 as m
from research_nifty_oi_wall_pcr_matrix_v2 import w,pcr,transitions,audit,core,candidate,dependencies,need,safe_out,write_atomic
from nifty_oi_fcw_lifecycle_v1 import quadrant
MODEL='PAT01_04_REFINEMENT_RESEARCH_V1'
MATRIX_PIN='2c6a2b136fe1b5af476bbad7dc2af78cc1892b721e642a01da60689c263de88d'
MODES=m.MODES
SIDES=('FARSH','CHHAT')
PAT={('FARSH',False):'PAT01_FARSH_BOUNCE',('CHHAT',False):'PAT02_CHHAT_REJECTION',
     ('FARSH',True):'PAT03_FARSH_TOOTA',('CHHAT',True):'PAT04_CHHAT_TOOTA'}
DISPLAY={'PAT01_FARSH_BOUNCE':'Farsh Bounce','PAT02_CHHAT_REJECTION':'Chhat Rejection',
         'PAT03_FARSH_TOOTA':'Farsh Toota','PAT04_CHHAT_TOOTA':'Chhat Tooti'}
RULES=('NEAR_50_CONTROL','WEAK_2OF3','WEAK_2OF3_APPROACH','WEAK_5PCT')
def load(p):return json.loads(p.read_text())
def t(r):return m.ts(r['time'])
def available(r):return m.ts(r['available_at'])
def seq_ok(seq,k):
    return bool(seq) and all(w.cont(a,b) and available(a)<available(b) for a,b in zip(seq,seq[1:])) and core.same_keys(seq,k)
def direction(side,broken):
    return ('BULLISH' if side=='CHHAT' else 'BEARISH') if broken else ('BULLISH' if side=='FARSH' else 'BEARISH')
def flow(hist,k,side):
    r=hist[-1];v=r['legs'].get(k)
    if not v or not core.identity(v):return None
    leg=w.leg(side);other='call' if leg=='put' else 'put'
    f=dict(wall=k,call_oi_lakh=audit.lakh(v.get('call_oi')),put_oi_lakh=audit.lakh(v.get('put_oi')),
           call_ltp=v.get('call_ltp'),put_ltp=v.get('put_ltp'),distance=round(w.dist(r,k,side),3),
           role_age=w.streak(hist,k,side,1000000)[0],flow9=None,opposite_flow9=None,delta3=None,delta9=None,
           relative9=None,fall_count=None,call_quadrant=None,put_quadrant=None,
           local_pcr=m.feature(hist,pcr.basket(k)),ladder_pcr=m.feature(hist,tuple(sorted(core.near(r)))))
    if len(hist)>=2 and seq_ok(hist[-2:],k):
        a=hist[-2]['legs'][k]
        f['call_quadrant']=quadrant(a,v,'call');f['put_quadrant']=quadrant(a,v,'put')
        if all(core.num(x.get(leg+'_oi')) for x in (a,v)):f['delta3']=audit.lakh(v[leg+'_oi']-a[leg+'_oi'])
    h=hist[-4:]
    if len(h)==4 and seq_ok(h,k):
        vals=[x['legs'][k].get(leg+'_oi') for x in h]
        opp=[x['legs'][k].get(other+'_oi') for x in h]
        if all(core.num(x) and x>=0 for x in vals):
            ds=[b-a for a,b in zip(vals,vals[1:])]
            f.update(flow9=[audit.lakh(x) for x in ds],delta9=audit.lakh(vals[-1]-vals[0]),
                     relative9=(vals[-1]-vals[0])/vals[0] if vals[0]>0 else None,fall_count=sum(x<0 for x in ds))
        if all(core.num(x) and x>=0 for x in opp):f['opposite_flow9']=audit.lakh(opp[-1]-opp[0])
    return f

def warning_conditions(hist,k,side,f):
    r=hist[-1]
    near=bool(f and w.sided(r,k,side) and 0<w.dist(r,k,side)<=50)
    weak=bool(near and f['fall_count'] is not None and f['fall_count']>=2 and f['delta9']<=-2)
    approach=bool(weak and len(hist)>=4 and seq_ok(hist[-4:],k) and w.dist(hist[-4],k,side)-w.dist(r,k,side)>=5)
    relative=bool(near and f['fall_count'] is not None and f['fall_count']>=2 and f['relative9'] is not None and f['relative9']<=-.05)
    return dict(zip(RULES,(near,weak,approach,relative)))

def structural(a,b,k,side):
    if k is None or not seq_ok([a,b],k) or not w.sided(a,k,side):return None
    if w.dist(b,k,side)<0 and w.sense(side)*(b['quote_spot']-k)<0:return PAT[side,True]
    if (w.dist(a,k,side)>20 and w.sided(b,k,side) and w.sense(side)*(b['body']['open']-k)>=0
        and 0<=w.near_distance(b,k,side)<=20 and w.sense(side)*(w.close(b)-b['body']['open'])>0):
        return PAT[side,False]
    return None

def warning_outcome(rows,i,k,side):
    for j in range(i+1,min(i+4,len(rows))):
        if not seq_ok(rows[i:j+1],k):return dict(status='INCOMPLETE_IDENTITY')
        if w.dist(rows[j],k,side)<0 and w.sense(side)*(rows[j]['quote_spot']-k)<0:
            return dict(status='BREAK',break_index=j,break_time=rows[j]['time'],break_available_at=rows[j]['available_at'],
                        lead_minutes=(available(rows[j])-available(rows[i])).total_seconds()/60,
                        break_outcome=m.recognition_outcome(rows,j,dict(wall=k,direction=direction(side,True))))
        if j==i+3:return dict(status='NO_BREAK_9M')
    return dict(status='INCOMPLETE_END')

def cohort_stats(sessions):
    out={};alerts=[x for s in sessions for x in s['alerts']];events=[x for s in sessions for x in s['events']]
    for mode in MODES:
        by_pattern={}
        for pattern in DISPLAY:
            es=[x for x in events if x['mode']==mode and x['pattern']==pattern]
            c=Counter(x['response']['outcome'] for x in es)
            rec=Counter(x['price_structure_outcome'] for x in es if x['price_structure_outcome'])
            med=[x['response']['close5'] for x in es if x['response']['close5'] is not None]
            old=Counter(k for x in es for k in x['existing_blockers'])
            warnings={rule:sum(rule in x['prior_warnings'] for x in es) for rule in RULES}
            matched_warnings={rule:sum(rule in x['warning_break_match'] for x in es) for rule in RULES}
            flow_groups={}
            for klass in ('WEAK_2OF3','NOT_WEAK_2OF3','UNAVAILABLE'):
                ys=[x for x in es if x['prior_flow_class']==klass]
                flow_groups[klass]=dict(events=len(ys),response=dict(Counter(x['response']['outcome'] for x in ys)),
                   structure=dict(Counter(x['price_structure_outcome'] for x in ys if x['price_structure_outcome'])))
            def median_field(xs,key):
                vs=[x[key] for x in xs if x and core.num(x.get(key))]
                return dict(n=len(vs),median=median(vs) if vs else None)
            sequence={}
            for name,get in (('PRIOR_3M',lambda x:x['prior_flow']),('EVENT',lambda x:x['at_flow']),('AFTER_3M',lambda x:x['post_event_flow'].get('3')),('AFTER_9M',lambda x:x['post_event_flow'].get('9'))):
                fs=[get(x) for x in es]
                sequence[name]={k:median_field(fs,k) for k in ('call_oi_lakh','put_oi_lakh','delta3','delta9','opposite_flow9')}
                for k in ('local_pcr','ladder_pcr'):
                    sequence[name][k]=median_field([f.get(k) for f in fs if f],'ratio')
            phases={p0:dict(events=sum(x['phase']['kind']==p0 for x in es),response=dict(Counter(x['response']['outcome'] for x in es if x['phase']['kind']==p0))) for p0 in m.PHASES}
            evidence=Counter(x['prior_flow_class'] for x in es)
            by_pattern[pattern]=dict(events=len(es),existing_same_pattern_wall=sum(x['existing_same_pattern_wall'] for x in es),
                 existing_same_entry=sum(x['existing_same_entry'] for x in es),existing_any_directional_entry=sum(x['existing_any_directional_entry'] for x in es),
                 same_mode_neutral_entry=sum(x['same_mode_neutral_entry'] for x in es),
                 same_mode_ladder_entry=sum(x['same_mode_ladder_entry'] for x in es),existing_blockers=dict(old),response=dict(c),
                 price_structure_outcomes=dict(rec),median_close5=median(med) if med else None,prior_warnings=warnings,matched_break_warnings=matched_warnings,prior_flow_class=dict(evidence),by_prior_flow=flow_groups,sequence=sequence,phases=phases)
        by_alert={}
        for side in SIDES:
            for rule in RULES:
                xs=[x for x in alerts if x['mode']==mode and x['side']==side and x['rule']==rule]
                counts=Counter(x['outcome']['status'] for x in xs)
                breaks=[x for x in xs if x['outcome']['status']=='BREAK']
                held=Counter(x['outcome']['break_outcome'] for x in breaks)
                lead=[x['outcome']['lead_minutes'] for x in breaks]
                by_alert[side+'|'+rule]=dict(alerts=len(xs),outcomes=dict(counts),break_outcomes=dict(held),
                     median_lead=median(lead) if lead else None)
        # Comparison on the SAME starting opportunities: not repeated alerts treated as independent trials.
        opp=Counter()
        for s in sessions:
            for x in s['opportunities']:
                if x['mode']!=mode:continue
                for rule in RULES:
                    if x['conditions'][rule]:
                        opp[x['side']+'|'+rule+'|'+x['outcome']['status']]+=1
                if x['conditions']['NEAR_50_CONTROL'] and x['flow_available']:opp[x['side']+'|NEAR_50_MATCHED_FLOW|'+x['outcome']['status']]+=1
                if not x['conditions']['WEAK_2OF3'] and x['conditions']['NEAR_50_CONTROL'] and x['flow_available']:
                    opp[x['side']+'|NON_WEAK_MATCHED|'+x['outcome']['status']]+=1
        out[mode]=dict(patterns=by_pattern,warnings=by_alert,matched_opportunity_rows=dict(opp))
    return out

def replay(rows,selection,matrix,svc):
    hist=[];prev=None;ps=None;active=set();alerts=[];events=[];opps=[];timeline=[]
    for i,(r,s,mr) in enumerate(zip(rows,selection,matrix)):
        if prev is None or not w.cont(prev,r):
            hist=[];ps=None;prev=None;active=set()
        hist.append(r)
        current_set=set();frame=dict(time=r['time'],available_at=r['available_at'],spot=r['quote_spot'],close=w.close(r),phase=mr['phase'],cricket=mr['cricket'],modes={})
        for mode in MODES:
            prior=m.selected_walls(ps,mode);current=m.selected_walls(s,mode);frame['modes'][mode]={'warnings':[],'patterns':[]}
            for side,k in prior.items():
                if prev is None:continue
                pattern=structural(prev,r,k,side)
                if pattern is None:continue
                broken=pattern in (PAT['FARSH',True],PAT['CHHAT',True]);d=direction(side,broken)
                ev0=mr['variants']['LEGACY_LADDER'];evn=mr['variants'][mode+'_NEUTRAL'];evl=mr['variants'][mode+'_LADDER']
                same=ev0['setup']==DISPLAY[pattern] and ev0['wall']==k and ev0['direction']==d
                same_action='BUY CALL (CE)' if d=='BULLISH' else 'BUY PUT (PE)'
                blockers=[]
                if not same:blockers.append('PATTERN_OR_WALL_MISMATCH')
                if ev0['direction']!=d:blockers.append('DIRECTION_MISMATCH')
                for j,g in enumerate(ev0['gates']):
                    if g!='PASS':blockers.append(('LEVEL','CRICKET','OI_REACTION')[j]+'_'+g)
                if same and svc.row_e_wall_distance(abs(r['quote_spot']-k))>svc.ROW_E_MAX_WALL_DISTANCE:blockers.append('WALL_DISTANCE')
                if same and mr['variants']['LEGACY_NEUTRAL']['action']==same_action and ev0['action']!=same_action:blockers.append('PCR_ONLY_BLOCK')
                if ev0['action']!=same_action and not blockers:blockers.append('OTHER_ENTRY_RESTRICTION')
                prior_flow=flow(hist[:-1],k,side);at_flow=flow(hist,k,side)
                weak=bool(prior_flow and prior_flow['fall_count'] is not None and prior_flow['fall_count']>=2 and prior_flow['delta9']<=-2)
                prior_class='UNAVAILABLE' if not prior_flow or prior_flow['flow9'] is None else 'WEAK_2OF3' if weak else 'NOT_WEAK_2OF3'
                # Only prior warning episodes with the identical reference and a continuous same-contract path.
                prior_warnings=sorted({x['rule'] for x in alerts if x['mode']==mode and x['side']==side and x['wall']==k and
                    0<i-x['index']<=3 and seq_ok(rows[x['index']:i+1],k) and available(rows[x['index']])<available(r)})
                matched_break_warnings=sorted({x['rule'] for x in alerts if broken and x['mode']==mode and x['side']==side and x['wall']==k and
                    0<i-x['index']<=3 and x['outcome'].get('break_index')==i and available(rows[x['index']])<available(r)})
                e=dict(mode=mode,pattern=pattern,side=side,direction=d,wall=k,time=r['time'],available_at=r['available_at'],index=i,
                    spot=r['quote_spot'],close=w.close(r),phase=mr['phase'],existing_same_pattern_wall=same,
                    existing_same_entry=same and ev0['action']==same_action,existing_any_directional_entry=ev0['action']==same_action,
                    same_mode_neutral_entry=evn['action']==same_action and evn['wall']==k and evn['setup']==DISPLAY[pattern],
                    same_mode_ladder_entry=evl['action']==same_action and evl['wall']==k and evl['setup']==DISPLAY[pattern],
                    existing_blockers=blockers,prior_flow_class=prior_class,prior_warnings=prior_warnings,warning_break_match=matched_break_warnings,prior_flow=prior_flow,at_flow=at_flow,
                    prior_selection_age=prior_flow and prior_flow['role_age'],response=m.measure(rows,i,d),price_structure_outcome=m.recognition_outcome(rows,i,dict(wall=k,direction=d)) if broken else None,
                    existing=ev0,neutral=evn,ladder=evl)
                # Outcome-only post-event measurements; never included in recognition or alert decisions.
                post={}
                for lag in (1,3):
                    j=i+lag
                    if j<len(rows) and seq_ok(rows[i:j+1],k):
                        h=rows[max(0,j-3):j+1]
                        # Stop flow lookback at any data discontinuity.
                        start=next((a+1 for a in range(len(h)-2,-1,-1) if not w.cont(h[a],h[a+1])),0)
                        post[str(lag*3)]=flow(h[start:],k,side)
                e['post_event_flow']=post;events.append(e)
                frame['modes'][mode]['patterns'].append(dict(pattern=pattern,wall=k,prior_flow_class=prior_class,prior_warnings=prior_warnings,warning_break_match=matched_break_warnings,
                    structure_outcome=e['price_structure_outcome'],existing_blockers=blockers,prior_flow=prior_flow,at_flow=at_flow))
            # Compare independent break recognition to frozen v2 on exactly the same prior wall choices.
            found=[(x['wall'],x['pattern']) for x in frame['modes'][mode]['patterns'] if x['pattern'] in (PAT['FARSH',True],PAT['CHHAT',True])]
            expected=[(x['wall'],PAT[x['old_role'],True]) for x in mr['wall_recognition'][mode]]
            need(sorted(found)==sorted(expected),'V2_BREAK_PARITY:'+mode)
            for side,k in current.items():
                if k is None:continue
                f=flow(hist,k,side);conditions=warning_conditions(hist,k,side,f)
                if not conditions['NEAR_50_CONTROL']:continue
                outcome=warning_outcome(rows,i,k,side)
                opps.append(dict(mode=mode,side=side,wall=k,time=r['time'],conditions=conditions,outcome=outcome,flow_available=bool(f and f['flow9'] is not None)))
                for rule,ok in conditions.items():
                    if not ok:continue
                    key=(mode,side,k,rule);current_set.add(key)
                    if key not in active:
                        e=dict(mode=mode,side=side,wall=k,rule=rule,index=i,time=r['time'],available_at=r['available_at'],phase=mr['phase'],flow=f,outcome=outcome)
                        alerts.append(e)
                        frame['modes'][mode]['warnings'].append(dict(side=side,wall=k,rule=rule,flow=f))
        active=current_set;timeline.append(frame);prev=r;ps=s
    return dict(events=events,alerts=alerts,opportunities=opps,timeline=timeline)

def self_test():
    from datetime import datetime
    t0=datetime.fromisoformat('2026-12-31T10:00:00+05:30')
    def row(i,spot,oi,op=None,lo=None,hi=None):
        op=spot if op is None else op
        return dict(time=(t0+i*timedelta(minutes=3)).isoformat(),available_at=(t0+i*timedelta(minutes=3,seconds=30)).isoformat(),
            expiry='x',quote_spot=spot,body=dict(open=op,close=spot,low=min(op,spot) if lo is None else lo,high=max(op,spot) if hi is None else hi),
            legs={k:dict(keys=[str(k)+'c',str(k)+'p'],call_oi=oi,put_oi=3000000,call_ltp=100,put_ltp=100) for k in (50,100,150,200)})
    rs=[row(0,65,3500000),row(1,72,3400000),row(2,78,3300000),row(3,85,3100000),row(4,111,3000000,85),row(5,115,2900000),row(6,120,2800000),row(7,125,2700000)]
    f=flow(rs[:4],100,'CHHAT');c=warning_conditions(rs[:4],100,'CHHAT',f)
    need(all(c.values()),'WARNING_TEST')
    need(structural(rs[3],rs[4],100,'CHHAT')==PAT['CHHAT',True],'BULL_BREAK')
    need(warning_outcome(rs,3,100,'CHHAT')['break_outcome']=='HELD_9M','ALERT_HOLD')
    need(structural(row(0,130,3000000),row(1,90,3000000,130),100,'FARSH')==PAT['FARSH',True],'BEAR_BREAK')
    need(structural(row(0,135,3000000),row(1,128,3000000,125,105,132),100,'FARSH')==PAT['FARSH',False],'BOUNCE')
    need(structural(row(0,65,3000000),row(1,72,3000000,75,65,95),100,'CHHAT')==PAT['CHHAT',False],'REJECTION')
    bad=dict(rs[4],expiry='y');need(structural(rs[3],bad,100,'CHHAT') is None,'EXPIRY_GUARD')
    need(warning_outcome(rs[:4]+[bad],3,100,'CHHAT')['status']=='INCOMPLETE_IDENTITY','ALERT_GAP_GUARD')
    need(flow(rs[:4],100,'CHHAT')==f,'FLOW_PREFIX')
    print('PAT01_04_REFINEMENT_SELF_TEST_PASS',flush=True)

def main():
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--self-test',action='store_true')
    for name in ('repo','wall-report','transition-report','matrix-report','report'):ap.add_argument('--'+name,type=Path)
    a=ap.parse_args()
    need(hashlib.sha256(Path(m.__file__).read_bytes()).hexdigest()==MATRIX_PIN,'MATRIX_PIN')
    need(hashlib.sha256(Path(w.__file__).read_bytes()).hexdigest()==m.WALL_PIN and hashlib.sha256(Path(transitions.__file__).read_bytes()).hexdigest()==w.TRANSITION_PIN,'WALL_TRANSITION_PINS');pcr.verify();self_test()
    if a.self_test:return
    need(all((a.repo,a.wall_report,a.transition_report,a.matrix_report,a.report)),'ARGS')
    repo=a.repo.resolve();out=a.report.resolve();safe_out(repo,out)
    summaries=[load(d/'summary.json') for d in (a.wall_report,a.transition_report,a.matrix_report)]
    for x,model in zip(summaries,(w.MODEL,transitions.MODEL,m.MODEL)):
        need(x['model']==model and x['observation_only'] is True and x['engine_changed'] is False and x['broker_execution_enabled'] is False,'PROVENANCE')
    labels=summaries[0]['qualified'];days=[x for x in labels if x<='2026-12-30']
    need(all(x['qualified']==labels for x in summaries) and len(labels)==54 and len(days)==50 and days==sorted(set(days)) and days[-2:]==['2026-12-29','2026-12-30'] and set(labels)==set(days)|{'2026-12-31',*[f'2027-01-01_LATENCY_{n}' for n in (0,30,45)]},'COHORT')
    common,svc,*_=dependencies(repo)
    need(hasattr(svc,'row_e_wall_distance') and hasattr(svc,'ROW_E_MAX_WALL_DISTANCE'),'DEPLOYED_GATE_IDENTITY')
    out.mkdir(parents=True,exist_ok=False);results={}
    with closing(common.connect(repo/'data/lab.db')) as db:
        need(db.execute('PRAGMA query_only').fetchone()[0]==1,'READ_ONLY');db.execute('BEGIN')
        for label in labels:
            tr=load(a.transition_report/(label+'.json'));wa=load(a.wall_report/(label+'.json'));ma=load(a.matrix_report/(label+'.json'))
            ss=wa['selection'];mm=ma['rows'];need(tr['label']==wa['label']==ma['label']==label and tr['mode']==wa['mode']==ma['mode'] and len(tr['rows'])==len(ss)==len(mm),'REPORT_IDENTITY')
            rows=[]
            for r,s,mr in zip(tr['rows'],ss,mm):
                need(all(r[k]==s[k]==mr[k] for k in ('time','available_at','expiry','spot')) and r['observation_id']==s['observation_id'] and r['body']==s['body'] and r['body']['close']==mr['close'],'ROW_IDENTITY')
                rec=db.execute('SELECT snapshot FROM observations WHERE session_date=? AND id=?',(label[:10],r['observation_id'])).fetchone();need(rec is not None,'SNAPSHOT_MISSING')
                snap=json.loads(rec[0]);spot,strikes=svc.unpack(snap);need(spot==r['spot'] and snap['expiry']==r['expiry'],'SNAPSHOT_IDENTITY')
                q=dict(time=r['time'],available_at=r['available_at'],expiry=r['expiry'],observation_id=r['observation_id'],quote_spot=spot,body=r['body'],legs=audit.legs(snap,strikes))
                need(pcr.ratio(q,tuple(core.near(q)))==r['features']['LADDER']['ratio'],'LADDER_IDENTITY');rows.append(q)
            res=replay(rows,ss,mm,svc);res.update(label=label,mode=ma['mode'])
            write_atomic(out/(label+'.json'),res)
            print('PAT_REFINEMENT_SESSION',label,len(rows),len(res['events']),len(res['alerts']),flush=True)
            results[label]=res
    splits=dict(HISTORICAL_48=days[:-2],EARLY_24=days[:24],LATE_24=days[24:-2],REFERENCE_29_30=days[-2:]);splits.update({k:[k] for k in labels if k not in days})
    summary={k:cohort_stats([results[x] for x in ds]) for k,ds in splits.items()}
    write_atomic(out/'summary.json',dict(model=MODEL,qualified=labels,cohorts=summary,observation_only=True,engine_changed=False,broker_execution_enabled=False,auto_promotion=False,
        notes=['Price recognition independent of advisory: crossing uses the previous wall with close and quote on new side; bounce/rejection uses fresh approach from outside 20pt band, wick inside on original side, directional candle and close/quote hold. Five wall methods unchanged. Prior observation known before current decision; intrabar approach order/fill not inferred. Break recognition reconciled exactly with matrix v2.',
               'Weakness alert at selected wall: on original side within 50 pts, at least 2 of past 3 same-contract OI changes negative and net loss >=2 lakh; approach sensitivity requires 5pt closer over 9m; relative sensitivity 5% decline. Near-50 control; alerts on rising condition edges, no future eligibility. Thresholds exploratory, not tuned.',
               'Fixed strike follow-up within next 3 samples, requires expiry and same contract identity; break requires future quote and close across. Held 9m price-only after crossing. Prior alert recall requires same wall/role, first alert-resolved break matching event, and previous available timestamp within 3 bars. Matched opportunity rows overlap, descriptive only.',
               'No trades or P&L; raw advisory compare frozen matrix. Entry blocker categories can overlap; price recognition not proof of trading signal. Post-event OI fields are outcome-only. Independent forward cohort required; Jan1 scenarios not independent.']))
    for co,groups in summary.items():
        for mode,x in groups.items():
            printed=x if co in ('HISTORICAL_48','2026-12-31','2027-01-01_LATENCY_30') else dict(x,patterns={k:{kk:vv for kk,vv in v.items() if kk not in ('sequence','phases')} for k,v in x['patterns'].items()})
            print('PAT_REFINEMENT_COMPARISON',co,mode,json.dumps(printed,separators=(',',':')),flush=True)
    for label,lo,hi in [('2026-12-31','12:24','13:15'),('2027-01-01_LATENCY_30','09:30','10:15')]:
        for r in results[label]['timeline']:
            if lo<=r['time'][11:16]<=hi:
                print('PAT_REFINEMENT_FOCUS',label,json.dumps(dict(time=r['time'],spot=r['spot'],close=r['close'],phase=r['phase'],cricket=r['cricket'],modes={k:v for k,v in r['modes'].items() if k in ('LEGACY','HYBRID6','HYBRID9')}),separators=(',',':')),flush=True)
    print('PAT01_04_REFINEMENT_RESEARCH_COMPLETE',out,flush=True)
if __name__=='__main__':main()
