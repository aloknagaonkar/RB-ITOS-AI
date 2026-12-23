import {useEffect,useState,type ReactNode} from 'react'
import type {Json} from './hilegaCombinedDecisionRows'
import {requestVerifiedAudit} from './hilegaVerifiedAuditRequest'

const ROOT='/api/live-shadow/hilega-rsi-two-route/e08/combined-live/candle-audit'
const record=(v:unknown):v is Json=>!!v&&typeof v==='object'&&!Array.isArray(v)
const name=(s:string)=>s.replaceAll('_',' ')
const show=(v:unknown):string=>v==null?'—':typeof v==='number'?Number.isInteger(v)?String(v):v.toFixed(2):
  typeof v==='boolean'?v?'Yes':'No':Array.isArray(v)?v.map(show).join(', ')||'None':String(v)
const when=(v:unknown)=>typeof v==='string'&&Number.isFinite(Date.parse(v))?
  new Intl.DateTimeFormat('en-GB',{timeZone:'Asia/Kolkata',day:'2-digit',month:'2-digit',hour:'2-digit',minute:'2-digit',second:'2-digit',hourCycle:'h23'}).format(new Date(v))+' IST':'—'
const equalTime=(a:unknown,b:string)=>typeof a==='string'&&Number.isFinite(Date.parse(a))&&Date.parse(a)===Date.parse(b)

export function completedCandleFor(model:Json|null|undefined, checkpoint:string):Json|undefined{
  return Array.isArray(model?.decision_candles)?model.decision_candles.find((c:Json)=>equalTime(c.checkpoint,checkpoint)):undefined
}
export function verifiedCandleResponse(value:unknown,session:string,checkpoint:string,summary:Json):value is Json{
  if(!record(value)||value.status!=='CANDLE_AUDIT_AVAILABLE'||value.source!=='PRIMARY_VERIFIED_EVENT_LEDGER'||
     value.session!==session||value.chain_verified!==true||value.observation_only!==true||
     value.execution_enabled!==false||value.broker_orders_sent!==false||!equalTime(value.checkpoint,checkpoint)||
     !record(value.audit)||!equalTime(value.audit.decision_time,checkpoint)||!record(value.audit.frame)||
     !record(value.audit.entry_evaluation?.CE)||!record(value.audit.entry_evaluation?.PE)||
     !Array.isArray(value.audit.events))return false
  return value.audit.frame.open===summary.open&&value.audit.frame.close===summary.close&&
    value.audit.owner_after===summary.owner_after
}

function Values({values,checks=false}:{values:Json;checks?:boolean}){
  return <table className="hd-table"><tbody>{Object.entries(values).map(([k,v])=>
    <tr key={k}><th style={{whiteSpace:'normal'}}>{name(k)}</th><td>
      {record(v)?<Values values={v} checks={checks}/>:Array.isArray(v)&&v.some(record)?
        <details><summary>{v.length} recorded items</summary><pre>{JSON.stringify(v,null,2)}</pre></details>:
        checks&&typeof v==='boolean'?<span className={'hd-badge '+(v?'hd-pass':'hd-fail')}>{v?'PASS':'FAIL'}</span>:show(v)}
    </td></tr>)}</tbody></table>
}

function Entry({side,ev}:{side:'CE'|'PE';ev:Json}){
  const blockers=Array.isArray(ev.blockers)?ev.blockers:[]
  const routes=record(ev.route_checks)?Object.entries(ev.route_checks):[]
  return <article>
    <h4>{side==='CE'?'CE · Bullish':'PE · Bearish'} entry evaluation</h4>
    <p><b>{show(ev.status)}</b> · Route {show(ev.selected_route)} · RSI votes {show(ev.rsi_pass_count)}/5</p>
    <p><b>Entry blockers:</b> {blockers.length?blockers.map(name).join(' · '):'None recorded'}</p>
    {record(ev.candle_strength)&&<Values values={ev.candle_strength}/>}
    {ev.current_entry_checks_not_applicable===true&&<p className="hd-muted">Current RSI entry checks are informational for the Old Hilega in-zone route.</p>}
    {record(ev.checks)&&<><h4>Indicator checks</h4><Values values={ev.checks} checks/></>}
    {routes.map(([route,gates])=><details key={route} open><summary>{route} · {ev.eligible_routes?.[route]===true?'QUALIFIED':ev.eligible_routes?.[route]===false?'NOT QUALIFIED':'Not evaluated'}</summary>
      {record(gates)&&<Values values={gates} checks/>}
      <p>Route blockers: {show(ev.route_blockers?.[route])}</p></details>)}
    {['moderate_entry_strength','policy_strength60','confirmation_audit','policy_zone_followup','old_hilega_in_zone'].map(k=>record(ev[k])&&
       <details key={k}><summary>{name(k)}</summary><Values values={ev[k]}/></details>)}
  </article>
}

