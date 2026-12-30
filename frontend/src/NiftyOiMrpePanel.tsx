import {useEffect,useState} from 'react'
import './NiftyOiMrpePanel.css'
import {patternKey,togglePattern,summarizePattern} from './niftyOiMrpeDisclosure'

type Evidence={time:string;available_at:string;wall:number;spot:number;observation_id:number}
type Attempt={attempt:number;status:string;invalidation?:{event:string;available_at:string}|null;steps:{stage:number;label:string;evidence:Evidence|null}[]}
type Pattern={id:string;name:string;direction:string;policy:string;state:string;active:boolean;stage:number;max_stage:number;max_attempts:number;new_attempt_cutoff:string;steps:string[];attempts:Attempt[]}
type Position={strike:number;entry_route:string;entry_time:string;entry_spot:number;entry_ltp:number;trigger_level?:number;context_wall_strike?:number;sample_gap?:boolean}
type Result={model:string;session:string;status:string;available:boolean;fresh:boolean;historical?:boolean;regime:string;observation_only:boolean;broker_execution_enabled:boolean;patterns:Pattern[];positions:Record<string,Position|null>;trades:Record<string,unknown[]>;verified_boundaries?:number;quote_age_seconds?:number|null;updated_at?:string;summaries?:Record<string,{closed:number;option_net:number|null}>}
const fmt=(n:number|null|undefined)=>typeof n==='number'&&Number.isFinite(n)?n.toLocaleString('en-IN',{maximumFractionDigits:2}):'—'
const ist=(v?:string)=>v?new Date(v).toLocaleTimeString('en-IN',{timeZone:'Asia/Kolkata',hour12:false}):'—'
const groupNames=[['BEARISH','Bearish Regime','↘'],['BULLISH','Bullish Regime','↗'],['NEUTRAL','Range-bound / Transitional Regime','↔']]
const readable=(v:string)=>v.replaceAll('_',' ').toLowerCase().replace(/^./,c=>c.toUpperCase())
export default function NiftyOiMrpePanel(){
  const [sessionDate,setSessionDate]=useState('')
  const [state,setState]=useState<{date:string;result:Result|null;error:string}>({date:sessionDate,result:null,error:''})
  const [expanded,setExpanded]=useState(true)
  const [openPatterns,setOpenPatterns]=useState<Set<string>>(()=>new Set())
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
  const status=error||s?.status||'LOADING'
  const context=fresh?s?.regime:s?.status==='OUTSIDE_SESSION'?'Awaiting session':sessionDate?'Historical record':'Unavailable'
  return <section className="mrpe-workspace" aria-label="Market Pattern Monitor">
    <div className="mrpe-header">
      <div><h3>Session pattern timeline</h3><p>Independent MRPE · observation only · no broker execution</p></div>
      <div className="mrpe-controls">
        <label>Session <input type="date" value={sessionDate} max={new Date().toLocaleDateString('sv-SE',{timeZone:'Asia/Kolkata'})} onChange={e=>setSessionDate(e.target.value)}/></label>
        <button type="button" onClick={()=>setSessionDate('')} aria-pressed={!sessionDate}>Today · Live</button>
        <span className={'mrpe-pill '+(error?'mrpe-negative':fresh?'mrpe-positive':'mrpe-muted')} title={status}>{readable(status)}</span>
        <button type="button" onClick={()=>setExpanded(x=>!x)} aria-expanded={expanded}>{expanded?'Collapse':'Expand'}</button>
      </div>
    </div>
    {expanded&&<>
      <div className="mrpe-kpis">
        <div><small>Pattern context</small><strong>{context?readable(context):'—'}</strong></div>
        <div><small>Verified boundaries</small><strong>{fmt(s?.verified_boundaries)}</strong></div>
        <div><small>Quote age (s)</small><strong>{fresh?fmt(s?.quote_age_seconds):'—'}</strong></div>
        <div><small>Session · IST</small><strong>{s?.session||sessionDate||'—'}</strong></div>
      </div>
      {groupNames.map(([dir,name,icon])=>{
        const patterns=s?.patterns.filter(p=>p.direction===dir)||[]
        const detected=patterns.filter(p=>summarizePattern(p,fresh,!!s?.historical).liveDetected).length
        return <section key={dir} className={'mrpe-regime mrpe-regime-'+dir.toLowerCase()} aria-label={name}>
          <div className="mrpe-regime-heading"><h4><span aria-hidden="true">{icon}</span>{name}</h4>{patterns.length>0&&<span className={'mrpe-pill '+(detected?'mrpe-positive':'mrpe-muted')}>{fresh?detected+' detected':s?.historical?'Historical record':'No live evidence'}</span>}</div>
          {!patterns.length&&<p className="mrpe-empty">{!s?'Pattern evidence unavailable.':dir==='BEARISH'?'No qualified bearish pattern evidence available.':'No qualified pattern registered in this regime.'}</p>}
          {patterns.map(p=>{
            const attempts=p.attempts.length?p.attempts:[{attempt:1,status:'NOT_STARTED',invalidation:null,steps:p.steps.map((label,i)=>({stage:i+1,label,evidence:null}))}]
            const latest=attempts[attempts.length-1]
            const summary=summarizePattern(p,fresh,!!s?.historical)
            const key=patternKey(s?.session||sessionDate,dir,p.id)
            const isOpen=openPatterns.has(key)
            const detailsId='mrpe-details-'+encodeURIComponent(key)
            const toggle=()=>setOpenPatterns(old=>togglePattern(old,key))
            const invalidated=p.attempts.filter(a=>!!a.invalidation).length
            return <article key={key} className="mrpe-pattern">
              <h5><button type="button" className="mrpe-pattern-toggle" aria-expanded={isOpen} aria-controls={detailsId} onClick={toggle}>
                <span className="mrpe-disclosure-arrow" aria-hidden="true">{isOpen?'▾':'▸'}</span>
                <span className="mrpe-pattern-title">{p.id} · {p.name}</span>
                <span className={'mrpe-pill mrpe-'+summary.tone}>{summary.label}</span>
                <span className="mrpe-ack-count">{!fresh||(!summary.liveDetected&&summary.count>0)?'Recorded ':''}ACK {summary.count}/{summary.total}</span>
              </button></h5>
              <p className="mrpe-meta">{p.policy} · max {p.max_attempts} attempts · new attempt cutoff {p.new_attempt_cutoff}</p>
              <div className="mrpe-card-summary">
                <span>Attempt {summary.attempt} of {p.max_attempts}</span>
                {summary.rearmed&&<span className="mrpe-pill mrpe-rearm">{fresh?'Re-armed':'Recorded re-arm'}</span>}
                {invalidated>0&&<span>{invalidated} recorded invalidation{invalidated===1?'':'s'}</span>}
                {p.id==='MP-001'&&<span>Connected shadow models: FEC baseline / Assisted FEC</span>}
              </div>
              <div className="mrpe-ack-progress" aria-label={'Recorded evidence: '+summary.count+' of '+summary.total+' steps'}>
                {p.steps.map((label,i)=><span key={i} title={'ACK '+(i+1)+' — '+label+(summary.verified.has(i+1)?' · recorded':' · pending')} className={summary.verified.has(i+1)?summary.invalidated?'mrpe-ack-invalidated':summary.liveDetected?'mrpe-ack-verified':'mrpe-ack-recorded':''}/>)}
              </div>
              <div id={detailsId} hidden={!isOpen}>
              {attempts.map(a=><section key={a.attempt} className="mrpe-attempt">
                <div className="mrpe-attempt-heading"><strong>Attempt {a.attempt} of {p.max_attempts}</strong><span className={'mrpe-pill '+(a.invalidation?'mrpe-negative':a.attempt>1&&fresh&&p.active?'mrpe-rearm':'mrpe-muted')}>{a.invalidation?'Invalidated':readable(a.status)}</span></div>
                {a.steps.map(t=><div key={t.stage} className={'mrpe-step '+(t.evidence?'mrpe-step-confirmed':fresh&&!a.invalidation&&a===latest&&a.steps.find(x=>!x.evidence)===t?'mrpe-step-evaluating':'mrpe-step-pending')}>
                  <span className="mrpe-step-icon" aria-hidden="true">{t.evidence?'✓':'○'}</span>
                  <div className="mrpe-step-main"><span>ACK {t.stage} — {t.label}</span>{t.evidence&&<small>Wall {fmt(t.evidence.wall)} · spot {fmt(t.evidence.spot)} · evidence #{t.evidence.observation_id}</small>}</div>
                  <div className="mrpe-step-status"><span>{t.evidence?(a.invalidation?'Recorded':'Confirmed'):fresh&&!a.invalidation&&a===latest&&a.steps.find(x=>!x.evidence)===t?'Awaiting':'Pending'}</span>{t.evidence&&<small>{ist(t.evidence.available_at)} IST</small>}</div>
                </div>)}
                {a.invalidation&&<p className="mrpe-invalidation">{readable(a.invalidation.event)} · {ist(a.invalidation.available_at)} IST</p>}
              </section>)}
              {p.id==='MP-001'&&<div className="mrpe-pattern-footer">
                <div><small>Connected shadow models</small><strong>FEC baseline / Assisted FEC (V2D-A-OR-BASE)</strong></div>
                <div><small>Recorded invalidations</small><strong>{invalidated}{invalidated>0&&p.attempts.length>1?' · re-armed':''}</strong></div>
              </div>}
              </div>
            </article>
          })}
        </section>
      })}
      <section className="mrpe-comparison">
        <h4>Independent FEC shadow comparison</h4>
        <div className="mrpe-table-scroll"><table><thead><tr><th>Model</th><th>Recorded position</th><th>Entry route</th><th>Entry IST / spot</th><th>PE strike / premium</th><th>Trigger / context wall</th><th>Closed option points</th></tr></thead><tbody>
          {Object.entries(s?.positions||{}).map(([k,p])=><tr key={k}><td>{k}</td><td>{p?'MODELED OPEN'+(!fresh?' · recorded only':''):'FLAT'}</td><td>{p?.entry_route||'—'}</td><td>{ist(p?.entry_time)} / {fmt(p?.entry_spot)}</td><td>{fmt(p?.strike)} / {fmt(p?.entry_ltp)}</td><td>{fmt(p?.trigger_level)} / {fmt(p?.context_wall_strike)}</td><td>{fmt(s?.summaries?.[k]?.option_net)}</td></tr>)}
          {!Object.keys(s?.positions||{}).length&&<tr><td colSpan={7}>No recorded shadow positions available.</td></tr>}
        </tbody></table></div>
      </section>
      <p className="mrpe-note">Green means recorded evidence, not current entry authorization. Existing FEC, CEC and Row E/F/BE30 remain independent.</p>
    </>}
  </section>
}
