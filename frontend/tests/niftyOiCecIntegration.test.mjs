import {test} from 'node:test'
import assert from 'node:assert/strict'
import {readFileSync} from 'node:fs'
const path=new URL('../src/niftyOiCecIntegration.ts',import.meta.url)
let m
try{const ts=(await import('typescript')).default;const js=ts.transpileModule(readFileSync(path,'utf8'),{compilerOptions:{target:ts.ScriptTarget.ES2022,module:ts.ModuleKind.ES2022}}).outputText;m=await import('data:text/javascript;base64,'+Buffer.from(js).toString('base64'))}
catch(e){if(e.code!=='ERR_MODULE_NOT_FOUND')throw e;m=await import(path.href)}
const {cecStages,mergeCecMonitor,CEC_KEYS}=m
const day='2026-12-30',signal=day+'T10:15:00+05:30',entry=day+'T10:15:30+05:30',sample=day+'T10:15:35+05:30',now=Date.parse(day+'T10:15:40+05:30')
const p=v=>({variant:v,pattern:'OIP-002A',modeled:true,side:'CE',strike:25300,expiry:day,entry_time:entry,signal_time:signal,entry_observation_id:1,entry_spot:25340,entry_ltp:100,mfe:45,last_sample_at:sample,last_sample_spot:25385,last_sample_ltp:120})
const s=()=>({session:day,available:true,source:'FORWARD_WATCHER',variants:CEC_KEYS,observation_only:true,broker_execution_enabled:false,full_session_verified:false,updated_at:sample,stale:false,status:'OBSERVING',positions:Object.fromEntries(CEC_KEYS.map(v=>[v,p(v)])),trades:Object.fromEntries(CEC_KEYS.map(v=>[v,[]])),unresolved:Object.fromEntries(CEC_KEYS.map(v=>[v,[]])),decisions:{[signal]:{time:signal,observation_id:1,admission:Object.fromEntries(CEC_KEYS.map(v=>[v,'ENTRY_MODELED'])),setups:Object.fromEntries(CEC_KEYS.map(v=>[v,{reason:'eligible'}]))}}})
const base={session_date:day,market_status:'OPEN',observation_only:true,execution_enabled:false,sources:{row_e_f:'AVAILABLE'},active_trades:[{trade_id:'old',strategy_route:'Row E'}],completed_trades:[],daily_summary:{by_strategy:{'Row E':{active_count:1}}}}
test('two separately confirmed entries and exit policies',()=>{
 const x=s();assert.deepEqual(cecStages(x,day,now).map(r=>r.stage),[4,4]);const b=mergeCecMonitor(base,x,now)
 assert.equal(b.active_trades.length,3);assert.equal(b.active_trades[1].target_level,25400);assert.equal(b.active_trades[1].sl_or_trail_level,25310)
 assert.equal(b.active_trades[2].sl_or_trail_level,25365);assert.equal(b.active_trades[2].target_level,null)
 assert.notEqual(b.active_trades[1].trade_id,b.active_trades[2].trade_id);assert.equal(base.active_trades.length,1)
})
test('closed and unresolved are never confirmed as entries',()=>{
 const x=s();x.positions['CEC-T60']=null;x.trades['CEC-T60']=[{...p('CEC-T60'),exit_time:sample,exit_spot:25400,exit_ltp:null,option_points:null,spot_points:60,exit_reason:'TARGET'}]
 x.positions['CEC-TR40']=null;x.unresolved['CEC-TR40']=[{...p('CEC-TR40'),unresolved_reason:'GAP'}]
 assert.deepEqual(cecStages(x,day,now).map(r=>r.stage),[6,1])
 const b=mergeCecMonitor(base,x,now);assert.equal(b.completed_trades.length,1);assert.equal(b.completed_trades[0].points_earned,null)
 assert.equal(b.daily_summary.by_strategy['OIP-002A CEC-T60'].unpriced_count,1)
})
test('stale replay and unsafe data cannot confirm entry',()=>{
 const x=s();assert.deepEqual(cecStages(x,day,now+60000).map(r=>r.stage),[1,1]);assert.deepEqual(cecStages(x,day,now,true).map(r=>r.stage),[1,1]);x.broker_execution_enabled=true;assert.equal(mergeCecMonitor(base,x,now).active_trades.length,1)
})
test('both CEC variants mark fresh and stale independently without fabricating premium',()=>{
 const x={...s(),age_seconds:5,historical:false},b={...base,lot_size:65}
 let a=mergeCecMonitor(b,x,now-300000).active_trades.slice(1)
 assert.deepEqual(a.map(t=>t.unrealized_pnl_inr),[1300,1300])
 assert.deepEqual(a.map(t=>t.feed_age_seconds),[5,5])
 a=mergeCecMonitor(b,{...x,age_seconds:26},now).active_trades.slice(1)
 assert.ok(a.every(t=>t.feed_status==='STALE_SAMPLE'&&t.last_sample_ltp===120&&t.live_ltp===null&&t.unrealized_pnl_inr===null))
 x.positions['CEC-T60'].last_sample_ltp=null
 a=mergeCecMonitor(b,x,now).active_trades.slice(1)
 assert.equal(a[0].unrealized_pnl_inr,null);assert.equal(a[1].unrealized_pnl_inr,1300)
 assert.equal(mergeCecMonitor(b,{...x,historical:true},now).active_trades[2].live_ltp,null)
})
