import {test} from 'node:test'
import assert from 'node:assert/strict'
import {readFileSync} from 'node:fs'
const path=new URL('../src/niftyOiFecIntegration.ts',import.meta.url)
let m
try {
 const ts=(await import('typescript')).default
 const js=ts.transpileModule(readFileSync(path,'utf8'),{compilerOptions:{target:ts.ScriptTarget.ES2022,module:ts.ModuleKind.ES2022}}).outputText
 m=await import('data:text/javascript;base64,'+Buffer.from(js).toString('base64'))
} catch(e){if(e.code!=='ERR_MODULE_NOT_FOUND')throw e;m=await import(path.href)}
const {fecStage,mergeFecMonitor,FEC_ROUTE}=m
const day='2026-12-29',signal=day+'T10:15:00+05:30',entry=day+'T10:15:30+05:30',sample=day+'T10:15:35+05:30',now=Date.parse(day+'T10:15:40+05:30')
const p={model:'OIP-001',pattern:'OIP-001',modeled:true,side:'PE',strike:25350,expiry:day,contract_key:'key',entry_time:entry,signal_time:signal,observation_id:123,entry_spot:25326,entry_ltp:100,stop:25355,mfe:45,last_sample_at:sample,last_sample_spot:25290,last_sample_ltp:115}
const close={...p,exit_time:sample,exit_spot:25290,exit_ltp:115,option_points:15,spot_points:36,exit_reason:'TRAIL'}
const view=(pos=p,trades=[])=>({session:day,available:true,source:'FORWARD_WATCHER',variants:['OIP-001'],observation_only:true,broker_execution_enabled:false,full_session_verified:false,updated_at:sample,stale:false,status:'OBSERVING',positions:{'OIP-001':pos},trades:{'OIP-001':trades},decisions:{[signal]:{time:signal,observation_id:123,admission:{'OIP-001':'ENTRY_MODELED'},setups:{'OIP-001':{reason:'eligible'}}}}})
const base={session_date:day,market_status:'OPEN',observation_only:true,execution_enabled:false,status:'AVAILABLE',sources:{row_e_f:'AVAILABLE'},active_trades:[{trade_id:'old',strategy_route:'Row E'}],completed_trades:[],daily_summary:{by_strategy:{'Row E':{active_count:1}}}}
test('recorded open entry shown only for matching decision',()=>{
 const s=view();assert.equal(fecStage(s,day,now).stage,4)
 s.decisions[signal].observation_id=124
 assert.equal(fecStage(s,day,now).stage,5)
 assert.notEqual(fecStage(view(null),day,now).stage,4)
})
test('closed ledger never becomes confirmed open',()=>{
 const s=view(null,[close]);assert.equal(fecStage(s,day,now).stage,6)
 const r=mergeFecMonitor(base,s,now)
 assert.equal(r.active_trades.length,1);assert.equal(r.completed_trades.length,1)
 assert.equal(r.completed_trades[0].points_earned,15);assert.equal(r.completed_trades[0].spot_points,36)
 assert.equal(r.daily_summary.by_strategy[FEC_ROUTE].net_pnl_inr,null)
})
test('sampled points and trailing level, source and legacy data retained',()=>{
 const s=view(),before=JSON.stringify({base,s})
 const r=mergeFecMonitor(base,s,now),a=r.active_trades[1]
 assert.equal(a.unrealized_points,15);assert.equal(a.unrealized_spot_points,36)
 assert.equal(a.sl_or_trail_level,25301);assert.equal(a.trail_armed,true)
 assert.equal(r.active_trades[0],base.active_trades[0]);assert.equal(r.sources.row_e_f,'AVAILABLE')
 assert.equal(JSON.stringify({base,s}),before)
})
test('stale historical or replay do not display live quote or confirmed stage',()=>{
 const s=view()
 assert.equal(fecStage(s,day,now+60000).stage,1)
 assert.equal(fecStage(s,day,now,true).stage,1)
 assert.equal(mergeFecMonitor(base,s,now+60000).active_trades[1].live_ltp,null)
 assert.equal(mergeFecMonitor(base,s,now+86400000).active_trades[1].unrealized_spot_points,null)
 const late=mergeFecMonitor(base,s,now+26000)
 assert.equal(late.active_trades[1].live_ltp,null)
})
test('missing, malformed, wrong-session and unsafe FEC do not alter legacy trades',()=>{
 for(const s of [null,{...view(),session:'2026-12-28'},{...view(),broker_execution_enabled:true},view({...p,side:'CE'}),view(p,[close])]){
  const r=mergeFecMonitor(base,s,now);assert.equal(r.active_trades.length,1);assert.equal(r.sources.oip001_fec,'UNAVAILABLE')
  assert.equal(fecStage(s,day,now).stage,1)
 }
})
test('unpriced exits not assigned zero option P&L or win',()=>{
 const r=mergeFecMonitor(base,view(null,[{...close,option_points:null,exit_ltp:null}]),now)
 const a=r.daily_summary.by_strategy[FEC_ROUTE]
 assert.equal(a.total_points_earned,null);assert.equal(a.win_rate_pct,null);assert.equal(a.unpriced_count,1);assert.equal(a.spot_points,36)
})
test('pending and stale entry decision are not trade confirmations',()=>{
 const s=view(null);s.pending={time:signal,last_wait_reason:'WAIT_VERIFIED_BODY'}
 assert.equal(fecStage(s,day,now).stage,1)
 assert.equal(mergeFecMonitor(base,s,now).active_trades.length,1)
})
test('FEC uses server age, monitor lot, and separates stale marks from live data',()=>{
 const s={...view(),age_seconds:5,historical:false}
 const b={...base,lot_size:65}
 const a=mergeFecMonitor(b,s,now-300000).active_trades[1]
 assert.equal(a.live_ltp,115);assert.equal(a.unrealized_pnl_inr,975)
 assert.equal(a.feed_age_seconds,5);assert.equal(a.hold_duration_min,10/60)
 const stale=mergeFecMonitor(b,{...s,age_seconds:26},now).active_trades[1]
 assert.equal(stale.feed_status,'STALE_SAMPLE');assert.equal(stale.last_sample_ltp,115)
 assert.equal(stale.last_sample_pnl_inr,975);assert.equal(stale.live_ltp,null)
 assert.equal(stale.unrealized_pnl_inr,null);assert.equal(stale.distance_to_sl_pts,null)
 assert.equal(mergeFecMonitor(b,s,now).active_trades[1].live_ltp,115)
 assert.equal(mergeFecMonitor(base,s,now).active_trades[1].unrealized_pnl_inr,null)
 const historical=mergeFecMonitor({...b,market_status:'CLOSED'},{...s,historical:true},now).active_trades[1]
 assert.equal(historical.last_sample_ltp,null);assert.equal(historical.live_ltp,null)
 assert.equal(mergeFecMonitor(b,view({...p,last_sample_ltp:null}),now).active_trades[1].unrealized_pnl_inr,null)
})
