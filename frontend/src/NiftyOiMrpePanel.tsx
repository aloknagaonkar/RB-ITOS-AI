import {useEffect,useState} from 'react'

type Evidence={time:string;available_at:string;wall:number;spot:number;observation_id:number}
type Attempt={attempt:number;status:string;invalidation?:{event:string;available_at:string}|null;steps:{stage:number;label:string;evidence:Evidence|null}[]}
type Pattern={id:string;name:string;direction:string;policy:string;state:string;active:boolean;stage:number;max_stage:number;max_attempts:number;new_attempt_cutoff:string;steps:string[];attempts:Attempt[]}
type Position={strike:number;entry_route:string;entry_time:string;entry_spot:number;entry_ltp:number;trigger_level?:number;context_wall_strike?:number;sample_gap?:boolean}
type Result={model:string;session:string;status:string;available:boolean;fresh:boolean;historical?:boolean;regime:string;observation_only:boolean;broker_execution_enabled:boolean;patterns:Pattern[];positions:Record<string,Position|null>;trades:Record<string,unknown[]>;verified_boundaries?:number;quote_age_seconds?:number|null;updated_at?:string;summaries?:Record<string,{closed:number;option_net:number|null}>}
const fmt=(n:number|null|undefined)=>typeof n==='number'&&Number.isFinite(n)?n.toLocaleString('en-IN',{maximumFractionDigits:2}):'—'
const ist=(v?:string)=>v?new Date(v).toLocaleTimeString('en-IN',{timeZone:'Asia/Kolkata',hour12:false}):'—'
const groupNames=[['BEARISH','Bearish patterns'],['BULLISH','Bullish patterns'],['NEUTRAL','Range-bound / transitional patterns']]
export default function NiftyOiMrpePanel(){
  const [sessionDate,setSessionDate]=useState('')
  const [state,setState]=useState<{date:string;result:Result|null;error:string}>({date:sessionDate,result:null,error:''})
  const [expanded,setExpanded]=useState(true)
  useEffect(()=>{
    let running=true,timer:ReturnType<typeof setTimeout>|undefined,ctrl:AbortController|undefined
    async function poll(){
      ctrl=new AbortController()
      const timeout=setTimeout(()=>ctrl?.abort(),8000)
      try{
        const r=await fetch('/api/nifty-three-strike-oi/mrpe'+(sessionDate?'?session_date='+encodeURIComponent(sessionDate):''),{signal:ctrl.signal,cache:'no-store'})
        if(!r.ok)throw Error('MRPE unavailable')
        const s=await r.json() as Result
        if(s.model!=='NIFTY_MRPE_FORWARD_V1'||s.observation_only!==true||s.broker_execution_enabled!==false||(sessionDate&&s.session!==sessionDate)||!Array.isArray(s.patterns))throw Error('Invalid evidence')
        if(running)setState({date:sessionDate,result:s,error:''})
      }catch{if(running)setState({date:sessionDate,result:null,error:'Pattern evidence unavailable'})}
      finally{clearTimeout(timeout);if(running&&!sessionDate)timer=setTimeout(poll,5000)}
    }
    void poll()
    return()=>{running=false;ctrl?.abort();if(timer)clearTimeout(timer)}
  },[sessionDate])
  const s=state.date===sessionDate?state.result:null
  const error=state.date===sessionDate?state.error:''
  const fresh=!!s?.fresh&&!sessionDate
  return <section className="panel oi-card" style={{margin:'12px 0'}} aria-label="Market Pattern Monitor">
    <div style={{display:'flex',justifyContent:'space-between',alignItems:'center',gap:12,flexWrap:'wrap'}}>
      <div><h3 style={{margin:0}}>Session pattern timeline</h3><small>Independent MRPE · observation only · no broker execution</small></div>
      <div style={{display:'flex',gap:10,alignItems:'center',flexWrap:'wrap'}}><label>Session <input type="date" value={sessionDate} max={new Date().toLocaleDateString('sv-SE',{timeZone:'Asia/Kolkata'})} onChange={e=>setSessionDate(e.target.value)}/></label><button type="button" onClick={()=>setSessionDate('')}>Today · Live</button><span className={'oi-pill '+(fresh?'oi-positive':'oi-warning')}>{error||s?.status||'LOADING'}</span><button type="button" onClick={()=>setExpanded(x=>!x)} aria-expanded={expanded}>{expanded?'Collapse':'Expand'}</button></div>
    </div>
    {expanded&&<>
      <div className="oi-kpis" style={{margin:'12px 0'}}><div><small>Pattern context</small><strong>{fresh?s?.regime:'UNAVAILABLE'}</strong></div><div><small>Verified boundaries</small><strong>{fmt(s?.verified_boundaries)}</strong></div><div><small>Quote age (s)</small><strong>{fresh?fmt(s?.quote_age_seconds):'—'}</strong></div><div><small>Session</small><strong>{s?.session||sessionDate||'—'}</strong></div></div>
      {groupNames.map(([dir,name])=><div key={dir} style={{borderTop:'1px solid #29404a',padding:'12px 0'}}>
        <h4 style={{margin:'0 0 8px'}} className={dir==='BEARISH'?'oi-negative':dir==='BULLISH'?'oi-positive':''}>{name}</h4>
        {!s?.patterns.some(p=>p.direction===dir)&&<small>No qualified pattern evidence available.</small>}
        {s?.patterns.filter(p=>p.direction===dir).map(p=><div key={p.id} style={{padding:12,border:'1px solid #29404a',borderRadius:8,margin:'8px 0'}}>
          <div style={{display:'flex',justifyContent:'space-between',gap:8,flexWrap:'wrap'}}><strong>{p.id} · {p.name}</strong><span className={'oi-pill '+(fresh&&p.active?'oi-warning':'')}>{fresh&&p.active?'ACK '+p.stage+' / '+p.steps.length:p.state}</span></div>
          <small>{p.policy} · max {p.max_attempts} attempts · cutoff {p.new_attempt_cutoff}</small>
          {(p.attempts.length?p.attempts:[{attempt:1,status:'NOT_STARTED',invalidation:null,steps:p.steps.map((label,i)=>({stage:i+1,label,evidence:null}))}]).map(a=><div key={a.attempt} style={{marginTop:12}}>
            <strong className={a.invalidation?'oi-negative':''}>Attempt {a.attempt} · {a.status}</strong>
            {a.steps.map(t=><div key={t.stage} style={{display:'flex',justifyContent:'space-between',gap:12,borderBottom:'1px solid #29404a',padding:'8px 0',flexWrap:'wrap'}}>
              <div><span className={t.evidence?'oi-positive':'oi-warning'}>{t.evidence?'✓':'○'} ACK {t.stage} — {t.label}</span>{t.evidence&&<div><small>Wall {fmt(t.evidence.wall)} · spot {fmt(t.evidence.spot)} · #{t.evidence.observation_id}</small></div>}</div>
              <small>{t.evidence?ist(t.evidence.available_at)+' IST':'Pending'}</small>
            </div>)}{a.invalidation&&<p className="oi-negative">{a.invalidation.event} · {ist(a.invalidation.available_at)} IST</p>}
          </div>)}
        </div>)}
      </div>)}
      <h4>Independent FEC shadow comparison</h4><div className="oi-scroll"><table><thead><tr><th>Model</th><th>Recorded position</th><th>Entry route</th><th>Entry IST / spot</th><th>PE strike / premium</th><th>Trigger / Context wall</th><th>Closed option points</th></tr></thead><tbody>
        {Object.entries(s?.positions||{}).map(([k,p])=><tr key={k}><td>{k}</td><td>{p?'MODELED OPEN'+(!fresh?' · recorded only':''):'FLAT'}</td><td>{p?.entry_route||'—'}</td><td>{ist(p?.entry_time)} / {fmt(p?.entry_spot)}</td><td>{fmt(p?.strike)} / {fmt(p?.entry_ltp)}</td><td>{fmt(p?.trigger_level)} / {fmt(p?.context_wall_strike)}</td><td>{fmt(s?.summaries?.[k]?.option_net)}</td></tr>)}
      </tbody></table></div>
      <small>Green means recorded evidence, not current entry authorization. Existing FEC, CEC and Row E/F/BE30 remain independent.</small>
    </>}
  </section>
}
