import { useEffect, useRef, useState } from 'react'
import { fmt } from './hilegaPcrContext'
import './niftyThreeStrikeOi.css'

type Nullable = number | null
type Strike = { strike: number; call_chg: Nullable; put_chg: Nullable; verdict: string; net_chg?: Nullable; net_oi?: Nullable; call_volume?: Nullable; put_volume?: Nullable }
type Wall = { strike: number; oi: number; change: Nullable; distance: number; status: string; role?: string }
type Signal = { direction: string; score: number; label: string }
type Advice = { action: string; confidence: string | null; reason: string; strike?: number; side?: string; ltp?: number; stop?: number; target?: number }
type Gate = {status: string; label: string; detail: string}
type Bias = {label:string; tone:"BULLISH"|"BEARISH"|"CHOPPY"|"WARMUP"}
type Guidance = {tone:"INSIDE"|"KEEP"|"SHIFT"; distance:number; label:string; suggested_base:number|null; can_shift:boolean}
type Commentary = {market_bias?:Bias; outlook_ahead?:string; signal_hit: boolean; cricket_badge_type: string; cricket_badge: string; cricket_score: string; direction: string|null; gates_passed_count: number; gate_1_level: Gate; gate_2_signal: Gate; gate_3_oi_reaction: Gate; candle_execution_guide: {stage_badge:string; target_candle_window:string; chart_rule:string; execution_action:string; candle_close_verified:boolean}; market_range_details:string; bullish_next_step:string; bearish_next_step:string; why_trade_decision:string; table_note:string}
type Snapshot = { time: string; observed_at: string; observation_id: number; expiry: string; spot: number; base: number; selected: Strike[]; ladder: Strike[]; support: Wall[]; resistance: Wall[]; call_change: Nullable; put_change: Nullable; difference: Nullable; change: Nullable; pcr: Nullable; signal: Signal | null; bases: number[]; recommendations: Record<'ITM' | 'ATM', Advice>; market_commentary?: Commentary; market_commentary_atm?: Commentary; table_note?: string; cricket_score?: string; candle_action?: string }
type Data = { available_dates?:string[]; replay?:boolean; base_guidance?:Guidance|null; date: string; base: number | null; status: string; latest: Snapshot | null; rows: Snapshot[]; outside_range: boolean; source_observed_at?: string | null }
const api = '/api/nifty-three-strike-oi'
const lakhs = (v: Nullable | undefined) => v == null ? '—' : (v / 100000).toLocaleString('en-IN', {minimumFractionDigits:2, maximumFractionDigits:2}) + ' L'
const signed = (v: Nullable | undefined) => v == null ? '—' : (v > 0 ? '+' : '') + fmt(v)
const signClass = (v: Nullable | undefined) => v == null || v === 0 ? '' : v > 0 ? 'oi-positive' : 'oi-negative'
const ist = (v: string) => new Date(v).toLocaleTimeString('en-IN', {timeZone:'Asia/Kolkata',hour12:false,hour:'2-digit',minute:'2-digit',second:'2-digit'})
const verdictClass = (v: string) => v.includes('Support') ? 'oi-positive' : v.includes('Resistance') ? 'oi-negative' : ''
const money = (v?: number) => v == null ? '—' : v.toLocaleString('en-IN',{style:'currency',currency:'INR'})

function Walls({rows, support}: {rows: Wall[]; support: boolean}) {
  return <section className="panel oi-card">
    <h3>{support ? 'Current Support — Farsh' : 'Current Resistance — Chhat'}</h3>
    <small>Total OI ≥ 10 lakh · nearest within 150 pts, else strongest</small>
    {rows.length === 0 && <p className="oi-warning">Building (&lt;10L)</p>}
    {rows.map((w,i) => <div className="oi-wall" key={w.strike}>
      <div className="oi-between"><span>{i===0?(w.role==='FALLBACK'?'Primary (positional fallback)':'Primary tactical'):'Major positional'} {support?'support':'resistance'}</span><strong>{fmt(w.strike)}</strong></div>
      <div className="oi-wall-metrics"><span>Total OI <b>{lakhs(w.oi)}</b></span><span>OI change <b>{signed(w.change)}</b></span><span>Distance <b>{fmt(w.distance)} pts</b></span></div>
      <span className={'oi-pill '+(w.change==null?'':support?(w.change>=0?'oi-positive':'oi-warning'):(w.change>=0?'oi-negative':'oi-positive'))}>{w.status}</span>
    </div>)}
  </section>
}

