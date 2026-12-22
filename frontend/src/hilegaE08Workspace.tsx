import {Fragment,useEffect,useState} from 'react'
import E08TradeAudit from './hilegaE08TradeAudit'
import type {CombinedStatusPoll} from './hilegaCombinedDecisionAudit'
const ROOT='/api/live-shadow/hilega-rsi-two-route/e08'
type Json=Record<string,unknown>
const show=(v:unknown)=>v===null||v===undefined?'—':String(v)
function localDate(){return new Intl.DateTimeFormat('en-CA',{timeZone:'Asia/Kolkata',year:'numeric',month:'2-digit',day:'2-digit'}).format(new Date())}
function CombinedLiveStrategy({poll}:{poll:CombinedStatusPoll}){
  const [expanded,setExpanded]=useState<string|null>(null)
  const {data,err}=poll
  const selected=data?.selected as Json|undefined
  const trade=selected?.active_trade as Json|undefined
  const trailing=selected?.trailing_state as Json|undefined
  const deferred=selected?.boundary_deferred as Json|undefined
  const rows:Json[]=[...(Array.isArray(selected?.trades)?selected.trades:[]) as Json[],
    ...((Array.isArray(selected?.unpriced_exits)?selected.unpriced_exits:[]) as Json[]).map(r=>({...r,exit_time:r.at,exit_reasons:r.reason}))]
  const comparisons=data?.comparators as Record<string,Json>|undefined
  const metrics=[['Hilega + E08 20/20',selected],['Existing Hilega',comparisons?.legacy],['Hilega + E08 40/20',comparisons?.['combined-40-20']]] as const
  return <section className="panel" style={{borderLeft:'3px solid #238b70'}}>
    <h2>Hilega Live Shadow · Combined strategy</h2>
    <p><b>Existing entry and exit rules + E08 20/20</b> · Observation-only model · {show(data?.status??'Connecting')}</p>
    <p>Independent validation owner. A fresh qualifying entry can follow a modeled E08 exit. Original native and option audit remain separate; no broker orders or option fills are generated.</p>
    {err&&<p role="alert">{err}</p>}
    {data?.status==='SESSION_REVIEW_COMPLETE'?<p role="status">Session review complete.</p>:data?.enabled!==true&&<p role="status">Not confirmed active{data?.failure?': '+show(data.failure):''}.</p>}
    {selected&&<>
      <div className="shadow-metrics hilega-dashboard-summary">
        <article><span>Validation trade owner</span><b>{show(selected.owner)}</b><small>{show(trade?.trade_id)}</small></article>
        <article><span>E08 trailing</span><b>{selected.trailing_block_reason?'BLOCKED':deferred?'WAITING FOR CANDLE':trailing?.active?'ARMED':'WAITING'}</b><small>{show(selected.trailing_block_reason??(deferred?'Fresh spot recheck after candle '+show(deferred.required_boundary):'20-point arm / 20-point trail'))}</small></article>
        <article><span>Reference / Current NIFTY</span><b>{show(trailing?.entry_spot)} / {show(trailing?.current_spot)}</b><small>Trailing level {show(trailing?.trail)}</small></article>
        <article><span>Closed modeled trades</span><b>{show(selected.closed_trades)}</b><small>E08 exits {show(selected.e08_exits)}</small></article>
      </div>
      <p>Session {show(data?.session)} · Spot ready {data?.spot_ready===true?'YES':'NO'} · Last candle {show(selected.last_boundary)} · Updated {show(data?.timestamp)}</p>
      <div style={{overflowX:'auto'}}><table><thead><tr><th>Strategy</th><th>Owner</th><th>Closed trades</th><th>E08 exits</th><th>Modeled NIFTY points</th></tr></thead>
      <tbody>{metrics.map(([label,m])=><tr key={label}><td>{label}</td><td>{show(m?.owner)}</td><td>{show(m?.closed_trades)}</td><td>{show(m?.e08_exits)}</td><td>{show(m?.net_modeled_nifty_points)}</td></tr>)}</tbody></table></div>
      {typeof trade?.trade_id==='string'&&<><button onClick={()=>setExpanded(expanded===trade.trade_id?null:String(trade.trade_id))}>{expanded===trade.trade_id?'Hide trade audit':'Active trade audit ▾'}</button>{expanded===trade.trade_id&&<E08TradeAudit tradeId={trade.trade_id}/>}</>}
      {rows.length>0&&<div style={{overflowX:'auto'}}><h3>Combined 20/20 trade history</h3><table><thead><tr>{['Trade','Side','Entry time','Entry spot','Exit time','Exit spot','NIFTY points','Exit reason','Audit'].map(x=><th key={x}>{x}</th>)}</tr></thead><tbody>{rows.map((r,i)=><Fragment key={show(r.trade_id??i)}><tr>{[r.trade_id,r.side,r.entry_time,r.entry_price,r.exit_time,r.exit_price,r.points,r.exit_reasons].map((v,j)=><td key={j}>{show(v)}</td>)}<td><button onClick={()=>setExpanded(expanded===r.trade_id?null:String(r.trade_id))}>{expanded===r.trade_id?'Hide':'Audit ▾'}</button></td></tr>{expanded===r.trade_id&&typeof r.trade_id==='string'&&<tr><td colSpan={9}><E08TradeAudit tradeId={r.trade_id}/></td></tr>}</Fragment>)}</tbody></table></div>}
    </>}
  </section>
}
function NativeMatchedShadow(){
  const [expanded,setExpanded]=useState<string|null>(null)
  const [data,setData]=useState<Json|null>(null)
  const [err,setErr]=useState('')
  useEffect(()=>{
    let stopped=false,timer:ReturnType<typeof setTimeout>|undefined
    const controller=new AbortController()
    const poll=async()=>{
      try{
        const r=await fetch(ROOT+'/native-shadow/status',{signal:controller.signal})
        if(!r.ok)throw Error('Native shadow status '+r.status)
        const x=await r.json()
        if(!stopped){setData(x);setErr('')}
      }catch(e){if(!stopped){setData(null);setErr(String(e))}}
      finally{if(!stopped)timer=setTimeout(poll,3000)}
    }
    void poll()
    return()=>{stopped=true;controller.abort();if(timer)clearTimeout(timer)}
  },[])
  const rows=(Array.isArray(data?.positions)?data.positions:[]) as Json[]
  return <section>
    <h3>Native matched-entry shadow exits</h3>
    <p>Status: {show(data?.status)} · Active profile: {show(data?.active_profile)}</p>
    <p>Uses the existing native entries. E08 closes only this separate model; native and broker positions continue under their existing exits. No additional entries or option fills are inferred.</p>
    {err&&<p role="alert">{err}</p>}
    {data?.collector_error!=null&&<p role="alert">Collector error: {show(data.collector_error)}</p>}
    {rows.length>0&&<div style={{overflowX:'auto'}}><table>
      <thead><tr>{['Native trade','Side','Arm / trail','Native entry spot','Reference spot','Current spot','MFE','Trailing level','Shadow state','Modeled exit','Exit spot','NIFTY points','Model exit reason','Baseline exit','Continuity','Audit'].map(x=><th key={x}>{x}</th>)}</tr></thead>
      <tbody>{rows.map(r=><Fragment key={show(r.position_id)}><tr>{[r.position_id,r.side,(r.e08_configuration as Json|null)?.profile??'40/20',r.native_entry_price,r.entry_spot,r.current_spot,r.mfe,r.trail,r.phase==='OPEN'&&r.boundary_deferred?'WAITING FOR CANDLE':r.phase,r.modeled_exit_timestamp,r.modeled_exit_price,r.modeled_points,r.exit_reason,r.baseline_exit_reason??(r.baseline_open?'Still open':null),r.continuity_block].map((v,j)=><td key={j}>{show(v)}</td>)}<td><button onClick={()=>setExpanded(expanded===r.position_id?null:String(r.position_id))}>{expanded===r.position_id?'Hide':'Audit ▾'}</button></td></tr>{expanded===r.position_id&&typeof r.position_id==='string'&&<tr><td colSpan={16}><E08TradeAudit positionId={r.position_id}/></td></tr>}</Fragment>)}</tbody>
    </table></div>}
  </section>
}
export default function HilegaE08Workspace({replay=false,combinedStatus}:{replay?:boolean;combinedStatus?:CombinedStatusPoll}){
  const [data,setData]=useState<Json|null>(null)
  const [err,setErr]=useState('')
  const [day,setDay]=useState(localDate)
  const [mode,setMode]=useState('C')
  const [profile,setProfile]=useState('20/20')
  const [busy,setBusy]=useState(false)
  useEffect(()=>{
    if(replay)return
    let stopped=false,timer:ReturnType<typeof setTimeout>|undefined
    const controller=new AbortController()
    const poll=async()=>{
      try{const r=await fetch(ROOT+'/status',{signal:controller.signal});if(!r.ok)throw Error('Status '+r.status);const x=await r.json();if(!stopped){setData(x);setErr('')}}
      catch(e){if(!stopped)setErr(String(e))}
      finally{if(!stopped)timer=setTimeout(poll,3000)}
    }
    void poll()
    return()=>{stopped=true;controller.abort();if(timer)clearTimeout(timer)}
  },[replay])
  const run=async()=>{
    setBusy(true);setErr('');setData(null)
    try{const r=await fetch(ROOT+'/replay?session_date='+encodeURIComponent(day)+'&mode='+mode+'&profile='+encodeURIComponent(profile));const x=await r.json();if(!r.ok)throw Error(String(x.detail??r.status));setData(x)}
    catch(e){setErr(String(e))}finally{setBusy(false)}
  }
  const rows=(Array.isArray(data?.[replay?'trades':'positions'])?data?.[replay?'trades':'positions']:[]) as Json[]
  return <> {!replay&&<CombinedLiveStrategy poll={combinedStatus??{data:null,err:"Combined status unavailable"}}/>}<section className="panel">
    <h2>E08 · Spot trailing {replay?'replay':'live observation'}</h2>
    <p>Model reference only. Existing strategy and broker execution unchanged. No actual broker exit is submitted by E08.</p>
    {replay?<div><label>Session <input type="date" value={day} onChange={e=>setDay(e.target.value)}/></label> <select value={mode} onChange={e=>setMode(e.target.value)}><option value="A">A · Existing exits</option><option value="C">C · Existing + E08</option></select> <label>E08 profile <select value={profile} onChange={e=>setProfile(e.target.value)}><option value="20/20">20-point arm / 20-point trail</option><option value="40/20">40-point arm / 20-point trail</option></select></label> <button disabled={busy||!day} onClick={()=>void run()}>{busy?'Running…':'Replay'}</button><p>E08 replay requires verified chronological spot observations; no candle substitution.</p></div>:<p>Status: {show(data?.status)}</p>}
    {err&&<p role="alert">{err}</p>}
    {replay&&data?.e08_activation_points!=null&&<p>Replay profile: {show(data.e08_activation_points)} / {show(data.e08_trailing_distance_points)} NIFTY spot points</p>}
    {replay&&data?.summary!=null&&<pre>{JSON.stringify(data.summary,null,2)}</pre>}
    <div style={{overflowX:'auto'}}><table><thead><tr>{(replay?['Trade','Side','Entry','Exit','Net points','Peak','Giveback','Exit reason']:['Position','Side','Arm / trail','Entry spot','Current spot','MFE','MAE','High','Low','Trailing active','Trailing SL','State','Trigger','Modeled exit','Feed integrity']).map(x=><th key={x}>{x}</th>)}</tr></thead>
    <tbody>{rows.map((r,i)=><tr key={show(r.position_id??r.trade_id??i)}>{(replay?[r.trade_id,r.side,r.entry_time,r.exit_time,r.points,r.peak_positive_points,r.giveback_points,r.exit_reasons]:[r.position_id,r.side,r.config?show((r.config as Json).activation)+' / '+show((r.config as Json).distance):null,r.entry_spot,r.current_spot,r.mfe,r.mae,r.highest,r.lowest,r.active,r.trail,r.phase,(r.intent as Json|null)?.trigger_at,r.modeled_exit_timestamp,r.continuity_block??'No recorded gap']).map((v,j)=><td key={j}>{show(v)}</td>)}</tr>)}</tbody></table></div>
    {!rows.length&&<p>No E08 records available.</p>}
    {!replay&&<NativeMatchedShadow/>}
  </section></>
}
