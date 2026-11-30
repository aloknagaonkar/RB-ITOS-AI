#!/usr/bin/env python3
"""Research-only standalone SMA20(close) 5m / 15m strategy. No 3m rules."""
import csv,json,os,sys,html,hashlib,zipfile
from datetime import datetime,timedelta,time
from pathlib import Path

def aggregate_tf(rows,interval,phase=0):
    if interval not in (5,15) or not 0<=phase<interval:raise ValueError("INVALID_TIMEFRAME_PHASE")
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

def normalize_prefix(raw, day, now):
    from market_lab.hilega_rsi_two_route_v1.calendar import SPECIAL,validate_rows
    # Reuse strict OHLC/time/volume validation by extending only the validation
    # envelope; padded rows are never fed into indicators, marks or journal.
    start=datetime.combine(day,time(14,20) if day==SPECIAL else time(9,15),IST)
    count=70 if day==SPECIAL else 375
    if not raw:return [],[]
    if len(raw)>count:raise ValueError('EXCESS_MINUTES')
    raw=sorted(raw,key=lambda r:r['timestamp'])
    for i,r in enumerate(raw):
        at=datetime.fromisoformat(r['timestamp'])
        if at.tzinfo is None or at.astimezone(IST)!=start+timedelta(minutes=i):
            raise ValueError('LIVE_MINUTE_COVERAGE_INVALID')
        if at>now:raise ValueError('FUTURE_MINUTE')
    tail=raw[-1]
    padded=raw+[dict(tail,timestamp=(start+timedelta(minutes=i)).isoformat()) for i in range(len(raw),count)]
    checked=validate_rows(padded,day)[:len(raw)]
    completed=[r for r in checked if datetime.fromisoformat(r['timestamp'])+timedelta(minutes=1)<=now]
    # The next minute open is a modeled reference; no forming high/low/close may
    # affect indicators or extrema. Incomplete rows are not durably committed.
    references=[dict(timestamp=r['timestamp'],open=r['open']) for r in checked[len(completed):]]
    return completed,references

def alignment_at(frames,boundary):
    from bisect import bisect_right
    evidence={};signals={}
    for interval in (5,15):
        choices=frames[interval];idx=bisect_right([b['available_at'] for b in choices],boundary)-1
        b=choices[idx] if idx>=0 else None
        if b and datetime.fromisoformat(b['start']).date()!=datetime.fromisoformat(boundary).date():b=None
        evidence[str(interval)]=b
    for side in ('CE','PE'):
        checks={};blockers=[]
        for interval in (5,15):
            b=evidence[str(interval)];ready=b is not None and b.get('sma20_close') is not None
            passed=bool(ready and (b['close']>b['sma20_close'] if side=='CE' else b['close']<b['sma20_close']))
            checks[str(interval)]=dict(passed=passed,ready=ready,required='close > SMA20(close)' if side=='CE' else 'close < SMA20(close)')
            if not passed:blockers.append(str(interval)+'M_'+('NOT_READY' if not ready else 'NOT_ABOVE_SMA20' if side=='CE' else 'NOT_BELOW_SMA20'))
        signals[side]=dict(passed=not blockers,checks=checks,blockers=blockers)
    qualified=[side for side,ev in signals.items() if ev['passed']]
    if len(qualified)>1:raise ValueError('CONTRADICTORY_SMA_ALIGNMENT')
    return dict(frames=evidence,directions=signals,desired_side=qualified[0] if qualified else None)


def excursion(trade,complete,end,mark):
    sign=1 if trade['side']=='CE' else -1
    held=[r for r in complete if trade['entry_time']<=r['timestamp']<end]
    net=sign*(mark-trade['entry_price'])
    peak=max([0.]+[sign*((r['high'] if sign==1 else r['low'])-trade['entry_price']) for r in held])
    return dict(points=net,peak_positive_points=peak,giveback_points=peak-net)


