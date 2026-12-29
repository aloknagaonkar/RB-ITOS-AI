// Presentation only. Never changes or infers a strategy entry from an OI recommendation.
type Json=Record<string,any>
export type ShadowStage={name:string;stage:1|2|3|4|5;label:string;detail:string;contract?:string}
const reason=(v:unknown)=>typeof v==='string'?({
  candle_body:'Candle missing or wrong direction',pcr_missing:'PCR missing',pcr_invalid:'PCR invalid',
  pcr_directional_threshold:'PCR directional threshold',recommendation_wait:'Recommendation did not qualify',
  setup_or_signal:'Setup / signal not eligible',entry_window:'Outside entry window',wall_distance:'Wall distance exceeds 20 pts',
  contract_unavailable:'Contract evidence unavailable'
} as Record<string,string>)[v]??v.replaceAll('_',' '):''
const at=(x:unknown)=>typeof x==='string'?Date.parse(x):NaN
const same=(a:unknown,b:unknown)=>Number.isFinite(at(a))&&at(a)===at(b)
const dayOf=(x:unknown)=>Number.isFinite(at(x))?new Date(at(x)).toLocaleDateString('sv-SE',{timeZone:'Asia/Kolkata'}):''
const contractOf=(p:Json)=>typeof p.strike==='number'&&Number.isFinite(p.strike)&&['CE','PE'].includes(p.side)?'NIFTY '+p.strike.toLocaleString('en-IN')+' '+p.side:undefined
export function shadowStages({day,status,snap,state,monitor,today}:{day?:string;status:string;mode:'ITM'|'ATM';snap?:Json|null;state?:Json|null;monitor?:Json|null;today:string}):ShadowStage[]{
 const base=(name:string,stage:ShadowStage['stage'],label:string,detail:string,contract?:string):ShadowStage=>({name,stage,label,detail,contract})
 const names=['Row E','Row F','Row F BE30']
 if(status!=='AVAILABLE'||day!==today||!snap||dayOf(snap.time)!==day)
  return names.map(name=>base(name,1,'NO LIVE ENTRY','Historical or unavailable feed'))
 const setup=String(snap.recommendations?.ITM?.action??'')
 const buy=setup.startsWith('BUY'),nearing=setup.includes('NEARING')||setup==='WATCHLIST'
 const pending=(name:string)=>base(name,buy?3:nearing?2:1,buy?'CONDITIONAL · AWAITING DECISION':nearing?'TRADE NEARING':'NO TRADE',buy?'No matching recorded decision yet.':'Snapshot setup only.')
 const nonOpen=(name:string,d:Json|null)=>{
  if(!d)return pending(name)
  const why=reason(d.eligibility_reason)
  if(d.status==='ENTRY_MODELED'||d.status==='ACTIVE')return base(name,1,'NO OPEN POSITION','Prior entry/active decision; no current open position in the same ledger.')
  if(d.status==='UNAVAILABLE')return base(name,1,'EVIDENCE UNAVAILABLE',why||'Required evidence was unavailable at evaluation.')
  if(d.status==='BLOCKED')return base(name,1,'ENTRY BLOCKED',why||'Traded ITM quadrant did not qualify.')
  if(d.status==='WAIT')return base(name,1,'NO ENTRY',why||'Recorded decision is WAIT.')
  return base(name,1,'DECISION UNAVAILABLE','Unrecognized decision state.')
 }
 const verified=state?.session===day&&state?.observation_only===true&&state.positions&&Array.isArray(state.decisions)
 const d=verified&&state?state.decisions.find((r:Json)=>same(r.time,snap.time)):null
 const rows=['E','F'].map((v,i)=>{
  const name=names[i]
  if(!verified||!state)return base(name,1,'STATE UNAVAILABLE','No current-session shadow ledger.')
  const p=state.positions[v]
  const ds=d?{...d,status:d.statuses?.[v]}:null
  const retry=d&&d.observation_id!==snap.observation_id?' · worker retry snapshot #'+String(d.observation_id):''
  if(p&&dayOf(p.entry_at)===day&&p.variant===v&&typeof p.trade_id==='string'&&p.trade_id.startsWith(day+'-'+v+'-')&&contractOf(p)){
   const newEntry=ds?.status==='ENTRY_MODELED'&&p.observation_id===ds.observation_id
   return base(name,newEntry?4:5,newEntry?'CONFIRMED SHADOW ENTRY':'ACTIVE SHADOW POSITION','Recorded entry '+new Date(p.entry_at).toLocaleTimeString('en-IN',{timeZone:'Asia/Kolkata',hour12:false})+' IST'+(newEntry?retry:''),contractOf(p))
  }
  if(p)return base(name,1,'STATE UNAVAILABLE','Open position identity could not be verified.')
  const item=nonOpen(name,ds);return {...item,detail:item.detail+retry}
 })
 const name=names[2]
 const m=monitor
 if(!m||m.session_date!==day||m.market_status!=='OPEN'||m.observation_only!==true||m.execution_enabled!==false||m.sources?.row_f_be30!=='AVAILABLE'||!Array.isArray(m.active_trades)){
  rows.push(base(name,1,'STATE UNAVAILABLE','Current-session BE30 trade monitor evidence required.'));return rows
 }
 const p=m.active_trades.find((t:Json)=>t.strategy_route===name)
 const x=m.be30_status
 const ds=x&&same(x.last_decision_at,snap.time)?{status:x.last_decision,eligibility_reason:x.eligibility_reason}:null
 if(p&&dayOf(p.entry_time)===day&&typeof p.trade_id==='string'&&p.trade_id.startsWith(day+'-row_f_be30_shadow-')&&typeof p.contract==='string'&&['CE','PE'].includes(p.side)){
  const age=at(p.entry_time)-at(snap.time)
  const newEntry=ds?.status==='ENTRY_MODELED'&&age>=0&&age<=45000
  rows.push(base(name,newEntry?4:5,newEntry?'CONFIRMED SHADOW ENTRY':'ACTIVE SHADOW POSITION','Recorded entry '+new Date(p.entry_time).toLocaleTimeString('en-IN',{timeZone:'Asia/Kolkata',hour12:false})+' IST · '+(p.be_armed===true?'BE30 armed':'BE30 not armed'),p.contract))
 }else if(p)rows.push(base(name,1,'STATE UNAVAILABLE','Open BE30 position identity could not be verified.'))
 else rows.push(nonOpen(name,ds))
 return rows
}
export const cleanLegacyExitCopy=(s:string)=>s.replace(' (No Trail on 1 lot; book 50% at +25p on 2 lots)','')

/** Prioritize only verified, currently open shadow positions. */
export const hasRecordedShadowPosition=(rows:readonly ShadowStage[])=>rows.some(r=>r.stage===4||r.stage===5)
/** Mirrors the existing snapshot classification; never assigns or upgrades confidence. */
export function snapshotConfidenceExplanation(action:string,confidence:string|null):string|null{
 const side=action==='BUY CALL (CE)'?'Call':action==='BUY PUT (PE)'?'Put':null
 if(!side)return null
 if(confidence==='HIGH CONFIDENCE')return `${side} OI unwinding confirmed at the reference wall. Rule-based setup confidence, not a win probability or entry confirmation.`
 if(confidence==='MEDIUM CONFIDENCE')return `Directional net OI passed (≥6L); ${side} OI unwinding at the reference wall was not confirmed. Rule-based setup confidence, not a win probability or entry confirmation.`
 return null
}