export function CandleDetails({audit,inputs,source}:{audit:Json;inputs?:Json;source:string}){
  const frame=audit.frame??{}
  const fields=['open','high','low','close','ema10_high','ema10_low','ema30_high','ema30_low','rsi5','rsi9','rsi14','rsi21','rsi28','wma21_rsi9']
  return <section>
    <h3>Strategy · Candle Decision Audit</h3>
    <p>{when(frame.start)} → {when(audit.decision_time)} · {source}</p>
    <div className="hd-cards"><article><b>Ownership before / after</b><span>{show(audit.owner_before??'FLAT')} → {show(audit.owner_after??'FLAT')}</span>
      <span>Exit policy before / after: {show(audit.exit_policy_owner_before)} → {show(audit.exit_policy_owner_after)}</span></article>
      <article><b>Recorded decision events</b>{audit.events?.length?audit.events.map((e:Json,i:number)=><span key={i}>{show(e.event)} · {show(e.side)} · {show(e.fill)} · {show(e.route_name??e.reasons)}</span>):<span>No entry or exit event at this candle</span>}</article>
      {inputs&&<article><b>E08 feed at candle decision</b><span>{inputs.feed_ready===true?'READY':inputs.feed_ready===false?'NOT READY':'Unknown'}</span><span>Processed {when(inputs.processed_at)}</span><span>Recovered candle: {show(inputs.recovered)}</span><span>Prior accepted spot age: {show(inputs.prior_accepted_spot_age_seconds)} s</span><small>Individual readiness gate results were not recorded.</small></article>}
    </div>
    <h4>Completed candle and indicators</h4><div className="hd-cards">{fields.map(k=><article key={k}><span>{name(k).toUpperCase()}</span><b>{show(frame[k])}</b></article>)}</div>
    <div className="hd-cards">{(['CE','PE'] as const).map(side=>record(audit.entry_evaluation?.[side])&&<Entry key={side} side={side} ev={audit.entry_evaluation[side]}/>)}</div>
    <h4>Existing route-owned exit checks</h4>
    {record(audit.exit_evaluation)?<><p className="hd-muted">Boolean values are recorded conditions, not an independent exit decision. The route-owned exit and recorded events determine the outcome.</p><Values values={audit.exit_evaluation}/></>:<p>Not applicable: no position was owned before this completed candle.</p>}
    {record(audit.old_hilega_audit)&&<details><summary>Old Hilega directional confirmation evidence</summary><Values values={audit.old_hilega_audit}/></details>}
    <details><summary>Complete recorded candle evidence</summary><pre>{JSON.stringify(audit,null,2)}</pre></details>
  </section>
}

export default function HilegaCombinedCandleAudit({session,checkpoint,summary,historicalAudit,children}:{
  session:string;checkpoint:string;summary:Json;historicalAudit?:Json;children?:ReactNode
}){
  const [result,setResult]=useState<Json|null>(null)
  const [error,setError]=useState('')
  const [attempt,setAttempt]=useState(0)
  const {open,close,owner_after}=summary
  useEffect(()=>{
    if(historicalAudit)return
    let active=true
    const controller=new AbortController()
    const timeout=setTimeout(()=>controller.abort(),30000)
    setResult(null);setError('')
    requestVerifiedAudit(ROOT+'?'+new URLSearchParams({session,checkpoint}),controller.signal)
      .then(v=>{if(!verifiedCandleResponse(v,session,checkpoint,{open,close,owner_after}))throw Error('Exact candle evidence did not match the published decision');if(active)setResult(v)})
      .catch(e=>{if(active)setError(String(e))}).finally(()=>clearTimeout(timeout))
    return()=>{active=false;clearTimeout(timeout);controller.abort()}
  },[session,checkpoint,open,close,owner_after,historicalAudit,attempt])
  const audit=historicalAudit??result?.audit
  return <div>
    {audit?<CandleDetails audit={audit} inputs={result?.boundary_inputs} source={historicalAudit?'Verified historical engine decision':'Verified primary ledger · as of this candle'}/>:
      error?<div role="alert" className="hd-warning">{error}. No reference-strategy details substituted. <button onClick={()=>setAttempt(n=>n+1)}>Retry candle audit</button></div>:
      <p role="status">Reading verified decision for this candle…</p>}
    {/* The two ledger reads share one bounded reader slot. Do not fire the
        E08 full trade reconstruction concurrently with the candle request. */}
    {(audit||error)&&children}
  </div>
}
