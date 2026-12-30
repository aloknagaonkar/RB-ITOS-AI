import {EntryAudit} from './niftyOiEntryAudit'
import {cecStages,type CecView} from './niftyOiCecIntegration'
import NiftyOiCecShadow from './niftyOiCecShadow'
import {fecStage,type FecStage,type FecView} from './niftyOiFecIntegration'
import NiftyOiFecShadow from './niftyOiFecShadow'
import NiftyOiContinuation from './niftyOiContinuation'
import UnifiedTradeMonitor,{type TradeMonitorView} from './UnifiedTradeMonitor'
import {shadowStages,cleanLegacyExitCopy,hasRecordedShadowPosition,snapshotConfidenceExplanation,type ShadowStage} from './niftyOiShadowStages'
import {startE08Polling} from './hilegaE08Polling'
import { useEffect, useRef, useState } from 'react'
import { fmt } from './hilegaPcrContext'
import './niftyThreeStrikeOi.css'

type Nullable = number | null
type Strike = { strike: number; call_chg: Nullable; put_chg: Nullable; verdict: string; net_chg?: Nullable; net_oi?: Nullable; call_volume?: Nullable; put_volume?: Nullable }
type Wall = { strike: number; oi: number; change: Nullable; distance: number; status: string; role?: string }
type Signal = { direction: string; score: number; label: string }
type Advice = { action: string; confidence: string | null; reason: string; strike?: number; side?: string; ltp?: number; stop?: number; target?: number }
type Gate = {status: string; label: string; detail: string}
type Bias = {label:string; tone:"BULLISH"|"BEARISH"|"CHOPPY"|"WARMUP"}
type Guidance = {tone:"INSIDE"|"KEEP"|"SHIFT"; distance:number; label:string; suggested_base:number|null; can_shift:boolean}
type Commentary = {market_bias?:Bias; outlook_ahead?:string; signal_hit: boolean; cricket_badge_type: string; cricket_badge: string; cricket_score: string; direction: string|null; gates_passed_count: number; gate_1_level: Gate; gate_2_signal: Gate; gate_3_oi_reaction: Gate; candle_execution_guide: {stage_badge:string; target_candle_window:string; chart_rule:string; execution_action:string; candle_close_verified:boolean}; market_range_details:string; bullish_next_step:string; bearish_next_step:string; why_trade_decision:string; table_note:string}
type QuadrantLeg={strike:number|null;side:string|null;quadrant:string;reason:string;price_before?:number;price_now?:number;price_change?:number;oi_before?:number;oi_now?:number;oi_change?:number;span_seconds?:number;price_pct?:number;oi_change_lakhs?:number;from_at?:string;to_at?:string}
type Quadrants={version:string;traded:QuadrantLeg;opposing_wall:QuadrantLeg}
type ShadowDecision={time:string;observation_id:number;statuses:Record<'E'|'F',string>;quadrants:Quadrants;body?:unknown}
type ShadowState={session:string;positions:Record<'E'|'F',unknown>;trades:unknown[];decisions:ShadowDecision[]}
type Snapshot = { quadrants?:Quadrants; time: string; observed_at: string; observation_id: number; expiry: string; spot: number; base: number; selected: Strike[]; ladder: Strike[]; support: Wall[]; resistance: Wall[]; call_change: Nullable; put_change: Nullable; difference: Nullable; change: Nullable; pcr: Nullable; signal: Signal | null; bases: number[]; recommendations: Record<'ITM' | 'ATM', Advice>; market_commentary?: Commentary; market_commentary_atm?: Commentary; table_note?: string; cricket_score?: string; candle_action?: string }
type Data = { row_f_shadow?:ShadowState; available_dates?:string[]; replay?:boolean; base_guidance?:Guidance|null; date: string; base: number | null; status: string; latest: Snapshot | null; rows: Snapshot[]; outside_range: boolean; source_observed_at?: string | null }
const api = '/api/nifty-three-strike-oi'
const lakhs = (v: Nullable | undefined) => v == null ? '—' : (v / 100000).toLocaleString('en-IN', {minimumFractionDigits:2, maximumFractionDigits:2}) + ' L'
const signed = (v: Nullable | undefined) => v == null ? '—' : (v > 0 ? '+' : '') + fmt(v)
const signClass = (v: Nullable | undefined) => v == null || v === 0 ? '' : v > 0 ? 'oi-positive' : 'oi-negative'
const ist = (v: string) => new Date(v).toLocaleTimeString('en-IN', {timeZone:'Asia/Kolkata',hour12:false,hour:'2-digit',minute:'2-digit',second:'2-digit'})
const verdictClass = (v: string) => v.includes('Support') ? 'oi-positive' : v.includes('Resistance') ? 'oi-negative' : ''
const money = (v?: number) => v == null ? '—' : v.toLocaleString('en-IN',{style:'currency',currency:'INR'})

function Walls({rows, support}: {rows: Wall[]; support: boolean}) {
  return <section className="panel oi-card">
    <h3>{support ? 'Current Support — Farsh' : 'Current Resistance — Chhat'}</h3>
    <small>Total OI ≥ 10 lakh · nearest within 150 pts, else strongest</small>
    {rows.length === 0 && <p className="oi-warning">Building (&lt;10L)</p>}
    {rows.map((w,i) => <div className="oi-wall" key={w.strike}>
      <div className="oi-between"><span>{i===0?(w.role==='FALLBACK'?'Primary (positional fallback)':'Primary tactical'):'Major positional'} {support?'support':'resistance'}</span><strong>{fmt(w.strike)}</strong></div>
      <div className="oi-wall-metrics"><span>Total OI <b>{lakhs(w.oi)}</b></span><span>OI change <b>{signed(w.change)}</b></span><span>Distance <b>{fmt(w.distance)} pts</b></span></div>
      <span className={'oi-pill '+(w.change==null?'':support?(w.change>=0?'oi-positive':'oi-warning'):(w.change>=0?'oi-negative':'oi-positive'))}>{w.status}</span>
    </div>)}
  </section>
}

