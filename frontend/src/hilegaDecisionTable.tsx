import {startE08Polling} from './hilegaE08Polling'
import E08TradeAudit from './hilegaE08TradeAudit'
import HilegaVwapAudit from './hilegaVwapAudit'
import HilegaPcrAuditCard from './hilegaPcrContext'
import { Fragment, useEffect, useMemo, useState } from 'react'
import './hilegaDecisionTable.css'

/* Pure presentation of canonical Hilega audit reports. No strategy decisions are
   recalculated, no market requests are made, and no execution APIs are called. */
export type HilegaAudit = {
  checkpoint: string
  audit_row_id?: string
  audit_sequence?: number
  linked_signal_bar?: string
  bar?: Record<string, any>
  indicators?: Record<string, any>
  conditions?: Record<string, any>
  strategy?: Record<string, any>
  route_a?: Record<string, any>
  route_b?: Record<string, any>
  transitions?: Array<Record<string, any>>
  option_candidate?: Record<string, any> | null
  option_market_snapshot?: Record<string, any> | null
  option_lifecycle?: Record<string, any> | null
  projection?: Record<string, any> | null
  audit_integrity?: Record<string, any>
  safety?: Record<string, any>
}
type Filter = 'ALL' | 'DETECTED' | 'ENTRY' | 'EXIT' | 'ACTIVE' | 'REJECTED' | 'REVIEW'
type Kind = 'DETECTED' | 'ENTRY' | 'EXIT' | 'ACTIVE' | 'REJECTED' | 'NONE'
export type DisplayKind = Kind | 'REVIEW'
const list = (x:unknown): any[] => Array.isArray(x) ? x : []
const val = (x:any) => x===undefined || x===null || x==='' ? '—' : String(x)
const money = (x:any) => x===undefined || x===null || !Number.isFinite(Number(x)) ? '—' : Number(x).toFixed(2)
const pct = (x:any) => x===undefined || x===null || !Number.isFinite(Number(x)) ? '—' : `${Number(x).toFixed(2)}%`
const clock = (x:any) => {
  if(!x)return '—'
  const d=new Date(String(x))
  return Number.isNaN(d.getTime())?String(x):d.toLocaleTimeString('en-IN',{timeZone:'Asia/Kolkata',hour12:false,hour:'2-digit',minute:'2-digit'})
}
export const shortDateTime = (x:any) => {
  if(!x)return '—'
  const d=new Date(String(x))
  if(Number.isNaN(d.getTime()))return String(x)
  const parts=new Intl.DateTimeFormat('en-IN',{timeZone:'Asia/Kolkata',month:'numeric',day:'numeric',hour:'2-digit',minute:'2-digit',hour12:false}).formatToParts(d)
  const get=(t:string)=>parts.find(x=>x.type===t)?.value??''
  return `${get('month')}/${get('day')} ${get('hour')}:${get('minute')}`
}

const candleTiming=(r:HilegaAudit)=>{
  if(r.strategy?.decision_timestamp)return {window:shortDateTime(r.strategy.decision_timestamp),processed:null as string|null,label:null as string|null}
  const start=new Date(String(r.checkpoint))
  if(Number.isNaN(start.getTime()))return {window:shortDateTime(r.checkpoint),processed:null as string|null,label:null as string|null}
  const end=new Date(start.getTime()+5*60_000)
  const day=new Intl.DateTimeFormat('en-IN',{timeZone:'Asia/Kolkata',month:'2-digit',day:'2-digit'}).format(start)
  const hm=(d:Date)=>d.toLocaleTimeString('en-IN',{timeZone:'Asia/Kolkata',hour12:false,hour:'2-digit',minute:'2-digit'})
  const hms=(x:any)=>{
    if(!x)return null
    const d=new Date(String(x))
    return Number.isNaN(d.getTime())?null:d.toLocaleTimeString('en-IN',{timeZone:'Asia/Kolkata',hour12:false,hour:'2-digit',minute:'2-digit',second:'2-digit'})
  }
  const records=list(r.audit_integrity?.records)
  const processed=records.find((x:any)=>x.stage==='UNDERLYING_5M_BUILD')
  const recovered=records.find((x:any)=>x.stage==='BOOTSTRAP_RECOVERED_CHECKPOINT')
  return {
    window:`${day} ${hm(start)}–${hm(end)}`,
    processed:hms(processed?.event_time??recovered?.event_time),
    label:processed?'processed':recovered?'recovered':null,
  }
}
const json=(v:unknown)=>JSON.stringify(v??{},null,2)
const isEntry=(x:any)=>String(x?.event_type??'').startsWith('ENTRY_')||String(x?.event_type??'')==='WMA_GAP_ENTRY'
const isExit=(x:any)=>String(x?.event_type??'').includes('EXIT')
const auditKey=(r:HilegaAudit)=>r.audit_row_id??r.checkpoint
const transitions=(r:HilegaAudit)=>list(r.transitions)
const sameInstant=(a:any,b:any):boolean=>{
  if(!a||!b)return false
  const ams=new Date(String(a)).getTime(),bms=new Date(String(b)).getTime()
  if(Number.isFinite(ams)&&Number.isFinite(bms))return ams===bms
  return String(a)===String(b)
}
// Canonical audit reports deliberately include linked lifecycle evidence so an
// entry row can show the eventual CE exit. Those linked future transitions must
// never classify the *current candle*. Only transitions whose event_time is the
// current checkpoint are eligible for the row's decision label.
export const checkpointTransitions=(r:HilegaAudit)=>transitions(r).filter(t=>sameInstant(t?.event_time,r.checkpoint))
// Display classifications are derived from the current checkpoint's strategy
// transition/result only. Explicit ENTRY is checked before EXIT so a linked
// future exit attached to an entry audit can never overwrite BULLISH_ENTRY.
const reportDirection=(r:HilegaAudit):'BULLISH'|'BEARISH'=>{
  const ownerAfter=String(r.strategy?.owner_after??'').toUpperCase()
  const ownerBefore=String(r.strategy?.owner_before??'').toUpperCase()
  const stateAfter=String(r.strategy?.state_after??'').toUpperCase()
  const action=String(r.strategy?.directional_action??'').toUpperCase()

  // Visible decision direction follows the exclusive active owner first.
  // Opposite-side ARMED state may remain preserved internally, but it must not
  // replace the displayed active trade with an opposite candidate.
  if(ownerAfter==='BULLISH')return 'BULLISH'
  if(ownerAfter==='BEARISH')return 'BEARISH'
  if(stateAfter==='BULLISH_ACTIVE')return 'BULLISH'
  if(stateAfter==='BEARISH_ACTIVE')return 'BEARISH'

  // On exit owner_after is NONE, so use the recorded exit action / prior owner.
  if(action.startsWith('BULLISH_'))return 'BULLISH'
  if(action.startsWith('BEARISH_'))return 'BEARISH'
  if(ownerBefore==='BULLISH'&&action.includes('EXIT'))return 'BULLISH'
  if(ownerBefore==='BEARISH'&&action.includes('EXIT'))return 'BEARISH'

  // When no trade is active, candidate direction comes from the recorded
  // directional evidence.
  // PENDING_DIRECTION_DISPLAY_FIX: audited exclusive flags precede stale/default direction.
  const pendingBullish=r.strategy?.bullish_armed===true
  const pendingBearish=r.strategy?.bearish_armed===true
  if(pendingBearish&&!pendingBullish)return 'BEARISH'
  if(pendingBullish&&!pendingBearish)return 'BULLISH'
  const pendingChecks=list(r.conditions?.wma_gap_checks)
  const pendingDirections=[...new Set(pendingChecks.map((c:any)=>String(c?.direction??'').toUpperCase()).filter((d:string)=>d==='BULLISH'||d==='BEARISH'))]
  if(pendingDirections.length===1)return pendingDirections[0] as 'BULLISH'|'BEARISH'
  const explicit=String(r.strategy?.direction??'').toUpperCase()
  if(explicit==='BEARISH')return 'BEARISH'
  if(explicit==='BULLISH')return 'BULLISH'
  const events=list(r.strategy?.events_emitted).map(x=>String(x).toUpperCase())
  if(events.some(x=>x.includes('BEARISH')))return 'BEARISH'
  if(events.some(x=>x.includes('BULLISH')||x.startsWith('ENTRY_PATH1_')))return 'BULLISH'
  const bearishState=String(r.strategy?.bearish_state??'').toUpperCase()
  if(bearishState.includes('BEARISH_ACTIVE')||bearishState.includes('BEARISH_PATH1_ARMED'))return 'BEARISH'
  return 'BULLISH'
}

