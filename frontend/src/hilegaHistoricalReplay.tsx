import {useEffect,useMemo,useState,useRef} from 'react'
import HilegaDecisionTable,{type HilegaAudit} from './hilegaDecisionTable'
import {overlayDirectionalAuditReports} from './hilegaDirectionalAuditOverlay'
import HilegaDirectionalReplayTrades from './hilegaDirectionalReplayTrades'
import HilegaReplayTradeLedger from './hilegaReplayTradeLedger'
import HilegaCombinedDecisionAudit from './hilegaCombinedDecisionAudit'
import type {Json} from './hilegaCombinedDecisionRows'
import './hilegaHistoricalReplay.css'
import HilegaV15Simulation,{type Simulation} from './hilegaV15Simulation'
import HilegaRecordedReplayCard from './hilegaRecordedReplayCard'
import {recordedE08,recordedNative,type Raw} from './hilegaRecordedReplaySummary'
import {requestHistoricalReplay} from './hilegaHistoricalReplayRequest'

type Session={
  session_date:string
  source:'PHASE7D'|'LIVE_SHADOW'|'SESSION_REPLAY'|'RESEARCH_120'|string
  source_id:string
  status:string
  evidence_level:'FULL'|'STRATEGY'|'SUMMARY'|'PARTIAL'|string
  ce_available:boolean
  expiry:string|null
  available_sources:string[]
}
type Response={
  session_date:string;source:string;source_id:string;evidence_level:string;ce_available:boolean
  input_comparison?:{local_net:number;validated_net:number}
  strategy_version?:string
  reports:HilegaAudit[];report_count:number;audit_chain_ok:boolean|null;audit_chain_issue:string|null
  manifest:Record<string,any>;warning:string;available_sources:string[]
  performance_summary?:Array<Record<string,any>>
  comparison?:Record<string,any>
  parity?:Record<string,any>
  forward_confirmation_eligible?:boolean
  zero_trade_session?:boolean
}
const shortTime=(v:string)=>{
  const d=new Date(v)
  return Number.isNaN(d.getTime())?v:d.toLocaleTimeString('en-IN',{hour:'2-digit',minute:'2-digit',hour12:false,timeZone:'Asia/Kolkata'})
}

