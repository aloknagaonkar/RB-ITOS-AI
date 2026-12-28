import {useState,Fragment} from 'react'
import {istDay,nativeCandleRows,nativeEvidenceLabel,nativeDecisionKind,filterNativeDecisions,type NativeAuditFilter} from './hilegaNativeCandleRows'
import './hilegaDecisionTable.css'

type Json=Record<string,any>
const value=(v:unknown)=>v===null||v===undefined||v===''?'—':String(v)
const number=(v:unknown)=>typeof v==='number'&&Number.isFinite(v)?v.toFixed(2):'—'
const time=(v:string)=>new Date(v).toLocaleTimeString('en-GB',{timeZone:'Asia/Kolkata',hour12:false,hour:'2-digit',minute:'2-digit',second:'2-digit'})
export default function HilegaNativeCandleAudit({feed,updatedAt,error,embedded=false}:{feed:Json|null;updatedAt:string|null;error:string;embedded?:boolean}){
  const [expanded,setExpanded]=useState<string|null>(null)
  const [filter,setFilter]=useState<NativeAuditFilter>("ALL")
  const day=istDay(new Date())
  const rows=nativeCandleRows(feed,day)
  const visible=filterNativeDecisions(rows,filter)
  return <section className={embedded?"hd-shell":"panel shadow-panel"}>
    <div className="panel-heading"><div><h2>Candle decision audit · HILEGA V1.5.0</h2>
      <p>{day} IST · Independent of E08 20/20. Native decisions only; no E08 exit or broker fill is inferred.</p></div>
      <span className="pill teal">OBSERVATION ONLY</span></div>
    <p className="hd-muted">{rows.length} decisions · Latest decision {rows.length?time(rows[0].decision_timestamp):'—'} IST · Last successful fetch {updatedAt&&istDay(new Date(updatedAt))===day?time(updatedAt):'—'} IST. Recovered rows are distinguished from original live decisions. Journal-chain verification is not claimed by this fast view.</p>
    {error&&<p className="hd-warning" role="alert">Native audit refresh failed: {error}. Any retained rows are last fetched evidence.</p>}
    <div className="hd-toolbar"><strong>{visible.length} / {rows.length} candle decisions</strong><label>Filter <select aria-label="Native candle filter" value={filter} onChange={e=>setFilter(e.target.value as NativeAuditFilter)}><option value="ALL">All candles</option><option value="ENTRY">Entries</option><option value="EXIT">Exits</option><option value="ACTIVE">Active candles</option><option value="FLAT">Flat candles</option></select></label></div>
    {!rows.length?<p role="status">No matching native V1.5.0 decision evidence for today's session yet.</p>:<div className="hd-scroll"><table className="hd-table hd-main">
      <thead><tr><th>Decision IST</th><th>NIFTY O / H / L / C</th><th>Owner before → after</th><th>Action</th><th>Accepted / suppressed</th><th>Evidence</th><th>Audit</th></tr></thead>
      <tbody>{visible.map((r:Json)=>{
        const key=r.decision_timestamp
        const kind=nativeDecisionKind(r).toLowerCase()
        return <Fragment key={key}><tr className={'hd-row hd-'+kind}>
          <td>{time(r.decision_timestamp)}</td><td>{[r.open,r.high,r.low,r.close].map(number).join(' / ')}</td>
          <td>{value(r.owner_before)} → {value(r.owner_after)}</td><td>{value(r.action)}</td>
          <td>{value(r.accepted_events)} / {value(r.suppressed_events)}</td><td>{nativeEvidenceLabel(r)}</td>
          <td><button aria-expanded={expanded===key} onClick={()=>setExpanded(expanded===key?null:key)}>{expanded===key?'Hide audit':'View audit ▾'}</button></td></tr>
          {expanded===key&&<tr className="hd-expanded"><td colSpan={7}><div className="hd-audit">
            <h4>Native decision evidence · {time(r.decision_timestamp)}</h4>
            <p>RSI9 {number(r.rsi9)} · EMA3 RSI {number(r.ema3_rsi)} · WMA21 RSI {number(r.wma21_rsi)}</p>
            {Array.isArray(r.strategy_steps)&&r.strategy_steps.length>0&&<table><thead><tr><th>Rule</th><th>Status</th><th>Value</th><th>Requirement / explanation</th></tr></thead><tbody>{r.strategy_steps.map((s:Json,j:number)=><tr key={j}><td>{value(s.label)}</td><td>{value(s.status)}</td><td>{value(s.value)}</td><td>{value(s.requirement)} · {value(s.explanation)}</td></tr>)}</tbody></table>}
            <details><summary>Complete source decision row</summary><pre style={{whiteSpace:'pre-wrap',overflowWrap:'anywhere'}}>{JSON.stringify(r,null,2)}</pre></details>
          </div></td></tr>}
        </Fragment>
      })}{!visible.length&&<tr><td colSpan={7}>No candle decisions match this filter.</td></tr>}</tbody>
    </table></div>}
  </section>
}