export function eventKind(r:HilegaAudit):Kind {
  const t=checkpointTransitions(r)
  const events=list(r.strategy?.events_emitted).map(String)
  const directionalAction=String(r.strategy?.directional_action??'').toUpperCase()
  const bullishArmed=r.strategy?.bullish_armed===true
  const bearishArmed=r.strategy?.bearish_armed===true

  if(t.some(isEntry)||events.some(x=>x.startsWith('ENTRY_')))return 'ENTRY'
  if(t.some(isExit)||events.some(x=>x.includes('EXIT')))return 'EXIT'
  if(events.some(x=>x.includes('NO_ENTRY_BY_T10')))return 'REJECTED'
  if(events.some(x=>x.startsWith('WMA_GAP_SIGNAL')||x==='WMA_GAP_WAIT'||x.includes('POST_T10')))return 'DETECTED'

  // Informational ARMED/candidate evidence may coexist with the opposite active
  // trade owner. Detect it before ACTIVE so it is not flattened into a
  // continuation row merely because state_after reflects the exclusive owner.
  if(
    directionalAction==='ARMED_INFORMATION' ||
    events.some(x=>/CANDIDATE|ARMED|DETECT|OPENING_HOLD/.test(x)) ||
    bullishArmed || bearishArmed ||
    ['PATH1_ARMED','BEARISH_PATH1_ARMED'].includes(String(r.strategy?.state_after??'').toUpperCase())
  )return 'DETECTED'

  if(['BULLISH_ACTIVE','BEARISH_ACTIVE'].includes(String(r.strategy?.state_after??'').toUpperCase()))return 'ACTIVE'
  if(events.some(x=>x.includes('REJECTED')))return 'REJECTED'
  return 'NONE'
}
export function decisionText(r:HilegaAudit):string {
  if(list(r.strategy?.events_emitted).includes('SESSION_CLOSED'))return 'SESSION CLOSED / NO ENTRY'
  const direction=reportDirection(r)
  switch(eventKind(r)) {
    case 'ENTRY':return `${direction}_ENTRY`
    case 'ACTIVE':return `${direction}_CONTINUATION`
    case 'EXIT':return `${direction}_EXIT`
    case 'DETECTED':return `${direction}_CANDIDATE / ARMED`
    case 'REJECTED':return 'SETUP REJECTED'
    default:return 'NO_SIGNAL'
  }
}
export function displayDecisionText(kind:DisplayKind,direction:'BULLISH'|'BEARISH'|null='BULLISH'):string {
  if(direction===null&&['ENTRY','ACTIVE','EXIT','DETECTED'].includes(kind))return 'REVIEW_REQUIRED'
  switch(kind){
    case 'ENTRY':return `${direction}_ENTRY`
    case 'ACTIVE':return `${direction}_CONTINUATION`
    case 'EXIT':return `${direction}_EXIT`
    case 'DETECTED':return `${direction}_CANDIDATE / ARMED`
    case 'REJECTED':return 'SETUP REJECTED'
    case 'REVIEW':return 'REVIEW_REQUIRED'
    default:return 'NO_SIGNAL'
  }
}
// Preserve the original entry route on continuation and exit, when earlier
// records in the currently available timeline prove it. Never infer an origin
// from a later successful trade or a future candle.
export function pathText(r:HilegaAudit,carriedRoute?:string):string {
  const route=r.strategy?.selected_route
  if(route)return String(route).replaceAll('_',' ')
  const events=list(r.strategy?.events_emitted).map(String)
  const origin=checkpointTransitions(r).find(isEntry)
  const source=origin?.source
  if(source)return String(source).replaceAll('_',' ')
  if(events.some(x=>x.startsWith('OPENING_')) || [r.strategy?.state_before,r.strategy?.state_after].some(x=>String(x??'').startsWith('OPENING_')))return 'Opening path'
  if(carriedRoute)return carriedRoute
  if(r.route_a?.eligible===true && r.route_b?.eligible===true)return 'Route A / Route B'
  if(r.route_a?.eligible===true)return 'Route A'
  if(r.route_b?.eligible===true)return 'Route B'
  if(eventKind(r)==='ACTIVE'||eventKind(r)==='EXIT')return 'Entry route not in available records'
  if(r.strategy?.state_after)return val(r.strategy.state_after).replaceAll('_',' ')
  return 'Not evaluated'
}
export type DecisionRow = {
  entryReconstructed:boolean
  displayDirection:'BULLISH'|'BEARISH'|null
  report:HilegaAudit
  origin:string|null
  originRoute:string|null
  entryNifty:number|null
  niftyPoints:number|null
  rawKind:Kind
  displayKind:DisplayKind
  lifecycleIssue:string|null
}
const explicitOrigin=(r:HilegaAudit):string|null=>{
  const direct=r.linked_signal_bar
  if(direct)return String(direct)
  const exit=checkpointTransitions(r).find(isExit)
  const linked=exit?.details?.original_entry_time
  return linked?String(linked):null
}
const finiteNumber=(x:any):number|null=>x===null||x===undefined||x===''||!Number.isFinite(Number(x))?null:Number(x)
const currentNifty=(r:HilegaAudit):number|null=>finiteNumber(r.bar?.close)
const entryNiftyAt=(r:HilegaAudit):number|null=>{
  const entry=checkpointTransitions(r).find(isEntry)
  // Canonical entries use transition price. Restart-reconstructed entries also
  // expose the recorded signal_spot as the projected transition price. Never
  // infer an entry from a later continuation candle.
  return finiteNumber(entry?.price??entry?.entry_price??r.bar?.close)
}
export function niftyPointsFromEntry(current:any,entry:any,direction:string="BULLISH"):number|null {
  const c=finiteNumber(current),e=finiteNumber(entry)
  return c===null||e===null?null:(c-e)*(direction==="BEARISH"?-1:1)
}
export function shortRuleText(
  r:HilegaAudit,
  kind:DisplayKind,
  lifecycleIssue?:string|null,
  directionOverride?:'BULLISH'|'BEARISH'|null,
):string {
  if(kind==='REVIEW'&&lifecycleIssue==='RECOVERY_OWNER_UNVERIFIED')return directionOverride ? `RECOVERY · LAST RECORDED ${directionOverride} · OWNER UNVERIFIED` : 'RECOVERY · OWNER UNVERIFIED'
  if(r.strategy?.rule_description)return String(r.strategy.rule_description)
  const path=pathText(r).toUpperCase()
  const at=clock(r.checkpoint)
  const direction=directionOverride??reportDirection(r)
  const wmaGap=String(r.strategy?.strategy_id??'')==='HILEGA_WMA_GAP_V2_REPLAY'

  if(wmaGap){
    const action=String(r.strategy?.directional_action??'')
    if(action==='WMA_GAP_ENTRY')return `${direction} WMA-GAP ENTRY · WMA≥0.75 PERSISTED + GAP POSITIVE/EXPANDING`
    if(action==='WMA_GAP_CONTINUATION')return `${direction} WMA-GAP · ACTIVE CANDLE MONITORING`
    if(action==='WMA_GAP_CANONICAL_EXIT')return `${direction} EXIT · UNCHANGED CANONICAL V1 EXIT`
    if(action==='WMA_GAP_NO_ENTRY_BY_T10')return `${direction} DENIED · NO CONFIRMATION BY T+10`
    if(action==='WMA_GAP_POST_T10_OBSERVATION')return `${direction} DENIED · POST-T+10 OBSERVATION ONLY`
    if(action==='WMA_GAP_WAIT')return `${direction} WMA-GAP · WAITING FOR COMPLETE CONFIRMATION`
    if(action==='WMA_GAP_SIGNAL_RECEIVED')return `${direction} CANONICAL SIGNAL · T+10 WATCH STARTED`
  }

  if(kind==='ENTRY'){
    if(path.includes('OPENING')){
      return direction==='BEARISH'
        ? 'BEARISH ENTRY · 09:15 ALIGN <50 → 09:20 RSI<WMA → 09:25 RSI<WMA'
        : 'BULLISH ENTRY · 09:15 ALIGN >50 → 09:20 RSI>WMA → 09:25 RSI>WMA'
    }
    if(path.includes('ROUTE A')){
      return direction==='BEARISH'
        ? 'BEARISH ENTRY · RSI↓EMA + RSI<50 + RSI<WMA'
        : 'BULLISH ENTRY · RSI↑EMA + RSI>50 + RSI>WMA'
    }
    if(path.includes('ROUTE B')){
      return direction==='BEARISH'
        ? 'BEARISH ENTRY · ARMED + (RSI<WMA OR EMA<WMA) + RSI↓ + EMA↓'
        : 'BULLISH ENTRY · ARMED + (RSI>WMA OR EMA>WMA) + RSI↑ + EMA↑'
    }
    return `${direction} ENTRY · RECORDED STRATEGY TRANSITION`
  }
  if(r.strategy?.manual_exit?.status==='REQUESTED')return `${direction} · MANUAL EXIT REQUESTED · WAITING FOR CLOSURE`
  if(kind==='ACTIVE')return `CONTINUE · ${direction}_ACTIVE`
  if(kind==='EXIT'){
    const ev=checkpointTransitions(r).find(isExit)
    const label=String(ev?.event_type??list(r.strategy?.events_emitted).find((x:any)=>String(x).includes('EXIT'))??'')
    if(label.startsWith('MANUAL_EXIT_'))return `${direction} EXIT · MANUAL EXIT`
    if(label.includes('STRUCTURAL_EXIT_BEARISH_RSI_CROSS_ABOVE_WMA21'))return 'BEARISH EXIT · RSI↑WMA21'
    if(label.includes('STRUCTURAL_EXIT_RSI_CROSS_BELOW_WMA21'))return 'BULLISH EXIT · RSI↓WMA21'
    if(label.includes('CUTOFF')||at==='14:55')return `${direction} EXIT · 14:55 CUTOFF`
    return `${direction} EXIT · RECORDED EXIT RULE`
  }
  if(kind==='DETECTED')return `${direction} · ARMED / CANDIDATE`
  if(kind==='REJECTED')return 'REJECTED · ENTRY CONDITIONS FAILED'
  if(kind==='REVIEW')return `REVIEW · ${lifecycleIssue??'LIFECYCLE'}`
  return 'NO_SIGNAL'
}

