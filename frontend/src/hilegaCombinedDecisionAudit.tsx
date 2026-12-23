import {Fragment,useEffect,useMemo,useState} from 'react'
import type {HilegaAudit} from './hilegaDecisionTable'
import E08TradeAudit from './hilegaE08TradeAudit'
import HilegaE08ValidationMonitor from './hilegaE08ValidationMonitor'
import HilegaCombinedCandleAudit,{completedCandleFor} from './hilegaCombinedCandleAudit'
import {combinedDecisionRows, type CombinedRow, type Json} from './hilegaCombinedDecisionRows'
import './hilegaDecisionTable.css'

const ROOT='/api/live-shadow/hilega-rsi-two-route/e08/combined-live/status'
export type CombinedStatusPoll={data:Json|null;err:string}
export function useE08CombinedStatus(enabled:boolean):CombinedStatusPoll{
  const [data,setData]=useState<Json|null>(null)
  const [err,setErr]=useState('')
  useEffect(()=>{
    setData(null);setErr('')
    if(!enabled)return
    let stopped=false,timer:ReturnType<typeof setTimeout>|undefined,request:AbortController|undefined
    const poll=async()=>{
      request=new AbortController()
      const timeout=setTimeout(()=>request?.abort(),8000)
      try{
        const r=await fetch(ROOT,{signal:request.signal,cache:'no-store'})
        if(!r.ok)throw Error('Combined status HTTP '+r.status)
        const x=await r.json()
        if(!stopped){setData(x);setErr('')}
      }catch(e){if(!stopped){setData(null);setErr(String(e))}}
      finally{clearTimeout(timeout);if(!stopped)timer=setTimeout(poll,1000)}
    }
    void poll()
    return()=>{stopped=true;request?.abort();if(timer)clearTimeout(timer)}
  },[enabled])
  return {data:enabled?data:null,err:enabled?err:''}
}
const when=(v:unknown)=>{
  if(typeof v!=='string')return '—'
  const d=new Date(v)
  return Number.isNaN(d.getTime())?'—':new Intl.DateTimeFormat('en-GB',{timeZone:'Asia/Kolkata',day:'2-digit',month:'2-digit',hour:'2-digit',minute:'2-digit',second:'2-digit',hourCycle:'h23'}).format(d)
}
const show=(x:unknown)=>x===null||x===undefined||x===''?'—':String(x)
const points=(v:number|null)=>v===null?'—':(v>0?'+':'')+v.toFixed(2)+' pts'
const price=(v:number|null)=>v===null?'—':v.toFixed(2)
const side=(r:CombinedRow)=>r.side==='CE'?'BULLISH':r.side==='PE'?'BEARISH':'FLAT'
const label=(r:CombinedRow)=>r.kind==='ENTRY'?side(r)+' ENTRY':r.kind==='ACTIVE'?'CONTINUE · '+side(r)+'_ACTIVE':
  r.kind==='EXIT'?side(r)+' EXIT · '+(r.reason.includes('E08_SPOT_TRAILING')?'E08 TRAILING':r.reason.replaceAll('_',' ')):
  r.kind==='UNPRICED_EXIT'?side(r)+' EXIT · UNPRICED':'NO ACTIVE TRADE'
