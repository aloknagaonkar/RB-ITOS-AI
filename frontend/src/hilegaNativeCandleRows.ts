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