const qName=(q?:QuadrantLeg)=>q?.quadrant.replaceAll('_',' ')??'UNAVAILABLE'
const qColor=(q?:QuadrantLeg)=>q?.quadrant==='SHORT_COVERING'||q?.quadrant==='LONG_UNWINDING'?'oi-positive':q?.quadrant==='LONG_BUILDUP'||q?.quadrant==='SHORT_BUILDUP'?'oi-warning':''
function QuadrantBadge({leg}:{leg?:QuadrantLeg}) {
  return <span className={'oi-pill '+qColor(leg)} title={leg?.reason}>{qName(leg)}</span>
}
function QuadrantPanel({value,decision,status,compact=false}:{value?:Quadrants;decision?:ShadowDecision;status:string;compact?:boolean}) {
  const historical=status!=='AVAILABLE'
  return <div className="oi-quadrants">
    <div className="oi-between"><b>Price + OI Confirmation</b><small>ITM · {historical?'Historical':'Shadow only'}</small></div>
    <div className={compact?'oi-q-grid':'oi-q-stack'}>{([['Traded ITM',value?.traded],['Opposing wall',value?.opposing_wall]] as const).map(([name,leg])=><div key={name} className="oi-q-leg">
      <div className="oi-between"><small>{name}{leg?.strike!=null?' · '+fmt(leg.strike)+' '+leg.side:''}</small><QuadrantBadge leg={leg}/></div>
      {leg?.price_pct!=null&&<small>Price {signed(leg.price_pct)}% · OI {signed(leg.oi_change_lakhs)} L</small>}
      {leg?.from_at&&leg.to_at&&<small>{ist(leg.from_at)}–{ist(leg.to_at)} IST</small>}
    </div>)}</div>
    <div className="oi-between"><small>Row E reference model</small><span className="oi-pill">{decision?.statuses.E?.replaceAll('_',' ')??(historical?'NOT EVALUATED':'WAIT')}</span></div>
    <div className="oi-between"><small>Row F shadow</small><span className={'oi-pill '+(decision?.statuses.F==='ENTRY_MODELED'&&!historical?'oi-positive':decision?.statuses.F==='BLOCKED'?'oi-negative':'oi-warning')}>{decision?.statuses.F?.replaceAll('_',' ')??(historical?'NOT EVALUATED':'WAIT')}</span></div>
    <small>{historical?'Historical only — no live entry.':'Verified candle and independent shadow eligibility required. No broker orders.'}</small>
  </div>
}

const qNumber=(v:unknown):v is number=>typeof v==='number'&&Number.isFinite(v)
const qDelta=(v:number|undefined,unit:string)=>qNumber(v)?(v>0?'+':'')+v.toLocaleString('en-IN',{minimumFractionDigits:2,maximumFractionDigits:2})+unit:'—'
const qExplanation:Record<string,string>={
  LONG_BUILDUP:'Premium rising + OI rising — consistent with long buildup.',
  SHORT_BUILDUP:'Premium falling + OI rising — consistent with short buildup.',
  SHORT_COVERING:'Premium rising + OI falling — consistent with short covering.',
  LONG_UNWINDING:'Premium falling + OI falling — consistent with long unwinding.',
  FLAT:'Premium or OI unchanged — no directional quadrant.'
}
function QuadrantDetail({label,leg}:{label:string;leg?:QuadrantLeg}) {
  const comparable=Boolean(leg&&leg.quadrant!=='UNAVAILABLE')
  const oiPct=comparable&&qNumber(leg?.oi_before)&&leg.oi_before>0&&qNumber(leg?.oi_change)?leg.oi_change/leg.oi_before*100:undefined
  const interval=comparable&&leg?.from_at&&leg.to_at?ist(leg.from_at)+'–'+ist(leg.to_at)+' IST':null
  return <div className="oi-q-overview-cell">
    <small>{label}</small>
    <div className="oi-q-overview-contract">{qNumber(leg?.strike)&&leg?.side?'NIFTY '+fmt(leg.strike)+' '+leg.side:'Contract unavailable'}</div>
    <div><QuadrantBadge leg={leg}/></div>
    <div className="oi-q-overview-metric"><small>Option premium</small><b>{comparable&&qNumber(leg?.price_before)&&qNumber(leg?.price_now)?money(leg.price_before)+' → '+money(leg.price_now):'—'}</b><small>{comparable?qDelta(leg?.price_change,' pts')+' · '+qDelta(leg?.price_pct,'%'):'—'}</small></div>
    <div className="oi-q-overview-metric"><small>Open interest</small><b>{comparable&&qNumber(leg?.oi_before)&&qNumber(leg?.oi_now)?lakhs(leg.oi_before)+' → '+lakhs(leg.oi_now):'—'}</b><small>{comparable?qDelta(qNumber(leg?.oi_change)?leg.oi_change/100000:leg?.oi_change_lakhs,' L')+' · '+qDelta(oiPct,'%'):'—'}</small></div>
    <small>{interval?'Comparison: '+interval+(qNumber(leg?.span_seconds)?' · '+Math.round(leg.span_seconds)+'s':''):'Comparison unavailable'}</small>
    <p>{comparable&&leg?qExplanation[leg.quadrant]??'No comparable classification.':leg?.reason?'Evidence unavailable: '+leg.reason.replaceAll('_',' '):'No comparable evidence recorded.'}</p>
  </div>
}
function QuadrantOverview({value,decision,status,stages}:{value?:Quadrants;decision?:ShadowDecision;status:string;stages:ShadowStage[]}) {
  const historical=status!=='AVAILABLE'
  return <section className="panel oi-card oi-quadrant-overview" aria-label="Price + OI Confirmation">
    <div className="oi-between oi-q-overview-header"><h3>Price + OI Confirmation</h3><span className="oi-pill">{historical?'ITM · '+status.replaceAll('_',' ')+' · Historical':'ITM · Shadow only'}</span></div>
    <div className="oi-q-overview-grid">
      <QuadrantDetail label="Traded ITM" leg={value?.traded}/>
      <QuadrantDetail label="Opposing tactical wall" leg={value?.opposing_wall}/>
      <div className="oi-q-overview-cell"><small>Row E · Reference model</small><div><span className={'oi-pill '+(!historical&&(stages[0]?.stage??0)>=4?'oi-positive':'')}>{historical?(decision?.statuses.E?.replaceAll('_',' ')??'NOT EVALUATED'):stages[0]?.label}</span></div><p>{historical?'Original Row E conditions.':stages[0]?.detail}</p></div>
      <div className="oi-q-overview-cell"><small>Row F · Shadow model</small><div><span className={'oi-pill '+(historical?'':(stages[1]?.stage??0)>=4?'oi-positive':stages[1]?.label==='ENTRY BLOCKED'?'oi-negative':'oi-warning')}>{historical?(decision?.statuses.F?.replaceAll('_',' ')??'NOT EVALUATED'):stages[1]?.label}</span></div><p>{historical?'Separate ITM quadrant eligibility.':stages[1]?.detail}</p></div>
    </div>
    <small className="oi-q-overview-footer">{historical?'Historical or unavailable feed — no live entry.':'Verified candle and independent shadow eligibility required. No broker orders.'}</small>
  </section>
}