// Build the visible lifecycle strictly in chronological order. A recorded exit
// cannot become BULLISH_EXIT unless a prior BULLISH_ENTRY is active (or the
// audit explicitly links the row to an earlier entry outside the loaded
// window). Likewise, continuation requires an active entry. This prevents raw
// exit/active fragments from creating impossible UI sequences.
// A same-checkpoint recorded exit and entry are two presentation steps.
// Never manufacture an exit from an opposite entry or from a future linked event.
export function expandRecordedReversals(reports:HilegaAudit[]):HilegaAudit[] {
  return reports.flatMap(report=>{
    const current=checkpointTransitions(report)
    const exit=current.find(isExit),entry=current.find(isEntry)
    if(!exit||!entry)return [report]
    const prior=String(report.strategy?.owner_before??'').toUpperCase()
    const next=reportDirection(report)
    const exitName=String(exit.event_type??'')
    const oldDirection=exitName.includes('BEARISH')?'BEARISH':prior==='BEARISH'?'BEARISH':'BULLISH'
    if(oldDirection===next)return [report]
    const originalEntry=exit.details?.original_entry_time??exit.entry_time
    const oldPrice=exit.details?.original_entry_price??exit.entry_price
    const exitTransition={...exit,details:{...exit.details,
      original_entry_time:originalEntry,original_entry_price:oldPrice}}
    const id=auditKey(report)
    const oldRoute=report.strategy?.original_entry_route
    return [{...report,audit_row_id:`${id}:reversal-exit`,
      linked_signal_bar:originalEntry?String(originalEntry):undefined,
      transitions:[exitTransition],
      strategy:{...report.strategy,owner_before:oldDirection,owner_after:'NONE',
        direction:oldDirection,state_after:'IDLE',directional_action:`${oldDirection}_EXIT`,
        selected_route:oldRoute,events_emitted:[exit.event_type],
        rule_description:`${oldDirection} EXIT · CONFIRMED OPPOSITE ENTRY`}},
      {...report,audit_row_id:`${id}:reversal-entry`,linked_signal_bar:undefined,
       transitions:[entry],strategy:{...report.strategy,owner_before:'NONE',owner_after:next,
         direction:next,state_before:'IDLE',state_after:`${next}_ACTIVE`,
         directional_action:`${next}_ENTRY`,events_emitted:[entry.event_type],
         rule_description:`${next} ENTRY · CONFIRMED REVERSAL`}}]
  })
}
export function preferredAuditReports(reports:HilegaAudit[]):HilegaAudit[] {
  const out:HilegaAudit[]=[], positions=new Map<string,number>()
  const rank=(r:HilegaAudit)=>r.strategy?.audit_status==='PROCESSED'&&r.strategy?.reconstructed!==true?3:r.strategy?.audit_status==='RECOVERED'||r.strategy?.reconstructed===true?1:2
  for(const r of reports){
    if(r.strategy?.strategy_id!=='HILEGA_RSI_TWO_ROUTE_CONFIRMED_MIDPOINT'){out.push(r);continue}
    const ms=new Date(r.checkpoint).getTime()
    const phase=String(r.audit_row_id??'').match(/:reversal-(exit|entry)$/)?.[0]??''
    const key=[Number.isFinite(ms)?ms:r.checkpoint,r.strategy?.strategy_version??'',phase].join('|')
    const existing=positions.get(key)
    if(existing===undefined){positions.set(key,out.length);out.push(r)}
    else if(rank(r)>rank(out[existing]))out[existing]=r
  }
  return out
}
export function deriveDecisionRows(reports:HilegaAudit[]):DecisionRow[] {
  let entryReconstructed=false
  let active=false,activeDirection:'BULLISH'|'BEARISH'|null=null,origin:string|null=null,originRoute:string|null=null,entryNifty:number|null=null,sessionDate:string|null=null
  return expandRecordedReversals(preferredAuditReports(reports).sort((a,b)=>a.checkpoint.localeCompare(b.checkpoint))).map(report=>{
    const date=report.checkpoint.slice(0,10)
    const timelineKey=date+'|'+String(report.strategy?.strategy_version??'legacy')
    if(sessionDate!==timelineKey){active=false;activeDirection=null;origin=null;originRoute=null;entryNifty=null;entryReconstructed=false;sessionDate=timelineKey}
    const rawKind=eventKind(report)
    const linked=explicitOrigin(report)
    let displayKind:DisplayKind=rawKind
    let lifecycleIssue:string|null=null

    const nativeRecovery=report.strategy?.strategy_id==='HILEGA_RSI_TWO_ROUTE_CONFIRMED_MIDPOINT' && (report.strategy?.reconstructed===true||report.strategy?.audit_status==='RECOVERED')
    if(nativeRecovery){
      displayKind='REVIEW'
      lifecycleIssue='RECOVERY_OWNER_UNVERIFIED'
    }else if(rawKind==='ENTRY'){
      if(active){
        displayKind='REVIEW'
        lifecycleIssue='ENTRY_WHILE_DIRECTIONAL_ACTIVE'
      }else{
        displayKind='ENTRY'
        active=true
        activeDirection=reportDirection(report)
        origin=report.checkpoint
        originRoute=pathText(report)
        entryNifty=entryNiftyAt(report)
        entryReconstructed=report.strategy?.reconstructed===true
      }
    }else if(rawKind==='EXIT'){
      if(active){
        displayKind='EXIT'
        if(linked)origin=linked
      }else if(linked){
        // Valid when a live/replay API returns a window beginning after entry.
        displayKind='EXIT'
        origin=linked
        originRoute=pathText(report,originRoute??undefined)
        entryNifty=finiteNumber(checkpointTransitions(report).find(isExit)?.details?.original_entry_price)
      }else{
        displayKind='REVIEW'
        lifecycleIssue='EXIT_WITHOUT_BULLISH_ENTRY'
      }
    }else if(active){
      const rowDirection=reportDirection(report)
      const owner=String(report.strategy?.owner_after??'').toUpperCase()
      if(report.strategy?.strategy_id==='HILEGA_RSI_TWO_ROUTE_CONFIRMED_MIDPOINT' && owner==='NONE'){
        displayKind='REVIEW';lifecycleIssue='OWNER_CLEARED_WITHOUT_RECORDED_EXIT'
      }else if(report.strategy?.strategy_id==='HILEGA_RSI_TWO_ROUTE_CONFIRMED_MIDPOINT' && ['BULLISH','BEARISH'].includes(owner) && owner!==activeDirection){
        displayKind='REVIEW';lifecycleIssue='OWNER_CHANGED_WITHOUT_RECORDED_REVERSAL'
      }else if(rawKind==='DETECTED' && activeDirection!==null && rowDirection!==activeDirection){
        // Opposite-side ARMED/candidate information is allowed to coexist with
        // the active trade owner. Preserve it as DETECTED instead of flattening
        // it into the active owner's continuation row.
        displayKind='DETECTED'
      }else if(String(report.strategy?.state_after??'').toUpperCase()==='SESSION_LOCKED'){
        displayKind='REVIEW'
        lifecycleIssue=`SESSION_LOCKED_WITHOUT_${activeDirection??'ACTIVE'}_EXIT`
      }else{
        displayKind='ACTIVE'
      }
    }else if(rawKind==='ACTIVE'){
      if(linked){
        displayKind='ACTIVE'
        active=true
        activeDirection=reportDirection(report)
        origin=linked
        originRoute=pathText(report)
        entryNifty=finiteNumber(report.strategy?.original_entry_price)
      }else{
        displayKind='REVIEW'
        lifecycleIssue='CONTINUATION_WITHOUT_BULLISH_ENTRY'
      }
    }

    const niftyPoints=(displayKind==='ENTRY'||displayKind==='ACTIVE'||displayKind==='EXIT')?niftyPointsFromEntry(currentNifty(report),entryNifty,activeDirection??reportDirection(report)):null
    const displayDirection = nativeRecovery ? activeDirection : ['ACTIVE','EXIT','REVIEW'].includes(displayKind)&&activeDirection!==null ? activeDirection : reportDirection(report)
    const result:DecisionRow={report,origin,originRoute,entryNifty,niftyPoints,rawKind,displayKind,lifecycleIssue,entryReconstructed,displayDirection}
    if(displayKind==='EXIT'){
      active=false
      activeDirection=null
      origin=null
      originRoute=null
      entryNifty=null
    }else if(displayKind==='REVIEW' && lifecycleIssue==='SESSION_LOCKED_WITHOUT_BULLISH_EXIT'){
      active=false
      activeDirection=null
      origin=null
      originRoute=null
      entryNifty=null
    }
    return result
  })
}
function score(v:any):string {return v===true?'PASS':v===false?'FAIL':'NOT EVALUATED'}
function evidence(key:string,i:Record<string,any>):string {
  const f=(k:string)=>money(i[k]); const pair=(l:string,a:string,b:string)=>`${l}: ${f(a)} → ${f(b)}`
  switch(key){
    case 'rsi_cross_ema_up':return `${pair('RSI', 'previous_rsi9', 'rsi9')}; ${pair('EMA','previous_ema3_rsi','ema3_rsi')}`
    case 'rsi_cross_wma_down':return `${pair('RSI','previous_rsi9','rsi9')}; ${pair('WMA','previous_wma21_rsi','wma21_rsi')}`
    case 'rsi_gt_50':return `RSI ${f('rsi9')}; threshold 50`
    case 'rsi_gt_wma':return `RSI ${f('rsi9')}; WMA ${f('wma21_rsi')}`
    case 'ema_gt_wma':return `EMA ${f('ema3_rsi')}; WMA ${f('wma21_rsi')}`
    case 'rsi_rising':return pair('RSI','previous_rsi9','rsi9')
    case 'ema_rising':return pair('EMA','previous_ema3_rsi','ema3_rsi')
    case 'full_alignment':return `RSI ${f('rsi9')}; EMA ${f('ema3_rsi')}; WMA ${f('wma21_rsi')}`
    default:return '—'
  }
}
const conditionNames:Record<string,string>={
  rsi_cross_ema_up:'RSI crosses above EMA',rsi_cross_wma_down:'RSI crosses below WMA',
  rsi_gt_50:'RSI > 50',rsi_gt_wma:'RSI > WMA21',ema_gt_wma:'EMA > WMA21',
  rsi_rising:'RSI rising',ema_rising:'EMA rising',full_alignment:'Full opening alignment'
}
// Compare actual instants rather than lexicographically comparing ISO offsets.
function reached(timestamp:any,cutoff?:string):boolean {
  if(!timestamp)return false
  if(cutoff===undefined)return true
  const a=new Date(String(timestamp)).getTime(),b=new Date(cutoff).getTime()
  return Number.isFinite(a)&&Number.isFinite(b)&&a<=b
}
function candleBoundary(checkpoint?:string):string|undefined {
  if(!checkpoint)return undefined
  const ms=new Date(checkpoint).getTime()
  return Number.isFinite(ms)?new Date(ms+5*60*1000).toISOString():undefined
}
// Recorded legs are preferred to candidate data; chronological review uses
// only snapshots provably available by the selected candle's completion.
export function reportedLegs(r:HilegaAudit,asOf?:string,phase?:DisplayKind){
  const l=r.option_lifecycle??{}
  const start=list(l.start?.legs)
  const updates=list(l.updates)
  const final=list(l.exit?.legs)

  // Entry rows may expose the exact causal CE entry once it is recorded, but
  // never an eventual exit/P&L that happened later in the same trade.
  if(phase==='ENTRY'){
    if(start.length)return start
    const firstWithEntry=updates.find((u:any)=>list(u?.legs).some((x:any)=>x?.entry_timestamp || number(x?.entry_open)!==null))
    return list(firstWithEntry?.legs)
  }

  // Continuation rows are checkpoint-progressive. They can use only option
  // updates that were available by the end of this 5-minute row. A linked
  // terminal exit is intentionally ignored until the BULLISH_EXIT row.
  if(phase==='ACTIVE'){
    const visible=asOf===undefined?updates:updates.filter((u:any)=>reached(u.latest_completed_minute??u.event_time,asOf))
    const candidate=visible.at(-1)
    if(candidate&&list(candidate.legs).length)return list(candidate.legs)
    return start
  }

  // Exit rows may show the exact terminal option observation associated with
  // that strategy exit. If the exact exit is still pending, fall back to the
  // latest non-terminal lifecycle state and leave realized P&L unavailable.
  if(phase==='EXIT'){
    if(final.length)return final
    if(updates.length&&list(updates.at(-1)?.legs).length)return list(updates.at(-1).legs)
    return start
  }

  // Neutral/backward-compatible behavior for callers that do not supply a
  // lifecycle phase.
  if(asOf!==undefined){
    const visible=updates.filter((u:any)=>reached(u.latest_completed_minute??u.event_time,asOf))
    const candidate=visible.at(-1)
    if(candidate&&list(candidate.legs).length)return list(candidate.legs)
    if(start.length)return start
    return []
  }
  return final.length?final:updates.length&&list(updates.at(-1)?.legs).length
    ?list(updates.at(-1).legs):start
}
function number(x:any):number|null {return x===null||x===undefined||x===''||!Number.isFinite(Number(x))?null:Number(x)}
export function computedPremiumPoints(leg:any):number|null {
  const en=number(leg.entry_open),ex=number(leg.exit_open)
  if(!leg.exit_timestamp || en===null || ex===null)return null
  return ex-en
}
function legStatus(l:any){
  if(!l.entry_timestamp || number(l.entry_open)===null)return 'ENTRY UNAVAILABLE'
  if(!l.exit_timestamp || number(l.exit_open)===null)return 'ACTIVE / EXIT PENDING'
  return 'CLOSED'
}
const relative=(r:any)=>Number(r)===0?'ATM':`ATM${Number(r)>0?'+':''}${val(r)}`
const color=(n:number|null)=>n===null?'':n>0?'hd-positive':n<0?'hd-negative':''
const eventAt=(t:any,r:HilegaAudit)=>clock(t?.event_time??r.checkpoint)

