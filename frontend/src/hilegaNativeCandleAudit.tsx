import {useState,Fragment} from 'react'
import {istDay,nativeCandleRows,nativeEvidenceLabel,nativeDecisionKind,filterNativeDecisions,nativeAuditDetail,type NativeAuditFilter} from './hilegaNativeCandleRows'
import './hilegaDecisionTable.css'

type Json=Record<string,any>
const value=(v:unknown)=>v===null||v===undefined||v===''?'—':typeof v==='object'?JSON.stringify(v):String(v)
const number=(v:unknown)=>typeof v==='number'&&Number.isFinite(v)?v.toFixed(2):'—'
const time=(v:unknown)=>typeof v==='string'&&Number.isFinite(Date.parse(v))?new Date(v).toLocaleTimeString('en-GB',{timeZone:'Asia/Kolkata',hour12:false,hour:'2-digit',minute:'2-digit',second:'2-digit'}):'—'
const status=(v:unknown)=>v==='PASS'?'PASS':v==='FAIL'?'FAIL':'INFO'
const frameFields=[['close','Close'],['rsi5','RSI 5'],['rsi9','RSI 9'],['rsi14','RSI 14'],['rsi21','RSI 21'],['rsi28','RSI 28'],['wma21_rsi9','WMA 21 (RSI 9)'],['ema10_high','EMA 10 high'],['ema10_low','EMA 10 low'],['ema30_high','EMA 30 high'],['ema30_low','EMA 30 low']]
function Detail({row}:{row:Json}){
  const detail=nativeAuditDetail(row)
  return <div className="hd-audit">
    <h4>Recorded strategy evaluation · {time(row.decision_timestamp)} IST</h4>
    <div className="hd-cards">
      <article><strong>Decision</strong><span>{value(row.action)}</span><span>{value(row.owner_before)} → {value(row.owner_after)}</span><span>{nativeEvidenceLabel(row)}</span></article>
      <article><strong>Recorded checks</strong><span>{detail.stepCount} steps · {detail.counts.pass} pass · {detail.counts.fail} fail · {detail.counts.info} info</span><span>Individual checks, not a combined entry score.</span></article>
      <article><strong>Native exit evaluation</strong><span>{detail.exit?value(detail.exit.exit_policy_owner??'Recorded route-owned exit'):'No exit evaluation recorded'}</span><span>{detail.exit?value(detail.exit.action):'—'}</span><span>E08 20/20 unavailable in this native evidence.</span></article>
    </div>
    <h4>Recorded entry evaluations &amp; indicator frames</h4>
    {detail.evaluations.length?<div className="hd-cards">{detail.evaluations.map((c,i)=>{
      const f=c.frame&&typeof c.frame==='object'?c.frame:null
      const old=c.old_hilega_in_zone
      return <article key={i}>
        <strong>{c.direction==='BULLISH'?'CE · Bullish':c.direction==='BEARISH'?'PE · Bearish':value(c.direction??c.side)}</strong>
        <span>Status: {value(c.status)} · Route: {value(c.selected_route??c.route_name)}</span>
        <span>Blockers / reasons: {value(c.blockers??c.reasons)}</span>
        {old&&<span>Old Hilega in-zone: {value(old.confirmed)} · Zones: {value(old.zones)}</span>}
        {f?<><span className="hd-muted">Recorded evaluation frame · start {time(f.start??f.candle_label)} · available {time(f.available_at)} IST. May refer to a signal candle rather than the decision candle.</span>
          <div className="hd-scroll"><table className="hd-table"><tbody>{frameFields.map(([k,label])=><tr key={k}><td>{label}</td><td>{number(f[k])}</td></tr>)}</tbody></table></div></>:<span className="hd-muted">Indicator frame not recorded in this evaluation.</span>}
      </article>
    })}</div>:<p>No directional entry evaluations recorded.</p>}
    {detail.groups.map(group=><details key={group.name} open={group.steps.length>0&&group.name.startsWith('Exit')}>
      <summary>{group.name} · {group.steps.length} checks</summary>
      {group.steps.length?<div className="hd-scroll"><table className="hd-table"><thead><tr><th>Rule</th><th>Status</th><th>Recorded value</th><th>Requirement / explanation</th></tr></thead><tbody>{group.steps.map((s,j)=><tr key={j}><td>{s.label}</td><td><span className={'hd-badge hd-'+status(s.status).toLowerCase()}>{status(s.status)}</span></td><td>{value(s.value)}</td><td>{value(s.requirement)}{s.explanation?' · '+value(s.explanation):''}</td></tr>)}</tbody></table></div>:<p>No steps recorded for this group.</p>}
    </details>)}
    <h4>Recorded entry and exit events</h4>
    {detail.events.length?<div className="hd-scroll"><table className="hd-table"><thead><tr><th>Event IST</th><th>Event</th><th>Route</th><th>Entry spot</th><th>Exit / event spot</th><th>Recorded points</th><th>Exit reason</th></tr></thead><tbody>{detail.events.map((e,i)=><tr key={i}><td>{time(e.event_time)}</td><td>{value(e.event_type)}</td><td>{value(e.route_name)}</td><td>{number(e.entry_price)}</td><td>{number(e.price)}</td><td>{number(e.points)}</td><td>{value(e.exit_reason)}</td></tr>)}</tbody></table></div>:<p>No entry or exit event recorded for this candle.</p>}
    <details><summary>Complete source decision row</summary><pre style={{whiteSpace:'pre-wrap',overflowWrap:'anywhere'}}>{JSON.stringify(row,null,2)}</pre></details>
  </div>
}
export default function HilegaNativeCandleAudit({feed,updatedAt,error,embedded=false}:{feed:Json|null;updatedAt:string|null;error:string;embedded?:boolean}){
  const [expanded,setExpanded]=useState<string|null>(null)
  const [filter,setFilter]=useState<NativeAuditFilter>("ALL")
  const day=istDay(new Date())
  const rows=nativeCandleRows(feed,day)
  const visible=filterNativeDecisions(rows,filter)
  return <section className={embedded?"hd-shell":"panel shadow-panel"}>
    <div className="panel-heading"><div><h2>Detailed candle decision audit · HILEGA V1.5.0</h2>
      <p>{day} IST · Recorded native decisions. E08 20/20 intrabar evidence is separate; no E08 exit or broker fill is inferred.</p></div>
      <span className="pill teal">OBSERVATION ONLY</span></div>
    <p className="hd-muted">{rows.length} decisions · Latest decision {rows.length?time(rows[0].decision_timestamp):'—'} IST · Last successful fetch {updatedAt&&istDay(new Date(updatedAt))===day?time(updatedAt):'—'} IST. Recovered rows are distinguished from original live decisions. Journal-chain verification is not claimed by this fast view.</p>
    {error&&<p className="hd-warning" role="alert">Native audit refresh failed: {error}. Any retained rows are last fetched evidence.</p>}
    <div className="hd-toolbar"><strong>{visible.length} / {rows.length} candle decisions</strong><label>Filter <select aria-label="Native candle filter" value={filter} onChange={e=>setFilter(e.target.value as NativeAuditFilter)}><option value="ALL">All candles</option><option value="ENTRY">Entries</option><option value="EXIT">Exits</option><option value="ACTIVE">Active candles</option><option value="FLAT">Flat candles</option></select></label></div>
    {!rows.length?<p role="status">No matching native V1.5.0 decision evidence for today's session yet.</p>:<div className="hd-scroll"><table className="hd-table hd-main">
      <thead><tr><th>Decision IST</th><th>NIFTY O / H / L / C</th><th>Owner before → after</th><th>Action</th><th>Accepted / suppressed</th><th>Evidence</th><th>Audit</th></tr></thead>
      <tbody>{visible.map((r:Json)=>{
        const key=r.decision_timestamp
        const kind=nativeDecisionKind(r).toLowerCase()
        const d=nativeAuditDetail(r)
        return <Fragment key={key}><tr className={'hd-row hd-'+kind}>
          <td>{time(r.decision_timestamp)}</td><td>{[r.open,r.high,r.low,r.close].map(number).join(' / ')}</td>
          <td>{value(r.owner_before)} → {value(r.owner_after)}</td><td><strong>{value(r.action)}</strong></td>
          <td>{value(r.accepted_events)} / {value(r.suppressed_events)}</td><td>{nativeEvidenceLabel(r)}</td>
          <td><button aria-expanded={expanded===key} onClick={()=>setExpanded(expanded===key?null:key)}>{expanded===key?'Hide audit':'View '+d.stepCount+' checks ▾'}</button></td></tr>
          {expanded===key&&<tr className="hd-expanded"><td colSpan={7}><Detail row={r}/></td></tr>}
        </Fragment>
      })}{!visible.length&&<tr><td colSpan={7}>No candle decisions match this filter.</td></tr>}</tbody>
    </table></div>}
  </section>
}