function Advisory({value, alt, mode, status, snap, stages, fec, cec, monitor, expectedIds}: {value?: Advice; alt?: Advice; mode: 'ITM'|'ATM'; status: string; snap?: Snapshot | null; stages:ShadowStage[];fec:FecStage;cec:FecStage[];monitor:TradeMonitorView|null;expectedIds:Record<string,string|undefined>}) {
  const fb = (() => {
    if (!snap || value?.strike != null) return null
    const s0 = snap.support?.[0], r0 = snap.resistance?.[0]
    const bull = (s0 && r0) ? (s0.distance <= r0.distance) : Boolean(s0) || ((snap.difference ?? 0) >= 0)
    const atm = Math.floor(snap.spot / 50 + 0.5) * 50
    const itm = bull ? atm - 50 : atm + 50
    const ref = bull ? s0 : r0
    const opp = bull ? r0 : s0
    const stop = ref ? ref.strike + (bull ? -20 : 20) : undefined
    const target = opp ? opp.strike : snap.spot + (bull ? 80 : -80)
    return {
      primary: {strike: mode==='ITM'?itm:atm, side: bull?'CE':'PE', stop, target},
      secondary: {strike: mode==='ITM'?atm:itm, side: bull?'CE':'PE'},
    }
  })()
  const available = status==='AVAILABLE'
  const a = value ? (available ? value : {...value, action:'NO TRADE / WAIT', confidence:null, reason:(status==='MARKET_CLOSED'?'Market closed — last snapshot is historical':'Fresh PCR observation required') + (value.strike!=null?` · Proposed strike NIFTY ${fmt(value.strike)} ${value.side}`:'')}) : {action:'NO TRADE / WAIT',confidence:null,reason:'Fresh PCR observation required'} as Advice
  const isBuy = a.action.startsWith('BUY')
  const isNearing = a.action.includes('NEARING') || a.action==='WATCHLIST'
  const pTag = mode==='ITM' ? '1-Step ITM (Primary)' : 'ATM (Primary)'
  const aTag = mode==='ITM' ? 'ATM Alternative' : '1-Step ITM Alternative'
  const strikeHeading = isBuy ? `Stage 3 · ${pTag} (CONFIRM 3-MIN BODY CLOSE)` : isNearing ? `Stage 2 · Pre-stage ${pTag} (WAIT FOR SIGNAL PASS)` : `Stage 1 · Proposed ${pTag} (DO NOT BUY YET)`
  const hasOpenPosition=(available&&hasRecordedShadowPosition(stages))||fec.stage===4||fec.stage===5||cec.some(r=>r.stage===4||r.stage===5)
  const confidenceExplanation=snapshotConfidenceExplanation(a.action,a.confidence)
  const proposal=<>
    <small>OI snapshot proposal · not a confirmed entry{mode==='ATM'?' · shadow models use ITM only':''}</small>
    <div className="oi-pills"><span className={'oi-pill '+(a.action.includes('CALL')?'oi-positive':a.action.includes('PUT')?'oi-negative':isNearing?'oi-warning':'')}>{isBuy?'STAGE 3 · CONDITIONAL '+a.action+' · SNAPSHOT ONLY':isNearing?'STAGE 2 · '+a.action:'STAGE 1 · '+a.action}</span>{a.confidence && <span className="oi-pill">{a.confidence}</span>}</div>
    <p>{a.reason}</p>
    {confidenceExplanation&&<small>{confidenceExplanation}</small>}
    {(() => {
      const pStrike = a.strike ?? fb?.primary.strike
      const pSide = a.side ?? fb?.primary.side
      const pStop = a.stop ?? fb?.primary.stop
      const pTarget = a.target ?? fb?.primary.target
      if (pStrike == null) return null
      const isCe = pSide === 'CE'
      const s0 = snap?.support?.[0]?.strike, r0 = snap?.resistance?.[0]?.strike
      const buyZone = a.ltp != null ? `₹${a.ltp.toFixed(0)} – ₹${(a.ltp + Math.min(15, Math.max(5, a.ltp * 0.07))).toFixed(0)}` : (isCe ? (s0 ? `Spot ≥ ${fmt(s0)}` : 'On 3m Close') : (r0 ? `Spot ≤ ${fmt(r0)}` : 'On 3m Close'))
      const triggerRule = isCe
        ? `Buy CE trigger: Farsh Bounce ≥ ${fmt(s0)} or Chhat Tooti > ${fmt(r0)} (3m green close)`
        : `Buy PE trigger: Chhat Rejection ≤ ${fmt(r0)} or Farsh Toota < ${fmt(s0)} (3m red close)`
      return <div className="oi-contract">
        <small>{strikeHeading}</small>
        <strong>NIFTY {fmt(pStrike)} {pSide}</strong>
        <div className="oi-wall-metrics">
          <span>Live LTP <b>{money(a.ltp)}</b></span>
          <span>Buy Zone <b>{buyZone}</b></span>
          <span>Spot stop-loss <b>{fmt(pStop)}</b></span>
          <span>Spot target <b>{fmt(pTarget)}</b></span>
        </div>
        <small style={{marginTop:8,color:'#8cddd0'}}>{triggerRule}</small>
        {(alt?.strike ?? fb?.secondary.strike) != null && <div className="oi-between" style={{borderTop:'1px solid #53647755',marginTop:8,paddingTop:8}}><small>{aTag}: <b>NIFTY {fmt(alt?.strike ?? fb?.secondary.strike)} {alt?.side ?? fb?.secondary.side}</b></small><small>LTP <b>{money(alt?.ltp)}</b></small></div>}
      </div>
    })()}
  </>
  return <section className="panel oi-card oi-advisory">
    <h3>{hasOpenPosition?'Recorded Shadow Positions':'OI Strategy Buy Recommendation'}</h3>
    {<div className="oi-contract" aria-label="Recorded shadow entry status">
      <small>Recorded shadow lifecycle · independent ITM models</small>
      {[...(available?stages:[]),fec,...cec].map(r=><div key={r.name} style={{borderTop:'1px solid #53647755',paddingTop:8,marginTop:6}}>
        <div className="oi-between"><b>{r.name}</b><span className={'oi-pill '+((r.stage===4||r.stage===5)?'oi-positive':r.stage===1?'':'oi-warning')}>STAGE {r.stage} · {r.label}</span></div>
        {r.contract&&<b>{r.contract}</b>}<small>{r.detail}</small>
        {(r.stage===4||r.stage===5)&&<EntryAudit compact route={r.name} a={monitor?.session_date===new Date().toLocaleDateString('sv-SE',{timeZone:'Asia/Kolkata'})?monitor.active_trades.find(t=>t.strategy_route===r.name&&t.trade_id===expectedIds[r.name])?.entry_attribution:null}/>}
      </div>)}
    </div>}
    {hasOpenPosition?<details key="open-shadow-snapshot" style={{borderTop:'1px solid #53647755',paddingTop:10,marginTop:6}}>
      <summary style={{cursor:'pointer',color:'#8cddd0'}}>OI snapshot proposal · {isBuy?'Stage 3':isNearing?'Stage 2':'Stage 1'}{a.confidence?' · '+a.confidence:''} · not a new entry</summary>
      <div style={{display:'grid',gap:8,marginTop:10}}>{proposal}</div>
    </details>:proposal}
    <small>Row E/F: ≤20p wall + PCR (≥0.90 CE / ≤1.15 PE) + 09:30–14:00 IST inclusive + verified 3m body. Row F adds traded ITM Short Covering / Long Unwinding; opposing wall quadrant is display-only. Baseline exits: spot target / SL / 15:15. Independent BE30: arms at +30 favorable spot points; breakeven on return to entry spot. No scale-out or daily SL cap for these shadow variants. FEC: independent pre-Farsh Toota, 40/20 trailing exit. CEC: independent pre-Chhat Toota, SL30/T60 and SL30/40–20 trail. No broker execution.</small>
  </section>
}