function OptionTable({r,allowedUntil,displayKind}:{r:HilegaAudit;allowedUntil?:string;displayKind:DisplayKind}){
  const direction=reportDirection(r)
  const side=direction==='BEARISH'?'PE':'CE'
  const raw=reportedLegs(r,allowedUntil,displayKind)
  // Realized option exit/P&L belongs only to the strategy's BULLISH_EXIT row.
  // Entry and continuation rows deliberately suppress linked future exits even
  // if the immutable audit report already contains the completed lifecycle.
  const canShowFinal=displayKind==='EXIT'
  const legs=raw.length?raw:list(r.option_candidate?.contracts??r.option_candidate?.candidates).map((x:any)=>({
    relation_to_atm:x.relation_to_atm,strike:x.strike,instrument_key:x.instrument_key,
    entry_open:null,exit_open:null,entry_timestamp:null,exit_timestamp:null
  }))
  if(!legs.length)return <p className="hd-muted">No five-strike {side} lifecycle rows are recorded for this checkpoint. Signal evidence remains valid; missing option evidence is not zero P&L.</p>
  return <div className="hd-scroll"><table className="hd-table hd-ce"><thead><tr><th>{side}</th><th>Instrument</th><th>Entry time</th><th>Entry premium</th><th>Exit time</th><th>Exit premium</th><th>P&amp;L pts</th><th>P&amp;L %</th><th>MFE</th><th>MAE</th><th>Status</th></tr></thead><tbody>
    {legs.map((x:any,i:number)=>{
      const isFinal=canShowFinal && Boolean(x.exit_timestamp) && (allowedUntil===undefined || reached(x.exit_timestamp,allowedUntil))
      const pts=isFinal?computedPremiumPoints(x):null
      const en=number(x.entry_open)
      const calculated=pts!==null && en!==null && en>0 ? pts/en*100:null
      const recorded=number(x.realized_points)
      const mismatch=isFinal && recorded!==null && pts!==null && Math.abs(pts-recorded)>0.011
      return <tr key={`${val(x.instrument_key)}-${i}`}>
        <td>{relative(x.relation_to_atm)} · {val(x.strike)} CE</td>
        <td title={val(x.instrument_key)}>{val(x.instrument_key)}</td>
        <td>{clock(x.entry_timestamp)}</td><td>{money(x.entry_open)}</td>
        <td>{isFinal?clock(x.exit_timestamp):'—'}</td><td>{isFinal?money(x.exit_open):'—'}</td>
        <td className={color(pts)}>{pts===null?'—':money(pts)}{mismatch&&<span className="hd-warning"> Recorded result differs</span>}</td>
        <td className={color(pts)}>{calculated===null?'—':pct(calculated)}</td>
        <td>{money(x.mfe_points)}</td><td>{money(x.mae_points)}</td>
        <td>{isFinal?'CLOSED':displayKind==='EXIT'?'PENDING EXACT EXIT':legStatus({...x,exit_timestamp:null,exit_open:null})}</td>
      </tr>
    })}
  </tbody></table><p className="hd-muted">Hypothetical premium points per independent CE contract; not executed account P&amp;L. No substitute premiums or assumed quantity/costs.</p></div>
}

