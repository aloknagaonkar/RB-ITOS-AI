import {requestVerifiedAudit} from './hilegaVerifiedAuditRequest'
import {useEffect,useState} from 'react'

type Row=Record<string,unknown>
const ROOT='/api/live-shadow/hilega-rsi-two-route/e08'
const show=(v:unknown)=>v===null||v===undefined||v===''?'—':String(v)
const time=(v:unknown)=>{
  if(typeof v!=='string')return '—'
  const d=new Date(v)
  return Number.isNaN(d.getTime())?v:new Intl.DateTimeFormat('en-GB',{timeZone:'Asia/Kolkata',day:'2-digit',month:'short',hour:'2-digit',minute:'2-digit',second:'2-digit',hour12:false}).format(d)
}
const label=(v:unknown)=>show(v).replaceAll('_',' ')
const stateLabel=(s:Row)=>s.phase==='OPEN'?(s.boundary_deferred?'WAITING FOR CANDLE':s.armed===true?'ARMED':'WAITING FOR ACTIVATION'):label(s.phase)

export default function E08TradeAudit({tradeId,positionId,entryAt,side}:{tradeId?:string;positionId?:string;entryAt?:string|null;side?:string|null}){
  const query=tradeId?'/combined-live/trade-audit?trade_id='+encodeURIComponent(tradeId):
    positionId?'/native-shadow/trade-audit?position_id='+encodeURIComponent(positionId):
    entryAt&&(side==='CE'||side==='PE')?'/native-shadow/trade-audit?entry_at='+encodeURIComponent(entryAt)+'&side='+side:null
  const [result,setResult]=useState<{query:string;data:Row}|null>(null)
  const data=result?.query===query?result?.data??null:null
  const [error,setError]=useState('')
  const [loading,setLoading]=useState(false)
  const [refresh,setRefresh]=useState(0)
  useEffect(()=>{
    setResult(null);setError('')
    if(!query){setLoading(false);return}
    let active=true;const controller=new AbortController()
    setLoading(true)
    const timeout=setTimeout(()=>controller.abort(),30000)
    requestVerifiedAudit(ROOT+query,controller.signal).then(value=>{if(value.status==='TRADE_AUDIT_AVAILABLE'&&(value.chain_verified!==true||value.observation_only!==true||value.execution_enabled!==false||value.broker_orders_sent!==false||(tradeId&&value.trade_id!==tradeId)))throw Error('Verified trade identity or chain mismatch');if(active)setResult({query,data:value})}).catch(e=>{if(active)setError(String(e))}).finally(()=>{clearTimeout(timeout);if(active)setLoading(false)})
    return()=>{active=false;clearTimeout(timeout);controller.abort()}
  },[query,refresh])
  const state=(data?.state??{}) as Row
  const cfg=(data?.configuration??{}) as Row
  const deferred=state.boundary_deferred as Row|undefined
  const timeline=(Array.isArray(data?.timeline)?data.timeline:[]) as Row[]
  return <section className="hilega-inline-audit" style={{marginTop:12,borderLeft:'3px solid #238b70',paddingLeft:12}}>
    <div className="panel-heading"><div><h3>E08 · Trade Audit Detail</h3><p>{tradeId?'Independent combined strategy — verified event reconstruction':'Existing native trade — matched E08 model'}. NIFTY spot points, not option premium; observation only.</p></div>{query&&<button disabled={loading} onClick={()=>setRefresh(n=>n+1)}>{loading?'Reading…':'Refresh audit'}</button>}</div>
    {!query&&<p>Exact entry boundary or trade identity unavailable; no E08 evidence has been associated.</p>}
    {loading&&<p role="status">Reading verified trailing history…</p>}
    {error&&<p role="alert">{error}. No unverified trailing values displayed.</p>}
    {data&&data.status!=='TRADE_AUDIT_AVAILABLE'&&<p>No E08 record for this exact trade. Historical prices and stops are not inferred.</p>}
    {data?.status==='TRADE_AUDIT_AVAILABLE'&&<>
      <p><b>{show(data.side)} · {stateLabel(state)}</b> · Profile {show(cfg.profile)} · verified ledger event {show(data.last_sequence)} · {show(data.trade_id)}</p>
      <div className="shadow-metrics hilega-dashboard-summary">
        <article><span>Entry / E08 reference</span><b>{show(data.entry_price)} / {show(state.reference_spot)}</b><small>Entry {time(data.entry_time)} IST</small></article>
        <article><span>Activation level</span><b>{show(state.activation_level)}</b><small>Arm {show(cfg.activation_points)} pts · trail {show(cfg.trailing_distance_points)} pts</small></article>
        <article><span>Last recorded spot</span><b>{show(state.current_spot)}</b><small>{time(state.last_spot_at)} IST</small></article>
        <article><span>Trailing stop</span><b>{show(state.trailing_stop)}</b><small>{stateLabel(state)}</small></article>
        <article><span>High / Low since reference</span><b>{show(state.highest)} / {show(state.lowest)}</b><small>MFE {show(state.favourable_excursion)} · MAE {show(state.adverse_excursion)}</small></article>
        <article><span>Modeled exit / reason</span><b>{show(data.modeled_exit_price)}</b><small>{time(data.modeled_exit_at)} · {label(data.exit_reason)}</small></article>
      </div>
      {deferred&&state.phase==='OPEN'&&state.block_reason==null&&<p role="status">Trailing stop crossed at {time(deferred.observed_at)} IST · waiting for candle {time(deferred.required_boundary)} IST and a fresh spot recheck. No exit recorded yet.</p>}
      {state.block_reason!=null&&<p role="status">Continuity block: {label(state.block_reason)}</p>}
      {data.baseline_open!==undefined&&<p>Original native owner: {data.baseline_open===true?'Still open':'Closed'} · {label(data.baseline_exit_reason)}</p>}
      <p>Last audit read {time(data.read_at)} IST · {data.live_confirmed===true?'Live service confirmed at read':'Live service not confirmed at read'}. Values are as of the last verified record, not a streaming quote.</p>
      <div className="shadow-table-scroll"><table className="shadow-table"><thead><tr>{['Event','Recorded time (IST)','Spot exchange time (IST)','Spot','MFE','Trailing stop','Status / reason'].map(x=><th key={x}>{x}</th>)}</tr></thead>
        <tbody>{timeline.map((r,i)=><tr key={show(r.sequence)+'-'+i}><td>{label(r.event)}</td><td>{time(r.processed_at)}</td><td>{time(r.exchange_at)}</td><td>{show(r.current_spot)}</td><td>{show(r.favourable_excursion)}</td><td>{show(r.trailing_stop)}</td><td>{stateLabel(r)}{r.reason!=null?' · '+label(r.reason):''}</td></tr>)}</tbody></table></div>
      {data.timeline_truncated===true&&<p>Showing first 10 and latest 490 of {show(data.timeline_count)} changes.</p>}
      <small>Missing recorded timestamps are shown as —. Modeled exits never imply broker fills.</small>
    </>}
  </section>
}
