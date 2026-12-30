import type {TradeMonitorView} from './UnifiedTradeMonitor'
import type {FecStage} from './niftyOiFecIntegration'
const istDay=(x:number)=>Number.isFinite(x)?new Date(x).toLocaleDateString('sv-SE',{timeZone:'Asia/Kolkata'}):''
export const CEC_KEYS=['CEC-T60','CEC-TR40'] as const
export const cecRoute=(v:string)=>'OIP-002A '+v
export const isCecRoute=(v:string)=>CEC_KEYS.some(k=>cecRoute(k)===v)
export type CecView=Record<string,any>
const finite=(n:any):n is number=>typeof n==='number'&&Number.isFinite(n)
const at=(s:any)=>typeof s==='string'?Date.parse(s):NaN
const tm=(s:string)=>new Date(s).toLocaleTimeString('en-IN',{timeZone:'Asia/Kolkata',hour12:false})
const word=(s:any)=>typeof s==='string'?s.replaceAll('_',' '):'Unavailable'
const validPosition=(p:any,v:string,day:string)=>p&&p.variant===v&&p.pattern==='OIP-002A'&&p.modeled===true&&p.side==='CE'&&finite(p.strike)&&p.strike>0&&finite(p.entry_spot)&&finite(p.mfe)&&p.mfe>=0&&Number.isSafeInteger(p.entry_observation_id)&&p.entry_observation_id>0&&istDay(at(p.entry_time))===day&&istDay(at(p.signal_time))===day&&at(p.entry_time)>=at(p.signal_time)&&(p.entry_ltp===null||finite(p.entry_ltp))&&typeof p.expiry==='string'&&p.expiry>=day
const valid=(s:CecView|null,day:string):s is CecView=>!!s&&s.session===day&&s.available===true&&s.observation_only===true&&s.broker_execution_enabled===false&&s.full_session_verified===false&&s.source==='FORWARD_WATCHER'&&istDay(at(s.updated_at))===day&&s.variants?.length===2&&CEC_KEYS.every(v=>s.variants.includes(v)&&Array.isArray(s.trades?.[v])&&Array.isArray(s.unresolved?.[v])&&(s.positions?.[v]===null||validPosition(s.positions?.[v],v,day))&&s.trades[v].every((p:any)=>validPosition(p,v,day)&&istDay(at(p.exit_time))===day&&at(p.exit_time)>=at(p.entry_time)&&finite(p.spot_points)&&finite(p.exit_spot)&&(p.option_points===null||finite(p.option_points))&&['STOP_LOSS','TARGET','TRAIL','EOD_1515'].includes(p.exit_reason)))&&s.decisions&&typeof s.decisions==='object'
const fresh=(s:CecView,now:number)=>s.stale===false&&now-at(s.updated_at)>=0&&now-at(s.updated_at)<=45000
const live=(s:CecView,now:number)=>istDay(now)===s.session&&fresh(s,now)&&s.status!=='OUTSIDE_SESSION'
const contract=(p:any)=>'NIFTY '+p.strike.toLocaleString('en-IN')+' CE · '+p.expiry
const stop=(p:any,v:string)=>p.entry_spot+(v==='CEC-TR40'&&p.mfe>=40?Math.max(-30,p.mfe-20):-30)
const sample=(p:any,now:number)=>finite(p.last_sample_spot)&&now-at(p.last_sample_at)>=0&&now-at(p.last_sample_at)<=25000
export function cecStages(s:CecView|null,day:string,now=Date.now(),replay=false):FecStage[]{
 return CEC_KEYS.map(v=>{
 const result=(stage:FecStage['stage'],label:string,detail:string,p?:any):FecStage=>({name:cecRoute(v),stage,label,detail,contract:p?contract(p):undefined})
 if(replay)return result(1,'REPLAY · NO LIVE ENTRY','See recorded trades.')
 if(!valid(s,day))return result(1,'EVIDENCE UNAVAILABLE','Current-session CEC ledger required.')
 if(!live(s,now))return result(1,s.status==='OUTSIDE_SESSION'?'OUTSIDE SESSION':'EVIDENCE STALE','See recorded trades.')
 const p=s.positions[v]
 const latest=(Object.values(s.decisions) as CecView[]).filter(d=>istDay(at(d?.time))===day&&at(d.time)<=now).sort((a,b)=>at(b.time)-at(a.time))[0]
 if(p){
 const entry=latest?.admission?.[v]==='ENTRY_MODELED'&&latest?.observation_id===p.entry_observation_id&&at(latest?.time)===at(p.signal_time)
 return result(entry?4:5,entry?'CONFIRMED SHADOW ENTRY':'ACTIVE SHADOW POSITION','Entry '+tm(p.entry_time)+' IST · Spot '+p.entry_spot.toFixed(2)+' · SL '+stop(p,v).toFixed(2)+(v==='CEC-T60'?' · Target '+(p.entry_spot+60).toFixed(2):' · 40/20 trail '+(p.mfe>=40?'armed':'not armed'))+(!sample(p,now)?' · stale quote':''),p)
 }
 if(s.unresolved[v].length)return result(1,'UNRESOLVED · BLOCKED','No qualified exit; no further entries this session.')
 const last=[...s.trades[v]].sort((a,b)=>at(b.exit_time)-at(a.exit_time))[0]
 if(last&&(!latest||at(last.exit_time)>=at(latest.time)))return result(6,'TRADE CLOSED',word(last.exit_reason)+' · '+tm(last.exit_time)+' IST · '+last.spot_points.toFixed(2)+' NIFTY pts',last)
 if(s.pending)return result(1,'AWAITING CONFIRMATION',word(s.pending.last_wait_reason))
 if(latest?.setups?.[v]?.reason==='eligible')return result(3,'QUALIFIED · NO ENTRY RECORDED',word(latest.admission?.[v]))
 return result(1,'NO OPEN POSITION',word(latest?.setups?.[v]?.reason??latest?.status??'Waiting for decision'))
 })
}
export async function fetchCec(day:string,signal:AbortSignal):Promise<CecView>{
 const monitorRequestStarted=performance.now()
 const c=new AbortController(),abort=()=>c.abort();signal.addEventListener('abort',abort,{once:true});if(signal.aborted)abort()
 const timer=setTimeout(abort,3000)
 try{const r=await fetch('/api/nifty-three-strike-oi/cec?session_date='+encodeURIComponent(day),{cache:'no-store',signal:c.signal});if(!r.ok)throw Error('CEC HTTP '+r.status);return {...await r.json(),monitorRequestStarted}}
 finally{clearTimeout(timer);signal.removeEventListener('abort',abort)}
}
// Telemetry only. Keep stale recorded marks separate from live marks.
function monitorWorkerAge(s:Record<string,any>,now:number){
 const elapsed=finite(s.monitorRequestStarted)?Math.max(0,performance.now()-s.monitorRequestStarted):0
 return finite(s.age_seconds)&&s.age_seconds>=0?s.age_seconds*1000+elapsed:now-at(s.updated_at)
}
function monitorTelemetry(base:TradeMonitorView,s:Record<string,any>,p:any,now:number){
 const updated=at(s.updated_at),sampleAt=at(p.last_sample_at),entryAt=at(p.entry_time)
 const workerAge=monitorWorkerAge(s,now)
 const sampleAge=workerAge+updated-sampleAt
 const current=base.market_status==='OPEN'&&s.historical!==true&&s.status!=='OUTSIDE_SESSION'&&istDay(updated)===base.session_date
 const known=current&&Number.isFinite(sampleAge)&&sampleAge>=0&&sampleAt>=entryAt&&sampleAt<=updated&&finite(p.last_sample_spot)
 const fresh=known&&s.stale===false&&workerAge>=0&&workerAge<=45000&&sampleAge<=25000
 const spot=known?p.last_sample_spot:null,ltp=known&&finite(p.last_sample_ltp)&&p.last_sample_ltp>=0?p.last_sample_ltp:null
 const option=ltp!==null&&finite(p.entry_ltp)?ltp-p.entry_ltp:null
 const spotPoints=spot!==null?(p.side==='PE'?p.entry_spot-spot:spot-p.entry_spot):null
 const lot=base.lot_size
 const pnl=option!==null&&typeof lot==='number'&&Number.isSafeInteger(lot)&&lot>0?Math.round(option*lot*100)/100:null
 const held=updated+workerAge-entryAt
 return {fresh,live_ltp:fresh?ltp:null,live_spot:fresh?spot:null,
  last_sample_ltp:known&&!fresh?ltp:null,last_sample_spot:known&&!fresh?spot:null,
  last_sample_option_points:known&&!fresh?option:null,last_sample_spot_points:known&&!fresh?spotPoints:null,
  last_sample_pnl_inr:known&&!fresh?pnl:null,
  feed_updated_at:known?p.last_sample_at:null,feed_age_seconds:known?sampleAge/1000:null,
  feed_status:fresh?'SAMPLED':known?'STALE_SAMPLE':'RECORDED_ONLY',hold_duration_min:current&&Number.isFinite(held)&&held>=0?held/60000:null,
  unrealized_points:fresh?option:null,unrealized_spot_points:fresh?spotPoints:null,unrealized_pnl_inr:fresh?pnl:null}
}
export function mergeCecMonitor(base:TradeMonitorView,s:CecView|null,now=Date.now()):TradeMonitorView{
 if(base.observation_only!==true||base.execution_enabled!==false)return base
 const day=base.session_date
 const out={...base,sources:{...base.sources,oip002a_cec:!valid(s,day)?'UNAVAILABLE':base.market_status==='OPEN'&&(s.stale!==false||monitorWorkerAge(s,now)<0||monitorWorkerAge(s,now)>45000)?'STALE_RECORDS':'AVAILABLE'},daily_summary:{...base.daily_summary,by_strategy:{...base.daily_summary.by_strategy}},active_trades:[...base.active_trades],completed_trades:[...base.completed_trades]}
 if(!valid(s,day))return out
 for(const v of CEC_KEYS){
 const route=cecRoute(v),p=s.positions[v],trades=s.trades[v]
 const common=(p:any)=>({trade_id:day+'-'+v+'-'+p.entry_observation_id,strategy_route:route,strategy_version:'OIP-002A-'+v,pricing_basis:'OPTION_PREMIUM',side:'CE',contract:contract(p),quadrant_badge:'DISPLAY NOT REQUIRED',entry_time:p.entry_time,entry_price:p.entry_ltp,entry_spot:p.entry_spot,signal_time:p.signal_time})
 if(p){const marks=monitorTelemetry(base,s,p,now),f=marks.fresh,sl=stop(p,v),target=v==='CEC-T60'?p.entry_spot+60:null
 out.active_trades.push({...common(p),...marks,sl_or_trail_level:sl,trail_armed:v==='CEC-TR40'?p.mfe>=40:null,target_level:target,distance_to_sl_pts:f?p.last_sample_spot-sl:null,distance_to_target_pts:f&&target!==null?target-p.last_sample_spot:null,peak_mfe_pts:p.mfe,mfe_complete:false})
 }
 out.completed_trades.push(...trades.map((t:any)=>({...common(t),exit_time:t.exit_time,exit_price:t.exit_ltp,exit_reason:t.exit_reason,points_earned:t.option_points,spot_points:t.spot_points,exit_spot:t.exit_spot,realized_pnl_inr:null})))
 const priced=trades.filter((t:any)=>finite(t.option_points)),wins=priced.filter((t:any)=>t.option_points>0).length
 out.daily_summary.by_strategy[route]={total_trades:trades.length,active_count:p?1:0,wins,losses:priced.filter((t:any)=>t.option_points<0).length,unpriced_count:trades.length-priced.length,win_rate_pct:priced.length?wins/priced.length*100:null,total_points_earned:priced.length?priced.reduce((a:number,t:any)=>a+t.option_points,0):null,net_pnl_inr:null,spot_points:trades.reduce((a:number,t:any)=>a+t.spot_points,0)}
 }
 return out
}