function lifecycleHasData(l:any):boolean {
  return Boolean(
    list(l?.start?.legs).length ||
    list(l?.updates).some((u:any)=>list(u?.legs).length) ||
    list(l?.exit?.legs).length
  )
}

function mergeUpdates(values:any[]):any[] {
  const out:any[]=[]
  const seen=new Set<string>()
  for(const v of values){
    for(const u of list(v)){
      const key=JSON.stringify([
        u?.event_time??u?.latest_completed_minute??'',
        u?.status??'',
        list(u?.legs).map((x:any)=>[
          x?.instrument_key??'',x?.strike??'',x?.entry_timestamp??'',
          x?.entry_open??null,x?.latest_completed_minute??'',x?.latest_open??null,
          x?.exit_timestamp??'',x?.exit_open??null
        ])
      ])
      if(!seen.has(key)){seen.add(key);out.push(u)}
    }
  }
  return out.sort((a:any,b:any)=>String(a?.event_time??a?.latest_completed_minute??'').localeCompare(String(b?.event_time??b?.latest_completed_minute??'')))
}

export function mergeLifecycleEvidence(base:HilegaAudit, peers:HilegaAudit[]):HilegaAudit {
  const all=[base,...peers.filter(x=>x!==base)]
  const candidate=all.find(x=>x.option_candidate && (list(x.option_candidate?.contracts??x.option_candidate?.candidates).length || x.option_candidate?.status))
  const snapshot=all.find(x=>x.option_market_snapshot && x.option_market_snapshot?.status)
  const withStart=all.find(x=>list(x.option_lifecycle?.start?.legs).length)
  const withExit=[...all].reverse().find(x=>list(x.option_lifecycle?.exit?.legs).length)
  const updates=mergeUpdates(all.map(x=>x.option_lifecycle?.updates))
  const mergedLifecycle:any={
    ...(base.option_lifecycle??{}),
    ...(withStart?.option_lifecycle??{}),
    start: withStart?.option_lifecycle?.start ?? base.option_lifecycle?.start,
    updates,
    exit: withExit?.option_lifecycle?.exit ?? base.option_lifecycle?.exit,
  }
  return {
    ...base,
    option_candidate: candidate?.option_candidate ?? base.option_candidate,
    option_market_snapshot: snapshot?.option_market_snapshot ?? base.option_market_snapshot,
    option_lifecycle: lifecycleHasData(mergedLifecycle)?mergedLifecycle:base.option_lifecycle,
  }
}

type DirectionalAuditCheck={label:string;result:boolean|null;evidence:string}
const indicatorValue=(r:HilegaAudit|undefined,key:string):number|null=>!r?null:finiteNumber(r.indicators?.[key])
const fmtIndicator=(v:number|null):string=>v===null?'—':Number(v).toFixed(2)
const checkpointTime=(r:HilegaAudit):string=>clock(r.checkpoint).slice(0,5)
const sessionReports=(reports:HilegaAudit[],r:HilegaAudit):HilegaAudit[]=>{
  const day=String(r.checkpoint).slice(0,10)
  return reports.filter(x=>String(x.checkpoint).slice(0,10)===day)
}
const reportAt=(reports:HilegaAudit[],r:HilegaAudit,hhmm:string):HilegaAudit|undefined=>sessionReports(reports,r).find(x=>checkpointTime(x)===hhmm)
const previousReport=(reports:HilegaAudit[],r:HilegaAudit):HilegaAudit|undefined=>sessionReports(reports,r).filter(x=>x.checkpoint<r.checkpoint).sort((a,b)=>a.checkpoint.localeCompare(b.checkpoint)).at(-1)
const priorArm=(
  reports:HilegaAudit[],
  r:HilegaAudit,
  direction:'BULLISH'|'BEARISH',
):HilegaAudit|undefined=>{
  const target=
    direction==='BEARISH'
      ? 'BEARISH_PATH1_ARMED_RSI_CROSS_EMA3_DOWN'
      : 'PATH1_ARMED_RSI_CROSS_EMA3_UP'

  const targetMs=
    new Date(r.checkpoint).getTime()

  return sessionReports(reports,r)
    .filter(x=>{
      const xMs=
        new Date(x.checkpoint).getTime()

      return Number.isFinite(xMs)
        && Number.isFinite(targetMs)
        && xMs<=targetMs
        && list(x.strategy?.events_emitted)
          .some((e:any)=>String(e)===target)
    })
    .sort(
      (a,b)=>
        new Date(a.checkpoint).getTime()
        - new Date(b.checkpoint).getTime()
    )
    .at(-1)
}

function directionalAuditChecks(r:HilegaAudit,reports:HilegaAudit[]):DirectionalAuditCheck[]{
  const direction=reportDirection(r),path=pathText(r).toUpperCase(),kind=eventKind(r)
  const cr=indicatorValue(r,'rsi9'),ce=indicatorValue(r,'ema3_rsi'),cw=indicatorValue(r,'wma21_rsi')
  const prev=previousReport(reports,r)
  const pr=indicatorValue(prev,'rsi9')??indicatorValue(r,'previous_rsi9')
  const pe=indicatorValue(prev,'ema3_rsi')??indicatorValue(r,'previous_ema3_rsi')
  const pw=indicatorValue(prev,'wma21_rsi')??indicatorValue(r,'previous_wma21_rsi')
  const known=(...v:Array<number|null>)=>v.every(x=>x!==null)
  const out:DirectionalAuditCheck[]=[]

  if(kind==='ENTRY'&&path.includes('OPENING')){
    const a=reportAt(reports,r,'09:15'),b=reportAt(reports,r,'09:20'),c=reportAt(reports,r,'09:25')
    const aR=indicatorValue(a,'rsi9'),aE=indicatorValue(a,'ema3_rsi'),aW=indicatorValue(a,'wma21_rsi')
    const bR=indicatorValue(b,'rsi9'),bW=indicatorValue(b,'wma21_rsi')
    const cR=indicatorValue(c,'rsi9'),cW=indicatorValue(c,'wma21_rsi')
    if(direction==='BEARISH'){
      out.push({label:'09:15 RSI, EMA and WMA below 50',result:known(aR,aE,aW)?[aR,aE,aW].every(x=>Number(x)<50):null,evidence:`RSI ${fmtIndicator(aR)} · EMA ${fmtIndicator(aE)} · WMA ${fmtIndicator(aW)}`})
      out.push({label:'09:15 RSI < EMA < WMA',result:known(aR,aE,aW)?Number(aR)<Number(aE)&&Number(aE)<Number(aW):null,evidence:`${fmtIndicator(aR)} < ${fmtIndicator(aE)} < ${fmtIndicator(aW)}`})
      out.push({label:'09:20 RSI < WMA21',result:known(bR,bW)?Number(bR)<Number(bW):null,evidence:`RSI ${fmtIndicator(bR)} · WMA ${fmtIndicator(bW)}`})
      out.push({label:'09:25 RSI < WMA21',result:known(cR,cW)?Number(cR)<Number(cW):null,evidence:`RSI ${fmtIndicator(cR)} · WMA ${fmtIndicator(cW)}`})
    }else{
      out.push({label:'09:15 RSI, EMA and WMA above 50',result:known(aR,aE,aW)?[aR,aE,aW].every(x=>Number(x)>50):null,evidence:`RSI ${fmtIndicator(aR)} · EMA ${fmtIndicator(aE)} · WMA ${fmtIndicator(aW)}`})
      out.push({label:'09:15 RSI > EMA > WMA',result:known(aR,aE,aW)?Number(aR)>Number(aE)&&Number(aE)>Number(aW):null,evidence:`${fmtIndicator(aR)} > ${fmtIndicator(aE)} > ${fmtIndicator(aW)}`})
      out.push({label:'09:20 RSI > WMA21',result:known(bR,bW)?Number(bR)>Number(bW):null,evidence:`RSI ${fmtIndicator(bR)} · WMA ${fmtIndicator(bW)}`})
      out.push({label:'09:25 RSI > WMA21',result:known(cR,cW)?Number(cR)>Number(cW):null,evidence:`RSI ${fmtIndicator(cR)} · WMA ${fmtIndicator(cW)}`})
    }
    return out
  }

  if(kind==='ENTRY'&&path.includes('ROUTE A')){
    if(direction==='BEARISH'){
      out.push({label:'Fresh RSI cross below EMA',result:known(pr,pe,cr,ce)?Number(pr)>=Number(pe)&&Number(cr)<Number(ce):null,evidence:`RSI ${fmtIndicator(pr)} → ${fmtIndicator(cr)} · EMA ${fmtIndicator(pe)} → ${fmtIndicator(ce)}`})
      out.push({label:'RSI < 50',result:cr===null?null:cr<50,evidence:`RSI ${fmtIndicator(cr)}`})
      out.push({label:'RSI < WMA21',result:known(cr,cw)?Number(cr)<Number(cw):null,evidence:`RSI ${fmtIndicator(cr)} · WMA ${fmtIndicator(cw)}`})
    }else{
      out.push({label:'Fresh RSI cross above EMA',result:known(pr,pe,cr,ce)?Number(pr)<=Number(pe)&&Number(cr)>Number(ce):null,evidence:`RSI ${fmtIndicator(pr)} → ${fmtIndicator(cr)} · EMA ${fmtIndicator(pe)} → ${fmtIndicator(ce)}`})
      out.push({label:'RSI > 50',result:cr===null?null:cr>50,evidence:`RSI ${fmtIndicator(cr)}`})
      out.push({label:'RSI > WMA21',result:known(cr,cw)?Number(cr)>Number(cw):null,evidence:`RSI ${fmtIndicator(cr)} · WMA ${fmtIndicator(cw)}`})
    }
    return out
  }

  if(kind==='ENTRY'&&path.includes('ROUTE B')){
    const arm=priorArm(reports,r,direction)
    out.push({label:`${direction} Route B arm established`,result:Boolean(arm),evidence:arm
        ? sameInstant(arm.checkpoint,r.checkpoint)
          ? `Arm recorded on entry candle at ${clock(arm.checkpoint)} IST`
          : `Arm recorded earlier at ${clock(arm.checkpoint)} IST`
        : 'No Route B arm event found in available session rows'})
    if(direction==='BEARISH'){
      out.push({label:'RSI < WMA21 OR EMA < WMA21',result:known(cr,ce,cw)?Number(cr)<Number(cw)||Number(ce)<Number(cw):null,evidence:`RSI ${fmtIndicator(cr)} · EMA ${fmtIndicator(ce)} · WMA ${fmtIndicator(cw)}`})
      out.push({label:'RSI falling',result:known(pr,cr)?Number(cr)<Number(pr):null,evidence:`RSI ${fmtIndicator(pr)} → ${fmtIndicator(cr)}`})
      out.push({label:'EMA falling',result:known(pe,ce)?Number(ce)<Number(pe):null,evidence:`EMA ${fmtIndicator(pe)} → ${fmtIndicator(ce)}`})
    }else{
      out.push({label:'RSI > WMA21 OR EMA > WMA21',result:known(cr,ce,cw)?Number(cr)>Number(cw)||Number(ce)>Number(cw):null,evidence:`RSI ${fmtIndicator(cr)} · EMA ${fmtIndicator(ce)} · WMA ${fmtIndicator(cw)}`})
      out.push({label:'RSI rising',result:known(pr,cr)?Number(cr)>Number(pr):null,evidence:`RSI ${fmtIndicator(pr)} → ${fmtIndicator(cr)}`})
      out.push({label:'EMA rising',result:known(pe,ce)?Number(ce)>Number(pe):null,evidence:`EMA ${fmtIndicator(pe)} → ${fmtIndicator(ce)}`})
    }
    return out
  }

  if(kind==='EXIT'){
    if(direction==='BEARISH')out.push({label:'Fresh RSI cross above WMA21',result:known(pr,pw,cr,cw)?Number(pr)<=Number(pw)&&Number(cr)>Number(cw):null,evidence:`RSI ${fmtIndicator(pr)} → ${fmtIndicator(cr)} · WMA ${fmtIndicator(pw)} → ${fmtIndicator(cw)}`})
    else out.push({label:'Fresh RSI cross below WMA21',result:known(pr,pw,cr,cw)?Number(pr)>=Number(pw)&&Number(cr)<Number(cw):null,evidence:`RSI ${fmtIndicator(pr)} → ${fmtIndicator(cr)} · WMA ${fmtIndicator(pw)} → ${fmtIndicator(cw)}`})
  }
  return out
}