const cricketColor = (c?: Commentary) => !c ? '' : c.cricket_badge_type==='HIT' ? (c.direction==='BULLISH'?'oi-positive':'oi-negative') : c.cricket_badge_type==='BUILDING'?'oi-warning':''
const gateColor = (status: string) => status==='PASS'?'oi-positive':status==='FAIL'?'oi-negative':'oi-warning'
function CommentaryPanel({value,status}:{value?:Commentary;status:string}) {
  if(!value) return <section className="panel oi-card"><h3>Live 3-Minute Market Commentary</h3><p>Awaiting a comparable PCR snapshot.</p></section>
  const guide=value.candle_execution_guide, available=status==='AVAILABLE'
  const stageClass=!available?'oi-warning':guide.stage_badge==='ENTRY WINDOW OPEN'?(value.direction==='BULLISH'?'oi-positive':'oi-negative'):guide.stage_badge.includes('LATE')?'oi-late':guide.stage_badge.includes('SIDEWAYS')?'':'oi-warning'
  return <section className="panel oi-card oi-commentary">
    <div className="oi-commentary-header"><div className="oi-bias-heading">{value.market_bias&&<span className={"oi-pill oi-bias oi-bias-"+value.market_bias.tone.toLowerCase()}>{value.market_bias.label}</span>}<h3>{status==="REPLAY"?"Replay · 3-Minute Market Commentary":"Live 3-Minute Market Commentary"}</h3></div><div className="oi-pills">
      <span className={'oi-pill '+(available&&value.gates_passed_count===3?'oi-positive':'oi-warning')}>{value.gates_passed_count}/3 GATES PASSED{!available?' · HISTORICAL':''}</span>
      <span className={'oi-pill '+stageClass}>{available?guide.stage_badge:'NO LIVE ENTRY · '+status.replaceAll('_',' ')}</span>
      <span className={'oi-pill '+cricketColor(value)}>{value.cricket_score}</span>
    </div></div>
    <div className="oi-gates">{[value.gate_1_level,value.gate_2_signal,value.gate_3_oi_reaction].map((g,i)=><div className="oi-gate" key={g.label}><div className="oi-between"><b>Gate {i+1}: {g.label}</b><span className={'oi-pill '+gateColor(g.status)}>{g.status}</span></div><p>{g.detail}</p></div>)}</div>
    {value.outlook_ahead&&<div className="oi-outlook"><h4>Outlook Ahead{!available?" · historical":""}</h4><p>{value.outlook_ahead}</p></div>}
    <div className="oi-entry-guide"><h3>3-Min Chart &amp; Entry Execution</h3><div className="oi-entry-window">{available?guide.target_candle_window:'Historical snapshot: '+guide.target_candle_window}</div><p>{guide.chart_rule}</p><strong>{available?cleanLegacyExitCopy(guide.execution_action):'Do not act on stale or historical OI. Wait for a fresh observation.'}</strong><small>OI snapshots do not verify candle OHLC. Confirm the completed candle body on the chart; no automatic order execution.</small></div>
    <div className="oi-commentary-row"><h4>1. Current Market Range &amp; Details</h4><p>{value.market_range_details}</p></div>
    <div className="oi-commentary-row"><h4>2. What Next to Take a Trade</h4><div className="oi-next-grid"><div className="oi-next oi-positive"><b>BUY CE — Bullish</b><p>{value.bullish_next_step}</p></div><div className="oi-next oi-negative"><b>BUY PE — Bearish</b><p>{value.bearish_next_step}</p></div></div></div>
    <div className="oi-commentary-row"><h4>3. Why Trade Is / Is Not Taken Right Now</h4><p>{available?value.why_trade_decision:'Feed unavailable or market closed. Historic gates are not an active entry.'}</p></div>
  </section>
}


