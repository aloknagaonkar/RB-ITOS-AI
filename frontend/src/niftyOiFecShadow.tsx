import {useEffect,useState} from 'react'
import type {FecView} from './niftyOiFecIntegration'
import './niftyOiContinuation.css'

type RecordValue=Record<string,any>
const MODELS=[['OIP-001','OIP-001 · FEC']] as const
const fmt=(v:unknown)=>typeof v==='number'&&Number.isFinite(v)?v.toLocaleString('en-IN',{maximumFractionDigits:2,minimumFractionDigits:2}):'—'
const word=(v:unknown)=>typeof v==='string'?v.replaceAll('_',' '):'—'
const ist=(v:unknown)=>typeof v==='string'&&!Number.isNaN(Date.parse(v))?new Date(v).toLocaleTimeString('en-IN',{timeZone:'Asia/Kolkata',hour12:false}):'—'
const dayNow=()=>new Intl.DateTimeFormat('en-CA',{timeZone:'Asia/Kolkata',year:'numeric',month:'2-digit',day:'2-digit'}).format(new Date())
const pairs=(x:unknown):[string,any][]=>x&&typeof x==='object'&&!Array.isArray(x)?Object.entries(x):[]
function Evidence({value}:{value:unknown}){
 return <dl className="oi-cont-evidence">{pairs(value).map(([key,v])=><div key={key}><dt>{word(key)}</dt><dd>{v==null?'—':typeof v==='object'?<pre>{JSON.stringify(v,null,2)}</pre>:typeof v==='number'?fmt(v):String(v)}</dd></div>)}</dl>
}
export default function NiftyOiFecShadow({sessionDate,onView}:{sessionDate:string;onView?:(v:FecView|null)=>void}){
 const [state,setState]=useState<RecordValue|null>(null)
 const [error,setError]=useState('')
 const [variant,setVariant]=useState<string>('OIP-001')
 const [filter,setFilter]=useState('all')
 const [clock,setClock]=useState(Date.now())
 useEffect(()=>{
   let stopped=false;let timer:ReturnType<typeof setTimeout>;let controller:AbortController
   setState(null);setError('');onView?.(null)
   async function poll(){
     controller=new AbortController()
     const deadline=setTimeout(()=>controller.abort(),12000)
     try{
       const r=await fetch('/api/nifty-three-strike-oi/fec'+(sessionDate?'?session_date='+encodeURIComponent(sessionDate):''),{signal:controller.signal,cache:'no-store'})
       if(!r.ok)throw Error('HTTP '+r.status)
       const s=await r.json()
       if(s.session!==(sessionDate||dayNow())||s.observation_only!==true||s.broker_execution_enabled!==false)throw Error('Session or safety mismatch')
       if(!stopped){setState(s);setError('');onView?.(s)}
     }catch(e){if(!stopped){setError(e instanceof Error?e.message:'Request failed');onView?.(null)}}
     finally{clearTimeout(deadline);if(!stopped){setClock(Date.now());timer=setTimeout(poll,5000)}}
   }
   void poll()
   return()=>{stopped=true;clearTimeout(timer);controller?.abort();onView?.(null)}
 },[sessionDate,onView])
 const expected=sessionDate||dayNow()
 const s=state?.session===expected?state:null
 const historical=!!sessionDate
 const stale=!historical&&!!s?.available&&(s.stale||clock-Date.parse(s.updated_at)>45000)
 const reliable=!!s?.available&&!error&&!stale
 const decisions=pairs(s?.decisions).map(([,d])=>d).sort((a,b)=>String(b.time).localeCompare(String(a.time)))
 const visible=decisions.filter(d=>filter==='all'||(filter==='entries'?d.admission?.[variant]==='ENTRY_MODELED':d.status!=='EVALUATED'||d.setups?.[variant]?.reason!=='eligible'))
 const trades=Array.isArray(s?.trades?.[variant])?s.trades[variant]:[]
 const pos=s?.positions?.[variant]
 const latest=decisions[0]
 const markFresh=reliable&&!historical&&!!pos?.last_sample_at&&clock-Date.parse(pos.last_sample_at)<=25000
 const setup=latest?.setups?.[variant]
 const signalState=!reliable?'UNAVAILABLE':pos?'MODELED OPEN':s?.pending?'WAITING FOR CONFIRMATION':latest?.admission?.[variant]==='ENTRY_MODELED'?'ENTRY RECORDED':setup?.reason==='eligible'?'SIGNAL QUALIFIED':setup?.reason??latest?.status??'WAITING'

 return <section className="panel oi-card oi-continuation" id="oi-fec-shadow">
   <div className="oi-between"><h3>Pre-Farsh Toota — Farsh Erosion Cascade (OIP-001)</h3><span className="oi-pill">OBSERVATION ONLY</span></div>
   <p className="oi-cont-sub">{expected} IST · Independent shadow strategy · Pure OI · 40-point arm / 20-point trail · No broker orders.</p>
   <div className="oi-pills"><span className={'oi-pill '+(reliable?'oi-positive':'oi-warning')}>{historical?'Recorded session':error?'API unavailable':stale?'STALE · last recorded values':word(s?.status??'Loading')}</span><span className="oi-pill">Last update {ist(s?.updated_at)}</span><span className="oi-pill">Quote {ist(s?.last_quote_received_at)}</span><span className="oi-pill">Gaps {Array.isArray(s?.gaps)?s.gaps.length:'—'}</span></div>
   <p className="oi-cont-sub">Forward samples only; full-session tick continuity is not verified. Closed points exclude costs. Open points use the latest recorded sample, not broker fills.</p>
   {error&&<p role="alert" className="oi-warning">Feed unavailable: {error}. Any retained record is not current.</p>}
   {!s?.available?<p>{s?'No valid forward session available.':'Waiting for independent watcher data…'}</p>:<>
   <div className="oi-scroll"><table><thead><tr><th>Model</th><th>Recorded position</th><th>Closed trades</th><th>Wins</th><th>NIFTY points</th><th>Option points</th></tr></thead><tbody>
   {MODELS.map(([key,label])=>{const p=s.positions?.[key],m=s.summary?.[key];return <tr key={key}><td><button type="button" className="oi-cont-model" aria-pressed={variant===key} onClick={()=>setVariant(key)}>{label}</button></td><td>{p?('NIFTY '+p.strike+' '+p.side+' · '+(!reliable?'LAST RECORDED OPEN':'MODELED OPEN')):'FLAT (recorded)'}</td><td>{m?.trades??'—'}</td><td>{m?.wins??'—'}</td><td className={m?.net_spot_points>0?'oi-positive':m?.net_spot_points<0?'oi-negative':''}>{fmt(m?.net_spot_points)}</td><td>{fmt(m?.option_points)} <small>({m?.option_priced_trades??0} priced)</small></td></tr>})}
   </tbody></table></div>
   <div className="oi-cont-toolbar"><label>Audit model <select value={variant} onChange={e=>setVariant(e.target.value)}>{MODELS.map(([key,label])=><option value={key} key={key}>{label}</option>)}</select></label><label>Decisions <select value={filter} onChange={e=>setFilter(e.target.value)}><option value="all">All</option><option value="entries">Modeled entries</option><option value="blocked">Rejected / missed</option></select></label></div>
   <h4>Signal &amp; shadow lifecycle</h4>
   <div className="oi-pills"><span className="oi-pill">{word(signalState)}</span><span className="oi-pill">Latest decision {ist(latest?.time)}</span><span className="oi-pill">Reason {word(setup?.reason??latest?.status)}</span></div>
   <h4>Recorded modeled position &amp; closed trades</h4>
   {pos?<div className="oi-cont-position">NIFTY {pos.strike} {pos.side} · {word(pos.continuation_setup)} · Entry {ist(pos.entry_time)} · Spot {fmt(pos.entry_spot)} · Premium {fmt(pos.entry_ltp)} · Stop {fmt(pos.stop)} · Peak MFE {fmt(pos.mfe)} · Trail {typeof pos.mfe==='number'&&pos.mfe>=40?'ARMED (sampled)':'NOT ARMED'}{pos.sample_gap?' · SAMPLE GAP':''} · Open spot points {markFresh?fmt(pos.entry_spot-pos.last_sample_spot):'—'} · Open option points {markFresh&&typeof pos.last_sample_ltp==='number'?fmt(pos.last_sample_ltp-pos.entry_ltp):'—'} · Sample {ist(pos.last_sample_at)}</div>:<p>No open modeled position recorded.</p>}
   <div className="oi-scroll"><table><thead><tr><th>Contract</th><th>Signal / entry IST</th><th>Entry spot / premium</th><th>Exit IST</th><th>Exit spot / premium</th><th>NIFTY pts</th><th>Option pts</th><th>Exit</th></tr></thead><tbody>{trades.slice().reverse().map((t:RecordValue,i:number)=><tr key={i}><td>{t.strike} {t.side}</td><td>{ist(t.signal_time)} / {ist(t.entry_time)}</td><td>{fmt(t.entry_spot)} / {fmt(t.entry_ltp)}</td><td>{ist(t.exit_time)}</td><td>{fmt(t.exit_spot)} / {fmt(t.exit_ltp)}</td><td>{fmt(t.spot_points)}</td><td>{fmt(t.option_points)}</td><td>{word(t.exit_reason)}{t.sample_gap?' · GAP':''}</td></tr>)}{!trades.length&&<tr><td colSpan={8}>No closed trades recorded.</td></tr>}</tbody></table></div>
   <h4>3-minute candle decision audit · {visible.length} / {decisions.length}</h4>
   {s.pending&&<p>Pending {ist(s.pending.time)} · {s.pending.attempts} attempts · {word(s.pending.last_wait_reason)}</p>}
   <div className="oi-scroll"><table><thead><tr><th>Boundary IST</th><th>Spot / PCR</th><th>Cricket</th><th>Candle</th><th>Setup / trigger</th><th>Decision</th><th>Evidence</th></tr></thead><tbody>
   {visible.map(d=>{const setup=d.setups?.[variant],admission=d.admission?.[variant];return <tr key={d.time}><td>{ist(d.time)}</td><td>{fmt(d.spot)} / {fmt(d.pcr)}</td><td>{d.signal?.label??'—'}</td><td>{d.body?fmt(d.body.open)+' → '+fmt(d.body.close):'Unavailable'}</td><td>{word(setup?.selected)} / {fmt(setup?.trigger)}</td><td><span className={'oi-pill '+(admission==='ENTRY_MODELED'?'oi-positive':'')}>{word(admission??setup?.reason??d.status)}</span></td><td><details><summary>View audit</summary><Evidence value={{status:d.status,decision_at:d.decision_at,quote_received_at:d.quote_received_at,quote_recorded_at:d.quote_recorded_at,observation_id:d.observation_id,body:d.body,previous:d.previous,signal:d.signal,pcr:d.pcr,net_oi:d.net_oi,flow_changes:d.flow_changes,quadrants:d.quadrants,setup,admission,timing:d.timing}}/></details></td></tr>})}
   {!visible.length&&<tr><td colSpan={7}>No matching decisions recorded.</td></tr>}</tbody></table></div>
   {!!s.gaps?.length&&<details><summary>Recorded gaps / restarts ({s.gaps.length})</summary><Evidence value={Object.fromEntries(s.gaps.map((g:unknown,i:number)=>[String(i+1),g]))}/></details>}
   </>}
 </section>
}
