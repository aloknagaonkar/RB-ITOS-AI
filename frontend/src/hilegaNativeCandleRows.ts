// Read-only projection of the native journal, never the independent E08 ledger.
export const NATIVE_VERSION='rsi-two-route-1.5.0-3m-entry-window-symmetric-old'
export const NATIVE_ID='HILEGA_RSI_TWO_ROUTE_CONFIRMED_MIDPOINT'
type Json=Record<string,any>
export const istDay=(d:Date)=>new Intl.DateTimeFormat('sv-SE',{timeZone:'Asia/Kolkata',year:'numeric',month:'2-digit',day:'2-digit'}).format(d)
export function nativeCandleRows(feed:Json|null,day:string){
  if(!feed||feed.mode!=='LIVE'||feed.session_date!==day||feed.display_strategy_version!==NATIVE_VERSION||!Array.isArray(feed.rows))return []
  return feed.rows.filter((r:Json)=>{
    if(!r||r.session_date!==day||r.strategy_id!==NATIVE_ID||r.strategy_version!==NATIVE_VERSION||r.decision_interval_minutes!==3||
      r.directional_evidence!==true||r.manual_exit||!['PROCESSED','RECOVERED'].includes(r.audit_status))return false
    const at=new Date(r.decision_timestamp)
    return typeof r.decision_timestamp==='string'&&Number.isFinite(at.getTime())&&istDay(at)===day
  }).sort((a:Json,b:Json)=>Date.parse(b.decision_timestamp)-Date.parse(a.decision_timestamp))
}
export function nativeEvidenceLabel(r:Json){
  return r.reconstructed===true||r.audit_status==='RECOVERED'?'RECOVERED · NOT ORIGINAL LIVE':'RECORDED NATIVE'
}

// The live panel must never treat an archived or mismatched E08 report as today's owner.
export function currentE08Poll(poll:{data:Json|null;err:string},day:string){
  const d=poll.data
  if(!d)return poll
  const unavailable=(reason:string)=>({data:null,err:reason+' Native V1.5.0 audit remains independent. Archived evidence is available in Historical Replay.'})
  if(d.session!==day)return unavailable('E08 is not active for '+day+'. Last report: '+(typeof d.session==='string'?d.session:'unavailable')+'.')
  if(d.strategy_version!==NATIVE_VERSION || d.strategy_mode!=='HILEGA_LIVE_SHADOW_ROUTE_EXITS_PLUS_E08_20_20')return unavailable('E08 strategy version or mode does not match the current live strategy.')
  if(d.observation_only!==true||d.execution_enabled!==false||d.shared_native_owner_mutation!==false||d.active_profile!=='20/20')return unavailable('E08 observation safety or profile not verified.')
  if(d.enabled!==true)return unavailable('E08 is not active: '+String(d.status??'unavailable')+'.')
  return poll
}

export type NativeAuditFilter='ALL'|'ENTRY'|'EXIT'|'ACTIVE'|'FLAT'
export function nativeDecisionKind(row:Json):Exclude<NativeAuditFilter,'ALL'>{
  const action=typeof row.action==='string'?row.action:''
  if(action.includes('ENTRY'))return 'ENTRY'
  if(action.includes('EXIT'))return 'EXIT'
  if(row.owner_after==='BULLISH'||row.owner_after==='BEARISH')return 'ACTIVE'
  return 'FLAT'
}
export function filterNativeDecisions(rows:Json[],filter:NativeAuditFilter){
  return filter==='ALL'?rows:rows.filter(r=>nativeDecisionKind(r)===filter)
}

// Presentation-only: retain recorded conditions and their direction. Never
// calculate a missing gate, reconstruct an entry or infer an E08 exit.
const records=(v:unknown):Json[]=>Array.isArray(v)?v.filter(x=>x!==null&&typeof x==='object'&&!Array.isArray(x)):[]
const record=(v:unknown):Json|null=>v!==null&&typeof v==='object'&&!Array.isArray(v)?v as Json:null
export function nativeAuditDetail(row:Json){
  const evaluations=records(row.wma_gap_checks)
  const steps=records(row.strategy_steps).filter(s=>typeof s.label==='string')
  const groups=[{name:'CE · Bullish entry evaluation',steps:[] as Json[]},{name:'PE · Bearish entry evaluation',steps:[] as Json[]},{name:'Exit evaluation',steps:[] as Json[]},{name:'Strategy / other recorded checks',steps:[] as Json[]}]
  for(const s of steps){
    const label=s.label as string
    const i=/^(BULLISH|CE) · /i.test(label)?0:/^(BEARISH|PE) · /i.test(label)?1:/^Exit(?: · | policy | decision|$)/i.test(label)?2:3
    groups[i].steps.push(s)
  }
  return {evaluations,groups,events:records(row.event_details),exit:record(row.exit_validation),stepCount:steps.length,
    counts:{pass:steps.filter(s=>s.status==='PASS').length,fail:steps.filter(s=>s.status==='FAIL').length,info:steps.filter(s=>s.status!=='PASS'&&s.status!=='FAIL').length}}
}
