#!/usr/bin/env python3
"""Fresh intraday research replay; never changes strategy services, controls or orders."""
import csv,hashlib,html,importlib,importlib.util,json,os,sys,types
from datetime import datetime,timedelta
from pathlib import Path

def load_engine(repo):
    package=repo/'hilega-rsi-zones-moderate-v3'
    if not package.is_dir():raise ValueError('EXTRACT_HILEGA_RSI_ZONES_MODERATE_V3_FIRST')
    manifest=json.loads((package/'manifest.json').read_text())
    installed=repo/'backend/market_lab/hilega_rsi_two_route_v1'
    prefix='backend/market_lab/hilega_rsi_two_route_v1/'
    for name in ('__init__.py','engine.py','policy.py'):
        path=package/'files'/prefix/name
        if hashlib.sha256(path.read_bytes()).hexdigest()!=manifest['package_files']['files/'+prefix+name]:raise ValueError('RESEARCH_PACKAGE_CHANGED:'+name)
    expected=manifest['guard_files'][prefix+'reference.py']
    if hashlib.sha256((installed/'reference.py').read_bytes()).hexdigest()!=expected:raise ValueError('REFERENCE_ENGINE_CHANGED')
    name='market_lab.hilega_rsi_today_isolated';module=types.ModuleType(name)
    module.__path__=[str(package/'files'/prefix),str(installed)];module.__package__=name
    sys.modules[name]=module
    exec(compile((package/'files'/prefix/'__init__.py').read_text(),'<research-identity>','exec'),module.__dict__)
    return importlib.import_module(name+'.engine').Engine

def print_result(result):
    print('\nSide | Route | Setup | Entry | Exit | Entry NIFTY | Exit NIFTY | Net | Peak + | Giveback | Exit reason')
    for t in result['trades']:
        print(f"{t['side']} | {t['route_name']} | {t['entry_candle_start'][11:16]} | {t['entry_time'][11:16]} | {t['exit_time'][11:16]} | {t['entry_price']:.2f} | {t['exit_price']:.2f} | {t['points']:+.2f} | {t['peak_positive_points']:.2f} | {t['giveback_points']:.2f} | {'; '.join(t['exit_reasons'])}")
    if not result['trades']:print('No closed trades yet.')
    print('\nCLOSED TRADE SUMMARY:',json.dumps(result['summary'],indent=2))
    t=result['active_trade'];print('\nOPEN TRADE:',json.dumps({k:t.get(k) for k in ('side','route_name','entry_time','entry_price')} if t else None,indent=2))
    print('OPEN POINTS / PEAK / GIVEBACK:',json.dumps(result['open_metrics'],indent=2))

def write_report(out,payload):
    result=payload['result'];rows=[]
    for a in result['audit']:
        for side,e in a['entry_evaluation'].items():
            events=[v for v in a['events'] if v['side']==side]
            status='ENTRY ACCEPTED' if any(v['event']=='ENTRY' for v in events) else 'EXIT ACCEPTED' if any(v['event']=='EXIT' for v in events) else 'ACTIVE / NO NEW ENTRY' if side in (a['owner_before'],a['owner_after']) else 'BLOCKED / WAIT'
            rows.append(dict(decision=a['decision_time'],side=side,status=status,route=e['selected_route'],rsi_votes=e['rsi_pass_count'],blockers='; '.join(e['blockers']),frame=a['frame'],entry_checks=e['checks'],route_checks=e['route_checks'],strength=e.get('moderate_entry_strength'),zone=e.get('confirmation_audit'),mtf_alignment=e.get('mtf_alignment'),exit_checks=a['exit_evaluation'],events=events))
    out.mkdir(parents=True)
    (out/'audit.json').write_text(json.dumps(payload,indent=2,allow_nan=False,default=str))
    with (out/'signals.csv').open('w',newline='',encoding='utf-8-sig') as f:
        w=csv.DictWriter(f,fieldnames=list(rows[0]));w.writeheader();w.writerows({k:json.dumps(v) if isinstance(v,(dict,list)) else v for k,v in r.items()} for r in rows)
    esc=lambda x:html.escape(str(x))
    def table(headers,data):return '<div class="scroll"><table><thead><tr>'+''.join('<th>'+esc(k)+'</th>' for k in headers)+'</tr></thead><tbody>'+''.join('<tr>'+''.join('<td>'+esc(v)+'</td>' for v in row)+'</tr>' for row in data)+'</tbody></table></div>'
    trades=[[t['side'],t['route_name'],t['entry_candle_start'][11:16],t['entry_time'][11:16],t['exit_time'][11:16],f"{t['entry_price']:.2f}",f"{t['exit_price']:.2f}",f"{t['points']:+.2f}",'WIN' if t['points']>0 else 'LOSS' if t['points']<0 else 'BREAKEVEN',f"{t['peak_positive_points']:.2f}",f"{t['giveback_points']:.2f}",'; '.join(t['exit_reasons'])] for t in result['trades']]
    body='<h1>'+esc(payload.get('configuration','RSI exit + EMA zones'))+'</h1><p>'+esc(payload['as_of'])+' IST snapshot. Research replay; not executed trade history. Fees/slippage excluded. Open positions are not forced closed.</p><h2>Accepted trades · entry / exit / points</h2>'+table(['Side','Route','Setup','Entry','Exit','Entry NIFTY','Exit NIFTY','Net','Result','Peak +','Giveback','Exit reason'],trades)+'<h2>Open trade and closed summary</h2><pre>'+esc(json.dumps({k:result[k] for k in ('active_trade','open_metrics','summary')},indent=2))+'</pre><h2>Every completed 3-minute decision · both directions</h2><p>Use browser Find to search a time or blocker. Open Details for exact values, both route gates, strength, zones and exit conditions. A failed alternative route does not necessarily prevent entry through the other route.</p>'
    for r in rows:
        body+='<details><summary>'+esc(r['decision'][11:16]+' · '+r['side']+' · '+r['status']+' · '+(r['route'] or 'No route')+' · '+r['blockers'])+'</summary><pre>'+esc(json.dumps(r,indent=2))+'</pre></details>'
    css='body{font:15px system-ui;background:#10212b;color:#e1eef4;padding:24px}h1,h2{color:#8ee5cf}.scroll{overflow:auto}table{border-collapse:collapse;white-space:nowrap}td,th{border:1px solid #385766;padding:10px;text-align:left}summary{cursor:pointer;padding:12px;border-bottom:1px solid #385766}pre{white-space:pre-wrap;overflow-wrap:anywhere;padding:16px;background:#192f3b}p{line-height:1.5}'
    (out/'audit.html').write_text('<!doctype html><html><meta charset="utf-8"><title>Today Hilega signal audit</title><style>'+css+'</style><body>'+body+'</body></html>')