def replay(day,frames,complete,references):
    refs={r['timestamp']:r for r in references};active=None;trades=[];audit=[];pending=[]
    for five in frames[5]:
        at=five['available_at'];closing=at[11:16]=='15:30'
        if not closing and at not in refs:pending.append(at);continue
        fill=complete[-1]['close'] if closing else refs[at]['open']
        if closing and complete[-1]['timestamp'][11:16]!='15:29':raise ValueError('EXACT_1529_CLOSE_REQUIRED')
        evidence=alignment_at(frames,at);desired=evidence['desired_side'];before=active['side'] if active else None;events=[]
        if active and (closing or desired!=active['side']):
            reason='SESSION_END_1530' if closing else 'OPPOSITE_ALIGNMENT' if desired else 'ALIGNMENT_LOST'
            active.update(exit_time=at,exit_price=fill,exit_reason=reason,exit_evidence=evidence,**excursion(active,complete,at,fill))
            trades.append(active);events.append(dict(event='EXIT',side=active['side'],price=fill,reason=reason));active=None
        if not closing and active is None and desired:
            active=dict(side=desired,setup_time=five['start'],entry_time=at,entry_price=fill,entry_evidence=evidence)
            events.append(dict(event='ENTRY',side=desired,price=fill))
        audit.append(dict(decision_time=at,five_minute_candle=five,alignment=evidence,owner_before=before,owner_after=active['side'] if active else None,events=events,fill_basis='EXACT_1529_CLOSE' if closing else 'NEXT_MINUTE_OPEN'))
    metrics=None
    if active:
        mark=audit[-1]['five_minute_candle']['close'];end=audit[-1]['decision_time'];metrics=dict(as_of=end,mark=mark,mark_basis='LAST_PROCESSED_5M_CLOSE',**excursion(active,complete,end,mark))
    summary=dict(trades=len(trades),winners=sum(t['points']>0 for t in trades),losers=sum(t['points']<0 for t in trades),gross_profit=sum(max(0,t['points']) for t in trades),gross_loss=sum(max(0,-t['points']) for t in trades),net_points=sum(t['points'] for t in trades),peak_positive_points=sum(t['peak_positive_points'] for t in trades),giveback_points=sum(t['giveback_points'] for t in trades))
    return dict(trades=trades,active_trade=active,open_metrics=metrics,summary=summary,audit=audit,pending_reference_boundaries=pending)


