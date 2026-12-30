import {useEffect,useState} from 'react'
import {fetchCec,cecStages,type CecView} from './niftyOiCecIntegration'
import {istDay} from './niftyOiFecIntegration'
export default function NiftyOiCecShadow({sessionDate,onView}:{sessionDate:string;onView:(v:CecView|null)=>void}){
 const [state,setState]=useState<CecView|null>(null)
 useEffect(()=>{
 let stopped=false,timer:ReturnType<typeof setTimeout>,controller:AbortController
 setState(null);onView(null)
 async function poll(){
 controller=new AbortController()
 try{const s=await fetchCec(sessionDate||istDay(Date.now()),controller.signal);if(!stopped){setState(s);onView(s)}}
 catch{if(!stopped){setState(null);onView(null)}}
 finally{if(!stopped)timer=setTimeout(poll,5000)}
 }
 void poll();return()=>{stopped=true;clearTimeout(timer);controller?.abort();onView(null)}
 },[sessionDate,onView])
 const day=sessionDate||istDay(Date.now()),s=state?.session===day&&state?.observation_only===true&&state?.broker_execution_enabled===false?state:null
 const rows=s?.available?Object.values(s.decisions??{}).sort((a:any,b:any)=>String(b.time).localeCompare(String(a.time))) as CecView[]:[]
 return <section className="panel oi-card oi-continuation"><h3>Pre-Chhat Toota — Persistent Chhat Erosion (OIP-002A)</h3>
 <p>Observation only · fixed wall CE OI falls in 2 of 3 intervals · bullish Cricket and flow · PCR ≥0.90 · verified prior-high break · independent SL30/T60 and SL30/40–20 trail.</p>
 <small>{day} IST · {s?.status??'UNAVAILABLE'} · {rows.length} decisions · {s?.stale?'Stale records':'Sampled evidence only'} · No broker orders</small>
 {cecStages(s,day,Date.now(),!!sessionDate).map(r=><p key={r.name}><b>{r.name} · {r.label}</b> {r.detail}</p>)}
 {s?.available&&Object.entries(s.unresolved??{}).map(([v,u])=><div key={v}>{Array.isArray(u)&&u.length>0&&<details><summary>{v}: {u.length} unresolved (excluded from P&amp;L)</summary><pre>{JSON.stringify(u,null,2)}</pre></details>}</div>)}
 <div className="oi-cont-scroll"><table><thead><tr><th>Decision IST</th><th>NIFTY</th><th>CEC eligibility</th><th>T60 / TR40 admission</th><th>Evidence</th></tr></thead><tbody>{rows.map(d=><tr key={d.time}><td>{String(d.time).slice(11,19)}</td><td>{d.spot??'—'}</td><td>{d.setups?.['CEC-T60']?.reason??d.status}</td><td>{d.admission?.['CEC-T60']??'—'} / {d.admission?.['CEC-TR40']??'—'}</td><td><details><summary>View audit</summary><pre>{JSON.stringify(d,null,2)}</pre></details></td></tr>)}</tbody></table></div>
 </section>
}
