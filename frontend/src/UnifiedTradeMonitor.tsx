import {fetchAttribution,attachAttribution,type EntryAttribution} from './niftyOiTradeAttribution'
import {EntryAudit} from './niftyOiEntryAudit'
import {CEC_KEYS,cecRoute,isCecRoute,fetchCec,mergeCecMonitor} from './niftyOiCecIntegration'
import {useEffect,useState} from 'react'
import {FEC_ROUTE,fetchFec,mergeFecMonitor} from './niftyOiFecIntegration'
import {startE08Polling} from './hilegaE08Polling'
import './unifiedTradeMonitor.css'

type Trade = {
  entry_attribution?:EntryAttribution|null;
  trade_id:string;strategy_route:string;strategy_version:string;pricing_basis:string;side:string;contract:string;quadrant_badge?:string|null;
  entry_time:string|null;entry_price:number|null;entry_spot:number|null;exit_time?:string|null;exit_price?:number|null;exit_reason?:string|null;
  points_earned?:number|null;realized_pnl_inr?:number|null;live_ltp?:number|null;live_spot?:number|null;feed_updated_at?:string|null;
  feed_age_seconds?:number|null;feed_status?:string;hold_duration_min?:number|null;sl_or_trail_level?:number|null;trail_armed?:boolean|null;
  target_level?:number|null;distance_to_sl_pts?:number|null;distance_to_target_pts?:number|null;peak_mfe_pts?:number|null;mfe_complete?:boolean;
  signal_time?:string;spot_points?:number|null;exit_spot?:number|null;unrealized_spot_points?:number|null;
  last_sample_ltp?:number|null;last_sample_spot?:number|null;last_sample_option_points?:number|null;last_sample_spot_points?:number|null;last_sample_pnl_inr?:number|null;
  unrealized_points?:number|null;unrealized_pnl_inr?:number|null;be_armed?:boolean;be_armed_at?:string|null;be_observed_at?:string|null;be_activation_points?:number;
}
type Totals={spot_points?:number;total_trades:number;active_count:number;wins:number;losses:number;unpriced_count:number;win_rate_pct:number|null;total_points_earned:number|null;net_pnl_inr:number|null}
export type TradeMonitorView={observation_only?:boolean;execution_enabled?:boolean;session_date:string;status:string;market_status:string;lot_size?:number;sources:Record<string,string>;be30_status?:{last_decision?:string;last_decision_at?:string;eligibility_reason?:string};active_trades:Trade[];completed_trades:Trade[];daily_summary:{by_strategy:Record<string,Totals>}}
const today=()=>new Date().toLocaleDateString('sv-SE',{timeZone:'Asia/Kolkata'})
const n=(x?:number|null)=>x==null?'—':x.toLocaleString('en-IN',{minimumFractionDigits:2,maximumFractionDigits:2})
const signed=(x?:number|null)=>x==null?'—':(x>0?'+':'')+n(x)
const money=(x?:number|null)=>x==null?'—':(x<0?'−':x>0?'+':'')+'₹'+n(Math.abs(x))
const tm=(x?:string|null)=>x?new Date(x).toLocaleTimeString('en-IN',{timeZone:'Asia/Kolkata',hour12:false,hour:'2-digit',minute:'2-digit',second:'2-digit'}):'—'
const tone=(x?:number|null)=>x==null||x===0?'':x>0?'utm-positive':'utm-negative'
const human=(x?:string|null)=>x?({TARGET:'Target',STOP_LOSS:'Spot SL',EOD_1515:'15:15 Close',SESSION_END_1530:'15:30 Close',E08_SPOT_TRAILING:'E08 20/20 Trail',BREAKEVEN_30PT:'BE30 spot breakeven'} as Record<string,string>)[x]??x.replaceAll('_',' '):'—'