def write_html(out,payload):
    data=json.dumps(payload,allow_nan=False).replace('<','\\u003c')
    page=r'''<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Standalone SMA20 5m + 15m</title><style>body{font:15px system-ui;background:#11242e;color:#e2eff4;padding:24px}h1,h2{color:#8de3d0}select,button{padding:9px;margin:5px;background:#203b49;color:white;border:1px solid #527582}.scroll{overflow:auto}table{border-collapse:collapse;white-space:nowrap;width:100%}td,th{border:1px solid #365461;padding:10px;text-align:left}pre{white-space:pre-wrap;overflow-wrap:anywhere}details{padding:8px;background:#1d3542}summary{cursor:pointer}</style><h1>Standalone SMA20 — 5m + 15m only</h1><p id="asof"></p><p>No 3m entry or exit rules, RSI, WMA, EMA, candle colour or strength gates. CE when BOTH closes &gt; their SMA20(close); PE when BOTH closes &lt; their SMA20(close). Equality or disagreement prevents entry and exits an active trade. Opposite alignment exits and reverses. Decisions every completed 5m; session exit 15:30. Modeled fills use next-minute open, session exit uses 15:29 close. Research NIFTY points; costs excluded. Open trades remain open intraday. Live rules unchanged.</p><p>FIXED uses standard session-anchored 5m and last completed 15m. ROLLING uses the same 5m candle and a trailing 15m ending exactly at that boundary. Its SMA uses an independent non-overlapping offset history with 20 prior sessions; indicators include the just-completed candle.</p><div class="scroll"><table><thead><tr><th>Variant</th><th>Closed</th><th>Wins</th><th>Losses</th><th>Gross profit</th><th>Gross loss</th><th>Net</th><th>Peak sum</th><th>Giveback</th><th>Open side</th><th>Open points</th></tr></thead><tbody id="summary"></tbody></table></div><label>Variant <select id="variant"></select></label><label>Side <select id="side"><option value="">Both</option><option>CE</option><option>PE</option></select></label><h2>Entry / exit / NIFTY points</h2><div class="scroll"><table><thead><tr><th>Side</th><th>Setup</th><th>Entry</th><th>Exit</th><th>Entry NIFTY</th><th>Exit NIFTY</th><th>Points</th><th>Win/loss</th><th>Peak</th><th>Giveback</th><th>Exit reason</th><th>Evidence</th></tr></thead><tbody id="trades"></tbody></table></div><h2>Open trade</h2><pre id="open"></pre><h2>Every 5m decision — CE and PE pass / block checks</h2><p>A WAIT check is a rejected directional condition, not an executed trade or a counterfactual profit/loss. A passing check while that direction is already active does not add another entry.</p><div class="scroll"><table><thead><tr><th>Decision</th><th>Side</th><th>Result</th><th>5m close</th><th>5m SMA20</th><th>15m candle end</th><th>15m close</th><th>15m SMA20</th><th>Blockers</th><th>Events</th><th>Full audit</th></tr></thead><tbody id="audit"></tbody></table></div><script type="application/json" id="data">PAYLOAD</script><script>
const D=JSON.parse(document.getElementById('data').textContent),$=x=>document.getElementById(x),E=x=>String(x??'—').replaceAll('&','&amp;').replaceAll('<','&lt;').replaceAll('>','&gt;').replaceAll('"','&quot;'),F=x=>x==null?'—':Number(x).toFixed(2),T=x=>x?x.slice(11,16):'—',td=x=>'<td>'+x+'</td>',detail=x=>'<details><summary>Details</summary><pre>'+E(JSON.stringify(x,null,2))+'</pre></details>';let p=0;
$('asof').textContent=D.as_of;for(const [v,r] of Object.entries(D.results)){const o=document.createElement('option');o.value=v;o.textContent=v;$('variant').append(o);const s=r.summary;$('summary').innerHTML+='<tr>'+[v,s.trades,s.winners,s.losers,F(s.gross_profit),F(s.gross_loss),F(s.net_points),F(s.peak_positive_points),F(s.giveback_points),r.active_trade?.side||'NONE',F(r.open_metrics?.points)].map(x=>td(E(x))).join('')+'</tr>'}
function render(){const r=D.results[$('variant').value],side=$('side').value;$('trades').innerHTML=r.trades.filter(t=>!side||t.side===side).map(t=>'<tr>'+[t.side,T(t.setup_time),T(t.entry_time),T(t.exit_time),F(t.entry_price),F(t.exit_price),F(t.points),t.points>0?'WIN':t.points<0?'LOSS':'BREAKEVEN',F(t.peak_positive_points),F(t.giveback_points),t.exit_reason].map(x=>td(E(x))).join('')+td(detail(t))+'</tr>').join('');$('open').textContent=JSON.stringify({trade:r.active_trade,metrics:r.open_metrics},null,2);$('audit').innerHTML=r.audit.flatMap(a=>['CE','PE'].filter(s=>!side||side===s).map(s=>{const ev=a.alignment.directions[s],five=a.alignment.frames['5'],fifteen=a.alignment.frames['15'],events=a.events.filter(e=>e.side===s),entry=events.some(e=>e.event==='ENTRY'),exit=events.some(e=>e.event==='EXIT'),status=entry?'ENTRY':exit?'EXIT':ev.passed?'ALIGNED / ACTIVE':'WAIT';return '<tr>'+[T(a.decision_time),s,status,F(five?.close),F(five?.sma20_close),T(fifteen?.available_at),F(fifteen?.close),F(fifteen?.sma20_close),ev.blockers.join('; '),events.map(e=>e.event+(e.reason?': '+e.reason:'')).join('; ')].map(x=>td(E(x))).join('')+td(detail(a))+'</tr>'})).join('')};$('variant').onchange=render;$('side').onchange=render;render();</script>'''
    (out/'index.html').write_text(page.replace('PAYLOAD',data))