export default function HilegaHistoricalReplay(){
  const loadSequence=useRef(0)
  const [sessions,setSessions]=useState<Session[]>([])
  const [selectedDate,setSelectedDate]=useState('')
  const [strategyVersion,setStrategyVersion]=useState<'LIVE'|'CURRENT'|'V1'|'V2'|'V2_ALIGN'|'V2_ALIGN_LEGACY'|'PREVIOUS'|'COMBINED13'|'COMBINED14'|'ROUTE_ONLY'|'NORMAL60'|'NORMAL60FOLLOW'|'V15_E08_SIM'>('LIVE')
  const [pricePath,setPricePath]=useState<'OHLC'|'OLHC'>('OHLC')
  const [simulation,setSimulation]=useState<Simulation|null>(null)
  const [data,setData]=useState<Response|null>(null)
  const [combined,setCombined]=useState<Json|null>(null)
  const [nativeRows,setNativeRows]=useState<Raw[]|null>(null)
  const [error,setError]=useState('')
  const [busy,setBusy]=useState(false)
  const [waitingReplay,setWaitingReplay]=useState(false)
  const [refreshing,setRefreshing]=useState(false)
  const [step,setStep]=useState(false)
  const [cursor,setCursor]=useState(0)
  const [playing,setPlaying]=useState(false)
  const [reviewCheckpoint,setReviewCheckpoint]=useState('')
  const [notes,setNotes]=useState<Record<string,{label:string;note:string}>>({})
  const [note,setNote]=useState('')
  const [label,setLabel]=useState('Unreviewed')

  const reports=useMemo(()=>[...(data?.reports??[])].sort((a,b)=>a.checkpoint.localeCompare(b.checkpoint)),[data])
  const selected=useMemo(()=>sessions.find(x=>x.session_date===selectedDate)??null,[sessions,selectedDate])

  async function refreshSessions(silent=false){
    if(!silent)setRefreshing(true)
    try{
      const r=await fetch('/api/live-shadow/hilega-historical/sessions')
      if(!r.ok)throw new Error(`Sessions HTTP ${r.status}`)
      const body=await r.json()
      const rows:Session[]=body.sessions??[]
      setSessions(rows)
      setSelectedDate(prev=>prev||(rows[0]?.session_date??''))
    }catch(e){if(!silent)setError(String(e))}
    finally{if(!silent)setRefreshing(false)}
  }

  useEffect(()=>{
    let active=true
    const run=async()=>{
      try{
        const r=await fetch('/api/live-shadow/hilega-historical/sessions')
        if(!r.ok)throw new Error(`Sessions HTTP ${r.status}`)
        const body=await r.json()
        if(!active)return
        const rows:Session[]=body.sessions??[]
        setSessions(rows)
        setSelectedDate(prev=>prev||(rows[0]?.session_date??''))
      }catch(e){if(active)setError(String(e))}
    }
    void run()
    const id=window.setInterval(()=>void refreshSessions(true),60000)
    return()=>{active=false;window.clearInterval(id)}
  },[])

  useEffect(()=>{setData(null);setCombined(null);setSimulation(null);setNativeRows(null);setPlaying(false);setCursor(0);setError('')},[selectedDate])

  async function load(){
    if(!selectedDate)return
    const sequence=++loadSequence.current
    setBusy(true);setWaitingReplay(false);setError('');setPlaying(false);setData(null);setCombined(null);setSimulation(null);setNativeRows(null);setCursor(0)
    try{
      const recorded=strategyVersion==='LIVE'
      const current=strategyVersion==='CURRENT'
      const frozen=strategyVersion==='PREVIOUS'
      const encoded=encodeURIComponent(selectedDate)
      if(strategyVersion==='V15_E08_SIM'){
        const r=await fetch(`/api/live-shadow/hilega-rsi-two-route/e08/ohlc-simulation?session_date=${encoded}&price_path=${pricePath}`)
        const result=await r.json()
        if(!r.ok)throw new Error(result.detail??`Simulation HTTP ${r.status}`)
        if(result.model!=='HILEGA_V15_E08_20_20_OHLC_SIMULATION_V1'||result.session_date!==selectedDate||result.price_path!==pricePath||result.profile!=='20/20'||result.status!=='COMPLETE'||result.observation_only!==true||result.execution_enabled!==false||result.recorded_live!==false||result.tick_continuity_verified!==false)
          throw new Error('Invalid simulation response.')
        if(sequence===loadSequence.current)setSimulation(result as Simulation)
        return
      }
      if(current||recorded){
        const cr=await requestHistoricalReplay(`/api/live-shadow/hilega-rsi-two-route/e08/combined-history/session?session_date=${encoded}&mode=${current?'CURRENT':'RECORDED'}`,()=>sequence===loadSequence.current,()=>setWaitingReplay(true))
        if(!cr)return
        if(sequence===loadSequence.current)setWaitingReplay(false)
        if(cr.ok){
          const result=cr.body as Json
          if(result.session!==selectedDate||result.historical_replay!==true||result.chain_verified!==true||result.decision_parity!==true||result.execution_enabled!==false)
            throw new Error('Invalid or mismatched historical E08 replay evidence.')
          if(sequence===loadSequence.current)setCombined(result)
          return
        }
        const failure=cr.body
        if(cr.status===429&&failure?.detail==='E08_REPLAY_BUSY')
          throw new Error('Historical replay is still busy. Please select Reload session shortly; the evidence has not been rejected.')
        if(!(recorded&&cr.status===404&&failure.detail==='NO_PRIMARY_RECORDED_SESSION'))
          throw new Error(`E08 historical replay: ${failure.detail??'HTTP '+cr.status}. Select Live Recorded or Previous Strategy for dates without matching E08 evidence.`)
        // Only dates that did not actually run the integrated primary
        // strategy may use the preserved native live-recorded route.
      }
      const comparison=strategyVersion==='NORMAL60'||strategyVersion==='NORMAL60FOLLOW'
      const url=strategyVersion==='ROUTE_ONLY'
        ? `/api/live-shadow/hilega-rsi-two-route/current-session?session_date=${encoded}`
        : (strategyVersion==='COMBINED13'||strategyVersion==='COMBINED14')
        ? `/api/live-shadow/hilega-rsi-two-route/previous-combined-session?session_date=${encoded}&version=${strategyVersion==='COMBINED14'?'1.4.0':'1.3.0'}`
        : comparison
        ? `/api/live-shadow/hilega-rsi-two-route/configuration-session?session_date=${encoded}&configuration=${strategyVersion==='NORMAL60'?'NORMAL_BODY60':'NORMAL_BODY60_FOLLOWUP'}`
        : frozen
        ? `/api/live-shadow/hilega-rsi-two-route/previous-session?session_date=${encoded}`
        : recorded
        ? `/api/live-shadow/hilega-historical/session?session_date=${encoded}&source=DIRECTIONAL_LIVE_SHADOW`
        : `/api/live-shadow/hilega-historical/strategy-test?session_date=${encoded}&strategy=${encodeURIComponent(strategyVersion)}`
      const r=await fetch(url)
      if(!r.ok)throw new Error(`Session HTTP ${r.status}: ${await r.text()}`)
      const body=await r.json() as Response
      if(recorded && !['LIVE_SHADOW','DIRECTIONAL_LIVE_SHADOW','PHASE7D'].includes(body.source))
        throw new Error('No recorded live evidence for this date. Choose Current Strategy (Replay) or a Previous Strategy for a reconstruction; replay outcomes are not live records.')
      if(recorded){
        const dr=await fetch(`/api/live-shadow/hilega-directional-candles/historical?session_date=${encodeURIComponent(selectedDate)}`)
        if(dr.ok){
          const directional=await dr.json()
          const rows=(directional.rows??[]).filter((row:any)=>(body.reports??[]).some((report:any)=>report.checkpoint===row.bar_timestamp && (!report.strategy?.strategy_version || report.strategy.strategy_version===row.strategy_version)))
          if(sequence===loadSequence.current&&directional.session_date===selectedDate)setNativeRows(rows)
          body.reports=overlayDirectionalAuditReports(body.reports??[],rows)
          body.report_count=body.reports.length
        }
      }
      // Keep recorded strategy versions and the selected evidence source intact.
      if(sequence===loadSequence.current)setData(body)
    }catch(e){if(sequence===loadSequence.current)setError(String(e))}finally{if(sequence===loadSequence.current){setBusy(false);setWaitingReplay(false)}}
  }

  useEffect(()=>{
    if(selectedDate)void load()
    return()=>{++loadSequence.current}
  // A selected date is a complete replay request; no separate Load click is required.
  // eslint-disable-next-line react-hooks/exhaustive-deps
  },[selectedDate,strategyVersion,pricePath])

  useEffect(()=>{
    if(!selectedDate||strategyVersion!=='LIVE'||selected?.status==='COMPLETE')return
    const id=window.setInterval(()=>void load(),60000)
    return()=>window.clearInterval(id)
  // Active/partial recorded evidence refreshes automatically; completed days are immutable.
  // eslint-disable-next-line react-hooks/exhaustive-deps
  },[selectedDate,selected?.status,strategyVersion])

  useEffect(()=>{
    if(!playing||!step||!reports.length)return
    const handle=window.setInterval(()=>setCursor(i=>Math.min(i+1,reports.length-1)),1200)
    return()=>clearInterval(handle)
  },[playing,step,reports.length])
  useEffect(()=>{if(cursor>=reports.length-1)setPlaying(false)},[cursor,reports.length])

  const until=step ? reports[Math.min(cursor,reports.length-1)]?.checkpoint??'' : undefined
  const reviewKey=`hime-review:${selectedDate}`
  useEffect(()=>{
    try{setNotes(JSON.parse(localStorage.getItem(reviewKey)??'{}'))}catch{setNotes({})}
    setReviewCheckpoint('')
  },[reviewKey])
  useEffect(()=>{
    const saved=notes[reviewCheckpoint]
    setNote(saved?.note??'');setLabel(saved?.label??'Unreviewed')
  },[reviewCheckpoint,notes])
  function save(){
    if(!reviewCheckpoint)return
    const next={...notes,[reviewCheckpoint]:{label,note}}
    localStorage.setItem(reviewKey,JSON.stringify(next));setNotes(next)
  }
  function download(){
    const blob=new Blob([JSON.stringify({session_date:selectedDate,source:data?.source,reviews:notes},null,2)],{type:'application/json'})
    const href=URL.createObjectURL(blob)
    const a=document.createElement('a');a.href=href;a.download=`hilega-${selectedDate}-manual-review.json`;a.click();URL.revokeObjectURL(href)
  }

  return <section className="hime-replay" aria-label="Hilega historical replay">
    <h3>Hilega-Milega · Session Replay</h3>
    <p>Live Recorded shows the strategy that actually ran on the selected date. Verified E08 session replay uses the recorded session strategy, not the upgraded v1.5 OHLC-path simulation. Dates without matching E08 evidence cannot be replayed with fabricated spot triggers. Current v1.5 route-only replay and Previous Strategy use local candles; frozen v1.4/v1.3 preserve route-owned exits without E08, the earlier Hilega, WMA-gap, legacy alignment and frozen RSI choices. Backtests never submit orders or relabel live history.</p>

    <div className="hime-controls">
      <label>Session date <select aria-label="Hilega historical session" value={selectedDate} onChange={e=>setSelectedDate(e.target.value)}>
        {!sessions.length&&<option value="">No Hilega sessions available</option>}
        {sessions.map(s=><option value={s.session_date} key={s.session_date}>
          {s.session_date} · {s.evidence_level} · {s.source}{s.ce_available?' · CE':''}
        </option>)}
      </select></label>
      <label>Strategy <select aria-label="Hilega historical strategy" value={['V1','V2','V2_ALIGN_LEGACY','PREVIOUS','COMBINED13','COMBINED14','NORMAL60','NORMAL60FOLLOW'].includes(strategyVersion)?'PREVIOUS':strategyVersion} onChange={e=>setStrategyVersion(e.target.value as 'LIVE'|'CURRENT'|'PREVIOUS'|'ROUTE_ONLY'|'V15_E08_SIM')}>
        <option value="LIVE">Live Recorded</option>
        <option value="CURRENT">Verified E08 20/20 session replay</option>
        <option value="V15_E08_SIM">HILEGA V1.5.0 + E08 20/20 (1m simulation)</option>
        <option value="ROUTE_ONLY">Current v1.5.0 route-owned replay (without E08)</option>
        <option value="PREVIOUS">Previous Strategy</option>
      </select></label>
      {['V1','V2','V2_ALIGN_LEGACY','PREVIOUS','COMBINED13','COMBINED14','NORMAL60','NORMAL60FOLLOW'].includes(strategyVersion)&&<label>Previous strategy <select aria-label="Previous Hilega strategy" value={strategyVersion} onChange={e=>setStrategyVersion(e.target.value as 'V1'|'V2'|'V2_ALIGN_LEGACY'|'PREVIOUS'|'COMBINED13'|'COMBINED14'|'ROUTE_ONLY'|'NORMAL60'|'NORMAL60FOLLOW')}>
        <option value="COMBINED14">Combined Hilega — frozen 1.4.0 (without E08)</option>
        <option value="COMBINED13">Combined Hilega — previous live strategy (1.3.0)</option>
        <option value="NORMAL60">Normal-only BODY60 (comparison)</option>
        <option value="NORMAL60FOLLOW">Normal BODY60 + zone follow-up (comparison)</option>
        <option value="PREVIOUS">RSI exit + EMA zones — Moderate every entry (1.1.0)</option>
        <option value="V1">Hilega v1 (canonical historical replay)</option>
        <option value="V2">WMA-gap V2 (historical observation)</option>
        <option value="V2_ALIGN_LEGACY">Hilega alignment + dual exit (legacy)</option>
      </select></label>}
      {strategyVersion!=='LIVE'&&<label>Replay date <input aria-label="Historical replay date" type="date" value={selectedDate} onChange={e=>setSelectedDate(e.target.value)}/></label>}
      {strategyVersion==='V15_E08_SIM'&&<label>Modeled price path <select aria-label="Modeled 1-minute price path" value={pricePath} onChange={e=>setPricePath(e.target.value as 'OHLC'|'OLHC')}><option value="OHLC">Open–High–Low–Close</option><option value="OLHC">Open–Low–High–Close</option></select></label>}
      {strategyVersion==='CURRENT'&&<span>Recorded session rules + E08 20/20 · verified timestamped input ledger (not a v1.5 simulation)</span>}
      {strategyVersion==='PREVIOUS'&&<span>Reconstructed from local candles · preserved version 1.1.0</span>}
      <button onClick={()=>void load()} disabled={!selectedDate||busy}>{waitingReplay?'Waiting for replay…':busy?'Loading…':'Reload session'}</button>
      <button onClick={()=>void refreshSessions()} disabled={refreshing}>{refreshing?'Refreshing…':'Refresh sessions'}</button>
    </div>

    {selected&&<div className="hime-meta">
      <span>Available source: {selected.source}</span>
      <span>Evidence: {selected.evidence_level}</span>
      <span>CE: {selected.ce_available?'AVAILABLE':'NOT RECORDED'}</span>
      <span>Status: {selected.status}</span>
    </div>}

    {waitingReplay&&<p role="status">Another verified replay is running. Waiting for its worker slot; retrying automatically.</p>}
    {error&&<p role="alert" className="hime-error">{error}</p>}

    {simulation&&<HilegaV15Simulation key={selectedDate+pricePath} data={simulation}/>}

    {combined&&<>
      {strategyVersion==='LIVE'&&<HilegaRecordedReplayCard key={selectedDate+'-recorded'} day={selectedDate} view={recordedE08(combined,selectedDate)}/>}
      <details className="panel" key={selectedDate+'-'+strategyVersion+'-audit'} open={strategyVersion==='CURRENT'}><summary>Full-session detailed {combined.source==='RECORDED_PRIMARY_E08'?'recorded event audit':'verified replay event audit'}</summary><HilegaCombinedDecisionAudit key={selectedDate+'-'+strategyVersion} poll={{data:combined,err:''}} reports={[]} primaryOnly historical/></details>
    </>}

    {data&&<>
      <div className="hime-meta">
        <span>Session: {data.session_date}</span>
        <span>Loaded from: {data.source}</span>
        <span>Strategy: {data.strategy_version??strategyVersion}</span>
        <span>Evidence: {data.evidence_level}</span>
      {(strategyVersion==='PREVIOUS'||strategyVersion==='COMBINED13'||strategyVersion==='COMBINED14'||strategyVersion==='ROUTE_ONLY'||strategyVersion==='NORMAL60'||strategyVersion==='NORMAL60FOLLOW'||strategyVersion==='CURRENT')&&<span>Inputs: {data.manifest?.input_basis??'LOCAL CANDLE CACHE'} · Warmup sessions: {data.manifest?.warmup_sessions??'see source manifest'}</span>}
        <span>CE: {data.ce_available?'AVAILABLE':'NOT RECORDED'}</span>
        <span>Checkpoints: {reports.length}</span>
        <span>Audit chain: {data.audit_chain_ok===null?'N/A':data.audit_chain_ok?'PASS':'FAIL'}</span>
      </div>
      {data.input_comparison&&<p className="hime-warning">Input comparison: local cache {data.input_comparison.local_net.toFixed(2)} points; validated research {data.input_comparison.validated_net.toFixed(2)} points. Select Validated research inputs to inspect the parity-tested trades. Different input histories can produce different prices and indicators.</p>}
      <p className="hime-warning">{data.warning} {data.audit_chain_issue??''}</p>

      {data.parity?.status==='PARITY_MISMATCH'&&<section className="hime-performance" aria-label="Forward replay parity diagnostic">
        <h4>Forward replay parity · ACTION REQUIRED</h4>
        <p>Recorded live evidence contains {data.parity.recorded_live_signals} signals / {data.parity.recorded_live_completed} completed trades, while final-candle replay contains {data.parity.canonical_replay_signals} signals / {data.parity.canonical_replay_completed} completed trades. This session is diagnostic and is not counted as a valid zero-trade V1/V2 result.</p>
        <div className="hime-performance-scroll"><table><thead><tr><th>Recorded time</th><th>Direction</th><th>Recorded live event</th><th>Replay match</th></tr></thead><tbody>
          {(data.parity.recorded_live_entries??[]).map((row:any,index:number)=><tr key={`${row.timestamp}-${row.event_type}-${index}`}><td>{shortTime(row.timestamp)}</td><td>{row.direction}</td><td>{row.event_type}</td><td className="hime-loss">MISSING FROM FINAL-CANDLE REPLAY</td></tr>)}
        </tbody></table></div>
      </section>}

      {data.performance_summary&&<section className="hime-performance" aria-label="Daily Nifty points performance">
        <h4>Daily strategy performance · Nifty points (full session)</h4>
        <div className="hime-performance-scroll"><table><thead><tr><th>Strategy</th><th>Signals</th><th>Entries</th><th>Denied</th><th>Wins / Losses</th><th>Points gained</th><th>Points lost</th><th>Net points</th><th>Gain / Loss</th><th>Win rate</th></tr></thead><tbody>
          {data.performance_summary.map((m:any)=><tr key={m.strategy_id}><td><strong>{m.strategy_id}</strong>{m.available===false&&<small>Unavailable: {m.unavailable_reason}</small>}</td><td>{m.available===false?'—':m.signals}</td><td>{m.available===false?'—':m.entries}</td><td>{m.available===false?'—':m.denied}</td><td>{m.available===false?'—':`${m.winning_trades} / ${m.losing_trades}`}</td><td className="hime-gain">{m.available===false?'—':Number(m.gross_points_gained).toFixed(2)}</td><td className="hime-loss">{m.available===false?'—':Number(m.gross_points_lost).toFixed(2)}</td><td>{m.available===false?'—':`${Number(m.net_points)>0?'+':''}${Number(m.net_points).toFixed(2)}`}</td><td>{m.available===false?'—':m.gain_loss_ratio===null?(Number(m.gross_points_gained)>0&&Number(m.gross_points_lost)===0?'∞':'—'):Number(m.gain_loss_ratio).toFixed(3)}</td><td>{m.available===false||m.win_rate_pct==null?'—':`${Number(m.win_rate_pct).toFixed(2)}%`}</td></tr>)}
        </tbody></table></div>
        {data.comparison&&<p><strong>WMA-gap vs v1:</strong> {Number(data.comparison.candidate_net_delta_vs_v1)>=0?'+':''}{Number(data.comparison.candidate_net_delta_vs_v1).toFixed(2)} points · Losses avoided {data.comparison.losses_avoided} · Winners denied {data.comparison.winners_denied}</p>}
      </section>}

      {data.evidence_level==='SUMMARY'&&<p className="hime-warning">
        This 120-session research day contains entry/exit summary evidence only. It is selectable now, but full five-minute conditions and exact CE lifecycle require a richer recorded replay for that date.
      </p>}

      <div className="hime-controls">
        <button onClick={()=>{setStep(false);setPlaying(false)}} aria-pressed={!step}>Full-session table</button>
        <button onClick={()=>{setStep(true);setCursor(0);setPlaying(false)}} aria-pressed={step} disabled={!reports.length}>Candle-by-candle mode</button>
        {step&&reports.length>0&&<>
          <button onClick={()=>{setCursor(0);setPlaying(false)}}>Reset</button>
          <button disabled={cursor===0} onClick={()=>{setCursor(i=>i-1);setPlaying(false)}}>◀ Previous</button>
          <button disabled={cursor>=reports.length-1} onClick={()=>setPlaying(p=>!p)}>{playing?'Pause':'Play'}</button>
          <button disabled={cursor>=reports.length-1} onClick={()=>{setCursor(i=>i+1);setPlaying(false)}}>Next ▶</button>
          <label>Checkpoint <input aria-label="Replay checkpoint" type="range" min={0} max={Math.max(0,reports.length-1)} value={cursor} onChange={e=>{setCursor(Number(e.target.value));setPlaying(false)}} /></label>
          <strong>{cursor+1}/{reports.length} · {shortTime(reports[Math.min(cursor,reports.length-1)].checkpoint)} IST</strong>
        </>}
      </div>

      {strategyVersion==='LIVE'&&data.session_date===selectedDate&&<HilegaRecordedReplayCard key={selectedDate+'-native'} day={selectedDate} view={recordedNative(nativeRows,selectedDate,data.strategy_version??'Version unavailable')} visibleUntil={until}/>}
      {(strategyVersion==='PREVIOUS'||strategyVersion==='COMBINED13'||strategyVersion==='COMBINED14'||strategyVersion==='ROUTE_ONLY'||strategyVersion==='NORMAL60'||strategyVersion==='NORMAL60FOLLOW'||strategyVersion==='CURRENT'||strategyVersion==='V2_ALIGN_LEGACY') ? <HilegaReplayTradeLedger data={data} visibleUntil={until}/> : <>
      {data?.source==='RECOVERED_HISTORICAL_REPLAY' ? <section className="panel"><h4>Recovered NIFTY trades · no option fills</h4><div style={{overflowX:'auto'}}><table><thead><tr><th>Direction</th><th>Signal candle</th><th>Decision</th><th>Entry time</th><th>Entry NIFTY</th><th>Exit candle</th><th>Exit NIFTY</th><th>Points</th><th>Canonical points</th></tr></thead><tbody>{((data as any).recovered_trades??[]).map((r:any)=><tr key={r.trade_id}><td>{r.direction}</td><td>{shortTime(r.entry_timestamp)}</td><td>{strategyVersion==='V1'?'ENTRY':r.candidate_decision}</td><td>{strategyVersion==='V1'?shortTime(r.entry_timestamp):r.candidate_entry_timestamp?shortTime(r.candidate_entry_timestamp):'—'}</td><td>{strategyVersion==='V1'?Number(r.entry_price).toFixed(2):r.candidate_entry_price==null?'—':Number(r.candidate_entry_price).toFixed(2)}</td><td>{shortTime(r.exit_timestamp)}</td><td>{Number(r.exit_price).toFixed(2)}</td><td>{strategyVersion==='V1'?Number(r.canonical_points).toFixed(2):r.candidate_points==null?'Not entered':Number(r.candidate_points).toFixed(2)}</td><td>{Number(r.canonical_points).toFixed(2)}</td></tr>)}</tbody></table></div><p>Denied V2 rows show the original canonical exit for comparison, not a V2 exit. Times are candle labels; no fees or slippage included.</p></section> : strategyVersion==='LIVE' ? <HilegaDirectionalReplayTrades sessionDate={selectedDate} /> : <p>Selected historical strategy: entries, exits and blocked signals are shown in the candle audit below.</p>}

      </>}
      <details className="panel" key={selectedDate+'-'+strategyVersion+'-decision-audit'} open>
      <summary>{step?'Candle-by-candle detailed':'Full-session detailed'} {strategyVersion==='LIVE'?'recorded':'reconstructed replay'} event audit</summary>
      <HilegaDecisionTable key={`${selectedDate}-${data.source}-${step?'step':'full'}`} reports={reports}
        mode="HISTORICAL" visibleUntil={until}
        emptyMessage={data.parity?.status==='PARITY_MISMATCH'
          ? 'WMA-gap decision audit is blocked: recorded live signals were not materialized into the forward V1 control. Rebuild this forward session from authoritative recorded-live lifecycles.'
          : 'No Hilega strategy rows were recorded for this session.'}
        onSelected={setReviewCheckpoint}/>
      </details>

      <div className="hime-review"><h4>Manual review (separate from immutable audit)</h4>
        <p>Selected checkpoint: {reviewCheckpoint?shortTime(reviewCheckpoint):'Select View audit on a row'}</p>
        <label>Classification <select value={label} disabled={!reviewCheckpoint} onChange={e=>setLabel(e.target.value)}>
          {['Unreviewed','Correct','Needs investigation','Possible missed opportunity','Possible incorrect entry or exit','Data discrepancy'].map(v=><option key={v}>{v}</option>)}
        </select></label>
        <textarea value={note} disabled={!reviewCheckpoint} onChange={e=>setNote(e.target.value)} placeholder="Compare the selected checkpoint with your external chart"/>
        <button disabled={!reviewCheckpoint} onClick={save}>Save observation</button>
        <button onClick={download}>Export reviews JSON</button>
      </div>
    </>}
  </section>
}