type VariantSummary = {id:string;label:string;takeaway:string;total_trades:number;wins:number;losses:number;win_rate_pct:number;profit_factor:number;net_spot_pts:number;avg_mfe_spot_pts:number;avg_mins_to_peak_mfe:number;net_itm_pnl:number;net_atm_pnl:number}
type BacktestTrade = {trade_id:string;signal_id:string;session_date:string;expiry:string;signal_candle_window:string;entry_time:string;exit_time:string;duration_mins:number;side:string;setup:string;signal_label:string;entry_spot:number;exit_spot:number;stop_loss_spot:number;target_spot:number;spot_pts:number;mfe_spot_pts:number;mfe_spot_time:string;minutes_to_peak_mfe:number;first_25pt_hit_time:string|null;mae_spot_pts:number;itm_strike:number;itm_entry_ltp:number;itm_exit_ltp:number;mfe_itm_ltp:number;itm_pnl:number;mfe_itm_pnl:number;exit_reason:string;trigger_evidence?:any}
type BacktestSignal = {signal_id:string;session_date:string;signal_time:string;signal_candle_window:string;direction:string;signal_label:string;cricket_score:string;signal_spot:number;trade_invoked:boolean;trade_id:string|null;blocked_reason:string|null;post_signal_mfe_pts:number;post_signal_mfe_time:string;mins_to_signal_mfe:number}
type BacktestLedger = {generated_at:string;sessions_count:number;variant_summaries:VariantSummary[];trades_by_variant:Record<string,BacktestTrade[]>;signals:BacktestSignal[]}

function BacktestAuditView() {
  const [ledger,setLedger]=useState<BacktestLedger|null>(null)
  const [err,setErr]=useState('')
  const [variant,setVariant]=useState('breakouts_4_6')
  const [subView,setSubView]=useState<'trades'|'signals'>('trades')
  const [dateFilter,setDateFilter]=useState('')
  const [inspected,setInspected]=useState<BacktestTrade|null>(null)

  useEffect(()=>{
    fetch(api+'/backtest-ledger').then(async r=>{if(!r.ok)throw Error('Backtest ledger unavailable');return r.json()}).then(setLedger).catch(e=>setErr(e.message))
  },[])

  if(err) return <section className="panel oi-card"><p className="oi-warning">{err}</p></section>
  if(!ledger) return <section className="panel oi-card"><p>Loading 64-session backtest &amp; MFE ledger…</p></section>

  const trades=(ledger.trades_by_variant[variant]??[]).filter(t=>!dateFilter||t.session_date===dateFilter)
  const sigs=(ledger.signals??[]).filter(s=>!dateFilter||s.session_date===dateFilter)
  const dates=[...new Set((ledger.trades_by_variant['baseline']??[]).map(t=>t.session_date))].sort().reverse()

  return <>
    <section className="panel oi-card">
      <div className="oi-between"><h3>Rule Variant Comparison ({ledger.sessions_count} Historical Sessions · 15s Tick Exits)</h3><small>Updated: {new Date(ledger.generated_at).toLocaleString('en-IN',{timeZone:'Asia/Kolkata'})} IST</small></div>
      <div className="oi-scroll"><table><thead><tr><th>Rule Variant (Click to Select)</th><th>Total Trades</th><th>Win Rate %</th><th>Profit Factor</th><th>Net Spot Pts</th><th>Avg Peak MFE (Timing)</th><th>Net ITM P&amp;L (1 Lot=65)</th><th>Key Takeaway</th></tr></thead><tbody>
        {ledger.variant_summaries.map(v=><tr key={v.id} onClick={()=>setVariant(v.id)} style={{cursor:'pointer',background:variant===v.id?'#64cbbb22':undefined}}>
          <td><strong>{v.label}</strong></td><td>{v.total_trades}</td><td>{v.win_rate_pct.toFixed(1)}% ({v.wins}W/{v.losses}L)</td><td><b>{v.profit_factor.toFixed(2)}</b></td>
          <td className={signClass(v.net_spot_pts)}>{signed(v.net_spot_pts)}</td><td>+{v.avg_mfe_spot_pts.toFixed(1)} pts ({v.avg_mins_to_peak_mfe.toFixed(0)}m)</td>
          <td className={signClass(v.net_itm_pnl)}><b>{money(v.net_itm_pnl)}</b></td><td>{v.takeaway}</td>
        </tr>)}
      </tbody></table></div>
    </section>

    <section className="panel oi-card">
      <div className="oi-controls-row" style={{marginBottom:12}}>
        <button type="button" onClick={()=>setSubView('trades')} style={{fontWeight:subView==='trades'?700:400}}>Invoked Trades ({trades.length})</button>
        <button type="button" onClick={()=>setSubView('signals')} style={{fontWeight:subView==='signals'?700:400}}>Baseline Signals &amp; Blocked ({sigs.length})</button>
        <label>Filter Date<select value={dateFilter} onChange={e=>setDateFilter(e.target.value)}><option value="">All {dates.length} Dates</option>{dates.map(d=><option key={d} value={d}>{d}</option>)}</select></label>
      </div>

      {inspected && <div className="oi-contract" style={{marginBottom:14}}>
        <div className="oi-between"><b>Trigger Data Audit · {inspected.trade_id} ({inspected.session_date} · {inspected.signal_candle_window})</b><button type="button" onClick={()=>setInspected(null)}>Close</button></div>
        <div className="oi-wall-metrics">
          <span>Spot Entry → Exit <b>{fmt(inspected.entry_spot)} → {fmt(inspected.exit_spot)}</b></span>
          <span>Peak Favorable (MFE) <b>+{inspected.mfe_spot_pts} pts @ {inspected.mfe_spot_time} ({inspected.minutes_to_peak_mfe}m)</b></span>
          <span>First +25pt Hit <b>{inspected.first_25pt_hit_time ?? 'Not reached'}</b></span>
          <span>PCR <b>{inspected.trigger_evidence?.pcr ?? '—'}</b></span>
          <span>3-Strike Diff <b>{lakhs(inspected.trigger_evidence?.net_3strike_diff)}</b></span>
          <span>3-Min Chg <b>{lakhs(inspected.trigger_evidence?.change_in_diff)}</b></span>
        </div>
        <>{inspected.trigger_evidence?.quadrants&&<QuadrantPanel value={inspected.trigger_evidence.quadrants} status="REPLAY" compact/>}</><p><small>Gate 1: {inspected.trigger_evidence?.gate_1_level?.detail} | Gate 3: {inspected.trigger_evidence?.gate_3_oi_reaction?.detail}</small></p>
      </div>}

      {subView==='trades' ? <div className="oi-scroll oi-history"><table><thead><tr><th>Date &amp; Candle</th><th>Entry → Exit</th><th>Contract</th><th>Setup &amp; Signal</th><th>Spot Net</th><th>Peak Favorable (MFE &amp; Time)</th><th>ITM LTP (Entry→Exit)</th><th>Net P&amp;L</th><th>Exit Reason</th><th>Data</th></tr></thead><tbody>
        {[...trades].reverse().map(t=><tr key={t.trade_id}>
          <td>{t.session_date}<small>{t.signal_candle_window}</small></td>
          <td>{t.entry_time.slice(0,5)} → {t.exit_time.slice(0,5)}<small>{t.duration_mins}m</small></td>
          <td><b>{fmt(t.itm_strike)} {t.side}</b></td>
          <td>{t.setup}<small>{t.signal_label}</small></td>
          <td className={signClass(t.spot_pts)}>{signed(t.spot_pts)} pts</td>
          <td className="oi-positive">+{t.mfe_spot_pts} pts<small>@ {t.mfe_spot_time.slice(0,5)} ({t.minutes_to_peak_mfe}m)</small></td>
          <td>₹{t.itm_entry_ltp} → ₹{t.itm_exit_ltp}<small>Peak ₹{t.mfe_itm_ltp}</small></td>
          <td className={signClass(t.itm_pnl)}><b>{money(t.itm_pnl)}</b></td>
          <td><span className={'oi-pill '+(t.exit_reason==='TARGET'?'oi-positive':t.exit_reason==='STOP_LOSS'?'oi-negative':'oi-warning')}>{t.exit_reason}</span></td>
          <td><button type="button" onClick={()=>setInspected(t)}>Inspect</button></td>
        </tr>)}
      </tbody></table></div>
      : <div className="oi-scroll oi-history"><table><thead><tr><th>Date &amp; Candle</th><th>Signal</th><th>Spot</th><th>Trade Invoked?</th><th>Blocked Reason / Trade ID</th><th>Post-Signal Peak MFE</th><th>Peak Time (Delay)</th></tr></thead><tbody>
        {[...sigs].reverse().slice(0,300).map(sg=><tr key={sg.signal_id}>
          <td>{sg.session_date}<small>{sg.signal_candle_window}</small></td>
          <td><span className={'oi-pill '+(sg.direction==='BULLISH'?'oi-positive':'oi-negative')}>{sg.signal_label}</span></td>
          <td>{fmt(sg.signal_spot)}</td>
          <td><span className={'oi-pill '+(sg.trade_invoked?'oi-positive':'oi-warning')}>{sg.trade_invoked?'YES · INVOKED':'BLOCKED'}</span></td>
          <td className="oi-history-note">{sg.trade_id ?? sg.blocked_reason ?? '—'}</td>
          <td className="oi-positive">+{sg.post_signal_mfe_pts} pts</td>
          <td>{sg.post_signal_mfe_time} ({sg.mins_to_signal_mfe}m)</td>
        </tr>)}
      </tbody></table></div>}
    </section>
  </>
}