function Advisory({value, status}: {value?: Advice; status: string}) {
  const available = status==='AVAILABLE'
  const a = available && value ? value : {action:'NO TRADE / WAIT',confidence:null,reason:status==='MARKET_CLOSED'?'Market closed — last snapshot is historical':'Fresh PCR observation required'} as Advice
  return <section className="panel oi-card oi-advisory">
    <h3>OI Strategy Buy Recommendation</h3>
    <div className="oi-pills"><span className={'oi-pill '+(a.action.includes('CALL')?'oi-positive':a.action.includes('PUT')?'oi-negative':a.action==='WATCHLIST'?'oi-warning':'')}>{a.action.startsWith('BUY')?'CONDITIONAL · '+a.action:a.action}</span>{a.confidence && <span className="oi-pill">{a.confidence}</span>}</div>
    <p>{a.reason}</p>
    {a.strike != null && <div className="oi-contract"><small>Recommended strike</small><strong>NIFTY {fmt(a.strike)} {a.side}</strong><div className="oi-wall-metrics"><span>Live LTP <b>{money(a.ltp)}</b></span><span>Spot stop-loss <b>{fmt(a.stop)}</b></span><span>Spot target <b>{fmt(a.target)}</b></span></div></div>}
    <small>Conditional OI setup only — verify the 3-min candle body close independently. No order execution.</small>
  </section>
}

const cricketColor = (c?: Commentary) => !c ? '' : c.cricket_badge_type==='HIT' ? (c.direction==='BULLISH'?'oi-positive':'oi-negative') : c.cricket_badge_type==='BUILDING'?'oi-warning':''
const gateColor = (status: string) => status==='PASS'?'oi-positive':status==='FAIL'?'oi-negative':'oi-warning'
function CommentaryPanel({value,status}:{value?:Commentary;status:string}) {
  if(!value) return <section className="panel oi-card"><h3>Live 3-Minute Market Commentary</h3><p>Awaiting a comparable PCR snapshot.</p></section>
  const guide=value.candle_execution_guide, available=status==='AVAILABLE'
  const stageClass=!available?'oi-warning':guide.stage_badge==='ENTRY WINDOW OPEN'?(value.direction==='BULLISH'?'oi-positive':'oi-negative'):guide.stage_badge.includes('LATE')?'oi-late':guide.stage_badge.includes('SIDEWAYS')?'':'oi-warning'
  return <section className="panel oi-card oi-commentary">
    <div className="oi-commentary-header"><div className="oi-bias-heading">{value.market_bias&&<span className={"oi-pill oi-bias oi-bias-"+value.market_bias.tone.toLowerCase()}>{value.market_bias.label}</span>}<h3>{status==="REPLAY"?"Replay · 3-Minute Market Commentary":"Live 3-Minute Market Commentary"}</h3></div><div className="oi-pills">
      <span className={'oi-pill '+(available&&value.gates_passed_count===3?'oi-positive':'oi-warning')}>{value.gates_passed_count}/3 GATES PASSED{!available?' · HISTORICAL':''}</span>
      <span className={'oi-pill '+stageClass}>{available?guide.stage_badge:'NO LIVE ENTRY · '+status.replaceAll('_',' ')}</span>
      <span className={'oi-pill '+cricketColor(value)}>{value.cricket_score}</span>
    </div></div>
    <div className="oi-gates">{[value.gate_1_level,value.gate_2_signal,value.gate_3_oi_reaction].map((g,i)=><div className="oi-gate" key={g.label}><div className="oi-between"><b>Gate {i+1}: {g.label}</b><span className={'oi-pill '+gateColor(g.status)}>{g.status}</span></div><p>{g.detail}</p></div>)}</div>
    {value.outlook_ahead&&<div className="oi-outlook"><h4>Outlook Ahead{!available?" · historical":""}</h4><p>{value.outlook_ahead}</p></div>}
    <div className="oi-entry-guide"><h3>3-Min Chart &amp; Entry Execution</h3><div className="oi-entry-window">{available?guide.target_candle_window:'Historical snapshot: '+guide.target_candle_window}</div><p>{guide.chart_rule}</p><strong>{available?guide.execution_action:'Do not act on stale or historical OI. Wait for a fresh observation.'}</strong><small>OI snapshots do not verify candle OHLC. Confirm the completed candle body on the chart; no automatic order execution.</small></div>
    <div className="oi-commentary-row"><h4>1. Current Market Range &amp; Details</h4><p>{value.market_range_details}</p></div>
    <div className="oi-commentary-row"><h4>2. What Next to Take a Trade</h4><div className="oi-next-grid"><div className="oi-next oi-positive"><b>BUY CE — Bullish</b><p>{value.bullish_next_step}</p></div><div className="oi-next oi-negative"><b>BUY PE — Bearish</b><p>{value.bearish_next_step}</p></div></div></div>
    <div className="oi-commentary-row"><h4>3. Why Trade Is / Is Not Taken Right Now</h4><p>{available?value.why_trade_decision:'Feed unavailable or market closed. Historic gates are not an active entry.'}</p></div>
  </section>
}