// Native E08 is keyed to the recorded directional trade, not to an option
// lifecycle (which can be absent even when the native trade is being tracked).
export function nativeE08AuditIdentity(r:HilegaAudit,reports:HilegaAudit[],origin:string|null|undefined,side:string,kind:DisplayKind):{positionId?:string;entryAt?:string} {
  const native='HILEGA_RSI_TWO_ROUTE_CONFIRMED_MIDPOINT'
  const entryName=side==='PE'?'ENTRY_BEARISH_ROUTE_B_STRUCTURAL':side==='CE'?'ENTRY_PATH1_ROUTE_A_CROSS_RSI50_ABOVE_WMA21':null
  const exitName=side==='PE'?'STRUCTURAL_EXIT_BEARISH_RSI_CROSS_ABOVE_WMA21':'STRUCTURAL_EXIT_RSI_CROSS_BELOW_WMA21'
  const recorded=(x:HilegaAudit)=>x.strategy?.strategy_id===native&&x.strategy?.audit_status==='PROCESSED'&&x.strategy?.reconstructed!==true
  const instant=(v:unknown)=>typeof v==='string'&&/(?:Z|[+-]\d{2}:\d{2})$/i.test(v)?Date.parse(v):NaN
  const same=(a:unknown,b:unknown)=>Number.isFinite(instant(a))&&instant(a)===instant(b)
  if(!entryName||!recorded(r)||!['ENTRY','ACTIVE','EXIT'].includes(kind))return {}
  const boundary=kind==='ENTRY'?r.checkpoint:origin
  const at=instant(boundary),now=instant(r.checkpoint)
  if(!Number.isFinite(at)||!Number.isFinite(now)||at>now)return {}
  if(kind==='ACTIVE'&&r.strategy?.owner_after!==(side==='CE'?'BULLISH':'BEARISH'))return {}
  const day=(ms:number)=>new Date(ms+330*60_000).toISOString().slice(0,10)
  if(day(at)!==day(now))return {}
  const version=r.strategy?.strategy_version
  if(typeof version!=='string'||!version)return {}
  const ids=new Set<string>()
  let verified=0,invalid=false
  const take=(t:Record<string,any>)=>{
    const times=[t.entry_time,t.details?.original_entry_time].filter(x=>x!=null)
    if(!times.length||times.some(x=>!same(x,boundary))){invalid=true;return}
    const keys=[t.native_trade_id,t.details?.native_trade_id].filter(x=>x!=null)
    for(const id of keys){
      if(typeof id!=='string'||!/^\d{4}-\d{2}-\d{2}-\d{3,}$/.test(id)||!id.startsWith(day(at)+'-')){invalid=true;return}
      ids.add(id)
    }
    verified++
  }
  // An exit can identify its original owner even when the entry lies outside
  // the loaded window. Never use a continuation candle as the entry boundary.
  if(kind==='EXIT'){
    const events=checkpointTransitions(r).filter(t=>t.event_type===exitName)
    if(events.length!==1)return {}
    take(events[0])
  }
  for(const row of [r,...reports]){
    if(!recorded(row)||row.strategy?.strategy_version!==version||!same(row.checkpoint,boundary))continue
    const events=checkpointTransitions(row).filter(t=>t.event_type===entryName)
    if(events.length>1)invalid=true
    for(const event of events)take(event)
  }
  if(invalid||!verified||ids.size>1)return {}
  if(ids.size===1)return {positionId:[...ids][0]}
  // Exact, side-qualified native boundary lookup is the only allowed fallback;
  // the backend refuses ambiguous records. No option-timestamp approximation.
  return {entryAt:new Date(at).toISOString()}
}

