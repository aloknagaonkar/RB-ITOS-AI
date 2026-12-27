/** Projection of returned simulation evidence only. Never fetch live events, infer
 * an intraminute order beyond the selected path, or recalculate strategy rules. */
export type Json=Record<string,any>
export type Kind='ENTRY'|'EXIT'|'ACTIVE'|'FLAT'
export type EventRow={key:string;at:string;kind:Kind;side:string|null;route:string|null;points:number|null;entry:number|null;exit:number|null;open:number|null;close:number|null;reason:string;basis:string|null;audit?:Json;event?:Json;trade?:Json}
const price=(v:unknown):number|null=>typeof v==='number'&&Number.isFinite(v)?v:null
const instant=(v:unknown)=>typeof v==='string'&&/(?:Z|[+-]\d{2}:\d{2})$/.test(v)?Date.parse(v):NaN
const dayAt=(ms:number)=>new Date(ms+330*60000).toISOString().slice(0,10)
const fail=(error:string)=>({rows:[] as EventRow[],error})
const reasons=(v:unknown)=>Array.isArray(v)?v.filter(x=>typeof x==='string').join(' · '):''
export function simulatedEventRows(data:Json):{rows:EventRow[];error:string|null}{
  if(data.model!=='HILEGA_V15_E08_20_20_OHLC_SIMULATION_V1'||data.recorded_live!==false||data.observation_only!==true||data.execution_enabled!==false||data.tick_continuity_verified!==false||data.status!=='COMPLETE'||data.profile!=='20/20'||!['OHLC','OLHC'].includes(data.price_path)||!Array.isArray(data.audit)||!Array.isArray(data.trades))return fail('Simulation evidence unavailable or invalid.')
  const session=data.session_date
  const at=(v:unknown)=>{const t=instant(v);return Number.isFinite(t)&&dayAt(t)===session?t:NaN}
  const trades=new Map<string,Json>(),entries=new Set<string>(),nativeExits=new Set<string>(),rows:EventRow[]=[]
  let last=-Infinity,active:Json|null=null
  for(const t of data.trades){
    const start=at(t.entry_time),end=at(t.exit_time),e=price(t.entry_price),x=price(t.exit_price),p=price(t.points)
    if(typeof t.trade_id!=='string'||trades.has(t.trade_id)||!['CE','PE'].includes(t.side)||!Number.isFinite(start)||!Number.isFinite(end)||end<start||e===null||x===null||p===null||Math.abs((x-e)*(t.side==='CE'?1:-1)-p)>0.011||!reasons(t.exit_reasons))return fail('Inconsistent modeled trade evidence.')
    trades.set(t.trade_id,t)
  }
  const e08=[...trades.values()].filter(t=>t.exit_reasons.includes('E08_SPOT_TRAILING')).sort((a,b)=>at(a.exit_time)-at(b.exit_time))
  if(data.summary?.trades!==trades.size||data.summary?.e08_exits!==e08.length)return fail('Simulation trade totals do not reconcile.')
  let ei=0
  const row=(t:Json,kind:Kind,stamp:string,a?:Json,event?:Json):EventRow=>({
    key:kind+':'+t.trade_id,at:stamp,kind,side:t.side,route:t.route_name??null,
    entry:t.entry_price,exit:kind==='EXIT'?t.exit_price:null,
    points:kind==='EXIT'?t.points:0,open:price(a?.frame?.open),close:price(a?.frame?.close),
    reason:kind==='EXIT'?reasons(t.exit_reasons):'MODELED_ENTRY',basis:kind==='EXIT'?t.exit_fill_basis??null:t.entry_fill_basis??null,
    audit:a,event,trade:undefined
  })
  function intrabar(t:Json){
    if(active?.trade_id!==t.trade_id||t.exit_fill_basis!=='MODELED_1M_OHLC_PATH')return false
    const r=row(t,'EXIT',t.exit_time)
    // A modeled minute timestamp is not a verified tick or a native decision.
    r.trade={trade_id:t.trade_id,side:t.side,route_name:t.route_name,entry_time:t.entry_time,entry_price:t.entry_price,exit_time:t.exit_time,exit_price:t.exit_price,exit_reasons:t.exit_reasons,exit_fill_basis:t.exit_fill_basis,points:t.points,peak_positive_points:t.peak_positive_points,giveback_points:t.giveback_points,worst_unrealized_points:t.worst_unrealized_points}
    rows.push(r);active=null;return true
  }
  for(const a of data.audit){
    const stamp=at(a.decision_time)
    if(!Number.isFinite(stamp)||stamp<=last||!Array.isArray(a.events)||price(a.frame?.open)===null||price(a.frame?.close)===null)return fail('Invalid or unordered modeled candle.')
    last=stamp
    while(ei<e08.length&&at(e08[ei].exit_time)<stamp){if(!intrabar(e08[ei++]))return fail('Modeled E08 exit owner mismatch.')}
    if((active?.side??null)!==(a.owner_before??null))return fail('Modeled candle owner before mismatch.')
    for(const ev of a.events){
      const t=trades.get(ev.trade_id)
      if(!t||ev.side!==t.side)return fail('Modeled event trade mismatch.')
      if(ev.event==='ENTRY'){
        if(active||entries.has(t.trade_id)||at(t.entry_time)!==stamp||ev.fill!==t.entry_price)return fail('Modeled entry mismatch.')
        entries.add(t.trade_id);active=t;rows.push(row(t,'ENTRY',a.decision_time,a,ev))
      }else if(ev.event==='EXIT'){
        if(active?.trade_id!==t.trade_id||nativeExits.has(t.trade_id)||t.exit_reasons.includes('E08_SPOT_TRAILING')||at(t.exit_time)!==stamp||ev.fill!==t.exit_price)return fail('Modeled native exit mismatch.')
        nativeExits.add(t.trade_id);rows.push(row(t,'EXIT',a.decision_time,a,ev));active=null
      }else return fail('Unknown modeled boundary event.')
    }
    if((active?.side??null)!==(a.owner_after??null))return fail('Modeled candle owner after mismatch.')
    if(!a.events.length){
      const t=active, close=price(a.frame.close)!
      rows.push({key:'CANDLE:'+a.decision_time,at:a.decision_time,kind:t?'ACTIVE':'FLAT',side:t?.side??null,route:t?.route_name??null,entry:t?.entry_price??null,exit:null,points:t?(close-t.entry_price)*(t.side==='CE'?1:-1):null,open:price(a.frame.open),close,reason:t?'MODELED_OWNER_AT_BOUNDARY':'NO_MODELED_OWNER_AT_BOUNDARY',basis:t?'COMPLETED_3M_CLOSE_CONTEXT':null,audit:a})
    }
    // Native boundary happens before the minute's modeled OHLC path.
    while(ei<e08.length&&at(e08[ei].exit_time)===stamp){if(!intrabar(e08[ei++]))return fail('Modeled same-minute E08 exit owner mismatch.')}
  }
  if(active||ei!==e08.length||entries.size!==trades.size||nativeExits.size+ei!==trades.size)return fail('Modeled session events are incomplete.')
  return {rows,error:null}
}
