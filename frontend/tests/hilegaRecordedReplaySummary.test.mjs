import test from 'node:test'
import assert from 'node:assert/strict'
import {readFileSync} from 'node:fs'
import {createRequire} from 'node:module'
const require=createRequire(import.meta.url)
let M
try {
  const ts=require('typescript')
  const text=readFileSync(new URL('../src/hilegaRecordedReplaySummary.ts',import.meta.url),'utf8')
  const js=ts.transpileModule(text,{compilerOptions:{module:ts.ModuleKind.ESNext,target:ts.ScriptTarget.ES2022}}).outputText
  M=await import('data:text/javascript;base64,'+Buffer.from(js).toString('base64'))
} catch(e) {
  if(e.code!=='MODULE_NOT_FOUND')throw e
  M=await import('../src/hilegaRecordedReplaySummary.ts')
}
const day='2026-12-23'
const at=t=>day+'T'+t+':00+05:30'
const ver='rsi-two-route-1.4.0-3m-body60-zone-followup-old-directional'
const t=(id,side,a,b,entry,exit,why='E08_SPOT_TRAILING')=>({trade_id:day+'-E08C-'+id,side,route_name:'Normal Route',entry_time:at(entry),exit_time:at(exit),entry_price:a,exit_price:b,points:(b-a)*(side==='CE'?1:-1),peak_positive_points:30,exit_reasons:[why]})
const trades=[t('001','PE',25000,24980,'09:30','09:39'),t('002','CE',24980,24970,'10:00','10:03','SIGNAL_MIDPOINT_AND_RSI5_RSI9')]
const body=()=>({model:'HILEGA_E08_COMBINED_LIVE_VIEW_V1',session:day,source:'RECORDED_PRIMARY_E08',recorded_primary:true,historical_replay:true,chain_verified:true,decision_parity:true,observation_only:true,execution_enabled:false,broker_orders_sent:false,active_profile:'20/20',status:'SESSION_REVIEW_COMPLETE',strategy_version:ver,full_session_verified:false,selected:{session_date:day,trades,unpriced_exits:[],closed_trades:2,net_modeled_nifty_points:10,e08_exits:1,decision_candle_audits:[{decision_time:at('09:36')},{decision_time:at('09:39')}]}})
test('verified recorded E08 preserves version and exact exits',()=>{
  const v=M.recordedE08(body(),day)
  assert.equal(v.error,null);assert.equal(v.version,ver);assert.equal(v.verified,false)
  assert.equal(v.trades[0].exitTime,at('09:39'));assert.equal(v.trades[0].mfe,30)
  assert.deepEqual(M.recordedMetrics(v.trades),{count:2,wins:1,losses:1,breakeven:0,winRate:50,profitFactor:2,net:10,drawdown:650,pnl:650,e08:1})
})
test('step mode hides future exits',()=>{
  const v=M.recordedE08(body(),day)
  assert.equal(M.through(v.trades,at('09:36')).length,0)
  assert.equal(M.through(v.trades,at('09:39')).length,1)
})
test('simulations, wrong date, tampered summary and unsafe flags rejected',()=>{
  for(const overrides of [{source:'OHLC'},{session:'2026-12-22'},{decision_parity:false},{execution_enabled:true}]){
    assert.ok(M.recordedE08({...body(),...overrides},day).error)
  }
  const b=body();b.selected.net_modeled_nifty_points=99;assert.ok(M.recordedE08(b,day).error)
})
test('unpriced reset retained as count not invented zero fill',()=>{
  const b=body();b.selected.unpriced_exits=[{trade_id:day+'-E08C-003',at:at('12:00'),exit_price:null}]
  const v=M.recordedE08(b,day);assert.equal(v.unpriced,1);assert.equal(v.trades.length,2)
})
const native=(e,opts={})=>({bar_timestamp:at('10:03'),audit_status:'PROCESSED',reconstructed:false,strategy_id:'HILEGA_RSI_TWO_ROUTE_CONFIRMED_MIDPOINT',strategy_version:ver,accepted_events:e.event_type,event_details:[e],...opts})
const exit={event_type:'STRUCTURAL_EXIT_BEARISH_RSI_CROSS_ABOVE_WMA21',entry_time:at('10:00'),event_time:at('10:03'),entry_price:25000,price:24990,points:10,route_name:'Old Hilega in-zone',native_trade_id:day+'-001',strategy_version:ver,exit_reason:'SIGNAL_MIDPOINT_AND_RSI5_RSI9'}
test('native exact original event only, no made-up MFE',()=>{
  const v=M.recordedNative([native(exit),native(exit)],day,ver)
  assert.equal(v.error,null);assert.equal(v.trades.length,1);assert.equal(v.trades[0].mfe,null);assert.equal(v.trades[0].side,'PE');assert.equal(v.trades[0].route,'Old Hilega in-zone');assert.equal(M.recordedMetrics(v.trades).pnl,650)
})
test('native recovered or foreign session never used',()=>{
  for(const row of [native(exit,{reconstructed:true}),native(exit,{audit_status:'RECOVERED'}),native(exit,{bar_timestamp:'2026-12-22T10:03:00+05:30'})])assert.ok(M.recordedNative([row],day,ver).error)
})
test('native missing or inconsistent prices remain unresolved',()=>{
  for(const e of [{...exit,price:null},{...exit,points:99},{...exit,event_time:at('10:04')}]){
    const v=M.recordedNative([native(e)],day,ver);assert.equal(v.unpriced,1);assert.equal(v.trades.length,0)
  }
})
test('native conflict not silently deduplicated',()=>{
  assert.ok(M.recordedNative([native(exit),native({...exit,price:24980,points:20})],day,ver).error)
})
test('native mandated cutoff recognized',()=>{
  const e={...exit,event_type:'BEARISH_SESSION_CUTOFF_EXIT_1530_CLOSE',event_time:at('15:30')}
  const v=M.recordedNative([native(e,{bar_timestamp:at('15:30')})],day,ver)
  assert.equal(v.trades.length,1)
})