function Detail({r,reports,allowedUntil,origin,originRoute,displayKind,lifecycleIssue,displayDirection,liveMode}:{r:HilegaAudit;reports:HilegaAudit[];allowedUntil?:string;origin?:string|null;originRoute?:string|null;displayKind:DisplayKind;lifecycleIssue?:string|null;displayDirection:'BULLISH'|'BEARISH'|null;liveMode:boolean}){
  const cand=r.bar??{},ind=r.indicators??{},direction=displayDirection,side=direction===null?'UNVERIFIED':direction==='BEARISH'?'PE':'CE'
  const entry=checkpointTransitions(r).find(isEntry),exit=checkpointTransitions(r).find(isExit)
  const checks=r.conditions?.latest_strategy_audit===true || r.conditions?.authoritative_strategy_steps===true || String(r.strategy?.strategy_id??'')==='HILEGA_WMA_GAP_V2_REPLAY'
    ? [] : directionalAuditChecks(r,reports)
  const reasons=[...list(r.route_a?.fail_reasons),...list(r.route_b?.fail_reasons)]
  const snapshotTime=r.option_market_snapshot?.signal_boundary
  const visibleSnapshot=allowedUntil===undefined||reached(snapshotTime,allowedUntil)
  return <div className="hd-audit">
    <HilegaVwapAudit at={String(r.audit_integrity?.decision_timestamp??(r.strategy as any)?.decision_timestamp??candleBoundary(r.checkpoint))} allowedUntil={allowedUntil}/>
    {r.conditions?.authoritative_strategy_steps!==true && <HilegaPcrAuditCard at={String(r.audit_integrity?.decision_timestamp??allowedUntil??candleBoundary(r.checkpoint))}/>} 
    <div className="hd-cards">
      <article><b>Nifty candle</b><span>{clock(r.checkpoint)} IST</span><span>O {val(cand.open)} · H {val(cand.high)} · L {val(cand.low)} · C {val(cand.close)}</span><span>Volume {val(cand.volume)}</span></article>
      <article><b>Indicators</b><span>RSI9 {money(ind.rsi9)} (prev {money(ind.previous_rsi9)})</span><span>EMA3(RSI) {money(ind.ema3_rsi)} (prev {money(ind.previous_ema3_rsi)})</span><span>WMA21(RSI) {money(ind.wma21_rsi)} (prev {money(ind.previous_wma21_rsi)})</span>{r.conditions?.wma21_slope_change!==undefined&&<><span>WMA21 change {money(r.conditions.wma21_slope_change)} · {val(r.conditions.wma21_slope_direction)}</span><span>Compared candle timestamps: {shortDateTime(r.conditions.wma21_previous_candle)} → {shortDateTime(r.conditions.wma21_current_candle)} ({val(r.conditions.wma21_slope_interval_minutes)} min)</span><span>WMA slope rule: {r.conditions.wma21_slope_required===true?`${val(r.conditions.wma21_slope_gate_status)} · V2 enforced`:'INFORMATIONAL ONLY · V1 does not gate entries'}</span>{r.conditions.wma21_slope_required===true&&<><span>No minimum slope threshold</span><span>Directional gate: {score(direction==='BULLISH'?r.conditions.bullish_wma21_slope_pass:r.conditions.bearish_wma21_slope_pass)}</span><span>Rejection: {val(direction==='BULLISH'?r.conditions.bullish_wma21_slope_rejection:r.conditions.bearish_wma21_slope_rejection)}</span></>}</>}</article>
      <article><b>Strategy state</b><span>{displayKind==='REVIEW'?'Last recorded direction: ':'Direction: '}{direction??'UNVERIFIED'}</span><span>{val(r.strategy?.state_before)} → {val(r.strategy?.state_after)}</span><span>Decision: {displayDecisionText(displayKind,direction)}</span><span>Original entry route: {originRoute??pathText(r)}</span><span>Entry signal candle: {origin?clock(origin):displayKind==='ENTRY'?clock(r.checkpoint):'Not available in current timeline'}</span></article>
      <article><b>Entry / exit</b><span>Entry: {entry?`${eventAt(entry,r)} · Nifty ${money(entry.price)}`:'Not detected'}</span><span>Exit: {exit?`${eventAt(exit,r)} · Nifty ${money(exit.price)}`:'Not detected'}</span><span>Reason: {val(exit?.exit_reason??exit?.event_type)}</span></article>
    </div>
    {displayKind==='ENTRY'&&<div className="hd-entry-reason"><b>{displayDecisionText('ENTRY',direction)} confirmed by {pathText(r)}</b><p>Recorded directional event is authoritative. Checks below are read-only validation and do not create signals.</p></div>}
    {displayKind==='ACTIVE'&&<div className="hd-continuation-reason"><b>{displayDecisionText('ACTIVE',direction)}</b><p>Recorded owner/state remains active and no directional exit was emitted for this candle.</p></div>}
    {displayKind==='EXIT'&&<div className="hd-exit-reason"><b>{displayDecisionText('EXIT',direction)}</b><p>Recorded exit: {val(exit?.exit_reason??exit?.event_type??list(r.strategy?.events_emitted).find((x:any)=>String(x).includes('EXIT')))}. Original entry signal: {origin?clock(origin):'not available in current timeline'}.</p></div>}
    {displayKind==='REVIEW'&&<div className="hd-review-reason"><b>REVIEW_REQUIRED</b><p>{val(lifecycleIssue)}. Raw evidence is preserved; UI does not promote unsupported lifecycle state.</p></div>}
    {r.conditions?.latest_strategy_audit&&<section><h4>{r.strategy?.strategy_id} · setup evidence</h4><p>Completed five-minute indicator candle: {shortDateTime(r.conditions.indicator_timestamp)}. Entry checks use adjacent completed-minute observations; dual exit uses the completed five-minute candle.</p><p>EMA10 and mandatory all-three slope gates are not enabled in this policy.</p><div className="hd-scroll"><table className="hd-table"><thead><tr><th>Setup source</th><th>Direction</th><th>Available at</th></tr></thead><tbody>{list(r.conditions.setup_attempts).length?list(r.conditions.setup_attempts).map((s:any,i:number)=><tr key={i}><td>{val(s.source)}</td><td>{val(s.direction)}</td><td>{shortDateTime(s.time)}</td></tr>):<tr><td colSpan={3}>No new setup was armed at this checkpoint.</td></tr>}</tbody></table></div><p>Recorded accepted setup events: {list(r.conditions.canonical_setup?.canonical_setup_events).join(' · ')||'None at this checkpoint'}</p><p>Recorded suppressed events: {list(r.conditions.canonical_setup?.canonical_suppressed_events).join(' · ')||'None recorded'}</p><p>First exit warning: {shortDateTime(r.conditions.exit_warning_time)} · Forced session cutoff: 14:55 IST · Exit precedes any permitted replacement entry.</p></section>}
    {list(r.conditions?.policy_events).length>0&&<><h4>Combined policy events</h4><div className="hd-scroll"><table className="hd-table"><thead><tr><th>Event</th><th>Direction</th><th>Route / status</th><th>Evidence / reason</th></tr></thead><tbody>{list(r.conditions?.policy_events).map((e:any,i:number)=><tr key={i}><td>{val(e.event)}</td><td>{val(e.direction)}</td><td>{val(e.entry_confirmation_route??(e.passed===true?'PASS':e.passed===false?'WAIT':'INFO'))}</td><td>{(e.reasons??[]).join(', ')||val(e.followup_due)}</td></tr>)}</tbody></table></div></>}
    {list(r.conditions?.strategy_steps).length>0&&<><h4>Recorded strategy rule inspection</h4><div className="hd-scroll"><table className="hd-table"><thead><tr><th>Monitored step</th><th>Status</th><th>Observed value</th><th>Required rule</th><th>Explanation</th></tr></thead><tbody>{list(r.conditions?.strategy_steps).map((x:any,i:number)=><tr key={`${x.label}-${i}`}><td>{val(x.label)}</td><td><span className={`hd-badge ${x.status==='PASS'?'hd-pass':x.status==='FAIL'?'hd-fail':'hd-neutral'}`}>{val(x.status)}</span></td><td>{val(x.value)}</td><td>{val(x.requirement)}</td><td>{val(x.explanation)}</td></tr>)}</tbody></table></div></>}
    {r.conditions?.latest_strategy_audit!==true && r.conditions?.authoritative_strategy_steps!==true && String(r.strategy?.strategy_id??'')!=='HILEGA_WMA_GAP_V2_REPLAY'&&<><h4>{direction} {pathText(r)} validation</h4>
    {checks.length?<div className="hd-scroll"><table className="hd-table"><thead><tr><th>Check</th><th>Result</th><th>Canonical evidence</th></tr></thead><tbody>{checks.map((x,i)=><tr key={`${x.label}-${i}`}><td>{x.label}</td><td><span className={`hd-badge ${x.result===true?'hd-pass':x.result===false?'hd-fail':'hd-neutral'}`}>{score(x.result)}</span></td><td>{x.evidence}</td></tr>)}</tbody></table></div>:<p className="hd-muted">No additional route-specific validation is required for this checkpoint.</p>}
    {reasons.length>0&&<p className="hd-muted">Recorded rejection reasons: {reasons.map(String).join(' · ')}</p>}</>}
    {r.conditions?.authoritative_strategy_steps===true ? <p className="hd-muted">Nifty research replay only. Exact option fills and PCR context were not reconstructed for this strategy.</p> : <>
    <h4>Five independent {side} contracts — exact historical/live observations</h4>
    <p>Expiry {val(r.option_candidate?.expiry)} · ATM {val(r.option_candidate?.atm)} · Lifecycle {val(r.option_lifecycle?.start?.status??r.option_candidate?.status)} · Entry boundary {clock(r.option_lifecycle?.start?.signal_boundary??r.option_candidate?.signal_boundary)}</p>
    {(r.option_lifecycle?.start?.issue??r.option_candidate?.issue)&&<p className="hd-muted"><b>Exact option data issue:</b> {val(r.option_lifecycle?.start?.issue??r.option_candidate?.issue)}</p>}
    <OptionTable r={r} allowedUntil={allowedUntil} displayKind={displayKind}/>
    {liveMode&&direction!==null&&['ENTRY','ACTIVE','EXIT'].includes(displayKind)&&<E08TradeAudit {...(r.strategy?.strategy_id==='HILEGA_RSI_TWO_ROUTE_CONFIRMED_MIDPOINT'?nativeE08AuditIdentity(r,reports,origin,side,displayKind):{entryAt:r.option_lifecycle?.start?.signal_boundary??r.option_candidate?.signal_boundary})} side={side}/>}
    <details><summary>Recorded candidate selection and option-market snapshot</summary><pre>{json({candidate:r.option_candidate,snapshot:visibleSnapshot?r.option_market_snapshot:'Not yet available at selected candle'})}</pre></details>
    </>}
    <details><summary>Advanced diagnostic evidence (JSON)</summary><pre>{json({strategy:r.strategy,route_a:r.route_a,route_b:r.route_b,transitions:r.transitions})}</pre></details>
    <details><summary>Audit integrity and recorded source events</summary><p>Full-capture hash-chain check: {r.audit_integrity?.chain_ok===true?'PASS':r.audit_integrity?.chain_ok===false?'FAIL':'NOT VERIFIED'}</p><pre>{json(allowedUntil===undefined?r.audit_integrity:{...r.audit_integrity,records:list(r.audit_integrity?.records).filter((x:any)=>reached(x.event_time??x.checkpoint,allowedUntil))})}</pre></details>
  </div>
}

