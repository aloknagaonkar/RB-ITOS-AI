import {useEffect,useState} from 'react'
const ROOT='/api/live-shadow/hilega-rsi-two-route/e08'
type Json=Record<string,unknown>
const show=(v:unknown)=>v===null||v===undefined?'—':String(v)
function localDate(){return new Intl.DateTimeFormat('en-CA',{timeZone:'Asia/Kolkata',year:'numeric',month:'2-digit',day:'2-digit'}).format(new Date())}
export default function HilegaE08Workspace({replay=false}:{replay?:boolean}){
  const [data,setData]=useState<Json|null>(null)
  const [err,setErr]=useState('')
  const [day,setDay]=useState(localDate)
  const [mode,setMode]=useState('C')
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
    try{const r=await fetch(ROOT+'/replay?session_date='+encodeURIComponent(day)+'&mode='+mode);const x=await r.json();if(!r.ok)throw Error(String(x.detail??r.status));setData(x)}
    catch(e){setErr(String(e))}finally{setBusy(false)}
  }
  const rows=(Array.isArray(data?.[replay?'trades':'positions'])?data?.[replay?'trades':'positions']:[]) as Json[]
  return <section className="panel">
    <h2>E08 · Spot trailing 40/20 {replay?'replay':'live observation'}</h2>
    <p>Model reference only. Existing strategy and broker execution unchanged. No actual broker exit is submitted by E08.</p>
    {replay?<div><label>Session <input type="date" value={day} onChange={e=>setDay(e.target.value)}/></label> <select value={mode} onChange={e=>setMode(e.target.value)}><option value="A">A · Existing exits</option><option value="C">C · Existing + E08</option></select> <button disabled={busy||!day} onClick={()=>void run()}>{busy?'Running…':'Replay'}</button><p>E08 replay requires verified chronological spot observations; no candle substitution.</p></div>:<p>Status: {show(data?.status)}</p>}
    {err&&<p role="alert">{err}</p>}
    {replay&&data?.summary!=null&&<pre>{JSON.stringify(data.summary,null,2)}</pre>}
    <div style={{overflowX:'auto'}}><table><thead><tr>{(replay?['Trade','Side','Entry','Exit','Net points','Peak','Giveback','Exit reason']:['Position','Side','Entry spot','Current spot','MFE','MAE','High','Low','Trailing active','Trailing SL','State','Trigger','Modeled exit','Feed integrity']).map(x=><th key={x}>{x}</th>)}</tr></thead>
    <tbody>{rows.map((r,i)=><tr key={show(r.position_id??r.trade_id??i)}>{(replay?[r.trade_id,r.side,r.entry_time,r.exit_time,r.points,r.peak_positive_points,r.giveback_points,r.exit_reasons]:[r.position_id,r.side,r.entry_spot,r.current_spot,r.mfe,r.mae,r.highest,r.lowest,r.active,r.trail,r.phase,(r.intent as Json|null)?.trigger_at,r.modeled_exit_timestamp,r.continuity_block??'No recorded gap']).map((v,j)=><td key={j}>{show(v)}</td>)}</tr>)}</tbody></table></div>
    {!rows.length&&<p>No E08 records available.</p>}
  </section>
}
