import { useEffect, useRef, useState } from 'react'
import { fmt } from './hilegaPcrContext'
import './niftyThreeStrikeOi.css'

type Nullable = number | null
type Strike = { strike: number; call_chg: Nullable; put_chg: Nullable; verdict: string; net_chg?: Nullable; net_oi?: Nullable; call_volume?: Nullable; put_volume?: Nullable }
type Wall = { strike: number; oi: number; change: Nullable; distance: number; status: string }
type Signal = { direction: string; score: number; label: string }
type Advice = { action: string; confidence: string | null; reason: string; strike?: number; side?: string; ltp?: number; stop?: number; target?: number }
type Snapshot = { time: string; observed_at: string; observation_id: number; expiry: string; spot: number; base: number; selected: Strike[]; ladder: Strike[]; support: Wall[]; resistance: Wall[]; call_change: Nullable; put_change: Nullable; difference: Nullable; change: Nullable; pcr: Nullable; signal: Signal | null; bases: number[]; recommendations: Record<'ITM' | 'ATM', Advice> }
type Data = { date: string; base: number | null; status: string; latest: Snapshot | null; rows: Snapshot[]; outside_range: boolean; source_observed_at?: string | null }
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
    <small>Total OI ≥ 10 lakh · current spot</small>
    {rows.length === 0 && <p className="oi-warning">Building (&lt;10L)</p>}
    {rows.map((w,i) => <div className="oi-wall" key={w.strike}>
      <div className="oi-between"><span>{i===0?'Primary':'Secondary'} {support?'support':'resistance'}</span><strong>{fmt(w.strike)}</strong></div>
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
    <div className="oi-pills"><span className={'oi-pill '+(a.action.includes('CALL')?'oi-positive':a.action.includes('PUT')?'oi-negative':a.action==='WATCHLIST'?'oi-warning':'')}>{a.action}</span>{a.confidence && <span className="oi-pill">{a.confidence}</span>}</div>
    <p>{a.reason}</p>
    {a.strike != null && <div className="oi-contract"><small>Recommended strike</small><strong>NIFTY {fmt(a.strike)} {a.side}</strong><div className="oi-wall-metrics"><span>Live LTP <b>{money(a.ltp)}</b></span><span>Spot stop-loss <b>{fmt(a.stop)}</b></span><span>Spot target <b>{fmt(a.target)}</b></span></div></div>}
    <small>For educational OI analysis only. Confirm 3-min candle close &amp; manage risk.</small>
  </section>
}

export default function NiftyThreeStrikeOi() {
  const [data,setData] = useState<Data|null>(null)
  const [mode,setMode] = useState<'ITM'|'ATM'>('ITM')
  const [error,setError] = useState('')
  const [busy,setBusy] = useState(false)
  const sequence = useRef(0)
  const active = useRef(true)
  const pending = useRef<AbortController|null>(null)
  const mutating = useRef(false)
  const load = async (path='/data', body?: object) => {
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
      if (active.current && id===sequence.current) {setData(result);setError('')}
    } catch (e) { if (active.current && id===sequence.current) setError(e instanceof Error?e.message:'Request failed') }
    finally {window.clearTimeout(timeout);if(id===sequence.current){pending.current=null;mutating.current=false;if(active.current)setBusy(false)}}
  }
  useEffect(()=>{
    active.current=true
    void load()
    const timer=window.setInterval(()=>{if(!document.hidden)void load()},15000)
    return ()=>{active.current=false;sequence.current++;pending.current?.abort();pending.current=null;mutating.current=false;window.clearInterval(timer)}
  },[])
  const s = data?.latest
  const status = error ? 'UNAVAILABLE' : data?.status ?? 'LOADING'
  const bases = [...new Set([...(s?.bases??[]),...(data?.base!=null?[data.base]:[])])].sort((a,b)=>a-b)
  const atm = s ? Math.floor(s.spot/50+.5)*50 : null
  return <div className="nifty-three-oi">
    <section className="panel oi-controls">
      <h2>NIFTY Three-Strike OI Analysis</h2>
      <div className="oi-controls-row">
        <label>Base strike (locked)<select disabled={busy||!bases.length||status!=='AVAILABLE'} value={data?.base??''} onChange={e=>void load('/base-strike',{base:Number(e.target.value)})}>{!bases.length&&<option value="">Awaiting observation</option>}{bases.map(b=><option key={b} value={b}>{fmt(b)} – {fmt(b+100)}</option>)}</select></label>
        <label>Recommended contract<select value={mode} onChange={e=>setMode(e.target.value as 'ATM'|'ITM')}><option value="ITM">1-Step ITM</option><option value="ATM">ATM</option></select></label>
        <button disabled={busy} onClick={()=>void load('/refresh',{})}>{busy?'Refreshing…':'Refresh Now'}</button>
        <div><small>Snapshot observation (IST)</small><b>{s?ist(s.observed_at):'—'}</b><small>{s?'Expiry '+s.expiry:''}</small>{data?.source_observed_at&&<small>PCR source {ist(data.source_observed_at)}</small>}</div>
        <span className={'oi-pill '+(status==='AVAILABLE'?'oi-positive':'oi-warning')}>{status.replaceAll('_',' ')}</span>
        {data?.outside_range && <span className="oi-pill oi-warning">Spot outside locked range</span>}
      </div>
      {error && <p role="alert" className="oi-warning">{error}</p>}
      <small>Read-only PCR observations · three-minute snapshots · exchange OI publication time unknown · no order execution</small>
    </section>
    <div className="oi-strategy-grid"><Walls rows={s?.support??[]} support/><Advisory value={s?.recommendations[mode]} status={status}/><Walls rows={s?.resistance??[]} support={false}/></div>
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
      <div className="oi-scroll oi-history"><table><thead><tr><th rowSpan={2}>Time IST / range</th>{[1,2,3].map(i=><th key={i} colSpan={2}>Strike {i}</th>)}<th rowSpan={2}>Call OI Change</th><th rowSpan={2}>Put OI Change</th><th rowSpan={2}>Difference</th><th rowSpan={2}>Change in Difference</th><th rowSpan={2}>Rev. Signal</th></tr><tr>{[1,2,3].flatMap(i=>[<th key={i+'c'}>Call</th>,<th key={i+'p'}>Put</th>])}</tr></thead><tbody>
        {data?.rows.map(r=><tr key={r.time}><td>{ist(r.time)}<small>{fmt(r.base)}–{fmt(r.base+100)}</small></td>{r.selected.flatMap(x=>[<td key={x.strike+'c'} title={String(x.strike)}>{signed(x.call_chg)}</td>,<td key={x.strike+'p'} title={String(x.strike)}>{signed(x.put_chg)}</td>])}<td>{signed(r.call_change)}</td><td>{signed(r.put_change)}</td><td className={signClass(r.difference)}>{signed(r.difference)}</td><td className={signClass(r.change)}>{signed(r.change)}</td><td>{r.signal&&<span className={'oi-pill '+(r.signal.direction==='BULLISH'?'oi-positive':'oi-negative')}>{r.signal.label}</span>}</td></tr>)}
        {!data?.rows.length&&<tr><td colSpan={12}>No current-session snapshots yet. Start the independent scheduler or refresh during market hours.</td></tr>}
      </tbody></table></div>
    </section>
  </div>
}