export default function NiftyThreeStrikeOi() {
  const [data,setData] = useState<Data|null>(null)
  const [tab,setTab] = useState<'live'|'backtest'>('live')
  const [mode,setMode] = useState<'ITM'|'ATM'>('ITM')
  const selectedMode=useRef<'ITM'|'ATM'>('ITM')
  const [error,setError] = useState('')
  const [busy,setBusy] = useState(false)
  const [replayDate,setReplayDate] = useState('')
  const [monitorView,setMonitorView]=useState<TradeMonitorView|null>(null)
  const [fecView,setFecView]=useState<FecView|null>(null)
  const [cecView,setCecView]=useState<CecView|null>(null)
  const selectedDate=useRef('')
  const [sound,setSound]=useState(false)
  const audio=useRef<AudioContext|null>(null)
  const lastSignal=useRef<{date:string;action:string}|null>(null)
  const soundEnabled=useRef(false)
  const toggleSound=async ()=>{
    if(soundEnabled.current){soundEnabled.current=false;setSound(false);return}
    try {
      audio.current??=new AudioContext()
      await audio.current.resume()
      soundEnabled.current=true;setSound(true)
    } catch {soundEnabled.current=false;setSound(false)}
  }
  const chime=()=>{
    const ctx=audio.current
    if(!soundEnabled.current||!ctx||ctx.state!=="running")return
    for(const [i,hz] of [660,880].entries()){
      const t=ctx.currentTime+i*.13
      const osc=ctx.createOscillator(), gain=ctx.createGain()
      osc.type="sine";osc.frequency.value=hz
      gain.gain.setValueAtTime(.001,t)
      gain.gain.exponentialRampToValueAtTime(.06,t+.025)
      gain.gain.exponentialRampToValueAtTime(.001,t+.22)
      osc.connect(gain);gain.connect(ctx.destination)
      osc.start(t);osc.stop(t+.23)
      osc.onended=()=>{osc.disconnect();gain.disconnect()}
    }
  }
  const sequence = useRef(0)
  const active = useRef(true)
  const pending = useRef<AbortController|null>(null)
  const mutating = useRef(false)
  const load = async (path=selectedDate.current?'/data?session_date='+encodeURIComponent(selectedDate.current):'/data', body?: object, signal?:AbortSignal) => {
    if(selectedDate.current&&body!==undefined)return
    if (mutating.current || (pending.current && body===undefined)) return
    pending.current?.abort()
    const id = ++sequence.current
    const controller = new AbortController()
    const cancel=()=>controller.abort()
    signal?.addEventListener('abort',cancel,{once:true})
    if(signal?.aborted)cancel()
    pending.current=controller
    if (body!==undefined) {mutating.current=true;setBusy(true)}
    const timeout = window.setTimeout(()=>controller.abort(), 12000)
    try {
      const r = await fetch(api+path,{signal:controller.signal,...(body===undefined?{}:{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)})})
      if (!r.ok) throw Error((await r.json().catch(()=>null))?.detail || 'Three-strike data unavailable')
      const result: Data = await r.json()
      if (active.current && !signal?.aborted && id===sequence.current) {
        if(!selectedDate.current&&result.status==='AVAILABLE'&&result.latest){
          const action=result.latest.recommendations[selectedMode.current].action
          const previous=lastSignal.current
          const gates=result.latest.market_commentary?.gates_passed_count
          if(previous?.date===result.date&&previous.action==='NO TRADE / WAIT'&&gates===3&&['BUY CALL (CE)','BUY PUT (PE)'].includes(action))chime()
          lastSignal.current={date:result.date,action}
        } else {lastSignal.current=null}
        setData(result);setError('')
      }
      return result
    } catch (e) { if (active.current && !signal?.aborted && id===sequence.current) setError(e instanceof Error?e.message:'Request failed') }
    finally {signal?.removeEventListener('abort',cancel);window.clearTimeout(timeout);if(id===sequence.current){pending.current=null;mutating.current=false;if(active.current)setBusy(false)}}
  }
  const chooseDate=(day:string)=>{
    if(mutating.current)return
    selectedDate.current=day;setReplayDate(day);lastSignal.current=null
    sequence.current++;pending.current?.abort();pending.current=null
    setData(null);setError('');void load()
  }
  useEffect(()=>{
    active.current=true
    const stop=startE08Polling(async signal=>{if(!selectedDate.current)return load(undefined,undefined,signal)},15000)
    return ()=>{active.current=false;sequence.current++;pending.current?.abort();pending.current=null;mutating.current=false;stop();soundEnabled.current=false;void audio.current?.close().catch(()=>{});audio.current=null}
  },[])
  const s = data?.latest
  const status = error ? 'UNAVAILABLE' : data?.status ?? 'LOADING'
  const expectedIds:Record<string,string|undefined>={}
  const legacyPositions=data?.row_f_shadow?.positions as Record<string,any>|undefined
  expectedIds['Row E']=legacyPositions?.E?.trade_id
  expectedIds['Row F']=legacyPositions?.F?.trade_id
  expectedIds['Row F BE30']=monitorView?.active_trades.find(t=>t.strategy_route==='Row F BE30')?.trade_id
  const fecPos=fecView?.positions?.['OIP-001']
  if(fecPos)expectedIds['OIP-001 FEC']=fecView?.session+'-OIP001-'+fecPos.observation_id
  for(const v of ['CEC-T60','CEC-TR40']){const p=cecView?.positions?.[v];if(p)expectedIds['OIP-002A '+v]=cecView?.session+'-'+v+'-'+p.entry_observation_id}
  const stages=shadowStages({day:data?.date,status,mode,snap:s,state:data?.row_f_shadow,monitor:monitorView,today:new Date().toLocaleDateString('sv-SE',{timeZone:'Asia/Kolkata'})})
  const bases = [...new Set([...(s?.bases??[]),...(data?.base!=null?[data.base]:[])])].sort((a,b)=>a-b)
  const guidance=data?.base_guidance
  const dates=(data?.available_dates??[]).filter(day=>day!==new Date().toLocaleDateString('sv-SE',{timeZone:'Asia/Kolkata'}))
  const atm = s ? Math.floor(s.spot/50+.5)*50 : null
  return <div className="nifty-three-oi">
    <section className="panel oi-controls">
      <h2>NIFTY Three-Strike OI Analysis</h2>
      <div className="oi-pills" style={{marginBottom:10}}><button type="button" onClick={()=>setTab('live')} style={{fontWeight:tab==='live'?700:400}}>Live &amp; Session Replay</button><button type="button" onClick={()=>setTab('backtest')} style={{fontWeight:tab==='backtest'?700:400}}>Backtest &amp; Trade Audit (64 Days)</button></div>
      <div className="oi-controls-row">
        <label>Session<select value={replayDate} disabled={busy} onChange={e=>chooseDate(e.target.value)}><option value="">Today · Live</option>{[...new Set([...dates,...(replayDate?[replayDate]:[])])].map(day=><option value={day} key={day}>{day} · Replay</option>)}</select></label>
        <label>Base strike (locked)<select disabled={busy||!bases.length||status!=='AVAILABLE'} value={data?.base??''} onChange={e=>void load('/base-strike',{base:Number(e.target.value)})}>{!bases.length&&<option value="">Awaiting observation</option>}{bases.map(b=><option key={b} value={b}>{fmt(b)} – {fmt(b+100)}</option>)}</select></label>
        <label>Recommended contract<select value={mode} onChange={e=>{const m=e.target.value as 'ATM'|'ITM';selectedMode.current=m;lastSignal.current=null;setMode(m)}}><option value="ITM">1-Step ITM</option><option value="ATM">ATM</option></select></label>
        <button disabled={busy||!!replayDate} onClick={()=>void load('/refresh',{})}>{busy?'Refreshing…':'Refresh Now'}</button>
        <button type="button" aria-pressed={sound} disabled={!!replayDate} onClick={()=>void toggleSound()}>{sound?"Sound On":"Muted"}</button>
        <div><small>Snapshot observation (IST)</small><b>{s?ist(s.observed_at):'—'}</b><small>{s?'Expiry '+s.expiry:''}</small>{data?.source_observed_at&&<small>PCR source {ist(data.source_observed_at)}</small>}</div>
        <span className={'oi-pill '+(status==='AVAILABLE'?'oi-positive':'oi-warning')}>{status.replaceAll('_',' ')}</span>
        {guidance&&<span className={'oi-pill '+(guidance.tone==='INSIDE'?'oi-positive':guidance.tone==='SHIFT'?'oi-late':'oi-warning')}>{guidance.label}</span>}
        {guidance?.tone==='SHIFT'&&guidance.can_shift&&guidance.suggested_base!=null&&status==='AVAILABLE'&&!replayDate&&<button disabled={busy} onClick={()=>void load('/base-strike',{base:guidance.suggested_base})}>Shift to {fmt(guidance.suggested_base)}</button>}
        {replayDate&&<span className="oi-pill">Read-only replay · {replayDate}</span>}
      </div>
      {error && <p role="alert" className="oi-warning">{error}</p>}
      <small>Read-only PCR observations · three-minute snapshots · exchange OI publication time unknown · no order execution</small>
    </section>
    {tab==='backtest' ? <BacktestAuditView/> : <>
    <div className="oi-strategy-grid"><Walls rows={s?.support??[]} support/><Advisory value={s?.recommendations[mode]} alt={s?.recommendations[mode==='ITM'?'ATM':'ITM']} mode={mode} status={status} snap={s} stages={stages} monitor={monitorView} expectedIds={expectedIds} fec={fecStage(fecView,new Date().toLocaleDateString('sv-SE',{timeZone:'Asia/Kolkata'}),Date.now(),!!replayDate)} cec={cecStages(cecView,new Date().toLocaleDateString('sv-SE',{timeZone:'Asia/Kolkata'}),Date.now(),!!replayDate)}/><Walls rows={s?.resistance??[]} support={false}/></div>
    <QuadrantOverview value={s?.quadrants} decision={data?.row_f_shadow?.decisions.find(d=>d.observation_id===s?.observation_id && d.time===s?.time)} status={status} stages={stages}/>
    <CommentaryPanel value={mode==='ATM'?s?.market_commentary_atm:s?.market_commentary} status={status}/>
    <UnifiedTradeMonitor endpoint="/api/nifty-three-strike-oi/trades" onView={setMonitorView} includeFec/>
    <NiftyOiFecShadow sessionDate={replayDate} onView={setFecView}/>
    <NiftyOiCecShadow sessionDate={replayDate} onView={setCecView}/>
    <NiftyOiContinuation sessionDate={replayDate}/>
    <div className="oi-analysis-grid">
      <section className="panel oi-card">
        <div className="oi-kpis"><div><small>NIFTY 50 Spot</small><strong>{fmt(s?.spot)}</strong></div><div><small>PCR (±500)</small><strong>{fmt(s?.pcr)}</strong></div><div><small>Net 3-Strike Diff</small><strong className={signClass(s?.difference)}>{lakhs(s?.difference)}</strong></div></div>
        <h3>Three-Strike Range</h3><div className="oi-scroll"><table><thead><tr><th>Strike</th><th>Call OI Chg</th><th>Put OI Chg</th><th>Verdict</th></tr></thead><tbody>
          {s?.selected.map(x=><tr key={x.strike}><td>{fmt(x.strike)}</td><td>{signed(x.call_chg)}</td><td>{signed(x.put_chg)}</td><td><span className={'oi-pill '+verdictClass(x.verdict)}>{x.verdict}</span></td></tr>)}
          <tr className="oi-total"><td>Total</td><td>{signed(s?.call_change)}</td><td>{signed(s?.put_change)}</td><td>{lakhs(s?.difference)}</td></tr>
        </tbody></table></div>
      </section>
      <section className="panel oi-card"><h3>Strike Ladder Heatmap <small>±500 pts</small></h3><div className="oi-scroll oi-ladder"><table><thead><tr><th>Strike</th><th>Net OI Chg</th><th>Net OI</th><th>Call Vol</th><th>Put Vol</th></tr></thead><tbody>
        {s?.ladder.map(x=><tr key={x.strike} className={x.strike===atm?'oi-atm':''}><td>{fmt(x.strike)} {x.strike===atm?'ATM':''}</td><td className={signClass(x.net_chg)}>{signed(x.net_chg)}</td><td className={signClass(x.net_oi)}>{signed(x.net_oi)}</td><td>{fmt(x.call_volume)}</td><td>{fmt(x.put_volume)}</td></tr>)}
      </tbody></table></div></section>
    </div>
    <section className="panel oi-card"><h3>Intraday 3-Minute OI History</h3><small>Newest first · OI change against previous-day close · signal uses Change in Difference · comparisons reset on range/expiry change or missing interval</small>
      <div className="oi-scroll oi-history"><table><thead><tr><th rowSpan={2}>Time IST / range</th>{[1,2,3].map(i=><th key={i} colSpan={2}>Strike {i}</th>)}<th rowSpan={2}>Call OI Change</th><th rowSpan={2}>Put OI Change</th><th rowSpan={2}>Difference</th><th rowSpan={2}>Change in Difference</th><th rowSpan={2}>Rev. Signal</th><th rowSpan={2}>Cricket Score</th><th rowSpan={2}>ITM Quadrant</th><th rowSpan={2}>Wall Quadrant / Row F</th><th rowSpan={2}>Candle Action &amp; Commentary</th></tr><tr>{[1,2,3].flatMap(i=>[<th key={i+'c'}>Call</th>,<th key={i+'p'}>Put</th>])}</tr></thead><tbody>
        {data?.rows.map(r=><tr key={r.time}><td>{ist(r.time)}<small>{fmt(r.base)}–{fmt(r.base+100)}</small></td>{r.selected.flatMap(x=>[<td key={x.strike+'c'} title={String(x.strike)}>{signed(x.call_chg)}</td>,<td key={x.strike+'p'} title={String(x.strike)}>{signed(x.put_chg)}</td>])}<td>{signed(r.call_change)}</td><td>{signed(r.put_change)}</td><td className={signClass(r.difference)}>{signed(r.difference)}</td><td className={signClass(r.change)}>{signed(r.change)}</td><td>{r.signal&&<span className={'oi-pill '+(r.signal.direction==='BULLISH'?'oi-positive':'oi-negative')}>{r.signal.label}</span>}</td><td><span className={'oi-pill '+cricketColor(r.market_commentary)} title={r.cricket_score}>{r.market_commentary?.cricket_badge??'—'}</span></td><td><QuadrantBadge leg={r.quadrants?.traded}/></td><td><QuadrantBadge leg={r.quadrants?.opposing_wall}/><small>Row F: {data?.row_f_shadow?.decisions.find(d=>d.observation_id===r.observation_id && d.time===r.time)?.statuses.F?.replaceAll('_',' ')??'—'}</small></td><td className="oi-history-note" title={r.candle_action}>{r.table_note??'—'}</td></tr>)}
        {!data?.rows.length&&<tr><td colSpan={14}>{replayDate?"No snapshots available for this session.":"No current-session snapshots yet. Start the independent scheduler or refresh during market hours."}</td></tr>}
      </tbody></table></div>
    </section>
    </>}
  </div>
}