export default function HilegaDecisionTable({reports,mode,fetchDetail,visibleUntil,emptyMessage,onSelected}:{
  reports:HilegaAudit[];mode:'HISTORICAL'|'LIVE';fetchDetail?:(checkpoint:string)=>Promise<HilegaAudit>;
  visibleUntil?:string;emptyMessage?:string;onSelected?:(checkpoint:string)=>void
}){
  const [filter,setFilter]=useState<Filter>('ALL')
  const [open,setOpen]=useState<string|null>(null)
  const [details,setDetails]=useState<Record<string,HilegaAudit>>({})
  const [loading,setLoading]=useState(false)
  const [error,setError]=useState('')
  const ordered=useMemo(()=>[...reports].filter(r=>!visibleUntil || r.checkpoint<=visibleUntil)
    .sort((a,b)=>a.checkpoint.localeCompare(b.checkpoint)),[reports,visibleUntil])
  const contextual=useMemo(()=>deriveDecisionRows(ordered),[ordered])
  // Derive lifecycle state chronologically, but present newest completed candle first.
  // This keeps entry/continuation/exit state correct while making live monitoring easier.
  const filtered=[...contextual.filter(row=>filter==='ALL'||row.displayKind===filter)].sort((a,b)=>b.report.checkpoint.localeCompare(a.report.checkpoint)||(a.report.audit_sequence??0)-(b.report.audit_sequence??0))
  const lifecycleGroup=(origin:string|null|undefined,checkpoint:string)=>{
    const key=origin??checkpoint
    return contextual.filter(row=>(row.origin??row.report.checkpoint)===key)
  }
  useEffect(()=>{
    if(mode!=='LIVE'||!open||!fetchDetail)return
    if(contextual.find(x=>auditKey(x.report)===open)?.report.conditions?.latest_strategy_audit)return
    let active=true
    const refresh=async(_signal:AbortSignal,canPublish:()=>boolean)=>{
      const current=contextual.find(x=>auditKey(x.report)===open)
      const group=current?lifecycleGroup(current.origin,open):[]
      const checkpoints=[...new Set((group.length?group.map(x=>x.report.checkpoint):[open]))]
      const values=await Promise.all(checkpoints.map(async cp=>[cp,await fetchDetail(cp)] as const))
      if(active&&canPublish())setDetails(prev=>({...prev,...Object.fromEntries(values)}))
    }
    const stop=startE08Polling(async(signal,canPublish)=>{try{await refresh(signal,canPublish)}catch(e){if(active&&canPublish())setError(`Live audit refresh failed: ${String(e)}`)}},5000,false)
    return()=>{active=false;stop()}
  },[mode,open,fetchDetail,contextual])
  async function toggle(row:DecisionRow){
    const r=row.report
    onSelected?.(r.checkpoint)
    if(open===auditKey(r)){setOpen(null);return}
    setOpen(auditKey(r));setError('')
    if(fetchDetail&&!r.conditions?.latest_strategy_audit){
      setLoading(true)
      try{
        const group=lifecycleGroup(row.origin,r.checkpoint)
        const checkpoints=[...new Set((group.length?group.map(x=>x.report.checkpoint):[r.checkpoint]))]
        const values=await Promise.all(checkpoints.map(async cp=>[cp,await fetchDetail(cp)] as const))
        setDetails(prev=>({...prev,...Object.fromEntries(values)}))
      }
      catch(e){setError(String(e))}finally{setLoading(false)}
    }
  }
  return <div className="hd-shell">
    <div className="hd-toolbar"><strong>{mode==='LIVE'?'Live-shadow':'Historical'} candle decision audit</strong><span>{ordered.length} checkpoints available</span>
      <label>Filter <select aria-label={`${mode} candle filter`} value={filter} onChange={e=>setFilter(e.target.value as Filter)}>
        {(['ALL','DETECTED','ENTRY','EXIT','ACTIVE','REJECTED','REVIEW'] as Filter[]).map(k=><option key={k} value={k}>{({ALL:'All candles',DETECTED:'Armed / candidates',ENTRY:'Directional entries',EXIT:'Directional exits',ACTIVE:'Directional continuations',REJECTED:'Rejected setups',REVIEW:'Review required'} as Record<Filter,string>)[k]}</option>)}
      </select></label>
    </div>
    {error&&<p role="alert" className="hd-warning">{error}</p>}
    <div className="hd-scroll"><table className="hd-table hd-main"><thead><tr><th>Date / Time (IST)</th><th>Strategy rule / decision</th><th>Nifty Δ from entry</th><th>Opening path / Route A / Route B</th><th>Signal detected</th><th>Audit</th></tr></thead><tbody>
      {filtered.map((row)=>{const {report:r,origin,originRoute,niftyPoints,displayKind:k,lifecycleIssue}=row
        const opened=open===auditKey(r)
        const phaseDetail=(shown:HilegaAudit):HilegaAudit=>{
          const loaded=details[shown.checkpoint]
          if(!loaded||shown.conditions?.latest_strategy_audit)return shown
          const phase=String(shown.audit_row_id??'').match(/:reversal-(exit|entry)$/)?.[0]
          if(!phase)return loaded
          return expandRecordedReversals([loaded]).find(x=>String(x.audit_row_id??'').endsWith(phase))??shown
        }
        const peers=lifecycleGroup(origin,r.checkpoint).map(x=>phaseDetail(x.report))
        const report=mergeLifecycleEvidence(phaseDetail(r),peers)
        const badge=k==='NONE'?'NO SIGNAL':k==='REVIEW'?'REVIEW REQUIRED':k==='REJECTED'?'REJECTED':displayDecisionText(k,row.displayDirection)
        const timing=candleTiming(r)
        return <Fragment key={auditKey(r)}><tr className={`hd-row hd-${k.toLowerCase()}`}><td><span style={{display:'block'}}>{timing.window}</span>{timing.processed&&<small style={{display:'block'}}>{timing.label==='recovered'?`recovered ${timing.processed}`:timing.processed}</small>}</td><td><strong>{shortRuleText(r,k,lifecycleIssue,row.displayDirection)}</strong>{row.entryReconstructed&&['ENTRY','ACTIVE','EXIT'].includes(k)&&<small style={{display:'block'}}>Underlying reference reconstructed · not a live option entry</small>}{lifecycleIssue&&<small className="hd-lifecycle-issue">{lifecycleIssue}</small>}</td><td><span className={color(niftyPoints)} style={{display:'block'}}>{niftyPoints===null?'—':`${niftyPoints>0?'+':''}${money(niftyPoints)} pts`}</span><small style={{display:'block'}}>O {money(r.bar?.open)} → C {money(r.bar?.close)}</small></td><td>{pathText(r,originRoute??undefined)}</td><td><span className={`hd-badge hd-${k.toLowerCase()}`}>{badge}</span></td><td><button aria-expanded={opened} aria-label={`Audit ${r.checkpoint}`} onClick={()=>void toggle(row)}>{opened?'Hide audit':'View audit ▾'}</button></td></tr>
        {opened&&<tr className="hd-expanded"><td colSpan={6}>{loading&&!details[r.checkpoint]&&<p>Loading linked directional option lifecycle…</p>}<Detail liveMode={mode==='LIVE'} r={report} displayDirection={row.displayDirection} reports={ordered} origin={origin} originRoute={originRoute} displayKind={k} lifecycleIssue={lifecycleIssue} allowedUntil={r.strategy?.decision_timestamp??candleBoundary(r.checkpoint)}/></td></tr>}
        </Fragment>
      })}
      {!filtered.length&&<tr><td colSpan={6}>{emptyMessage??'No recorded checkpoints for this selection.'}</td></tr>}
    </tbody></table></div>
  </div>
}
