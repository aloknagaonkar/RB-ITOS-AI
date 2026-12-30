// Presentation adapter only: no strategy, broker, or worker mutation.
import type {TradeMonitorView} from './UnifiedTradeMonitor'
export type FecView=Record<string,any>
export const FEC_ROUTE='OIP-001 FEC'
const KEY='OIP-001'
const finite=(x:unknown):x is number=>typeof x==='number'&&Number.isFinite(x)
const at=(x:unknown)=>typeof x==='string'?Date.parse(x):NaN
export const istDay=(x:number)=>Number.isFinite(x)?new Date(x).toLocaleDateString('sv-SE',{timeZone:'Asia/Kolkata'}):''
const tm=(x:string)=>new Date(x).toLocaleTimeString('en-IN',{timeZone:'Asia/Kolkata',hour12:false})
const word=(x:unknown)=>typeof x==='string'?x.replaceAll('_',' '):'Unavailable'
const valid=(s:FecView|null|undefined,day:string):s is FecView=>!!s&&s.session===day&&s.available===true&&s.observation_only===true&&s.broker_execution_enabled===false&&s.full_session_verified===false&&s.source==='FORWARD_WATCHER'&&Array.isArray(s.variants)&&s.variants.length===1&&s.variants[0]===KEY&&istDay(at(s.updated_at))===day&&Array.isArray(s.trades?.[KEY])&&s.positions&&typeof s.decisions==='object'&&s.decisions!==null
const position=(p:any,day:string)=>!!p&&p.model===KEY&&p.pattern===KEY&&p.modeled===true&&p.side==='PE'&&finite(p.strike)&&p.strike>0&&Number.isSafeInteger(p.observation_id)&&p.observation_id>0&&typeof p.contract_key==='string'&&p.contract_key.length>0&&typeof p.expiry==='string'&&p.expiry>=day&&istDay(at(p.entry_time))===day&&istDay(at(p.signal_time))===day&&at(p.signal_time)<=at(p.entry_time)&&finite(p.entry_spot)&&finite(p.entry_ltp)&&p.entry_ltp>0&&finite(p.stop)&&finite(p.mfe)&&p.mfe>=0
const closed=(p:any,day:string)=>position(p,day)&&istDay(at(p.exit_time))===day&&at(p.exit_time)>=at(p.entry_time)&&finite(p.exit_spot)&&finite(p.spot_points)&&['TRAIL','STOP_LOSS','EOD_1515'].includes(p.exit_reason)&&(p.option_points===null||finite(p.option_points))&&(p.exit_ltp===null||finite(p.exit_ltp))
const clockFresh=(s:FecView,now:number)=>s.stale===false&&now-at(s.updated_at)>=0&&now-at(s.updated_at)<=45000
const liveSession=(s:FecView,now:number)=>istDay(now)===s.session&&clockFresh(s,now)&&s.status!=='OUTSIDE_SESSION'
const sampleFresh=(p:any,now:number)=>now-at(p.last_sample_at)>=0&&now-at(p.last_sample_at)<=25000&&finite(p.last_sample_spot)
const contract=(p:any)=>'NIFTY '+p.strike.toLocaleString('en-IN')+' PE · '+p.expiry
const id=(p:any,day:string)=>day+'-OIP001-'+p.observation_id
const usable=(s:FecView,day:string)=> (s.positions[KEY]===null||position(s.positions[KEY],day))&&s.trades[KEY].every((p:any)=>closed(p,day))&&new Set([...s.trades[KEY],...(s.positions[KEY]?[s.positions[KEY]]:[])].map(p=>id(p,day))).size===s.trades[KEY].length+(s.positions[KEY]?1:0)
export type FecStage={name:string;stage:1|3|4|5|6;label:string;detail:string;contract?:string}
export function fecStage(s:FecView|null,day:string,now=Date.now(),replay=false):FecStage{
 const result=(stage:FecStage['stage'],label:string,detail:string,p?:any):FecStage=>({name:FEC_ROUTE,stage,label,detail,contract:p?contract(p):undefined})
 if(replay)return result(1,'REPLAY · NO LIVE ENTRY','See date-wise trade monitor and FEC audit.')
 if(!valid(s,day)||!usable(s,day))return result(1,'EVIDENCE UNAVAILABLE','Current-session independent FEC ledger required.')
 if(!liveSession(s,now))return result(1,s.status==='OUTSIDE_SESSION'?'OUTSIDE SESSION':'EVIDENCE STALE','See recorded trades; no live entry inferred.')
 const p=s.positions[KEY]
 const decisions=Object.values(s.decisions).filter((d:any)=>istDay(at(d?.time))===day&&at(d.time)<=now).sort((a:any,b:any)=>at(b.time)-at(a.time)) as FecView[]
 const latest=decisions[0]
 if(p){
  const entry=latest?.admission?.[KEY]==='ENTRY_MODELED'&&latest?.observation_id===p.observation_id&&at(latest?.time)===at(p.signal_time)
  return result(entry?4:5,entry?'CONFIRMED SHADOW ENTRY':'ACTIVE SHADOW POSITION','Recorded entry '+tm(p.entry_time)+' IST · Spot '+p.entry_spot.toFixed(2)+' · SL '+p.stop.toFixed(2)+' · 40/20 trail '+(p.mfe>=40?'armed':'not armed')+(!sampleFresh(p,now)?' · quote unavailable/stale':''),p)
 }
 const last=[...s.trades[KEY]].sort((a,b)=>at(b.exit_time)-at(a.exit_time))[0]
 if(last&&(!latest||at(last.exit_time)>=at(latest.time)))return result(6,'TRADE CLOSED',word(last.exit_reason)+' · '+tm(last.exit_time)+' IST · '+last.spot_points.toFixed(2)+' NIFTY pts',last)
 if(s.pending&&istDay(at(s.pending.time))===day)return result(1,'AWAITING CONFIRMATION','Evidence pending · '+word(s.pending.last_wait_reason))
 if(latest?.setups?.[KEY]?.reason==='eligible'&&latest?.admission?.[KEY]!=='ENTRY_MODELED')return result(3,'QUALIFIED · NO ENTRY RECORDED','No open modeled trade; no buy confirmation.')
 return result(1,'NO OPEN POSITION',word(latest?.setups?.[KEY]?.reason??latest?.status??'Waiting for decision'))
}
export async function fetchFec(day:string,signal:AbortSignal):Promise<FecView>{
 const monitorRequestStarted=performance.now()
 const controller=new AbortController()
 const abort=()=>controller.abort()
 signal.addEventListener('abort',abort,{once:true})
 if(signal.aborted)abort()
 const timeout=setTimeout(abort,3000)
 try{
  const response=await fetch('/api/nifty-three-strike-oi/fec?session_date='+encodeURIComponent(day),{cache:'no-store',signal:controller.signal})
  if(!response.ok)throw Error('FEC HTTP '+response.status)
  return {...await response.json(),monitorRequestStarted}
 }finally{clearTimeout(timeout);signal.removeEventListener('abort',abort)}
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
export function mergeFecMonitor(base:TradeMonitorView,s:FecView|null,now=Date.now()):TradeMonitorView{
 if(base.observation_only!==true||base.execution_enabled!==false)return base
 const day=base.session_date
 const source=!valid(s,day)||!usable(s,day)?'UNAVAILABLE':base.market_status==='OPEN'&&(s.stale!==false||monitorWorkerAge(s,now)<0||monitorWorkerAge(s,now)>45000)?'STALE_RECORDS':'AVAILABLE'
 const out={...base,sources:{...base.sources,oip001_fec:source},daily_summary:{...base.daily_summary,by_strategy:{...base.daily_summary.by_strategy}}}
 if(!valid(s,day)||!usable(s,day))return out
 const p=s.positions[KEY],trades=s.trades[KEY]
 // The FEC ledger is independent of the legacy monitor. Never derive entries from a signal.
 const common=(p:any)=>({trade_id:id(p,day),strategy_route:FEC_ROUTE,strategy_version:'OIP-001-40/20',pricing_basis:'OPTION_PREMIUM',side:'PE',contract:contract(p),quadrant_badge:p.quadrant,entry_time:p.entry_time,entry_price:p.entry_ltp,entry_spot:p.entry_spot,signal_time:p.signal_time})
 const completed=trades.map((t:any)=>({...common(t),exit_time:t.exit_time,exit_price:t.exit_ltp,exit_reason:t.exit_reason==='TRAIL'?'FEC 40/20 TRAIL':t.exit_reason,points_earned:t.option_points,spot_points:t.spot_points,exit_spot:t.exit_spot,realized_pnl_inr:null}))
 const open=p?(()=>{const marks=monitorTelemetry(base,s,p,now),fresh=marks.fresh;const arm=p.mfe>=40;
 const stop=arm?Math.min(p.stop,p.entry_spot-p.mfe+20):p.stop
 return {...common(p),...marks,sl_or_trail_level:stop,trail_armed:arm,target_level:null,distance_to_sl_pts:fresh?stop-p.last_sample_spot:null,peak_mfe_pts:p.mfe,mfe_complete:false}})():null
 const priced=trades.filter((t:any)=>finite(t.option_points)),wins=priced.filter((t:any)=>t.option_points>0).length
 out.daily_summary.by_strategy[FEC_ROUTE]={total_trades:trades.length,active_count:p?1:0,wins,losses:priced.filter((t:any)=>t.option_points<0).length,unpriced_count:trades.length-priced.length,win_rate_pct:priced.length?wins/priced.length*100:null,total_points_earned:priced.length?priced.reduce((a:number,t:any)=>a+t.option_points,0):null,net_pnl_inr:null,spot_points:trades.reduce((a:number,t:any)=>a+t.spot_points,0)}
 return {...out,active_trades:[...base.active_trades,...(open?[open]:[])],completed_trades:[...base.completed_trades,...completed]}
}