export default function HilegaCombinedDecisionAudit({poll,reports,primaryOnly=false,historical=false}:{poll:CombinedStatusPoll;reports:HilegaAudit[];primaryOnly?:boolean;historical?:boolean}){
  const [filter,setFilter]=useState<'ALL'|'ENTRY'|'EXIT'|'ACTIVE'|'FLAT'>('ALL')
  const [expanded,setExpanded]=useState<string|null>(null)
  const {data,err}=poll
  const projected=useMemo(()=>combinedDecisionRows(data,reports,primaryOnly),[data,reports,primaryOnly])
  const model=!projected.error?data?.selected:null
  const trailing=model?.trailing_state
  const deferred=model?.boundary_deferred
  const rows=projected.rows.filter(r=>filter==='ALL'||r.kind===filter||(filter==='EXIT'&&r.kind==='UNPRICED_EXIT'))
  const count=projected.rows.filter(r=>r.kind==='EXIT'&&r.reason.includes('E08_SPOT_TRAILING')).length
  const candleAudits=historical&&Array.isArray(model?.decision_candle_audits)?model.decision_candle_audits:[]
  const auditFor=(at:string)=>candleAudits.find((a:Json)=>Date.parse(a.decision_time)===Date.parse(at))
  return <div className="hd-shell">
    {!historical&&primaryOnly&&<HilegaE08ValidationMonitor session={new Intl.DateTimeFormat('sv-SE',{timeZone:'Asia/Kolkata',year:'numeric',month:'2-digit',day:'2-digit'}).format(new Date())}/>}
    <div className="hd-toolbar"><strong>{historical?"Historical candle & intrabar decision audit":"Candle & intrabar decision audit"}</strong><span>{projected.rows.length} rows · {count} E08 exits</span>
      <label>Filter <select aria-label="Combined decision filter" value={filter} onChange={e=>setFilter(e.target.value as typeof filter)}>
        <option value="ALL">All events and candles</option><option value="ENTRY">Entries</option><option value="EXIT">Exits</option><option value="ACTIVE">Active candles</option><option value="FLAT">Flat candles</option>
      </select></label></div>
    <p>Session {show(data?.session)} · {historical?(data?.source==="RECORDED_PRIMARY_E08"?"Recorded integrated strategy":"Current E08 strategy replay from verified recorded inputs"):show(data?.status)} · Last model publication {when(data?.timestamp)} IST. Observation only.</p>
    {historical&&data?.chain_verified===true&&data?.decision_parity===true&&<p>Ledger hash chain and replay decision parity: PASS. Historical model points are not option P&amp;L or broker fills.</p>}
    {err&&<p role="alert" className="hd-warning">{err}</p>}
    {!data&&!err&&<p role="status">Reading combined strategy evidence…</p>}
    {data&&projected.error&&<p role="alert" className="hd-warning">{projected.error}</p>}
    {model&&<>
      <div className="shadow-metrics hilega-dashboard-summary">
        <article><span>{historical?"Final recorded owner":"Live shadow owner"}</span><b>{show(model.owner)}</b><small>{show(model.active_trade?.trade_id)}</small></article>
        <article><span>{historical?"Final E08 state":"Current E08 state"}</span><b>{model.owner==='NONE'?'FLAT':model.trailing_block_reason?'BLOCKED':deferred?'WAITING FOR CANDLE RECHECK':trailing?.active?'ARMED':'WAITING'}</b><small>{show(model.trailing_block_reason??(deferred?'Boundary '+when(deferred.required_boundary):'20-point arm / 20-point trail'))}</small></article>
        <article><span>{historical?"Final trail / Last recorded spot":"Trailing stop / Current spot"}</span><b>{show(trailing?.trail)} / {show(trailing?.current_spot)}</b><small>{historical?"Completed session only":"Current model only"}</small></article>
        <article><span>Closed modeled NIFTY points</span><b>{points(typeof model.net_modeled_nifty_points==='number'?model.net_modeled_nifty_points:null)}</b><small>{show(model.closed_trades)} closed · {count} E08 exits</small></article>
      </div>
      {data?.status==='SESSION_REVIEW_COMPLETE'&&data?.full_session_verified!==true&&<p role="status" className="hd-muted">Session review complete; strict full-session tape continuity was not certified. Recorded exits remain shown.</p>}
      <p className="hd-muted">Entry and exit rows use the recorded strategy events. In primary mode, candle context is from the same strategy engine. Exit points use the modeled exit price, not the next candle close or option premium. {historical?"Intrabar exits use the original verified trigger timestamps.":"Confirmed intrabar exits appear on the next status refresh (no additional candle wait)."}</p>
      {projected.contextWarning&&<p role="status" className="hd-warning">{projected.contextWarning}</p>}
      <div className="hd-scroll"><table className="hd-table hd-main"><thead><tr><th>Date / Time (IST)</th><th>Strategy rule / decision</th><th>NIFTY Δ from entry</th><th>Route</th><th>Recorded event / context</th><th>Audit</th></tr></thead>
      <tbody>{rows.map(r=>{
        const style=r.kind==='UNPRICED_EXIT'?'exit':r.kind.toLowerCase()
        const candleSummary=completedCandleFor(model,r.at)
        const candleAudit=auditFor(r.at)
        const canReadCandle=!!candleSummary&&(!historical||!!candleAudit)
        const tradeAudit=r.tradeId?<><p className="hd-muted">E08 trade {r.tradeId} · latest verified trade state, not an as-of-candle snapshot.</p><E08TradeAudit tradeId={r.tradeId}/></>:null
        return <Fragment key={r.key}><tr className={'hd-row hd-'+style}><td>{when(r.at)}</td><td><strong>{label(r)}</strong></td>
          <td><span className={r.points===null?'':r.points>=0?'hd-positive':'hd-negative'}>{points(r.points)}</span>
          {r.candle?<small style={{display:'block'}}>O {price(r.candle.open)} → C {price(r.candle.close)}</small>:
            r.kind==='EXIT'?<small style={{display:'block'}}>Entry {price(r.entryPrice)} → Exit {price(r.exitPrice)}</small>:
            r.entryPrice!==null?<small style={{display:'block'}}>Entry {price(r.entryPrice)}</small>:null}</td>
          <td>{show(r.route)}</td><td><span className={'hd-badge hd-'+style}>{r.kind==='EXIT'&&r.reason.includes('E08_SPOT_TRAILING')?'E08_SPOT_TRAILING':r.kind==='ACTIVE'||r.kind==='FLAT'?'CANDLE CONTEXT':r.reason.replaceAll('_',' ')}</span>{r.fillBasis&&<small style={{display:'block'}}>{r.fillBasis.replaceAll('_',' ')}</small>}</td>
          <td>{(canReadCandle||r.tradeId)?<button aria-expanded={expanded===r.key} onClick={()=>setExpanded(expanded===r.key?null:r.key)}>{expanded===r.key?'Hide audit':'View audit ▾'}</button>:'—'}</td></tr>
          {expanded===r.key&&(canReadCandle||r.tradeId)&&<tr className="hd-expanded"><td colSpan={6}><div className="hd-audit">
            {canReadCandle&&candleSummary?<HilegaCombinedCandleAudit key={data?.session+':'+r.key} session={data?.session} checkpoint={r.at} summary={candleSummary} historicalAudit={candleAudit}>
              {tradeAudit??<p className="hd-muted">E08: no active trade to trail for this row.</p>}
            </HilegaCombinedCandleAudit>:<><p className="hd-muted">Recorded intrabar or trade event; no completed-candle decision is attributed to this timestamp.</p>{tradeAudit}</>}
          </div></td></tr>}
        </Fragment>
      })}{!rows.length&&<tr><td colSpan={6}>No recorded events or eligible candle context for this selection.</td></tr>}</tbody></table></div>
    </>}
  </div>
}