VARIANTS={'BASE_3M':(),'ALIGN_5M':(5,),'ALIGN_15M':(15,),'ALIGN_5M_15M':(5,15),'ROLLING_5M':(5,),'ROLLING_15M':(15,),'ROLLING_5M_15M':(5,15)}

def aggregate_tf(rows,interval,phase=0):
    if interval not in (3,5,15) or not 0<=phase<interval:raise ValueError("INVALID_TIMEFRAME_PHASE")
    # Independent session-anchored buckets; incomplete leading/trailing buckets are excluded.
    groups={}
    for r in rows:
        at=datetime.fromisoformat(r['timestamp'])
        start=at.replace(hour=9,minute=15,second=0,microsecond=0)
        offset=int((at-start).total_seconds()//60)
        if at.second or at.microsecond or not 0<=offset<375:raise ValueError('INVALID_REGULAR_MINUTE_GRID')
        bucket=start+timedelta(minutes=phase+interval*((offset-phase)//interval));groups.setdefault(bucket,[]).append(r)
    result=[]
    for start,items in sorted(groups.items()):
        items=sorted(items,key=lambda r:r['timestamp'])
        if len(items)!=interval:continue
        stamps=[datetime.fromisoformat(r['timestamp']) for r in items]
        if stamps!=[start+timedelta(minutes=i) for i in range(interval)]:raise ValueError('DUPLICATE_OR_GAPPED_TF_BUCKET')
        result.append(dict(start=start.isoformat(),available_at=(start+timedelta(minutes=interval)).isoformat(),open=items[0]['open'],high=max(r['high'] for r in items),low=min(r['low'] for r in items),close=items[-1]['close']))
    return result

def higher_frames(Indicator,warm_sessions,complete):
    frames={}
    for interval in (5,15):
        tracker=Indicator();seed_count=0
        for day,rows in warm_sessions:
            for b in aggregate_tf(rows,interval):tracker.update(b);seed_count+=1
        current=[]
        for b in aggregate_tf(complete,interval):current.append(dict(b,**tracker.update(b),warmup_bar_count=seed_count))
        frames[interval]=current
    return frames

def rolling_higher_frames(Indicator,warm_sessions,complete):
    # One independent NON-overlapping indicator sequence per minute offset.
    # Merging outputs selects a trailing window ending exactly at each decision.
    # Never feed overlapping windows to the same RSI/EMA/WMA tracker.
    frames={}
    for interval in (5,15):
        current=[]
        for phase in range(interval):
            tracker=Indicator();seed_count=0
            for day,rows in warm_sessions:
                for b in aggregate_tf(rows,interval,phase):tracker.update(b);seed_count+=1
            for b in aggregate_tf(complete,interval,phase):
                current.append(dict(b,**tracker.update(b),warmup_bar_count=seed_count,
                                    phase_minutes=phase,indicator_basis='INDEPENDENT_NONOVERLAPPING_OFFSET_STREAM'))
        current.sort(key=lambda f:f['available_at'])
        if len({b['available_at'] for b in current})!=len(current):raise ValueError('DUPLICATE_ROLLING_BOUNDARY')
        frames[interval]=current
    return frames

class MA20Indicators:
    """20-close SMA, including the just-completed candle; no other HTF gates."""
    def __init__(self):
        from collections import deque
        self.closes=deque(maxlen=20)
    def update(self,bar):
        from math import isfinite
        value=bar['close']
        if isinstance(value,bool) or not isinstance(value,(int,float)) or not isfinite(value) or value<=0:raise ValueError('INVALID_MA20_CLOSE')
        self.closes.append(float(value))
        return dict(sma20_close=sum(self.closes)/20 if len(self.closes)==20 else None)

class AlignmentGate:
    def __init__(self,evaluator,frames,required):self.evaluator=evaluator;self.frames=frames;self.required=required
    def evaluate(self,frame,side):
        from bisect import bisect_right
        from copy import deepcopy
        from math import isfinite
        ev=self.evaluator(frame,side);boundary=(datetime.fromisoformat(frame['start'])+timedelta(minutes=3)).isoformat();alignment={};failed=[]
        for interval in (5,15):
            choices=self.frames[interval];times=[f['available_at'] for f in choices];index=bisect_right(times,boundary)-1
            higher=choices[index] if index>=0 else None
            if higher is not None and datetime.fromisoformat(higher['start']).date()!=datetime.fromisoformat(frame['start']).date():higher=None
            if higher is None:
                alignment[str(interval)]=dict(required=interval in self.required,passed=False,status='WAIT_CURRENT_SESSION_COMPLETED_BAR',candle=None,checks={})
                if interval in self.required:failed.append('WAIT_CURRENT_SESSION_'+str(interval)+'M_CLOSE')
                continue
            if datetime.fromisoformat(higher['available_at'])>datetime.fromisoformat(boundary):raise ValueError('FUTURE_HIGHER_TIMEFRAME_USED')
            bull=side=='CE'
            value=higher.get('sma20_close')
            ready=isinstance(value,(int,float)) and not isinstance(value,bool) and isfinite(value)
            checks=dict(sma20_ready=ready,close_vs_sma20=bool(ready and (higher['close']>value if bull else higher['close']<value)))
            passed=all(checks.values());alignment[str(interval)]=dict(required=interval in self.required,passed=passed,status='ALIGNED' if passed else 'NOT_ALIGNED',candle=deepcopy(higher),checks=checks,required_rule='close > SMA20(close)' if bull else 'close < SMA20(close)',close_minus_sma20=higher['close']-value if ready else None)
            if interval in self.required and not passed:failed.append(str(interval)+'M_NOT_ALIGNED')
        ev['mtf_alignment']=dict(decision_time=boundary,required_timeframes=list(self.required),frames=alignment,passed=not failed)
        ev['route_before_mtf']=ev['selected_route']
        for name,gates in ev['route_checks'].items():
            for interval in self.required:gates['alignment_'+str(interval)+'m']=alignment[str(interval)]['passed']
            if failed:ev['eligible_routes'][name]=False;ev['route_blockers'][name]+=failed
        if failed:ev['selected_route']=None;ev['blockers']+=failed
        return ev

def make_mtf_engine(Base,day,warm,frames,required):
    original=sys.modules[Base.__module__];gate=AlignmentGate(original.evaluate_entry,frames,required)
    ns=dict(__name__=Base.__module__+'_mtf',__package__=original.__package__)
    exec(compile(Path(original.__file__).read_text(),'<mtf-research-engine>','exec'),ns)
    ns['evaluate_entry']=gate.evaluate;ns['VERSION']=original.VERSION+'-research-sma20-align-'+('-'.join(map(str,required)) or 'none')
    return ns['Engine'](str(day),warm)

def acquire_warmup(repo,day,source):
    from market_lab.hilega_rsi_two_route_v1.calendar import required_sessions,validate_rows,read_session,UNDERLYING
    from market_lab.hilega_rsi_two_route_v1.data import candidates,digest
    sessions=[];evidence=[]
    for d in required_sessions(day):
        if d>=day:raise ValueError('NONPRIOR_SEED_SESSION')
        rows=None;origin=None
        paths=list(candidates(repo,d))+sorted((repo/'data/research').glob('*/inputs/'+str(d)+'.json'),reverse=True)
        for p in paths:
            if not p.is_file():continue
            try:rows=read_session(p,d);origin=str(p);break
            except (ValueError,KeyError,TypeError,OSError):continue
        if rows is None:
            print('Fetching missing prior session into memory:',d,flush=True)
            items=source.historical_candles(UNDERLYING,d)
            rows=validate_rows([dict(timestamp=c.timestamp.astimezone(IST).isoformat(),open=float(c.open),high=float(c.high),low=float(c.low),close=float(c.close),volume=getattr(c,'volume',None)) for c in items],d);origin='FRESH_BROKER_HISTORY_IN_MEMORY'
        sessions.append((str(d),rows));evidence.append(dict(day=str(d),source=origin,sha256=digest(rows),minutes=len(rows),bars_5m=len(aggregate_tf(rows,5)),bars_15m=len(aggregate_tf(rows,15))))
    return sessions,evidence

def master_html(out,results,comparisons,asof):
    payload=json.dumps(dict(results=results,comparisons=comparisons,asof=asof),allow_nan=False).replace('<','\\u003c')
    page='''<!doctype html><meta charset="utf-8"><title>Hilega 3m / 5m / 15m alignment</title><style>body{font:15px system-ui;background:#11242e;color:#e2eff4;padding:24px}h1,h2{color:#8de3d0}select,button{padding:9px;margin:5px;background:#203b49;color:white;border:1px solid #527582}.scroll{overflow:auto}table{border-collapse:collapse;white-space:nowrap;width:100%}td,th{border:1px solid #365461;padding:10px;text-align:left}pre{white-space:pre-wrap;overflow-wrap:anywhere}details{padding:8px;background:#1d3542}summary{cursor:pointer}</style><h1>SMA20-only fixed versus rolling 5m / 15m alignment</h1><p id="asof"></p><p>Research NIFTY points, not executed trades. Same candles and 20 prior sessions. Current-session completed higher-timeframe candles only. No live changes. ALIGN variants use fixed session buckets; ROLLING variants end exactly at the 3m decision. Rolling indicators use separate non-overlapping offset streams, each seeded on the same 20 prior sessions; their values can differ from standard chart indicators. No cross-session windows. Entry body >=50%; exits remain 3m. Higher filters ONLY require completed close above SMA20(close) for CE or below SMA20(close) for PE. Equality waits. No higher-timeframe RSI, WMA, EMA, colour, slope or strength gates.</p><div class="scroll"><table><thead><tr><th>Variant</th><th>Closed</th><th>Wins</th><th>Losses</th><th>Gross profit</th><th>Gross loss</th><th>Net</th><th>Peak sum</th><th>Giveback</th><th>Open side</th><th>Open points</th></tr></thead><tbody id="summary"></tbody></table></div><h2>Entries, exits and wins/losses</h2><label>Variant <select id="variant"></select></label><label>Direction <select id="side"><option value="">Both</option><option>CE</option><option>PE</option></select></label><div class="scroll"><table><thead><tr><th>Side</th><th>Route</th><th>Setup</th><th>Entry</th><th>Exit</th><th>Entry NIFTY</th><th>Exit NIFTY</th><th>Net</th><th>Result</th><th>Peak</th><th>Giveback</th><th>Exit reason</th><th>Evidence</th></tr></thead><tbody id="trades"></tbody></table></div><h2>Baseline entries: accepted / blocked / delayed</h2><p>Baseline P&amp;L below is reference context only. Delayed same-side entries are listed as context, not guaranteed replacements or savings.</p><div class="scroll"><table><thead><tr><th>Side</th><th>Baseline entry</th><th>Baseline net</th><th>Selected variant</th><th>Status</th><th>Blockers</th><th>Later same-side entry</th></tr></thead><tbody id="comparison"></tbody></table></div><h2>Every 3-minute direction check</h2><p>Each Details section contains recorded 3m entry gates, actual 5m/15m values, candle availability times, exit checks and accepted events.</p><div class="scroll"><table><thead><tr><th>Decision</th><th>Side</th><th>Status</th><th>Route</th><th>5m candle end / state</th><th>15m candle end / state</th><th>Blockers</th><th>Details</th></tr></thead><tbody id="audit"></tbody></table></div><p><button id="prev">Previous</button><span id="page"></span><button id="next">Next</button></p><script type="application/json" id="data">PAYLOAD</script><script>
const D=JSON.parse(document.getElementById('data').textContent),$=id=>document.getElementById(id),E=x=>String(x??'—').replaceAll('&','&amp;').replaceAll('<','&lt;').replaceAll('>','&gt;').replaceAll('"','&quot;'),F=x=>x==null?'—':Number(x).toFixed(2),T=x=>x?x.slice(11,16):'—',td=x=>'<td>'+x+'</td>',detail=x=>'<details><summary>Details</summary><pre>'+E(JSON.stringify(x,null,2))+'</pre></details>';let p=0;
$('asof').textContent=D.asof;
for(const [v,r] of Object.entries(D.results)){const o=document.createElement('option');o.value=v;o.textContent=v;$('variant').append(o);const s=r.summary,g=r.trades.reduce((n,t)=>n+Math.max(0,t.points),0),l=r.trades.reduce((n,t)=>n+Math.max(0,-t.points),0);$('summary').innerHTML+='<tr>'+[v,s.trades,s.winners,s.losers,F(g),F(l),F(s.net_points),F(s.peak_positive_points),F(s.giveback_points),r.owner||'NONE',F(r.open_metrics?.unrealized_points)].map(x=>td(E(x))).join('')+'</tr>'}
function render(reset=true){if(reset)p=0;const v=$('variant').value,r=D.results[v],side=$('side').value;
$('trades').innerHTML=r.trades.filter(t=>!side||t.side===side).map(t=>'<tr>'+[t.side,t.route_name,T(t.entry_candle_start),T(t.entry_time),T(t.exit_time),F(t.entry_price),F(t.exit_price),F(t.points),t.points>0?'WIN':t.points<0?'LOSS':'BREAKEVEN',F(t.peak_positive_points),F(t.giveback_points),t.exit_reasons.join('; ')].map(x=>td(E(x))).join('')+td(detail(t))+'</tr>').join('');
$('comparison').innerHTML=D.comparisons.filter(c=>c.variant===v&&(!side||c.side===side)).map(c=>'<tr>'+[c.side,T(c.entry_time),F(c.baseline_net),v,c.status,c.blockers.join('; '),c.later_same_side_entry?T(c.later_same_side_entry)+' / net '+F(c.later_same_side_net):'None'].map(x=>td(E(x))).join('')+'</tr>').join('');
const rows=r.audit.flatMap(a=>['CE','PE'].filter(s=>!side||s===side).map(s=>({a,s,e:a.entry_evaluation[s]})));p=Math.max(0,Math.min(p,Math.ceil(rows.length/60)-1));$('audit').innerHTML=rows.slice(p*60,(p+1)*60).map(({a,s,e})=>{const h=e.mtf_alignment?.frames||{},show=n=>(h[n]?.candle?T(h[n].candle.available_at):'—')+' / '+(h[n]?.status||'NOT USED');return '<tr>'+[T(a.decision_time),s,e.status,e.selected_route||'None',show('5'),show('15'),e.blockers.join('; ')].map(x=>td(E(x))).join('')+td(detail({frame:a.frame,entry:e,owner_before:a.owner_before,owner_after:a.owner_after,exit:a.exit_evaluation,events:a.events}))+'</tr>'}).join('');$('page').textContent=rows.length+' direction checks · page '+(p+1)+' / '+Math.max(1,Math.ceil(rows.length/60))}
$('variant').onchange=()=>render();$('side').onchange=()=>render();$('prev').onclick=()=>{p--;render(false)};$('next').onclick=()=>{p++;render(false)};render();</script>'''
    (out/'index.html').write_text(page.replace('PAYLOAD',payload))

def run_day(day,out,source,Base):
    global IST
    repo=Path.cwd();sys.path.insert(0,str(repo/'backend'))
    from dotenv import load_dotenv
    load_dotenv(repo/'.env')
    from market_lab.domain import IST
    from market_lab.hilega_rsi_two_route_v1.data import bars,digest
    from market_lab.hilega_rsi_two_route_v1.calendar import session_day
    from market_lab.hilega_rsi_two_route_v1.live import normalize_prefix
    from market_lab.hilega_rsi_two_route_v1.calendar import fetch_session
    now=datetime.now(IST)
    if day>=now.date():raise ValueError('COMPLETED_PAST_SESSION_REQUIRED')
    if not session_day(day):raise ValueError('NOT_A_REVIEWED_TRADING_SESSION')
    Reference=MA20Indicators
    print('DATE:',day,'| BODY50 3m strategy | SMA20-only fixed versus rolling 5m / 15m alignment',flush=True)
    print('Fetching fresh historical NIFTY candles...',flush=True)
    complete=fetch_session(source,day);forming=[]
    eligible=aggregate_tf(complete,3);references=complete+forming;available={r['timestamp'] for r in references}
    eligible=[b for b in eligible if b['available_at'][11:16]=='15:30' or b['available_at'] in available]
    if not eligible:raise ValueError('NO_COMPLETED_3M_WITH_FILL_REFERENCE')
    print('Completed minutes:',len(complete),'| 3m decisions:',len(eligible),flush=True)
    warm_sessions,evidence=acquire_warmup(repo,day,source)
    warm=[b for d,rows in warm_sessions for b in bars(rows,datetime.fromisoformat(d).date())]
    frames=higher_frames(Reference,warm_sessions,complete);rolling=rolling_higher_frames(Reference,warm_sessions,complete);results={}
    for variant,required in VARIANTS.items():
        engine=Base(str(day),warm) if not required else make_mtf_engine(Base,day,warm,rolling if variant.startswith('ROLLING_') else frames,required)
        for bar in eligible:engine.advance({k:bar[k] for k in ('start','open','high','low','close')},references)
        result=engine.result();results[variant]=result
        print('\n'+'='*70+'\nVARIANT: '+variant+' | LAST DECISION: '+result['audit'][-1]['decision_time']);print_result(result)
        write_report(out/variant,dict(configuration=variant,as_of=now.isoformat(),warmup=evidence,result=result))
    print('\nALL CONFIGURATIONS — SAME DATA SNAPSHOT')
    print('Variant | Closed | Wins | Losses | Net | Gross loss | Peak + | Giveback | Open points')
    for name,r in results.items():
        s=r['summary'];loss=sum(max(0,-t['points']) for t in r['trades'])
        op=r['open_metrics']['unrealized_points'] if r['open_metrics'] else None
        print(f"{name} | {s['trades']} | {s['winners']} | {s['losers']} | {s['net_points']:+.2f} | {loss:.2f} | {s['peak_positive_points']:.2f} | {s['giveback_points']:.2f} | {op if op is not None else 'NONE'}")
    comparisons=[];base=results['BASE_3M']
    print('\nBASELINE ENTRIES — HIGHER-TIMEFRAME BLOCKERS')
    print('Variant | Side | Baseline entry | Baseline net | Status | Blockers | Later same-side entry')
    originals=base['trades']+([base['active_trade']] if base['active_trade'] else [])
    for variant,result in results.items():
        if variant=='BASE_3M':continue
        for t in originals:
            a=next(a for a in result['audit'] if a['decision_time']==t['entry_time']);e=a['entry_evaluation'][t['side']]
            accepted=any(v['event']=='ENTRY' and v['side']==t['side'] for v in a['events'])
            later=next((x for x in result['trades']+([result['active_trade']] if result['active_trade'] else []) if x['side']==t['side'] and t['entry_time']<x['entry_time']<t.get('exit_time','9999')),None)
            c=dict(baseline_exit_time=t.get('exit_time'),baseline_entry_price=t['entry_price'],baseline_exit_price=t.get('exit_price'),baseline_peak=t.get('peak_positive_points'),baseline_giveback=t.get('giveback_points'),variant=variant,side=t['side'],entry_time=t['entry_time'],baseline_net=t.get('points'),status='ENTRY ACCEPTED' if accepted else 'ALREADY ACTIVE' if t['side'] in (a['owner_before'],a['owner_after']) else 'BLOCKED / WAIT',blockers=e['blockers'],later_same_side_entry=later['entry_time'] if later else None,later_same_side_net=later.get('points') if later else None)
            comparisons.append(c);print(variant,'|',t['side'],'|',t['entry_time'][11:16],'|',round(t['points'],2) if 'points' in t else 'OPEN','|',c['status'],'|','; '.join(c['blockers']) or 'NONE','|',c['later_same_side_entry'] or 'None')
    payload=dict(session_date=str(day),as_of=now.isoformat(),target_sha256=digest(complete),warmup=evidence,results=results,comparisons=comparisons,rules=dict(body_minimum=50,higher_filter='CE close > SMA20(close); PE close < SMA20(close); equality waits; no other HTF gates',current_session_higher_candles_required=True,exits='UNCHANGED_3M',rolling_basis='INDEPENDENT_NONOVERLAPPING_OFFSET_STREAMS',rolling_end='EXACT_3M_DECISION_BOUNDARY; excludes forming minute',no_cross_session_windows=True,live_changes=False))
    (out/'comparison.json').write_text(json.dumps(payload,indent=2,allow_nan=False));master_html(out,results,comparisons,now.isoformat())
    inputs=out/'inputs';inputs.mkdir()
    (inputs/(str(day)+'.json')).write_text(json.dumps(dict(session_date=str(day),underlying='NSE_INDEX|Nifty 50',candles=complete),allow_nan=False))
    for d,rows in warm_sessions:(inputs/(d+'.json')).write_text(json.dumps(dict(session_date=d,underlying='NSE_INDEX|Nifty 50',candles=rows),allow_nan=False))
    return payload

def week_html(out,days,coverage):
    compact={d:dict(results={v:dict(trades=r['trades'],summary=r['summary']) for v,r in p['results'].items()},comparisons=p['comparisons']) for d,p in days.items()}
    data=json.dumps(dict(days=compact,coverage=coverage),allow_nan=False).replace('<','\\u003c')
    page='''<!doctype html><meta charset="utf-8"><title>Last week — SMA20-only MTF</title><style>body{font:15px system-ui;background:#11242e;color:#e2eff4;padding:24px}h1,h2{color:#8de3d0}select,button{padding:9px;margin:5px;background:#203b49;color:white;border:1px solid #527582}.scroll{overflow:auto}table{border-collapse:collapse;white-space:nowrap;width:100%}td,th{border:1px solid #365461;padding:10px;text-align:left}a{color:#8de3d0}pre{white-space:pre-wrap}summary{cursor:pointer}.win{color:#7fe8bb}.loss{color:#ff9b9b}</style>
<h1>Last week: current 3m versus SMA20-only 5m / 15m alignment</h1><p>Research NIFTY points; fees/slippage excluded. BODY50 rules and 3m exits retained. Higher alignment ONLY checks completed close above SMA20(close) for CE or below SMA20(close) for PE; equality waits. No higher RSI/WMA/EMA/colour/slope/strength gates. Every target is a freshly fetched, validated complete session; each variant uses identical inputs and 20 prior verified sessions. Rolling indicators use independent non-overlapping offset streams, not one overlapping indicator history. Live configuration unchanged.</p>
<p id="coverage"></p><label>Date <select id="date"><option value="">All dates</option></select></label><label>Configuration <select id="variant"><option value="">All configurations</option></select></label><label>Direction <select id="side"><option value="">Both</option><option>CE</option><option>PE</option></select></label>
<h2>Selected-period comparison</h2><div class="scroll"><table><thead><tr><th>Configuration</th><th>Sessions</th><th>Trades</th><th>Wins</th><th>Losses</th><th>Win %</th><th>Gross profit</th><th>Gross loss</th><th>Net points</th><th>Peak sum</th><th>Giveback</th></tr></thead><tbody id="summary"></tbody></table></div>
<h2>Day-wise results</h2><div class="scroll"><table><thead><tr><th>Date</th><th>Configuration</th><th>Trades</th><th>Wins</th><th>Losses</th><th>Gross profit</th><th>Gross loss</th><th>Net</th><th>Peak sum</th><th>Giveback</th><th>Full audit</th></tr></thead><tbody id="daily"></tbody></table></div>
<h2>Accepted entries / exits and rejected baseline entries together</h2><p>ACCEPTED rows show actual modeled results for the selected configuration. BLOCKED BASELINE rows show the original 3m trade's reference outcome, not a trade taken by the filter. These reference points are excluded from all strategy totals; they are not guaranteed savings. All other 3-minute candidate decisions are in the linked full daily audits.</p><label>Records <select id="kind"><option value="">Accepted and blocked</option><option value="ACCEPTED">Accepted only</option><option value="BLOCKED BASELINE">Blocked baseline only</option></select></label><div class="scroll"><table><thead><tr><th>Date</th><th>Configuration</th><th>Record</th><th>Side</th><th>Route</th><th>Setup</th><th>Entry / candidate</th><th>Exit / reference exit</th><th>Entry NIFTY</th><th>Exit NIFTY</th><th>Net / reference points</th><th>Result</th><th>Peak</th><th>Giveback</th><th>Exit reason / blockers</th><th>Evidence</th></tr></thead><tbody id="records"></tbody></table></div><p id="count"></p>
<script id="data" type="application/json">PAYLOAD</script><script>
const D=JSON.parse(document.getElementById('data').textContent),$=x=>document.getElementById(x),E=x=>String(x??'—').replaceAll('&','&amp;').replaceAll('<','&lt;').replaceAll('>','&gt;').replaceAll('"','&quot;'),F=x=>x==null?'—':Number(x).toFixed(2),T=x=>x?x.slice(11,16):'—',td=x=>'<td>'+x+'</td>',tr=xs=>'<tr>'+xs.map(x=>td(E(x))).join('')+'</tr>';
const variants=Object.keys(Object.values(D.days)[0]?.results||{});for(const d of Object.keys(D.days))$('date').add(new Option(d,d));for(const v of variants)$('variant').add(new Option(v,v));$('coverage').textContent=D.coverage.map(c=>c.day+': '+c.status+(c.error?' ('+c.error+')':'')).join(' | ');
function metrics(ts){const n=ts.length,w=ts.filter(t=>t.points>0).length,l=ts.filter(t=>t.points<0).length,g=ts.reduce((a,t)=>a+Math.max(0,t.points),0),loss=ts.reduce((a,t)=>a+Math.max(0,-t.points),0),peak=ts.reduce((a,t)=>a+t.peak_positive_points,0),give=ts.reduce((a,t)=>a+t.giveback_points,0);return [n,w,l,F(g),F(loss),F(g-loss),F(peak),F(give)]}
function render(){const days=Object.keys(D.days).filter(d=>!$('date').value||d===$('date').value),vs=variants.filter(v=>!$('variant').value||v===$('variant').value),side=$('side').value,filter=ts=>ts.filter(t=>!side||t.side===side);$('summary').innerHTML=vs.map(v=>{const m=metrics(days.flatMap(d=>filter(D.days[d].results[v].trades)));return tr([v,days.length,...m.slice(0,3),m[0]?F(100*m[1]/m[0]):'—',...m.slice(3)])}).join('');
$('daily').innerHTML=days.flatMap(d=>vs.map(v=>'<tr>'+[d,v,...metrics(filter(D.days[d].results[v].trades))].map(x=>td(E(x))).join('')+td('<a href="'+d+'/index.html">Daily audit</a>')+'</tr>')).join('');
let rows=[];for(const d of days)for(const v of vs){for(const t of filter(D.days[d].results[v].trades))rows.push({d,v,kind:'ACCEPTED',side:t.side,route:t.route_name,setup:t.entry_candle_start,entry:t.entry_time,exit:t.exit_time,ep:t.entry_price,xp:t.exit_price,net:t.points,peak:t.peak_positive_points,give:t.giveback_points,why:t.exit_reasons.join('; '),detail:t});for(const c of D.days[d].comparisons.filter(c=>c.variant===v&&c.status==='BLOCKED / WAIT'&&(!side||c.side===side)))rows.push({d,v,kind:'BLOCKED BASELINE',side:c.side,entry:c.entry_time,exit:c.baseline_exit_time,ep:c.baseline_entry_price,xp:c.baseline_exit_price,net:c.baseline_net,peak:c.baseline_peak,give:c.baseline_giveback,why:c.blockers.join('; '),detail:c})}
rows=rows.filter(r=>!$('kind').value||r.kind===$('kind').value).sort((a,b)=>(a.d+a.entry+a.v+a.kind).localeCompare(b.d+b.entry+b.v+b.kind));$('records').innerHTML=rows.map(r=>'<tr>'+[r.d,r.v,r.kind,r.side,r.route,T(r.setup),T(r.entry),T(r.exit),F(r.ep),F(r.xp),F(r.net),r.net>0?'WIN':r.net<0?'LOSS':'BREAKEVEN',F(r.peak),F(r.give),r.why].map(x=>td(E(x))).join('')+td('<details><summary>Details</summary><pre>'+E(JSON.stringify(r.detail,null,2))+'</pre></details>')+'</tr>').join('');$('count').textContent=rows.length+' records shown. Blocked baseline outcomes are reference-only.'}
for(const id of ['date','variant','side','kind'])$(id).onchange=render;render();</script>'''
    (out/'index.html').write_text(page.replace('PAYLOAD',data))


def main():
    global IST
    import argparse,zipfile
    from datetime import date
    repo=Path.cwd();sys.path.insert(0,str(repo/'backend'))
    from dotenv import load_dotenv
    load_dotenv(repo/'.env')
    from market_lab.domain import IST
    from market_lab.hilega_rsi_two_route_v1.calendar import session_day
    from market_lab.upstox_live_shadow_sources_v1 import UpstoxLiveShadowSourcesV1
    parser=argparse.ArgumentParser(description='Fresh complete-session seven-variant research comparison; no live changes.')
    parser.add_argument('--start',type=date.fromisoformat);parser.add_argument('--end',type=date.fromisoformat)
    args=parser.parse_args();now=datetime.now(IST);this_monday=now.date()-timedelta(days=now.weekday())
    if bool(args.start)!=bool(args.end):parser.error('Provide --start and --end together')
    start=args.start or this_monday-timedelta(days=7);end=args.end or this_monday-timedelta(days=1)
    if end<start or end>=now.date() or (end-start).days>31:parser.error('Use a past date range of at most 32 days')
    Base=load_engine(repo)
    class MemoSource:
        def __init__(self):self.upstream=UpstoxLiveShadowSourcesV1(os.getenv('UPSTOX_ACCESS_TOKEN',''));self.memory={}
        def historical_candles(self,instrument,day):
            key=(instrument,str(day))
            if key not in self.memory:self.memory[key]=list(self.upstream.historical_candles(instrument,day))
            return self.memory[key]
    source=MemoSource();out=repo/'data/research'/('hilega-ma20-alignment-week-'+now.strftime('%Y%m%dT%H%M%S%f'));out.mkdir(parents=True)
    days={};coverage=[]
    for i in range((end-start).days+1):
        day=start+timedelta(days=i)
        if not session_day(day):coverage.append(dict(day=str(day),status='NON_SESSION'));continue
        try:
            payload=run_day(day,out/str(day),source,Base)
            if any(r['active_trade'] for r in payload['results'].values()):raise ValueError('FULL_SESSION_REPLAY_LEFT_OPEN_TRADE')
            days[str(day)]=payload;coverage.append(dict(day=str(day),status='PASS'))
        except Exception as exc:
            coverage.append(dict(day=str(day),status='FAILED',error=type(exc).__name__+': '+str(exc)));print('SESSION FAILED:',day,str(exc),flush=True)
    fields=['day','variant','trades','wins','losses','gross_profit','gross_loss','net','peak','giveback']
    daily=[]
    for d,p in days.items():
        for v,r in p['results'].items():
            s=r['summary'];daily.append(dict(day=d,variant=v,trades=s['trades'],wins=s['winners'],losses=s['losers'],gross_profit=sum(max(0,t['points']) for t in r['trades']),gross_loss=sum(max(0,-t['points']) for t in r['trades']),net=s['net_points'],peak=s['peak_positive_points'],giveback=s['giveback_points']))
    with (out/'daily-summary.csv').open('w',newline='') as f:
        w=csv.DictWriter(f,fieldnames=fields);w.writeheader();w.writerows(daily)
    trade_rows=[];blocked=[]
    for d,p in days.items():
        for v,r in p['results'].items():
            for t in r['trades']:trade_rows.append(dict(day=d,variant=v,side=t['side'],route=t['route_name'],setup=t['entry_candle_start'],entry=t['entry_time'],exit=t['exit_time'],entry_price=t['entry_price'],exit_price=t['exit_price'],net=t['points'],peak=t['peak_positive_points'],giveback=t['giveback_points'],reason='; '.join(t['exit_reasons'])))
        blocked.extend(dict(day=d,**c) for c in p['comparisons'] if c['status']=='BLOCKED / WAIT')
    for name,rows in [('trades.csv',trade_rows),('blocked-baseline-entries.csv',blocked)]:
        with (out/name).open('w',newline='') as f:
            if rows:
                w=csv.DictWriter(f,fieldnames=list(rows[0]));w.writeheader();w.writerows({k:'; '.join(v) if isinstance(v,list) else v for k,v in row.items()} for row in rows)
    totals={v:{k:sum(r[k] for r in daily if r['variant']==v) for k in fields[2:]} for v in VARIANTS}
    status='COMPLETE' if days and not any(c['status']=='FAILED' for c in coverage) else 'INCOMPLETE'
    (out/'comparison.json').write_text(json.dumps(dict(status=status,start=str(start),end=str(end),coverage=coverage,totals=totals,days=days,live_changes=False),allow_nan=False))
    week_html(out,days,coverage)
    print('\nDAY-WISE RESULTS\nDate | Variant | Trades | Wins | Losses | Net | Gross loss | Peak + | Giveback')
    for r in daily:print(f"{r['day']} | {r['variant']} | {r['trades']} | {r['wins']} | {r['losses']} | {r['net']:+.2f} | {r['gross_loss']:.2f} | {r['peak']:.2f} | {r['giveback']:.2f}")
    print('\nPERIOD TOTALS — '+status+'\nVariant | Trades | Wins | Losses | Gross profit | Gross loss | Net | Peak + | Giveback')
    for v,r in totals.items():print(f"{v} | {r['trades']} | {r['wins']} | {r['losses']} | {r['gross_profit']:.2f} | {r['gross_loss']:.2f} | {r['net']:+.2f} | {r['peak']:.2f} | {r['giveback']:.2f}")
    with zipfile.ZipFile(out.with_suffix('.zip'),'w',compression=zipfile.ZIP_DEFLATED) as z:
        for p in out.rglob('*'):
            if p.is_file():z.write(p,str(Path(out.name)/p.relative_to(out)))
    print('COVERAGE:',json.dumps(coverage));print('HTML:',out/'index.html');print('UPLOAD ZIP:',out.with_suffix('.zip'))
    print('Research only. No live strategy, services, controls or orders changed. NIFTY points; costs excluded.')
    if status!='COMPLETE':raise SystemExit('INCOMPLETE: inspect coverage; failed sessions are excluded from totals')
if __name__=='__main__':main()