export default function NiftyThreeStrikeOi() {
  const [data,setData] = useState<Data|null>(null)
  const [mode,setMode] = useState<'ITM'|'ATM'>('ITM')
  const selectedMode=useRef<'ITM'|'ATM'>('ITM')
  const [error,setError] = useState('')
  const [busy,setBusy] = useState(false)
  const [replayDate,setReplayDate] = useState('')
  const selectedDate=useRef('')
  const [sound,setSound]=useState(false)
  const audio=useRef<AudioContext|null>(null)
  const lastSignal=useRef<{date:string;action:string}|null>(null)
  const soundEnabled=useRef(false)
  const toggleSound=async ()=>{
    if(soundEnabled.current){soundEnabled.current=false;setSound(false);return}
    try {
      audio.current??=new AudioContext()
      await audio.current.resume()
      soundEnabled.current=true;setSound(true)
    } catch {soundEnabled.current=false;setSound(false)}
  }
  const chime=()=>{
    const ctx=audio.current
    if(!soundEnabled.current||!ctx||ctx.state!=="running")return
    for(const [i,hz] of [660,880].entries()){
      const t=ctx.currentTime+i*.13
      const osc=ctx.createOscillator(), gain=ctx.createGain()
      osc.type="sine";osc.frequency.value=hz
      gain.gain.setValueAtTime(.001,t)
      gain.gain.exponentialRampToValueAtTime(.06,t+.025)
      gain.gain.exponentialRampToValueAtTime(.001,t+.22)
      osc.connect(gain);gain.connect(ctx.destination)
      osc.start(t);osc.stop(t+.23)
      osc.onended=()=>{osc.disconnect();gain.disconnect()}
    }
  }
  const sequence = useRef(0)
  const active = useRef(true)
  const pending = useRef<AbortController|null>(null)
  const mutating = useRef(false)
  const load = async (path=selectedDate.current?'/data?session_date='+encodeURIComponent(selectedDate.current):'/data', body?: object) => {
    if(selectedDate.current&&body!==undefined)return
    if (mutating.current || (pending.current && body===undefined)) return
    pending.current?.abort()
    const id = ++sequence.current
    const controller = new AbortController()
    pending.current=controller
    if (body!==undefined) {mutating.current=true;setBusy(true)}
    const timeout = window.setTimeout(()=>controller.abort(), 12000)
    try {
      const r = await fetch(api+path,{signal:controller.signal,...(body===undefined?{}:{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)})})
      if (!r.ok) throw Error((await r.json().catch(()=>null))?.detail || 'Three-strike data unavailable')
      const result: Data = await r.json()
      if (active.current && id===sequence.current) {
        if(!selectedDate.current&&result.status==='AVAILABLE'&&result.latest){
          const action=result.latest.recommendations[selectedMode.current].action
          const previous=lastSignal.current
          const gates=result.latest.market_commentary?.gates_passed_count
          if(previous?.date===result.date&&previous.action==='NO TRADE / WAIT'&&gates===3&&['BUY CALL (CE)','BUY PUT (PE)'].includes(action))chime()
          lastSignal.current={date:result.date,action}
        } else {lastSignal.current=null}
        setData(result);setError('')
      }
    } catch (e) { if (active.current && id===sequence.current) setError(e instanceof Error?e.message:'Request failed') }
    finally {window.clearTimeout(timeout);if(id===sequence.current){pending.current=null;mutating.current=false;if(active.current)setBusy(false)}}
  }
  const chooseDate=(day:string)=>{
    if(mutating.current)return
    selectedDate.current=day;setReplayDate(day);lastSignal.current=null
    sequence.current++;pending.current?.abort();pending.current=null
    setData(null);setError('');void load()
  }
  useEffect(()=>{
    active.current=true
    void load()
    const timer=window.setInterval(()=>{if(!document.hidden&&!selectedDate.current)void load()},15000)
    return ()=>{active.current=false;sequence.current++;pending.current?.abort();pending.current=null;mutating.current=false;window.clearInterval(timer);soundEnabled.current=false;void audio.current?.close().catch(()=>{});audio.current=null}
  },[])
  const s = data?.latest
  const status = error ? 'UNAVAILABLE' : data?.status ?? 'LOADING'
  const bases = [...new Set([...(s?.bases??[]),...(data?.base!=null?[data.base]:[])])].sort((a,b)=>a-b)
  const guidance=data?.base_guidance
  const dates=(data?.available_dates??[]).filter(day=>day!==new Date().toLocaleDateString('sv-SE',{timeZone:'Asia/Kolkata'}))
  const atm = s ? Math.floor(s.spot/50+.5)*50 : null
  return <div className="nifty-three-oi">
    <section className="panel oi-controls">
      <h2>NIFTY Three-Strike OI Analysis</h2>
      <div className="oi-controls-row">
        <label>Session<select value={replayDate} disabled={busy} onChange={e=>chooseDate(e.target.value)}><option value="">Today · Live</option>{[...new Set([...dates,...(replayDate?[replayDate]:[])])].map(day=><option value={day} key={day}>{day} · Replay</option>)}</select></label>
        <label>Base strike (locked)<select disabled={busy||!bases.length||status!=='AVAILABLE'} value={data?.base??''} onChange={e=>void load('/base-strike',{base:Number(e.target.value)})}>{!bases.length&&<option value="">Awaiting observation</option>}{bases.map(b=><option key={b} value={b}>{fmt(b)} – {fmt(b+100)}</option>)}</select></label>
        <label>Recommended contract<select value={mode} onChange={e=>{const m=e.target.value as 'ATM'|'ITM';selectedMode.current=m;lastSignal.current=null;setMode(m)}}><option value="ITM">1-Step ITM</option><option value="ATM">ATM</option></select></label>
        <button disabled={busy||!!replayDate} onClick={()=>void load('/refresh',{})}>{busy?'Refreshing…':'Refresh Now'}</button>
        <button type="button" aria-pressed={sound} disabled={!!replayDate} onClick={()=>void toggleSound()}>{sound?"Sound On":"Muted"}</button>
        <div><small>Snapshot observation (IST)</small><b>{s?ist(s.observed_at):'—'}</b><small>{s?'Expiry '+s.expiry:''}</small>{data?.source_observed_at&&<small>PCR source {ist(data.source_observed_at)}</small>}</div>
        <span className={'oi-pill '+(status==='AVAILABLE'?'oi-positive':'oi-warning')}>{status.replaceAll('_',' ')}</span>
        {guidance&&<span className={'oi-pill '+(guidance.tone==='INSIDE'?'oi-positive':guidance.tone==='SHIFT'?'oi-late':'oi-warning')}>{guidance.label}</span>}
        {guidance?.tone==='SHIFT'&&guidance.can_shift&&guidance.suggested_base!=null&&status==='AVAILABLE'&&!replayDate&&<button disabled={busy} onClick={()=>void load('/base-strike',{base:guidance.suggested_base})}>Shift to {fmt(guidance.suggested_base)}</button>}
        {replayDate&&<span className="oi-pill">Read-only replay · {replayDate}</span>}
      </div>
      {error && <p role="alert" className="oi-warning">{error}</p>}
      <small>Read-only PCR observations · three-minute snapshots · exchange OI publication time unknown · no order execution</small>
    </section>
    <div className="oi-strategy-grid"><Walls rows={s?.support??[]} support/><Advisory value={s?.recommendations[mode]} status={status}/><Walls rows={s?.resistance??[]} support={false}/></div>
    <CommentaryPanel value={mode==='ATM'?s?.market_commentary_atm:s?.market_commentary} status={status}/>
    <div className="oi-analysis-grid">
      <section className="panel oi-card">
        <div className="oi-kpis"><div><small>NIFTY 50 Spot</small><strong>{fmt(s?.spot)}</strong></div><div><small>PCR (±500)</small><strong>{fmt(s?.pcr)}</strong></div><div><small>Net 3-Strike Diff</small><strong className={signClass(s?.difference)}>{lakhs(s?.difference)}</strong></div></div>
        <h3>Three-Strike Range</h3><div className="oi-scroll"><table><thead><tr><th>Strike</th><th>Call OI Chg</th><th>Put OI Chg</th><th>Verdict</th></tr></thead><tbody>
          {s?.selected.map(x=><tr key={x.strike}><td>{fmt(x.strike)}</td><td>{signed(x.call_chg)}</td><td>{signed(x.put_chg)}</td><td><span className={'oi-pill '+verdictClass(x.verdict)}>{x.verdict}</span></td></tr>)}
          <tr className="oi-total"><td>Total</td><td>{signed(s?.call_change)}</td><td>{signed(s?.put_change)}</td><td>{lakhs(s?.difference)}</td></tr>
        </tbody></table></div>
      </section>
      <section className="panel oi-card"><h3>Strike Ladder Heatmap <small>±500 pts</small></h3><div className="oi-scroll oi-ladder"><table><thead><tr><th>Strike</th><th>Net OI Chg</th><th>Net OI</th><th>Call Vol</th><th>Put Vol</th></tr></thead><tbody>
        {s?.ladder.map(x=><tr key={x.strike} className={x.strike===atm?'oi-atm':''}><td>{fmt(x.strike)} {x.strike===atm?'ATM':''}</td><td className={signClass(x.net_chg)}>{signed(x.net_chg)}</td><td className={signClass(x.net_oi)}>{signed(x.net_oi)}</td><td>{fmt(x.call_volume)}</td><td>{fmt(x.put_volume)}</td></tr>)}
      </tbody></table></div></section>
    </div>
    <section className="panel oi-card"><h3>Intraday 3-Minute OI History</h3><small>Newest first · OI change against previous-day close · signal uses Change in Difference · comparisons reset on range/expiry change or missing interval</small>
      <div className="oi-scroll oi-history"><table><thead><tr><th rowSpan={2}>Time IST / range</th>{[1,2,3].map(i=><th key={i} colSpan={2}>Strike {i}</th>)}<th rowSpan={2}>Call OI Change</th><th rowSpan={2}>Put OI Change</th><th rowSpan={2}>Difference</th><th rowSpan={2}>Change in Difference</th><th rowSpan={2}>Rev. Signal</th><th rowSpan={2}>Cricket Score</th><th rowSpan={2}>Candle Action &amp; Commentary</th></tr><tr>{[1,2,3].flatMap(i=>[<th key={i+'c'}>Call</th>,<th key={i+'p'}>Put</th>])}</tr></thead><tbody>
        {data?.rows.map(r=><tr key={r.time}><td>{ist(r.time)}<small>{fmt(r.base)}–{fmt(r.base+100)}</small></td>{r.selected.flatMap(x=>[<td key={x.strike+'c'} title={String(x.strike)}>{signed(x.call_chg)}</td>,<td key={x.strike+'p'} title={String(x.strike)}>{signed(x.put_chg)}</td>])}<td>{signed(r.call_change)}</td><td>{signed(r.put_change)}</td><td className={signClass(r.difference)}>{signed(r.difference)}</td><td className={signClass(r.change)}>{signed(r.change)}</td><td>{r.signal&&<span className={'oi-pill '+(r.signal.direction==='BULLISH'?'oi-positive':'oi-negative')}>{r.signal.label}</span>}</td><td><span className={'oi-pill '+cricketColor(r.market_commentary)} title={r.cricket_score}>{r.market_commentary?.cricket_badge??'—'}</span></td><td className="oi-history-note" title={r.candle_action}>{r.table_note??'—'}</td></tr>)}
        {!data?.rows.length&&<tr><td colSpan={14}>{replayDate?"No snapshots available for this session.":"No current-session snapshots yet. Start the independent scheduler or refresh during market hours."}</td></tr>}
      </tbody></table></div>
    </section>
  </div>
}