def run_day(day,out,source):
    global IST
    repo=Path.cwd();sys.path.insert(0,str(repo/'backend'))
    from dotenv import load_dotenv
    load_dotenv(repo/'.env')
    from market_lab.domain import IST
    from market_lab.hilega_rsi_two_route_v1.calendar import session_day
    from market_lab.hilega_rsi_two_route_v1.calendar import fetch_session
    now=datetime.now(IST)
    if day>=now.date() or not session_day(day):raise ValueError('COMPLETED_PAST_TRADING_SESSION_REQUIRED')
    print('DATE:',day,'| STANDALONE SMA20(close): 5m + 15m ONLY; no 3m conditions',flush=True)
    complete=fetch_session(source,day);forming=[]
    print('Completed minutes:',len(complete),'| Loading 20 verified prior sessions...',flush=True)
    warm,evidence=acquire_warmup(repo,day,source);references=complete+forming
    frames={'FIXED_5M_15M':higher_frames(MA20Indicators,warm,complete),'ROLLING_15M_AT_5M':rolling_higher_frames(MA20Indicators,warm,complete)}
    # 5m decision grid remains fixed in both variants. Offset-zero rolling 5m
    # is identical; other 5m offsets must never create extra decision times.
    frames['ROLLING_15M_AT_5M'][5]=frames['FIXED_5M_15M'][5]
    results={name:replay(day,f,complete,references) for name,f in frames.items()}
    if not any(r['audit'] for r in results.values()):raise ValueError('NO_COMPLETED_5M_WITH_FILL_REFERENCE')
    if any(r['active_trade'] or r['pending_reference_boundaries'] for r in results.values()):raise ValueError('INCOMPLETE_FULL_DAY_REPLAY')
    out.mkdir(parents=True)
    for name,r in results.items():
        print('\nVARIANT:',name,'| LAST DECISION:',r['audit'][-1]['decision_time'])
        print('Side | Entry | Exit | Entry NIFTY | Exit NIFTY | Net | Peak + | Giveback | Reason')
        for t in r['trades']:print(f"{t['side']} | {t['entry_time'][11:16]} | {t['exit_time'][11:16]} | {t['entry_price']:.2f} | {t['exit_price']:.2f} | {t['points']:+.2f} | {t['peak_positive_points']:.2f} | {t['giveback_points']:.2f} | {t['exit_reason']}")
        print('CLOSED SUMMARY:',json.dumps(r['summary'],indent=2));print('OPEN TRADE:',json.dumps(r['active_trade'],indent=2));print('OPEN POINTS:',json.dumps(r['open_metrics'],indent=2))
    payload=dict(as_of=now.isoformat(),day=str(day),strategy='SMA20_CLOSE_5M_15M_STANDALONE_V1',warmup=evidence,target_sha256=hashlib.sha256(json.dumps(complete,sort_keys=True).encode()).hexdigest(),results=results,rules=dict(entry='both completed closes above own SMA20 for CE, below for PE; equality waits',exits='alignment lost OR opposite alignment OR 15:30',decision_timeframe='5m',three_minute_rules=False,live_changes=False))
    (out/'comparison.json').write_text(json.dumps(payload,indent=2,allow_nan=False));write_html(out,payload)
    signal_rows=[];trade_rows=[]
    for name,r in results.items():
        trade_rows.extend(dict(variant=name,**{k:t[k] for k in ('side','setup_time','entry_time','exit_time','entry_price','exit_price','points','peak_positive_points','giveback_points','exit_reason')}) for t in r['trades'])
        for a in r['audit']:
            for side,ev in a['alignment']['directions'].items():signal_rows.append(dict(variant=name,decision_time=a['decision_time'],side=side,passed=ev['passed'],blockers='; '.join(ev['blockers']),evidence=json.dumps(a['alignment']),events=json.dumps(a['events'])))
    for filename,rows in [('signals.csv',signal_rows),('trades.csv',trade_rows)]:
        with (out/filename).open('w',newline='') as f:
            fields=['variant','side','setup_time','entry_time','exit_time','entry_price','exit_price','points','peak_positive_points','giveback_points','exit_reason'] if filename=='trades.csv' else list(rows[0])
            w=csv.DictWriter(f,fieldnames=fields);w.writeheader();w.writerows(rows)
    inputs=out/'inputs';inputs.mkdir()
    for d,rows in warm+[(str(day),complete)]: (inputs/(d+'.json')).write_text(json.dumps(dict(session_date=d,underlying='NSE_INDEX|Nifty 50',candles=rows)))
    return payload

