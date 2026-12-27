import {Fragment,useMemo,useState} from 'react'
import {simulatedEventRows,type Json,type Kind} from './hilegaSimulatedEventRows'
import './hilegaDecisionTable.css'

const show=(v:unknown):string=>v==null||v===''?'—':typeof v==='number'?v.toFixed(2):typeof v==='boolean'?v?'PASS':'FAIL':Array.isArray(v)?v.map(show).join(' · '):String(v)
const time=(v:string)=>new Date(v).toLocaleTimeString('en-IN',{timeZone:'Asia/Kolkata',hour:'2-digit',minute:'2-digit',second:'2-digit',hour12:false})
const name=(v:string)=>v.replaceAll('_',' ')
const isObject=(v:unknown):v is Json=>!!v&&typeof v==='object'&&!Array.isArray(v)
function Values({value}:{value:Json}){
  return <table className="hd-table"><tbody>{Object.entries(value).map(([k,v])=><tr key={k}><th style={{whiteSpace:'normal'}}>{name(k)}</th><td>{isObject(v)?<details><summary>{name(k)} details</summary><Values value={v}/></details>:Array.isArray(v)&&v.some(isObject)?<details><summary>{v.length} items</summary><pre>{JSON.stringify(v,null,2)}</pre></details>:typeof v==='boolean'?<span className={'hd-badge '+(v?'hd-pass':'hd-fail')}>{show(v)}</span>:show(v)}</td></tr>)}</tbody></table>
}
function CandleAudit({audit}:{audit:Json}){
  const frame=audit.frame??{}
  const fields=['open','high','low','close','ema10_high','ema10_low','ema30_high','ema30_low','rsi5','rsi9','rsi14','rsi21','rsi28','wma21_rsi9']
  return <>
    <h4>Completed candle · {show(frame.start)} → {time(audit.decision_time)} IST</h4>
    <p>Owner {audit.owner_before??'FLAT'} → {audit.owner_after??'FLAT'} · Modeled decision, not recorded live.</p>
    <div className="hd-cards">{fields.map(k=><article key={k}><span>{name(k).toUpperCase()}</span><b>{show(frame[k])}</b></article>)}</div>
    <div className="hd-cards">{['CE','PE'].map(side=>{
      const ev=audit.entry_evaluation?.[side]
      return <article key={side}><h4>{side} entry evaluation</h4>{isObject(ev)?<>
        <p>{show(ev.status)} · Route {show(ev.selected_route)} · RSI votes {show(ev.rsi_pass_count)}/5</p>
        <p>Blockers: {show(ev.blockers)||'None'}</p>
        {isObject(ev.checks)&&<><h4>Indicator checks</h4><Values value={ev.checks}/></>}
        {isObject(ev.route_checks)&&Object.entries(ev.route_checks).map(([route,checks])=><details key={route} open><summary>{route} · {ev.eligible_routes?.[route]===true?'QUALIFIED':ev.eligible_routes?.[route]===false?'NOT QUALIFIED':'Not evaluated'}</summary>{isObject(checks)&&<Values value={checks}/>}<p>Route blockers: {show(ev.route_blockers?.[route])||'None'}</p></details>)}
        <details><summary>Complete {side} entry evaluation</summary><Values value={ev}/></details>
      </>:<p>Not available.</p>}</article>
    })}</div>
    <h4>Route-owned exit checks</h4>{isObject(audit.exit_evaluation)?<Values value={audit.exit_evaluation}/>:<p>No exit evaluation at this boundary.</p>}
    <details><summary>Complete modeled candle evidence</summary><pre>{JSON.stringify(audit,null,2)}</pre></details>
  </>
}
export default function HilegaSimulatedEventAudit({data}:{data:Json}){
  const result=useMemo(()=>simulatedEventRows(data),[data])
  const [filter,setFilter]=useState<'ALL'|Kind>('ALL')
  const [expanded,setExpanded]=useState<string|null>(null)
  const visible=result.rows.filter(r=>filter==='ALL'||r.kind===filter)
  return <details className="panel">
    <summary>Full-session detailed modeled event audit</summary>
    <div className="hd-shell">
      <div className="hd-toolbar"><strong>Candle &amp; intrabar decision audit</strong><span>{result.rows.length} rows · {data.price_path} · {data.session_date}</span>
        <label>Filter <select aria-label="Modeled decision filter" value={filter} onChange={e=>setFilter(e.target.value as typeof filter)}><option value="ALL">All events and candles</option><option value="ENTRY">Entries</option><option value="EXIT">Exits</option><option value="ACTIVE">Active candles</option><option value="FLAT">Flat candles</option></select></label>
      </div>
      <p>Complete selected simulation, independent of the candle-by-candle cursor. Modeled E08 exits use the one-minute path timestamp, not a recorded exchange tick. No live data or recorded trade evidence substituted.</p>
      {result.error?<p role="alert" className="hd-warning">{result.error}</p>:<div className="hd-scroll"><table className="hd-table hd-main"><thead><tr><th>Time (IST)</th><th>Strategy rule / decision</th><th>NIFTY Δ from entry</th><th>Route</th><th>Modeled event / context</th><th>Audit</th></tr></thead><tbody>
      {visible.map(r=><Fragment key={r.key}><tr className={'hd-row hd-'+r.kind.toLowerCase()}><td>{time(r.at)}</td><td><strong>{r.side==='CE'?'BULLISH ':r.side==='PE'?'BEARISH ':''}{r.kind==='FLAT'?'NO ACTIVE TRADE':r.kind==='ACTIVE'?'CONTINUE':r.kind}</strong></td>
      <td><span className={r.points===null?'':r.points>=0?'hd-positive':'hd-negative'}>{r.points===null?'—':show(r.points)+' pts'}</span><small style={{display:'block'}}>{r.kind==='EXIT'?'Entry '+show(r.entry)+' → Exit '+show(r.exit):r.kind==='ENTRY'?'Entry '+show(r.entry):'O '+show(r.open)+' → C '+show(r.close)}</small></td>
      <td>{show(r.route)}</td><td>{name(r.reason)}{r.basis&&<small style={{display:'block'}}>{name(r.basis)}</small>}</td><td><button aria-expanded={expanded===r.key} onClick={()=>setExpanded(expanded===r.key?null:r.key)}>{expanded===r.key?'Hide audit':'View audit ▾'}</button></td></tr>
      {expanded===r.key&&<tr className="hd-expanded"><td colSpan={6}><div className="hd-audit">{r.audit?<CandleAudit audit={r.audit}/>:r.trade?<><h4>Modeled E08 20/20 intraminute exit</h4><p>Only the returned modeled trade evidence is available; no exact tick, level-by-level trail history or native candle decision is asserted.</p><Values value={r.trade}/></>:<p>Audit evidence unavailable.</p>}{r.event&&<details><summary>Modeled boundary event</summary><Values value={r.event}/></details>}</div></td></tr>}
      </Fragment>)}
      {!visible.length&&<tr><td colSpan={6}>No events for this filter.</td></tr>}
      </tbody></table></div>}
    </div>
  </details>
}
