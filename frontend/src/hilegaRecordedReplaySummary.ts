/** Pure recorded-evidence projection. No inferred fills, candle price paths, or strategy reruns. */
export type Raw=Record<string,any>
export type RecordedTrade={id:string;route:string;side:'CE'|'PE';entryTime:string;entry:number;exitTime:string;exit:number;points:number;mfe:number|null;reason:string}
export type RecordedView={trades:RecordedTrade[];unpriced:number;checkpoints:Raw[];error:string|null;version:string;basis:'E08'|'NATIVE';verified:boolean}
const record=(x:unknown):x is Raw=>!!x&&typeof x==='object'&&!Array.isArray(x)
const num=(x:unknown):number|null=>typeof x==='number'&&Number.isFinite(x)?x:typeof x==='string'&&x.trim()!==''&&Number.isFinite(Number(x))?Number(x):null
const price=(x:unknown)=>{const n=num(x);return n!==null&&n>0?n:null}
const instant=(x:unknown)=>typeof x==='string'&&/(?:Z|[+-]\d{2}:\d{2})$/i.test(x)?Date.parse(x):NaN
const sameDay=(x:unknown,day:string)=>{const t=instant(x);return Number.isFinite(t)&&new Date(t+330*60000).toISOString().slice(0,10)===day}
const round=(x:number)=>Math.round((x+Number.EPSILON)*100)/100
const sideFor=(s:unknown):'CE'|'PE'|null=>s==='CE'?'CE':s==='PE'?'PE':null
const reasonFor=(x:unknown)=>Array.isArray(x)&&x.length&&x.every(v=>typeof v==='string')?x.join(' · '):typeof x==='string'&&x.trim()?x:'Recorded exit reason unavailable'
const failure=(basis:RecordedView['basis'],version:string,error:string):RecordedView=>({trades:[],unpriced:0,checkpoints:[],error,version,basis,verified:false})
function trade(day:string,id:string,route:unknown,side:unknown,entryTime:unknown,entry:unknown,exitTime:unknown,exit:unknown,points:unknown,mfe:unknown,reason:unknown):RecordedTrade|null{
  const s=sideFor(side),a=price(entry),b=price(exit),p=num(points),m=num(mfe)
  if(!s||a===null||b===null||p===null||!sameDay(entryTime,day)||!sameDay(exitTime,day)||instant(exitTime)<instant(entryTime)||Math.abs(p-(b-a)*(s==='CE'?1:-1))>.011)return null
  return {id,route:typeof route==='string'&&route.trim()?route:'Route unavailable',side:s,entryTime:entryTime as string,entry:a,exitTime:exitTime as string,exit:b,points:round(p),mfe:m!==null&&m>=0?m:null,reason:reasonFor(reason)}
}
const sorted=(trades:RecordedTrade[])=>[...trades].sort((a,b)=>instant(a.exitTime)-instant(b.exitTime)||instant(a.entryTime)-instant(b.entryTime)||a.id.localeCompare(b.id))
const checkpoints=(a:unknown,day:string,key:string)=>Array.isArray(a)?a.filter(x=>record(x)&&sameDay(x[key],day)).sort((a,b)=>instant(a[key])-instant(b[key])):[]
export function recordedE08(data:unknown,day:string):RecordedView{
  const version=record(data)&&typeof data.strategy_version==='string'?data.strategy_version:'Version unavailable'
  const fail=(e:string)=>failure('E08',version,e)
  if(!record(data)||data.session!==day||data.model!=='HILEGA_E08_COMBINED_LIVE_VIEW_V1'||data.source!=='RECORDED_PRIMARY_E08'||data.recorded_primary!==true||data.historical_replay!==true||data.chain_verified!==true||data.decision_parity!==true||data.observation_only!==true||data.execution_enabled!==false||data.broker_orders_sent!==false||data.active_profile!=='20/20'||data.status!=='SESSION_REVIEW_COMPLETE')return fail('Verified recorded E08 evidence unavailable.')
  const m=data.selected
  if(!record(m)||m.session_date!==day||!Array.isArray(m.trades)||!Array.isArray(m.unpriced_exits)||m.closed_trades!==m.trades.length)return fail('Recorded E08 trade ledger unavailable.')
  const ids=new Set<string>();const out:RecordedTrade[]=[]
  for(const t of m.trades){
    if(!record(t)||typeof t.trade_id!=='string'||!t.trade_id.startsWith(day+'-E08C-')||ids.has(t.trade_id))return fail('Recorded trade identity is invalid or duplicated.')
    const row=trade(day,t.trade_id,t.route_name,t.side,t.entry_time,t.entry_price,t.exit_time,t.exit_price,t.points,t.peak_positive_points,t.exit_reasons)
    if(!row)return fail('Recorded priced trade evidence is incomplete or inconsistent.')
    ids.add(t.trade_id);out.push(row)
  }
  for(const t of m.unpriced_exits){
    if(!record(t)||typeof t.trade_id!=='string'||!t.trade_id.startsWith(day+'-E08C-')||ids.has(t.trade_id)||!sameDay(t.at,day)||t.exit_price!==null)return fail('Recorded unpriced exit evidence is inconsistent.')
    ids.add(t.trade_id)
  }
  if(num(m.net_modeled_nifty_points)===null||Math.abs(out.reduce((n,t)=>n+t.points,0)-m.net_modeled_nifty_points)>.011||out.filter(t=>t.reason.includes('E08_SPOT_TRAILING')).length!==m.e08_exits)return fail('Recorded summary does not reconcile with trades.')
  return {trades:sorted(out),unpriced:m.unpriced_exits.length,checkpoints:checkpoints(m.decision_candle_audits,day,'decision_time'),error:null,version,basis:'E08',verified:data.full_session_verified===true}
}
const sideOfExit=(name:string):'CE'|'PE'|null=>{
  if(name==='STRUCTURAL_EXIT_RSI_CROSS_BELOW_WMA21'||name==='SESSION_CUTOFF_EXIT_1455_OPEN'||name==='SESSION_CUTOFF_EXIT_1530_CLOSE')return 'CE'
  if(name==='STRUCTURAL_EXIT_BEARISH_RSI_CROSS_ABOVE_WMA21'||name==='BEARISH_SESSION_CUTOFF_EXIT_1455_OPEN'||name==='BEARISH_SESSION_CUTOFF_EXIT_1530_CLOSE')return 'PE'
  return null
}
export function recordedNative(rows:unknown,day:string,version:string):RecordedView{
  const fail=(e:string)=>failure('NATIVE',version,e)
  if(!Array.isArray(rows))return fail('Recorded directional evidence unavailable.')
  const evidence=rows.filter(r=>record(r)&&r.audit_status==='PROCESSED'&&r.reconstructed===false&&r.strategy_id==='HILEGA_RSI_TWO_ROUTE_CONFIRMED_MIDPOINT'&&sameDay(r.bar_timestamp,day))
  if(!evidence.length)return fail('No original route-owned directional decisions recorded for this date.')
  const versions=new Set(evidence.map(r=>r.strategy_version))
  if(versions.size!==1||typeof evidence[0].strategy_version!=='string')return fail('Recorded strategy version is ambiguous.')
  version=evidence[0].strategy_version
  const byId=new Map<string,RecordedTrade>();const missing=new Set<string>()
  for(const r of evidence){
    const accepted=Array.isArray(r.accepted_events)?r.accepted_events:typeof r.accepted_events==='string'?r.accepted_events.split(',').map((s:string)=>s.trim()):[]
    for(const e of accepted){
      if(typeof e!=='string'||!e.includes('EXIT'))continue
      const side=sideOfExit(e)
      const matches=Array.isArray(r.event_details)?r.event_details.filter((d:unknown)=>record(d)&&d.event_type===e):[]
      const d=matches.length===1?matches[0]:null
      const fallback=r.bar_timestamp+'-'+e
      if(!side||!d||d.strategy_version!==version||!sameDay(d.event_time,day)||instant(d.event_time)!==instant(r.bar_timestamp)){missing.add(fallback);continue}
      const id=typeof d.native_trade_id==='string'&&d.native_trade_id.startsWith(day+'-')?d.native_trade_id:side+'-'+String(d.entry_time)
      const row=trade(day,id,d.route_name??d.combined_entry?.route_name,side,d.entry_time,d.entry_price,d.event_time,d.price,d.points,d.peak_positive_points,d.exit_reason??e)
      if(!row){missing.add(fallback);continue}
      const prev=byId.get(id)
      if(prev&&JSON.stringify(prev)!==JSON.stringify(row))return fail('Conflicting recorded exit events.')
      byId.set(id,row)
    }
  }
  return {trades:sorted([...byId.values()]),unpriced:missing.size,checkpoints:checkpoints(evidence,day,'bar_timestamp'),error:null,version,basis:'NATIVE',verified:false}
}
export function recordedMetrics(trades:RecordedTrade[]){
  let equity=0,peak=0,maxDrawdown=0,grossWin=0,grossLoss=0,wins=0,losses=0,e08=0
  for(const t of sorted(trades)){
    const p=t.points;equity=round(equity+p);peak=Math.max(peak,equity);maxDrawdown=Math.max(maxDrawdown,peak-equity)
    if(p>0){wins++;grossWin+=p}else if(p<0){losses++;grossLoss-=p}
    if(t.reason.includes('E08_SPOT_TRAILING'))e08++
  }
  return {count:trades.length,wins,losses,breakeven:trades.length-wins-losses,winRate:trades.length?100*wins/trades.length:null,profitFactor:grossLoss?grossWin/grossLoss:grossWin>0?Infinity:null,net:equity,drawdown:round(maxDrawdown*65),pnl:round(equity*65),e08}
}
export function through(trades:RecordedTrade[],until?:string){
  return !until?trades:trades.filter(t=>instant(t.exitTime)<=instant(until))
}
