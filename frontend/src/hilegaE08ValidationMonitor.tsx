import {useEffect,useState} from 'react'
import type {Json} from './hilegaCombinedDecisionRows'

const ROOT='/api/live-shadow/hilega-rsi-two-route/e08/combined-live/monitor-status'
const show=(x:unknown)=>x==null?'—':String(x).replaceAll('_',' ')
const when=(x:unknown)=>typeof x==='string'&&Number.isFinite(Date.parse(x))?
 new Intl.DateTimeFormat('en-GB',{timeZone:'Asia/Kolkata',hour:'2-digit',minute:'2-digit',second:'2-digit',hourCycle:'h23'}).format(new Date(x))+' IST':'—'
export function monitorResponse(value:unknown,session:string):value is Json{
 if(!value||typeof value!=='object')return false
 const x=value as Json
 return x.session===session&&x.observation_only===true&&x.execution_enabled===false&&x.broker_orders_sent===false&&typeof x.status==='string'
}
export default function HilegaE08ValidationMonitor({session}:{session:string}){
 const [result,setResult]=useState<{session:string;data:Json}|null>(null)
 const [error,setError]=useState('')
 useEffect(()=>{
  setResult(null);setError('')
  if(!session)return
  let stopped=false,timer:ReturnType<typeof setTimeout>|undefined,controller:AbortController|undefined
  const poll=async()=>{
   controller=new AbortController()
   const timeout=setTimeout(()=>controller?.abort(),8000)
   try{
    const r=await fetch(ROOT+'?'+new URLSearchParams({session}),{signal:controller.signal,cache:'no-store'})
    if(!r.ok)throw Error('Monitor HTTP '+r.status)
    const value=await r.json()
    if(!monitorResponse(value,session))throw Error('Monitor identity unavailable')
    if(!stopped){setResult({session,data:value});setError('')}
   }catch(e){if(!stopped){setResult(null);setError(String(e))}}
   finally{clearTimeout(timeout);if(!stopped)timer=setTimeout(poll,20000)}
  }
  void poll()
  return()=>{stopped=true;controller?.abort();if(timer)clearTimeout(timer)}
 },[session])
 const data=result?.session===session?result.data:null
 const available=data?.status==='MONITOR_AVAILABLE'?data:null
 const t=available?.current_validation??null
 const mfe=t?.favourable_excursion==null?null:Number(t.favourable_excursion)
 const pct=mfe!==null&&Number.isFinite(mfe)?Math.min(100,Math.max(0,mfe/20*100)):null
 return <section className="hilega-inline-audit" style={{margin:'12px 0',borderLeft:'3px solid #238b70',paddingLeft:12}}>
  <div className="panel-heading"><div><h3>E08 · Live validation &amp; monitoring</h3><p>Read-only monitor · 20-point activation / 20-point trailing · last check {when(data?.checked_at)}</p></div></div>
  {error&&<p className="hd-warning" role="alert">{error}. No unverified monitor values shown.</p>}
  {!error&&!data&&<p role="status">Reading monitor publication…</p>}
  {data&&!available&&<p role="status" className="hd-muted">{show(data.status)}. No current monitor values available.</p>}
  {available&&<>
   <div className="shadow-metrics hilega-dashboard-summary">
    <article><span>Spot feed</span><b>{available.spot_ready===true?'READY':available.spot_ready===false?'NOT READY':'UNKNOWN'}</b><small>{show(available.health)}</small></article>
    <article><span>Current E08 validation</span><b>{t?(t.phase==='REFERENCE_CAPTURED'?'WAITING FOR ACTIVATION':show(t.phase)):'NO ACTIVE TRADE'}</b><small>{t?show(t.trade_id):'Awaiting next entry'}</small></article>
    <article><span>Verified CE exits</span><b>{show(available.verified_exit_counts?.CE)}</b><small>Verified event replay</small></article>
    <article><span>Verified PE exits</span><b>{show(available.verified_exit_counts?.PE)}</b><small>Verified event replay</small></article>
   </div>
   {t&&<><div className="hd-cards">
    <article><span>Reference spot</span><b>{show(t.reference_spot)}</b></article>
    <article><span>Activation level</span><b>{show(t.activation_level)}</b></article>
    <article><span>Favourable excursion</span><b>{show(t.favourable_excursion)}{t.favourable_excursion!=null?' pts':''}</b></article>
    <article><span>Trailing stop</span><b>{show(t.trailing_stop)}</b><small>Latest spot {show(t.current_spot)} · {when(t.last_spot_at)}</small></article>
   </div>
   {pct!==null&&<div style={{margin:'8px 0'}}><label>Activation progress · {pct.toFixed(1)}% <progress max={100} value={pct} style={{width:'100%',accentColor:'#238b70'}}/></label></div>}
   {t.block_reason&&<p className="hd-warning" role="status">Continuity block: {show(t.block_reason)}</p>}
   {t.validation_issue&&<p className="hd-warning" role="alert">Validation review: {show(t.validation_issue)}</p>}
   <p className="hd-muted">Trade audit chain: {t.audit_chain_verified===true?'Verified':'Awaiting verification'}.</p></>}
   <p className="hd-muted">Closed audits pending: {show(available.closed_audits_pending)} · Trades requiring review: {show(available.review_required_count)}. Full-session continuity: {available.full_session_continuity_verified===true?'Verified':'Not certified'}.</p>
  </>}
 </section>
}