export default function UnifiedTradeMonitor({endpoint,onView,includeFec=false}:{endpoint:string;onView?:(v:TradeMonitorView|null)=>void;includeFec?:boolean}){
  const [date,setDate]=useState('')
  const [data,setData]=useState<TradeMonitorView|null>(null)
  const [error,setError]=useState('')
  const [filter,setFilter]=useState('ALL')
  useEffect(()=>{
    setData(null);setError('');onView?.(null)
    const stop=startE08Polling(async(signal,canPublish)=>{
      try{
        const r=await fetch(endpoint+(date?'?session_date='+encodeURIComponent(date):''),{cache:'no-store',signal})
        if(!r.ok)throw Error('Trade monitor HTTP '+r.status)
        let result:TradeMonitorView=await r.json()
        if(includeFec){const [fec,cec,a]=await Promise.all([fetchFec(result.session_date,signal).catch(()=>null),fetchCec(result.session_date,signal).catch(()=>null),fetchAttribution(result.session_date,signal).catch(()=>null)]);result=attachAttribution(mergeCecMonitor(mergeFecMonitor(result,fec),cec),a)}
        if(canPublish()&&!signal.aborted){setData(result);setError('');onView?.(result)}
        return result
      }catch(e){if(canPublish()&&!signal.aborted){setData(null);setError(String(e));onView?.(null)}}
    },date&&date!==today()?30000:5000)
    return()=>{stop();onView?.(null)}
  },[endpoint,date,onView,includeFec])
  const visible=(t:Trade)=>filter==='ALL'||t.strategy_route===filter
  const active=data?.active_trades.filter(visible)??[]
  const completed=data?.completed_trades.filter(visible)??[]
  const routes=Object.entries(data?.daily_summary.by_strategy??{}).filter(([r,v])=>r!=='HILEGA Route Unavailable'||v.total_trades||v.active_count).filter(([r])=>filter==='ALL'||r===filter)
  const be30=data?.active_trades.find(t=>t.strategy_route==='Row F BE30')
  const beSource=data?.sources.row_f_be30
  const beRecorded=beSource==='AVAILABLE'
  const beStatus=!beRecorded?human(beSource??'NOT_RECORDED'):be30?(be30.be_armed?'BREAKEVEN ARMED':'OPEN · NOT ARMED'):'NO OPEN POSITION'
  const beTone=beRecorded&&be30?.be_armed?'utm-positive':beRecorded&&be30?'utm-be-wait':''
  const historical=!!data&&data.session_date!==today()
  return <section className="panel unified-trade-monitor">
    <div className="utm-header"><div><h3>Unified Date-Wise Trade Monitor</h3><small>Forward shadow records · IST · 65 quantity · no broker execution</small></div><div className="utm-controls">
      <label>Session date <input type="date" value={date||today()} max={today()} onChange={e=>setDate(e.target.value)}/></label>
      <button type="button" onClick={()=>setDate('')}>Today</button>
      <label>Strategy <select value={filter} onChange={e=>setFilter(e.target.value)}><option value="ALL">All strategies</option>{['Row E','Row F','Row F BE30','HILEGA Normal','HILEGA Old In-Zone','HILEGA Route Unavailable',...(includeFec?[FEC_ROUTE,...CEC_KEYS.map(cecRoute)]:[])].map(r=><option key={r}>{r}</option>)}</select></label>
    </div></div>
    {error&&<p role="alert">{error}</p>}
    {!data&&!error&&<p>Loading date-wise records…</p>}
    {data&&<>
      <div className="utm-source"><small>Session {data.session_date} · {historical?'Historical records':human(data.market_status)} · Row E/F: {human(data.sources.row_e_f)} · Row F BE30: {human(beSource)} · HILEGA v1.5: {human(data.sources.hilega)}{includeFec?' · FEC: '+human(data.sources.oip001_fec)+' · CEC: '+human(data.sources.oip002a_cec):''}</small></div>
      <div className="utm-summary">{routes.map(([r,v])=><article className={"utm-kpi"+(r==="Row F BE30"?" utm-be-card":"")} key={r}><b>{r}</b>{r==='Row F BE30'&&<div className="utm-be-details">
          <strong className={beTone}>{beStatus}</strong><small>Independent shadow · arms at +30 spot pts</small>
          {be30&&<><small>{be30.contract} · Entry spot {n(be30.entry_spot)}</small><small>Active stop {n(be30.sl_or_trail_level)} · {be30.be_armed?'Stop at entry spot':'Original spot SL'}</small><small>Armed at {tm(be30.be_armed_at)} · Last processed spot {tm(be30.be_observed_at)}</small></>}
          {beRecorded&&!be30&&data.be30_status?.last_decision&&<small>Last decision: {human(data.be30_status.last_decision)} · {tm(data.be30_status.last_decision_at)}{data.be30_status.eligibility_reason?' · '+human(data.be30_status.eligibility_reason):''}</small>}
          <button type="button" onClick={()=>setFilter(filter==='Row F BE30'?'ALL':'Row F BE30')}>{filter==='Row F BE30'?'Show all strategies':'View BE30 trades'}</button>
        </div>}<small>{(r===FEC_ROUTE||isCecRoute(r))?'Option premium · modeled · wins based on priced option exits':r.startsWith('Row')?'Option premium · modeled':'NIFTY spot · modeled'}</small><div className="utm-metrics"><span>Trades<b>{v.total_trades}</b></span><span>Win %<b>{v.win_rate_pct==null?'—':n(v.win_rate_pct)+'%'}</b></span><span>Points<b className={tone(v.total_points_earned)}>{signed(v.total_points_earned)}</b></span><span>Net P&amp;L<b className={tone(v.net_pnl_inr)}>{money(v.net_pnl_inr)}</b></span></div>{(r===FEC_ROUTE||isCecRoute(r))&&<small>NIFTY spot points: {signed(v.spot_points)} · {r.endsWith('T60')?'SL30/T60':'40/20 trail'}</small>}<small>{v.active_count} open · {v.wins} wins / {v.losses} losses{v.unpriced_count?' · '+v.unpriced_count+' unpriced':''}</small></article>)}</div>
      <small>Row E, Row F and Row F BE30 are parallel models, not a portfolio. HILEGA P&amp;L is spot points × 65, not option P&amp;L. Unpriced exits are excluded from priced results; no fees or slippage included.{includeFec&&" FEC and CEC live INR is modeled option premium × monitor lot size; stale marks are last sampled values only. Closed INR remains unavailable."}</small>
      <h3>Active Trades {historical?'(Recorded open positions)':'(Live Telemetry)'} · {active.length}</h3>
      <div className="utm-scroll"><table><thead><tr>{['Strategy / Contract',...(includeFec?['Market Pattern / Entry Wall']:[]),'Quadrant','Entry IST / Price','Live LTP / Spot','Peak MFE (spot)',includeFec?'SL / BE30 / E08 / OI Trail':'SL / BE30 / E08 Trail','Target','Live Points','Unrealized P&L','Duration','Feed Age'].map(h=><th key={h}>{h}</th>)}</tr></thead><tbody>
      {active.map(t=><tr key={t.trade_id}><td><b>{t.strategy_route}</b><small>{t.contract} · {t.side}</small></td>{includeFec&&<td><EntryAudit a={t.entry_attribution} route={t.strategy_route}/></td>}<td>{human(t.quadrant_badge)}</td><td>{tm(t.entry_time)}{t.signal_time&&<small>Signal {tm(t.signal_time)}</small>}<small>{n(t.entry_price)} · Spot {n(t.entry_spot)}</small></td><td>{t.feed_status==='STALE_SAMPLE'?<><small>STALE · last sample</small>{n(t.last_sample_ltp)}<small>Spot {n(t.last_sample_spot)}</small></>:<>{n(t.live_ltp)}<small>Spot {n(t.live_spot)}</small></>}</td><td>{signed(t.peak_mfe_pts)}<small>{t.mfe_complete?'Observed':'Partial / unavailable'}</small></td><td>{n(t.sl_or_trail_level)}<small>{t.trail_armed==null?'':t.trail_armed?'ARMED · ':'NOT ARMED · '}{signed(t.distance_to_sl_pts)} pts away</small></td><td>{n(t.target_level)}<small>{signed(t.distance_to_target_pts)} pts away</small></td><td className={tone(t.unrealized_points)}>{t.feed_status==='STALE_SAMPLE'?<><small>Last sampled</small>{signed(t.last_sample_option_points)}<small>Spot {signed(t.last_sample_spot_points)}</small></>:<>{signed(t.unrealized_points)}{(t.strategy_route===FEC_ROUTE||isCecRoute(t.strategy_route))&&<small>Spot {signed(t.unrealized_spot_points)}</small>}</>}</td><td className={tone(t.unrealized_pnl_inr)}>{t.feed_status==='STALE_SAMPLE'?<><small>Last sampled · modeled</small>{money(t.last_sample_pnl_inr)}</>:<>{money(t.unrealized_pnl_inr)}{(t.strategy_route===FEC_ROUTE||isCecRoute(t.strategy_route))&&t.unrealized_pnl_inr!=null&&<small>Modeled · {data.lot_size} units</small>}</>}</td><td>{t.hold_duration_min==null?'—':n(t.hold_duration_min)+'m'}</td><td>{t.feed_age_seconds==null?'—':n(t.feed_age_seconds)+'s'}<small>{tm(t.feed_updated_at)} · {human(t.feed_status)}</small></td></tr>)}
      {!active.length&&<tr><td colSpan={includeFec?12:11}>No recorded open trades for the selected date/filter.</td></tr>}</tbody></table></div>
      <h3>Completed Trades (Date-Wise History) · {completed.length}</h3>
      <div className="utm-scroll"><table><thead><tr>{['Strategy / Contract',...(includeFec?['Market Pattern / Entry Wall']:[]),'Quadrant','Entry IST','Entry price','Exit IST','Exit price','Points earned','P&L (₹)','Exit reason'].map(h=><th key={h}>{h}</th>)}</tr></thead><tbody>
      {[...completed].reverse().map(t=><tr key={t.trade_id}><td><b>{t.strategy_route}</b><small>{t.contract} · {t.side}</small></td>{includeFec&&<td><EntryAudit a={t.entry_attribution} route={t.strategy_route}/></td>}<td>{human(t.quadrant_badge)}</td><td>{tm(t.entry_time)}{t.signal_time&&<small>Signal {tm(t.signal_time)}</small>}</td><td>{n(t.entry_price)}{(t.strategy_route===FEC_ROUTE||isCecRoute(t.strategy_route))&&<small>Spot {n(t.entry_spot)}</small>}</td><td>{tm(t.exit_time)}</td><td>{n(t.exit_price)}{(t.strategy_route===FEC_ROUTE||isCecRoute(t.strategy_route))&&<small>Spot {n(t.exit_spot)}</small>}</td><td className={tone(t.points_earned)}>{signed(t.points_earned)}{(t.strategy_route===FEC_ROUTE||isCecRoute(t.strategy_route))&&<small>Spot {signed(t.spot_points)}</small>}</td><td className={tone(t.realized_pnl_inr)}>{money(t.realized_pnl_inr)}</td><td>{human(t.exit_reason)}</td></tr>)}
      {!completed.length&&<tr><td colSpan={includeFec?10:9}>No recorded completed trades for the selected date/filter.</td></tr>}</tbody></table></div>
    </>}
  </section>
}
