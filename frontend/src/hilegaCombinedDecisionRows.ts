/** Pure read-only projection. The combined validator is the sole trade owner.
 * Native candle OHLC is context only, never a source of combined decisions.
 */
import type {HilegaAudit} from './hilegaDecisionTable'

export type Json=Record<string,any>
export type CombinedKind='ENTRY'|'EXIT'|'ACTIVE'|'FLAT'|'UNPRICED_EXIT'
export type CombinedRow={
  key:string;at:string;kind:CombinedKind;side:'CE'|'PE'|null;tradeId:string|null;
  route:string|null;reason:string;points:number|null;entryPrice:number|null;exitPrice:number|null;
  candle:{open:number|null;close:number}|null;fillBasis:string|null
}
export type Projection={rows:CombinedRow[];error:string|null;contextWarning:string|null}
const fail=(error:string):Projection=>({rows:[],error,contextWarning:null})
const record=(x:unknown):x is Json=>!!x&&typeof x==='object'&&!Array.isArray(x)
const number=(x:unknown):number|null=>typeof x==='number'&&Number.isFinite(x)?x:
  typeof x==='string'&&x.trim()!==''&&Number.isFinite(Number(x))?Number(x):null
const instant=(x:unknown)=>typeof x==='string'&&/(?:Z|[+-]\d{2}:\d{2})$/i.test(x)?Date.parse(x):NaN
const dayAt=(ms:number)=>new Date(ms+330*60_000).toISOString().slice(0,10)
const round=(x:number)=>Math.round((x+Number.EPSILON)*100)/100
const idValid=(v:unknown,day:string):v is string=>typeof v==='string'&&v.startsWith(day+'-E08C-')&&/^\d{4}-\d{2}-\d{2}-E08C-\d{3,6}$/.test(v)
const safePrice=(x:unknown)=>{const n=number(x);return n!==null&&n>0?n:null}
const route=(t:Json)=>typeof t.route_name==='string'?t.route_name:null
const kindForSide=(s:unknown)=>s==='CE'?'BULLISH':s==='PE'?'BEARISH':null
export const pointsFrom=(side:'CE'|'PE',entry:number,spot:number)=>round((spot-entry)*(side==='CE'?1:-1))

