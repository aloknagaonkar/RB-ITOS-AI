export type EntryAttribution=Record<string,any>
const finite=(x:any):x is number=>typeof x==='number'&&Number.isFinite(x)
const time=(x:any)=>typeof x==='string'?Date.parse(x):NaN
const expected:Record<string,string[]>={'Row E':['Farsh Bounce','Chhat Rejection'],'Row F':['Farsh Bounce','Chhat Rejection'],'Row F BE30':['Farsh Bounce','Chhat Rejection'],'OIP-001 FEC':['Pre-Farsh Toota (FEC)'],'OIP-002A CEC-T60':['Pre-Chhat Toota (CEC)'],'OIP-002A CEC-TR40':['Pre-Chhat Toota (CEC)']}
export const oiRoute=(r:string)=>Object.prototype.hasOwnProperty.call(expected,r)
export function matchAttribution(t:Record<string,any>,s:any,day:string):EntryAttribution|null{
 if(!oiRoute(t.strategy_route)||s?.model!=='NIFTY_OI_TRADE_ATTRIBUTION_V1'||s.session!==day||s.observation_only!==true||s.broker_execution_enabled!==false)return null
 const a=s.entries?.[t.trade_id]
 if(!a||a.session!==day||a.trade_id!==t.trade_id||a.admission!=='ENTRY_MODELED'||!expected[t.strategy_route].includes(a.pattern)||!finite(a.wall_level)||a.wall_level<=0||!finite(a.wall_distance)||a.wall_distance<0||!finite(a.entry_spot)||!finite(t.entry_spot)||Math.abs(a.entry_spot-t.entry_spot)>0.000001||a.side!==t.side||!Number.isFinite(time(a.entry_time))||time(a.entry_time)!==time(t.entry_time)||!['MATCHED_ENTRY_SNAPSHOT','RECONSTRUCTED_EXACT_RETRY','RULE_DERIVED_FROM_RECORDED_ENTRY','RECORDED_ENTRY_DECISION'].includes(a.source))return null
 if(a.entry_price!==t.entry_price&&!(finite(a.entry_price)&&finite(t.entry_price)&&Math.abs(a.entry_price-t.entry_price)<0.000001))return null
 if(a.side==='CE'&&!['Farsh Bounce','Pre-Chhat Toota (CEC)'].includes(a.pattern)||a.side==='PE'&&!['Chhat Rejection','Pre-Farsh Toota (FEC)'].includes(a.pattern))return null
 return a
}
export async function fetchAttribution(day:string,signal:AbortSignal){
 const c=new AbortController(),abort=()=>c.abort();signal.addEventListener('abort',abort,{once:true});if(signal.aborted)abort()
 const timer=setTimeout(abort,3500)
 try{const r=await fetch('/api/nifty-three-strike-oi/entry-attribution?session_date='+encodeURIComponent(day),{cache:'no-store',signal:c.signal});if(!r.ok)throw Error('Trade attribution unavailable');return await r.json()}
 finally{clearTimeout(timer);signal.removeEventListener('abort',abort)}
}
export function attachAttribution<T extends {session_date:string;observation_only?:boolean;execution_enabled?:boolean;active_trades:Record<string,any>[];completed_trades:Record<string,any>[]}>(base:T,s:any):T{
 if(base.observation_only!==true||base.execution_enabled!==false)return base
 const attach=(t:Record<string,any>)=>({...t,entry_attribution:matchAttribution(t,s,base.session_date)})
 return {...base,active_trades:base.active_trades.map(attach),completed_trades:base.completed_trades.map(attach)} as T
}
export const patternText=(a:EntryAttribution)=>a.pattern+(a.pattern==='Farsh Bounce'?' from ':a.pattern==='Chhat Rejection'?' at ':' · '+(a.wall_type==='FARSH'?'Farsh ':'Chhat '))+a.wall_level.toLocaleString('en-IN')