def weekly_html(out,days,coverage):
    data=json.dumps(dict(days=days,coverage=coverage),allow_nan=False).replace('<','\\u003c')
    page=r'''<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Standalone SMA20 — weekly audit</title><style>body{font:15px system-ui;background:#11242e;color:#e2eff4;padding:24px}h1,h2,a{color:#8de3d0}select,button{padding:9px;margin:5px;background:#203b49;color:white;border:1px solid #527582}.scroll{overflow:auto;max-height:650px}table{border-collapse:collapse;white-space:nowrap;width:100%}td,th{border:1px solid #365461;padding:10px;text-align:left}th{position:sticky;top:0;background:#23414f}pre{white-space:pre-wrap;overflow-wrap:anywhere}details{padding:8px;background:#1d3542}summary{cursor:pointer}</style><h1>Standalone SMA20 — 5m and 15m weekly results</h1><p>Only completed close versus SMA20(close) on 5m and 15m. No 3m, RSI, WMA, EMA, colour or strength requirements. Enter CE when both are above, PE when both are below. Exit on disagreement/equality, reverse when both align oppositely, and close at 15:30. Decisions every completed 5m. FIXED uses standard 15m; ROLLING uses trailing 15m ending at that 5m boundary, with independent non-overlapping offset warmup. Research NIFTY points, fees/slippage excluded; no live changes.</p><p id="coverage"></p><label>Date <select id="date"><option value="">All dates</option></select></label><label>Variant <select id="variant"><option value="">Both variants</option><option>FIXED_5M_15M</option><option>ROLLING_15M_AT_5M</option></select></label><label>Side <select id="side"><option value="">Both</option><option>CE</option><option>PE</option></select></label><h2>Period totals</h2><div class="scroll"><table><thead><tr><th>Variant</th><th>Sessions</th><th>Trades</th><th>Wins</th><th>Losses</th><th>Gross profit</th><th>Gross loss</th><th>Net</th><th>Peak sum</th><th>Giveback</th></tr></thead><tbody id="totals"></tbody></table></div><h2>Day-wise results</h2><div class="scroll"><table><thead><tr><th>Date</th><th>Variant</th><th>Trades</th><th>Wins</th><th>Losses</th><th>Gross profit</th><th>Gross loss</th><th>Net</th><th>Peak sum</th><th>Giveback</th><th>Daily audit</th></tr></thead><tbody id="daily"></tbody></table></div><h2>All accepted entries and exits</h2><div class="scroll"><table><thead><tr><th>Date</th><th>Variant</th><th>Side</th><th>Entry</th><th>Exit</th><th>Entry NIFTY</th><th>Exit NIFTY</th><th>Points</th><th>Win/loss</th><th>Peak</th><th>Giveback</th><th>Exit reason</th><th>Evidence</th></tr></thead><tbody id="trades"></tbody></table></div><h2>Every 5m CE/PE pass/block decision</h2><p>WAIT rows show directional conditions that failed; no hypothetical profit/loss is assigned. Passing conditions while already active do not add entries. Peak sum and giveback are per-trade sums, not portfolio drawdown.</p><label>Checks <select id="status"><option value="">All</option><option>ENTRY</option><option>EXIT</option><option>WAIT</option><option>ALIGNED / ACTIVE</option></select></label><div class="scroll"><table><thead><tr><th>Date</th><th>Variant</th><th>Decision</th><th>Side</th><th>Status</th><th>5m close</th><th>5m SMA20</th><th>15m candle end</th><th>15m close</th><th>15m SMA20</th><th>Blockers</th><th>Evidence</th></tr></thead><tbody id="audit"></tbody></table></div><p><button id="prev">Previous</button><span id="page"></span><button id="next">Next</button></p><script type="application/json" id="data">PAYLOAD</script><script>
const D=JSON.parse(document.getElementById('data').textContent),$=x=>document.getElementById(x),E=x=>String(x??'—').replaceAll('&','&amp;').replaceAll('<','&lt;').replaceAll('>','&gt;').replaceAll('"','&quot;'),F=x=>x==null?'—':Number(x).toFixed(2),T=x=>x?x.slice(11,16):'—',td=x=>'<td>'+x+'</td>',row=xs=>'<tr>'+xs.map(x=>td(E(x))).join('')+'</tr>',detail=x=>'<details><summary>Details</summary><pre>'+E(JSON.stringify(x,null,2))+'</pre></details>';let page=0;
for(const d of Object.keys(D.days))$('date').add(new Option(d,d));$('coverage').textContent=D.coverage.map(c=>c.day+': '+c.status+(c.error?' ('+c.error+')':'')).join(' | ');
function metrics(ts){return [ts.length,ts.filter(t=>t.points>0).length,ts.filter(t=>t.points<0).length,...[ts.reduce((s,t)=>s+Math.max(0,t.points),0),ts.reduce((s,t)=>s+Math.max(0,-t.points),0),ts.reduce((s,t)=>s+t.points,0),ts.reduce((s,t)=>s+t.peak_positive_points,0),ts.reduce((s,t)=>s+t.giveback_points,0)].map(F)]}
function render(reset=true){if(reset)page=0;const ds=Object.keys(D.days).filter(d=>!$('date').value||d===$('date').value),vs=['FIXED_5M_15M','ROLLING_15M_AT_5M'].filter(v=>!$('variant').value||v===$('variant').value),side=$('side').value,filter=ts=>ts.filter(t=>!side||t.side===side);$('totals').innerHTML=vs.map(v=>row([v,ds.length,...metrics(ds.flatMap(d=>filter(D.days[d].results[v].trades)))])).join('');$('daily').innerHTML=ds.flatMap(d=>vs.map(v=>'<tr>'+[d,v,...metrics(filter(D.days[d].results[v].trades))].map(x=>td(E(x))).join('')+td('<a href="'+d+'/index.html">Full daily audit</a>')+'</tr>')).join('');$('trades').innerHTML=ds.flatMap(d=>vs.flatMap(v=>filter(D.days[d].results[v].trades).map(t=>'<tr>'+[d,v,t.side,T(t.entry_time),T(t.exit_time),F(t.entry_price),F(t.exit_price),F(t.points),t.points>0?'WIN':t.points<0?'LOSS':'BREAKEVEN',F(t.peak_positive_points),F(t.giveback_points),t.exit_reason].map(x=>td(E(x))).join('')+td(detail(t))+'</tr>')))).join('');
let checks=ds.flatMap(d=>vs.flatMap(v=>D.days[d].results[v].audit.flatMap(a=>['CE','PE'].filter(s=>!side||s===side).map(s=>{const ev=a.alignment.directions[s],events=a.events.filter(e=>e.side===s),status=events.some(e=>e.event==='ENTRY')?'ENTRY':events.some(e=>e.event==='EXIT')?'EXIT':a.decision_time.slice(11,16)==='15:30'?'SESSION CLOSED':ev.passed?'ALIGNED / ACTIVE':'WAIT';return {d,v,a,s,ev,status}}))));checks=checks.filter(c=>!$('status').value||c.status===$('status').value);page=Math.max(0,Math.min(page,Math.ceil(checks.length/80)-1));$('audit').innerHTML=checks.slice(page*80,(page+1)*80).map(({d,v,a,s,ev,status})=>{const f=a.alignment.frames['5'],h=a.alignment.frames['15'];return '<tr>'+[d,v,T(a.decision_time),s,status,F(f?.close),F(f?.sma20_close),T(h?.available_at),F(h?.close),F(h?.sma20_close),ev.blockers.join('; ')].map(x=>td(E(x))).join('')+td(detail(a))+'</tr>'}).join('');$('page').textContent=checks.length+' direction checks · page '+(page+1)+' / '+Math.max(1,Math.ceil(checks.length/80))}
for(const id of ['date','variant','side','status'])$(id).onchange=()=>render();$('prev').onclick=()=>{page--;render(false)};$('next').onclick=()=>{page++;render(false)};render();</script>'''
    (out/'index.html').write_text(page.replace('PAYLOAD',data))