export const PRIMARY_MODE="HILEGA_LIVE_SHADOW_ROUTE_EXITS_PLUS_E08_20_20"
export function combinedDecisionRows(data:unknown,reports:HilegaAudit[],primaryOnly=false):Projection{
  if(!record(data)||data.model!=='HILEGA_E08_COMBINED_LIVE_VIEW_V1'||
     data.observation_only!==true||data.execution_enabled!==false||data.shared_native_owner_mutation!==false||
     data.active_profile!=='20/20'||!['WAITING_FOR_SESSION','VALIDATING_ACTIVE_MODEL_EXITS','SESSION_REVIEW_COMPLETE'].includes(data.status))
    return fail('Combined 20/20 evidence unavailable. Native decisions are not substituted.')
  const primary=data.strategy_mode===PRIMARY_MODE
  if(primaryOnly&&!primary)return fail('Integrated Hilega shadow strategy is not active. Historical comparison results are not substituted.')
  if(primary&&(data.strategy_id!=='RSI_TWO_ROUTE_CONFIRMED_MIDPOINT'||data.entry_policy_unchanged!==true||data.legacy_exits_retained!==true||!record(data.comparators)||Object.keys(data.comparators).length!==0))
    return fail('Primary Hilega strategy contract is invalid.')
  const d=data.session,m=data.selected
  if(typeof d!=='string'||!/^\d{4}-\d{2}-\d{2}$/.test(d)||!record(m)||
     m.model!=='HILEGA_E08_INDEPENDENT_COMBINED_REVIEW_V1'||m.session_date!==d||
     m.observation_only!==true||m.review_only!==true||m.execution_enabled!==false||
     m.broker_orders_sent!==false||m.independent_entry_recomputation!==true||
     m.trailing_enabled!==true||m.e08_configuration?.profile!=='20/20'||
     m.e08_configuration?.activation_points!==20||m.e08_configuration?.trailing_distance_points!==20||
     !Array.isArray(m.trades)||!Array.isArray(m.unpriced_exits)||m.closed_trades!==m.trades.length||
     !Number.isInteger(m.ledger_sequence)||m.ledger_sequence<0)
    return fail('Combined 20/20 model evidence is incomplete or inconsistent.')
  const sessionTime=(v:unknown)=>{const t=instant(v);return Number.isFinite(t)&&dayAt(t)===d?t:NaN}
  const last= sessionTime(m.last_boundary)
  const lastEvent=sessionTime(m.last_event_at)
  const rows:CombinedRow[]=[]
  type Interval={id:string;side:'CE'|'PE';start:number;end:number;price:number;route:string|null}
  const intervals:Interval[]=[]
  const identities=new Set<string>()
  let total=0,e08Count=0
  const base=(t:Json,kind:CombinedKind,at:string,side:'CE'|'PE',entry:number|null,exit:number|null,points:number|null,reason:string,fillBasis:string|null):CombinedRow=>
    ({key:kind+':'+t.trade_id,at,kind,side,tradeId:t.trade_id,route:route(t),reason,points,entryPrice:entry,exitPrice:exit,candle:null,fillBasis})
  for(const t of m.trades){
    if(!record(t)||!idValid(t.trade_id,d)||identities.has(t.trade_id)||(t.side!=='CE'&&t.side!=='PE'))return fail('Invalid or duplicate closed trade identity.')
    const start=sessionTime(t.entry_time),end=sessionTime(t.exit_time),entry=safePrice(t.entry_price),exit=safePrice(t.exit_price),p=number(t.points)
    if(!Number.isFinite(start)||!Number.isFinite(end)||!Number.isFinite(lastEvent)||end<start||end>lastEvent||entry===null||exit===null||p===null||
       Math.abs(pointsFrom(t.side,entry,exit)-p)>0.011||!Array.isArray(t.exit_reasons)||!t.exit_reasons.length||t.exit_reasons.some((v:unknown)=>typeof v!=='string'||!v))
      return fail('Closed trade prices, modeled points or chronology are inconsistent.')
    const hasE08=t.exit_reasons.includes('E08_SPOT_TRAILING')
    if(hasE08){
      if(t.exit_fill_basis!=='FRESH_SPOT_TRIGGER_MODELED'||!record(t.e08)||t.e08.trade_id!==t.trade_id||
         t.e08.side!==t.side||t.e08.reason!=='E08_SPOT_TRAILING'||sessionTime(t.e08.trigger_at)!==end||
         safePrice(t.e08.spot)!==exit)
        return fail('E08 exit has no matching confirmed intrabar trigger.')
      e08Count++
    }
    identities.add(t.trade_id);total+=p
    intervals.push({id:t.trade_id,side:t.side,start,end,price:entry,route:route(t)})
    rows.push(base(t,'ENTRY',t.entry_time,t.side,entry,null,0,'RECORDED_COMBINED_ENTRY',typeof t.entry_fill_basis==='string'?t.entry_fill_basis:null))
    rows.push(base(t,'EXIT',t.exit_time,t.side,entry,exit,round(p),t.exit_reasons.join(' · '),typeof t.exit_fill_basis==='string'?t.exit_fill_basis:null))
  }
  const reportedTotal=number(m.net_modeled_nifty_points)
  if(m.e08_exits!==e08Count||reportedTotal===null||Math.abs(round(total)-reportedTotal)>0.011)return fail('Combined trade totals do not reconcile.')
  let contextWarning:string|null=null
  for(const t of m.unpriced_exits){
    if(!record(t)||!idValid(t.trade_id,d)||identities.has(t.trade_id)||(t.side!=='PE'&&t.side!=='CE')||
       !Number.isFinite(sessionTime(t.at))||!Number.isFinite(lastEvent)||sessionTime(t.at)>lastEvent||typeof t.reason!=='string'||t.exit_price!==null)
      return fail('Unpriced exit evidence is inconsistent.')
    identities.add(t.trade_id)
    rows.push(base(t,'UNPRICED_EXIT',t.at,t.side,null,null,null,t.reason,null))
    // The status does not provide the entry for manual/unpriced exits.
    contextWarning='Unpriced exit exists: candle ownership context is withheld; recorded trade events remain visible.'
  }
  if(m.active_trade!=null){
    const t=m.active_trade
    if(!record(t)||!idValid(t.trade_id,d)||identities.has(t.trade_id)||(t.side!=='CE'&&t.side!=='PE')||kindForSide(t.side)!==m.owner||
       !Number.isFinite(sessionTime(t.entry_time))||!Number.isFinite(lastEvent)||sessionTime(t.entry_time)>lastEvent||
       t.exit_time!=null||t.exit_price!=null)
      return fail('Active combined owner identity or chronology is inconsistent.')
    const entry=safePrice(t.entry_price)
    if(entry===null)return fail('Active combined entry price unavailable.')
    intervals.push({id:t.trade_id,side:t.side,start:sessionTime(t.entry_time),end:Infinity,price:entry,route:route(t)})
    rows.push(base(t,'ENTRY',t.entry_time,t.side,entry,null,0,'RECORDED_COMBINED_ENTRY',typeof t.entry_fill_basis==='string'?t.entry_fill_basis:null))
  }else if(m.owner!=='NONE')return fail('Combined owner exists without an active trade.')
  intervals.sort((a,b)=>a.start-b.start)
  for(let i=1;i<intervals.length;i++)if(intervals[i].start<intervals[i-1].end||intervals[i].start===intervals[i-1].start)return fail('Overlapping combined owners.')
  if(rows.length&&(!Number.isFinite(last)||!Number.isFinite(lastEvent)||last>lastEvent))return fail('Combined checkpoint coverage unavailable.')
  // Include only actual, processed, same-session native candle OHLC as context.
  // Never use native events, owner, route, reconstructed rows or option prices.
  if(!contextWarning&&Number.isFinite(last)){
    const context=new Map<number,{at:string;open:number|null;close:number}>()
    const ambiguous=new Set<number>()
    if(primary){
      if(m.boundary_policy!=='DEFER_AND_RECHECK_FRESH_SPOT_V2'||!Array.isArray(m.decision_candles)||m.decision_candles.length>125)
        return fail('Primary decision candle evidence unavailable.')
      const openTime=Date.parse(d+'T09:15:00+05:30')
      for(const [i,r] of m.decision_candles.entries()){
        if(!record(r))return fail('Invalid primary decision candle.')
        const t=sessionTime(r.checkpoint),open=safePrice(r.open),close=safePrice(r.close)
        if(t!==openTime+(i+1)*180000||t>last||open===null||close===null||![null,'CE','PE'].includes(r.owner_after))
          return fail('Primary decision candle clocks or prices are invalid.')
        const owner=intervals.find(j=>j.start<=t&&t<j.end)
        if((owner?.side??null)!==r.owner_after)return fail('Primary candle owner and trade history disagree.')
        context.set(t,{at:r.checkpoint,open,close})
      }
      if(!context.size||!context.has(last))return fail('Primary candle evidence does not reach the latest completed boundary.')
    }else for(const r of reports){
      const t=sessionTime(r.checkpoint),close=safePrice(r.bar?.close),open=safePrice(r.bar?.open)
      if(!Number.isFinite(t)||t>last||close===null||r.strategy?.strategy_id!=='HILEGA_RSI_TWO_ROUTE_CONFIRMED_MIDPOINT'||
        r.strategy?.audit_status!=='PROCESSED'||r.strategy?.reconstructed===true)continue
      const prev=context.get(t)
      if(prev&&(prev.close!==close||prev.open!==open))ambiguous.add(t)
      else context.set(t,{at:r.checkpoint,open,close})
    }
    for(const [t,c] of context){
      if(ambiguous.has(t))continue
      // Recorded transitions already have their own exact timestamp rows.
      if(rows.some(r=>instant(r.at)===t))continue
      const owner=intervals.find(i=>i.start<=t&&t<i.end)
      rows.push({key:'CANDLE:'+t,at:c.at,kind:owner?'ACTIVE':'FLAT',side:owner?.side??null,tradeId:owner?.id??null,
        route:owner?.route??null,reason:owner?'COMBINED_OWNER_AT_BOUNDARY':'NO_COMBINED_OWNER_AT_BOUNDARY',
        points:owner?pointsFrom(owner.side,owner.price,c.close):null,entryPrice:owner?.price??null,exitPrice:null,
        candle:{open:c.open,close:c.close},fillBasis:null})
    }
    if(ambiguous.size)contextWarning='Conflicting candle context was withheld; exact trade events are preserved.'
  }
  // Descending chronological order; a same-boundary reversal shows the entry
  // first in newest-first presentation. No rounding to the next candle.
  rows.sort((a,b)=>instant(b.at)-instant(a.at)||(a.kind==='ENTRY'?-1:b.kind==='ENTRY'?1:0)||a.key.localeCompare(b.key))
  return {rows,error:null,contextWarning}
}
