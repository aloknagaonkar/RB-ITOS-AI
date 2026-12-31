// Read-only projection of the deployed FCW_D15_2 ledger. No entry or exit decisions.
import type {TradeMonitorView} from './UnifiedTradeMonitor'
export const D15_KEYS=['E','F','BE30'] as const
type Key=typeof D15_KEYS[number]
export const d15Route=(k:Key)=>({E:'Row E · Adaptive',F:'Row F · Adaptive',BE30:'Row F BE30 · Adaptive'})[k]
export const isD15Route=(r:string)=>D15_KEYS.some(k=>d15Route(k)===r)
const MODEL='NIFTY_OI_D15_FORWARD_V1',POLICY='FCW_D15_2|LADDER|NONE',LOT=65
const variant=(k:Key)=>k==='BE30'?'row_f_be30_shadow':k
const finite=(v:unknown):v is number=>typeof v==='number'&&Number.isFinite(v)
const positive=(v:unknown):v is number=>finite(v)&&v>0
const stamp=(v:unknown)=>typeof v==='string'&&/(?:Z|[+-]\d\d:\d\d)$/.test(v)?Date.parse(v):NaN
const dayOf=(t:number)=>Number.isFinite(t)?new Date(t).toLocaleDateString('sv-SE',{timeZone:'Asia/Kolkata'}):''
const sameDay=(v:unknown,day:string)=>dayOf(stamp(v))===day
const round=(v:number)=>Math.round(v*100)/100
const obj=(v:any)=>v!=null&&typeof v==='object'&&!Array.isArray(v)
const id=(p:any,k:Key,day:string)=>MODEL+'-'+day+'-'+variant(k)+'-'+p.observation_id
const keyOf=(p:any):Key|undefined=>D15_KEYS.find(k=>variant(k)===p?.variant)
const validPosition=(p:any,k:Key,day:string)=>obj(p)&&p.variant===variant(k)&&Number.isSafeInteger(p.observation_id)&&p.observation_id>0&&p.trade_id===id(p,k,day)&&typeof p.contract_key==='string'&&p.contract_key.length>0&&['CE','PE'].includes(p.side)&&positive(p.strike)&&typeof p.expiry==='string'&&/^\d{4}-\d{2}-\d{2}$/.test(p.expiry)&&p.expiry>=day&&sameDay(p.entry_at,day)&&sameDay(p.signal_time,day)&&stamp(p.signal_time)<=stamp(p.entry_at)&&positive(p.entry_spot)&&positive(p.entry_ltp)&&positive(p.stop)&&positive(p.target)&&positive(p.entry_base)&&(!('exit_at' in p)||p.exit_at!=null)&&(k!=='BE30'||typeof p.be_armed==='boolean')
const validExit=(p:any,k:Key,day:string)=>validPosition(p,k,day)&&Number.isSafeInteger(p.exit_observation_id)&&p.exit_observation_id>p.observation_id&&sameDay(p.exit_at,day)&&stamp(p.exit_at)>stamp(p.entry_at)&&positive(p.exit_spot)&&(['TARGET','STOP_LOSS','EOD_1515'].includes(p.exit_reason)||(k==='BE30'&&p.exit_reason==='BREAKEVEN_30PT'))&&((p.exit_ltp===null&&p.itm_pnl===null)||(positive(p.exit_ltp)&&finite(p.itm_pnl)&&Math.abs(p.itm_pnl-round((p.exit_ltp-p.entry_ltp)*LOT))<0.011))
function valid(s:any,day:string){
 if(!obj(s)||s.model!==MODEL||s.policy!==POLICY||s.session!==day||s.available!==true||s.observation_only!==true||s.broker_execution_enabled!==false||!obj(s.positions)||!Array.isArray(s.trades)||Object.keys(s.positions).length!==3||!D15_KEYS.every(k=>Object.prototype.hasOwnProperty.call(s.positions,k)))return false
 const seen=new Set<string>()
 for(const k of D15_KEYS){const p=s.positions[k];if(p===null)continue;if(!validPosition(p,k,day)||'exit_at' in p||seen.has(p.trade_id))return false;seen.add(p.trade_id)}
 for(const p of s.trades){const k=keyOf(p);if(!k||!validExit(p,k,day)||seen.has(p.trade_id))return false;seen.add(p.trade_id)}
 return true
}
export async function fetchD15(day:string,signal:AbortSignal,replay=false){
 const c=new AbortController(),abort=()=>c.abort();signal.addEventListener('abort',abort,{once:true});if(signal.aborted)abort()
 const timer=setTimeout(abort,3000),started=performance.now()
 try{
  // Explicit dates force replay in the D15 API, even today's date. Use the undated endpoint only for live.
  const r=await fetch('/api/nifty-three-strike-oi/adaptive'+(replay||day!==dayOf(Date.now())?'?session_date='+encodeURIComponent(day):''),{cache:'no-store',signal:c.signal})
  if(!r.ok)throw Error('Adaptive ledger HTTP '+r.status)
  return {...await r.json(),monitorRequestStarted:started}
 }finally{clearTimeout(timer);signal.removeEventListener('abort',abort)}
}
function wall(p:any){
 const pattern=p.side==='CE'?'Farsh Bounce':'Chhat Rejection'
 if(typeof p.setup!=='string'||p.setup.trim()!==pattern||!positive(p.original_wall?.strike))return null
 return {pattern,wall_type:p.side==='CE'?'FARSH':'CHHAT',wall_level:p.original_wall.strike,wall_distance:Math.abs(p.entry_spot-p.original_wall.strike),wall:p.original_wall,entry_time:p.entry_at,signal_time:p.signal_time,observation_id:p.observation_id,entry_spot:p.entry_spot,entry_price:p.entry_ltp,entry_base:p.entry_base,original_stop:p.stop,target:p.target,side:p.side,source:'RECORDED_ENTRY_DECISION'}
}
function common(p:any,k:Key){
 return {trade_id:p.trade_id,strategy_route:d15Route(k),strategy_version:POLICY,pricing_basis:'OPTION_PREMIUM',side:p.side,contract:'NIFTY '+p.strike.toLocaleString('en-IN')+' '+p.side+' · '+p.expiry,
  quadrant_badge:typeof p.quadrants?.traded?.quadrant==='string'?p.quadrants.traded.quadrant:null,entry_time:p.entry_at,entry_price:p.entry_ltp,entry_spot:p.entry_spot,signal_time:p.signal_time,entry_attribution:wall(p)}
}
function openTrade(base:TradeMonitorView,s:any,p:any,k:Key,now:number,replay:boolean){
 const elapsed=finite(s.monitorRequestStarted)?Math.max(0,performance.now()-s.monitorRequestStarted)/1000:0
 const liveSession=!replay&&dayOf(now)===base.session_date&&base.market_status==='OPEN'&&s.status!=='OUTSIDE_SESSION'&&s.status!=='HISTORICAL_RECORDED'
 const sampleAt=stamp(p.last_sample_at),entryAt=stamp(p.entry_at),localAge=(now-sampleAt)/1000
 const known=liveSession&&sameDay(p.last_sample_at,base.session_date)&&sampleAt>=entryAt&&finite(localAge)&&localAge>=0&&positive(p.last_sample_spot)
 const workerAge=finite(s.worker_age_seconds)&&s.worker_age_seconds>=0?s.worker_age_seconds+elapsed:Infinity
 const quoteAge=finite(s.quote_age_seconds)&&s.quote_age_seconds>=0?s.quote_age_seconds+elapsed:Infinity
 const age=known?Math.max(localAge,Number.isFinite(quoteAge)?quoteAge:localAge):null
 const fresh=known&&s.status==='OBSERVING'&&s.fresh===true&&workerAge<=15&&quoteAge<=25&&age!==null&&age<=25
 const spot=known?p.last_sample_spot:null,ltp=known&&positive(p.last_sample_ltp)?p.last_sample_ltp:null
 const points=ltp===null?null:round(ltp-p.entry_ltp),spotPoints=spot===null?null:round((spot-p.entry_spot)*(p.side==='CE'?1:-1))
 const pnl=points!==null&&base.lot_size===LOT?round((ltp-p.entry_ltp)*LOT):null
 const armed=k==='BE30'?p.be_armed:null,stop=armed?p.entry_spot:p.stop
 return {...common(p,k),feed_status:fresh?'SAMPLED':known?'STALE_SAMPLE':'RECORDED_ONLY',feed_updated_at:known?p.last_sample_at:null,feed_age_seconds:age,
  live_ltp:fresh?ltp:null,live_spot:fresh?spot:null,unrealized_points:fresh?points:null,unrealized_spot_points:fresh?spotPoints:null,unrealized_pnl_inr:fresh?pnl:null,
  last_sample_ltp:known&&!fresh?ltp:null,last_sample_spot:known&&!fresh?spot:null,last_sample_option_points:known&&!fresh?points:null,last_sample_spot_points:known&&!fresh?spotPoints:null,last_sample_pnl_inr:known&&!fresh?pnl:null,
  hold_duration_min:liveSession&&now>=entryAt?(now-entryAt)/60000:null,sl_or_trail_level:stop,trail_armed:armed,be_armed:armed,be_armed_at:k==='BE30'?p.be_armed_at:null,be_observed_at:k==='BE30'?p.last_spot_at:null,be_activation_points:k==='BE30'?30:undefined,
  target_level:p.target,distance_to_sl_pts:fresh?(spot-stop)*(p.side==='CE'?1:-1):null,distance_to_target_pts:fresh?(p.target-spot)*(p.side==='CE'?1:-1):null,peak_mfe_pts:null,mfe_complete:false}
}
export function mergeD15Monitor(base:TradeMonitorView,s:any,now=Date.now(),replay=false):TradeMonitorView{
 if(base.observation_only!==true||base.execution_enabled!==false)return base
 const day=base.session_date
 const out={...base,sources:{...base.sources,adaptive_d15:'UNAVAILABLE'},daily_summary:{...base.daily_summary,by_strategy:{...base.daily_summary.by_strategy}}}
 if(!valid(s,day))return out
 // Never overwrite a legacy record or double-count an already merged variant.
 if([...base.active_trades,...base.completed_trades].some(t=>isD15Route(t.strategy_route)||t.trade_id.startsWith(MODEL+'-'))||D15_KEYS.some(k=>Object.prototype.hasOwnProperty.call(base.daily_summary.by_strategy,d15Route(k))))return out
 out.sources.adaptive_d15=typeof s.status==='string'?s.status:'RECORDED_ONLY'
 if(!replay&&dayOf(now)===day&&base.market_status==='OPEN'&&s.status==='OBSERVING'&&(s.fresh!==true||!finite(s.worker_age_seconds)||s.worker_age_seconds<0||s.worker_age_seconds>15||!finite(s.quote_age_seconds)||s.quote_age_seconds<0||s.quote_age_seconds>25))out.sources.adaptive_d15='STALE_RECORDS'
 const active:D15Trade[]=[],completed:D15Trade[]=[]
 for(const k of D15_KEYS){
  const p=s.positions[k],trades=s.trades.filter((t:any)=>keyOf(t)===k)
  if(p)active.push(openTrade(base,s,p,k,now,replay))
  const closed:D15Trade[]=trades.map((t:any)=>({...common(t,k),exit_time:t.exit_at,exit_price:t.exit_ltp,exit_reason:t.exit_reason,points_earned:t.exit_ltp===null?null:round(t.exit_ltp-t.entry_ltp),realized_pnl_inr:base.lot_size===LOT?t.itm_pnl:null,spot_points:round((t.exit_spot-t.entry_spot)*(t.side==='CE'?1:-1)),exit_spot:t.exit_spot}))
  completed.push(...closed)
  const priced=closed.filter(t=>finite(t.points_earned)),wins=priced.filter(t=>t.points_earned!>0).length
  out.daily_summary.by_strategy[d15Route(k)]={total_trades:closed.length,active_count:p?1:0,wins,losses:priced.filter(t=>t.points_earned!<0).length,unpriced_count:closed.length-priced.length,win_rate_pct:priced.length?wins/priced.length*100:null,total_points_earned:priced.length?round(priced.reduce((a,t)=>a+t.points_earned!,0)):null,net_pnl_inr:priced.length&&base.lot_size===LOT?round(priced.reduce((a,t)=>a+t.realized_pnl_inr!,0)):null,spot_points:round(closed.reduce((a,t)=>a+(t.spot_points??0),0))}
 }
 return {...out,active_trades:[...base.active_trades,...active],completed_trades:[...base.completed_trades,...completed]}
}
type D15Trade=TradeMonitorView['active_trades'][number]