def main():
    global IST
    import argparse
    from datetime import date
    repo=Path.cwd();sys.path.insert(0,str(repo/'backend'))
    from dotenv import load_dotenv
    load_dotenv(repo/'.env')
    from market_lab.domain import IST
    from market_lab.hilega_rsi_two_route_v1.calendar import session_day
    from market_lab.upstox_live_shadow_sources_v1 import UpstoxLiveShadowSourcesV1
    parser=argparse.ArgumentParser(description='Standalone SMA20 5m and 15m full-session research; no live changes.')
    parser.add_argument('--start',type=date.fromisoformat);parser.add_argument('--end',type=date.fromisoformat);args=parser.parse_args()
    now=datetime.now(IST);monday=now.date()-timedelta(days=now.weekday())
    if bool(args.start)!=bool(args.end):parser.error('Provide start and end together')
    start=args.start or monday-timedelta(days=7);end=args.end or monday-timedelta(days=1)
    if end<start or end>=now.date() or (end-start).days>31:parser.error('Choose past dates spanning at most 32 days')
    class MemoSource:
        def __init__(self):self.upstream=UpstoxLiveShadowSourcesV1(os.getenv('UPSTOX_ACCESS_TOKEN',''));self.cache={}
        def historical_candles(self,instrument,day):
            key=(instrument,str(day))
            if key not in self.cache:self.cache[key]=list(self.upstream.historical_candles(instrument,day))
            return self.cache[key]
    source=MemoSource();out=repo/'data/research'/('hilega-sma20-standalone-week-'+now.strftime('%Y%m%dT%H%M%S%f'));out.mkdir(parents=True)
    days={};coverage=[]
    for i in range((end-start).days+1):
        day=start+timedelta(days=i)
        if not session_day(day):coverage.append(dict(day=str(day),status='NON_SESSION'));continue
        try:days[str(day)]=run_day(day,out/str(day),source);coverage.append(dict(day=str(day),status='PASS'))
        except Exception as exc:coverage.append(dict(day=str(day),status='FAILED',error=type(exc).__name__+': '+str(exc)));print('SESSION FAILED:',day,str(exc),flush=True)
    variants=('FIXED_5M_15M','ROLLING_15M_AT_5M');daily=[dict(day=d,variant=v,**p['results'][v]['summary']) for d,p in days.items() for v in variants]
    keys=('trades','winners','losers','gross_profit','gross_loss','net_points','peak_positive_points','giveback_points')
    totals={v:{k:sum(p['results'][v]['summary'][k] for p in days.values()) for k in keys} for v in variants}
    fields=['day','variant',*keys]
    with (out/'daily-summary.csv').open('w',newline='') as f:w=csv.DictWriter(f,fieldnames=fields);w.writeheader();w.writerows(daily)
    for filename in ('trades.csv','signals.csv'):
        with (out/filename).open('w',newline='') as f:
            writer=None
            for d in days:
                with (out/d/filename).open(newline='') as src:
                    reader=csv.DictReader(src)
                    if writer is None:writer=csv.DictWriter(f,fieldnames=['day',*reader.fieldnames]);writer.writeheader()
                    writer.writerows(dict(day=d,**r) for r in reader)
    status='COMPLETE' if days and not any(c['status']=='FAILED' for c in coverage) else 'INCOMPLETE'
    payload=dict(status=status,start=str(start),end=str(end),coverage=coverage,totals=totals,days=days,three_minute_rules=False,live_changes=False)
    (out/'comparison.json').write_text(json.dumps(payload,allow_nan=False));weekly_html(out,days,coverage)
    print('\nDAY-WISE RESULTS\nDate | Variant | Trades | Wins | Losses | Net | Gross loss | Peak + | Giveback')
    for r in daily:print(f"{r['day']} | {r['variant']} | {r['trades']} | {r['winners']} | {r['losers']} | {r['net_points']:+.2f} | {r['gross_loss']:.2f} | {r['peak_positive_points']:.2f} | {r['giveback_points']:.2f}")
    print('\nPERIOD TOTALS — '+status+'\nVariant | Trades | Wins | Losses | Gross profit | Gross loss | Net | Peak + | Giveback')
    for v,r in totals.items():print(f"{v} | {r['trades']} | {r['winners']} | {r['losers']} | {r['gross_profit']:.2f} | {r['gross_loss']:.2f} | {r['net_points']:+.2f} | {r['peak_positive_points']:.2f} | {r['giveback_points']:.2f}")
    with zipfile.ZipFile(out.with_suffix('.zip'),'w',compression=zipfile.ZIP_DEFLATED) as z:
        for p in out.rglob('*'):
            if p.is_file():z.write(p,str(Path(out.name)/p.relative_to(out)))
    print('COVERAGE:',json.dumps(coverage));print('HTML:',out/'index.html');print('UPLOAD ZIP:',out.with_suffix('.zip'));print('Research NIFTY points; costs excluded. No live strategy, services, controls or orders changed.')
    if status!='COMPLETE':raise SystemExit('INCOMPLETE: inspect failed sessions; totals include successful sessions only')
if __name__=='__main__':main()
