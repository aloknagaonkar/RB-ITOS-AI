import {test} from 'node:test'
import assert from 'node:assert/strict'
import {readFileSync} from 'node:fs'
const path=new URL('../src/niftyOiD15Integration.ts',import.meta.url)
let m
try{const ts=(await import('typescript')).default;const js=ts.transpileModule(readFileSync(path,'utf8'),{compilerOptions:{target:ts.ScriptTarget.ES2022,module:ts.ModuleKind.ES2022}}).outputText;m=await import('data:text/javascript;base64,'+Buffer.from(js).toString('base64'))}
catch(e){if(e.code!=='ERR_MODULE_NOT_FOUND')throw e;m=await import(path.href)}
const {mergeD15Monitor,d15Route,fetchD15}=m
const day='2027-01-01',stamp=t=>day+'T'+t+'+05:30',now=Date.parse(stamp('10:15:45'))
const model='NIFTY_OI_D15_FORWARD_V1'
const p=(k,side='CE')=>{const v=k==='BE30'?'row_f_be30_shadow':k;return {variant:v,trade_id:model+'-'+day+'-'+v+'-42',observation_id:42,contract_key:'NSE_FO|42',side,strike:25300,expiry:'2027-01-05',entry_at:stamp('10:15:30'),signal_time:stamp('10:15:00'),entry_spot:25340,entry_ltp:100,stop:side==='CE'?25300:25380,target:side==='CE'?25400:25280,entry_base:25300,setup:side==='CE'?'Farsh Bounce':'Chhat Rejection',original_wall:{strike:side==='CE'?25320:25350,oi:1230000,change:100000},quadrants:{traded:{quadrant:'SHORT_COVERING'}},last_sample_at:stamp('10:15:40'),last_sample_spot:side==='CE'?25380:25300,last_sample_ltp:120,...(k==='BE30'?{be_armed:true,be_armed_at:stamp('10:15:40'),last_spot_at:stamp('10:15:40')}: {})}}
const state=()=>({model,policy:'FCW_D15_2|LADDER|NONE',session:day,status:'OBSERVING',available:true,fresh:true,observation_only:true,broker_execution_enabled:false,worker_age_seconds:1,quote_age_seconds:5,positions:{E:p('E'),F:p('F','PE'),BE30:p('BE30')},trades:[],basket:{base:25200}})
const base=()=>({session_date:day,status:'AVAILABLE',market_status:'OPEN',observation_only:true,execution_enabled:false,lot_size:65,sources:{row_e_f:'AVAILABLE'},active_trades:[{trade_id:'legacy',strategy_route:'Row E',entry_attribution:{wall_level:25400}}],completed_trades:[],daily_summary:{by_strategy:{'Row E':{total_trades:0,active_count:1}}}})
const merged=(b=base(),s=state(),t=now,replay=false)=>mergeD15Monitor(b,s,t,replay)
test('three independent routes; exact trade identity, original wall and original entry basket retained',()=>{
 const b=base(),s=state(),out=merged(b,s);assert.equal(out.active_trades.length,4)
 assert.deepEqual(out.active_trades.slice(1).map(t=>t.strategy_route),['E','F','BE30'].map(d15Route))
 assert.equal(new Set(out.active_trades.map(t=>t.trade_id)).size,4)
 assert.equal(out.active_trades[1].entry_attribution.wall_level,25320);assert.equal(out.active_trades[1].entry_attribution.entry_base,25300)
 assert.equal(out.active_trades[2].entry_attribution.pattern,'Chhat Rejection')
 assert.equal(out.active_trades[0],b.active_trades[0]);assert.equal(b.active_trades.length,1)
 assert.equal(out.daily_summary.by_strategy[d15Route('BE30')].active_count,1)
})
test('fresh LTP/spot/option P&L, directional distances, independently armed BE30',()=>{
 const x=merged().active_trades.slice(1);assert.deepEqual(x.map(t=>t.unrealized_pnl_inr),[1300,1300,1300])
 assert.deepEqual(x.map(t=>t.unrealized_spot_points),[40,40,40]);assert.deepEqual(x.map(t=>t.sl_or_trail_level),[25300,25380,25340])
 assert.equal(x[2].distance_to_sl_pts,40);assert.equal(x[2].trail_armed,true);assert.equal(x[0].peak_mfe_pts,null)
})
test('stale worker or stale per-contract quote never appears as live; stale marks separately labeled',()=>{
 for(const s of [{...state(),worker_age_seconds:16},{...state(),quote_age_seconds:26},{...state(),fresh:false}]){
  const t=merged(base(),s).active_trades[1];assert.equal(t.feed_status,'STALE_SAMPLE');assert.equal(t.last_sample_ltp,120);assert.equal(t.live_ltp,null);assert.equal(t.unrealized_pnl_inr,null);assert.equal(t.last_sample_pnl_inr,1300)
 }
 const s=state();s.positions.F.last_sample_at=stamp('10:15:10')
 assert.equal(merged(base(),s).active_trades[2].feed_status,'RECORDED_ONLY') // sample before entry
 const t=merged(base(),state(),now+26000).active_trades[1];assert.equal(t.feed_status,'STALE_SAMPLE')
})
test('missing option mark or unexpected lot never fabricates INR; spot remains sampled',()=>{
 const s=state();s.positions.E.last_sample_ltp=null
 const x=merged(base(),s).active_trades[1];assert.equal(x.live_spot,25380);assert.equal(x.live_ltp,null);assert.equal(x.unrealized_pnl_inr,null)
 assert.equal(merged({...base(),lot_size:50}).active_trades[2].unrealized_pnl_inr,null)
})
test('historical, outside session, or replay has no live mark',()=>{
 for(const x of [merged(base(),state(),now,true),merged({...base(),market_status:'CLOSED'}),merged(base(),{...state(),status:'HISTORICAL_RECORDED'}),merged(base(),state(),now+86400000)])assert.ok(x.active_trades.slice(1).every(t=>t.live_ltp===null&&t.feed_status==='RECORDED_ONLY'))
})
const close=(p,price,reason='TARGET')=>({...p,exit_at:stamp('10:20:00'),exit_observation_id:45,exit_spot:25400,exit_ltp:price,itm_pnl:price===null?null:(price-100)*65,exit_reason:reason})
test('completed exit price, points, recorded P&L and reason; unpriced not scored as zero',()=>{
 const s=state();s.trades=[close(s.positions.E,130),close(s.positions.F,null,'STOP_LOSS'),close(s.positions.BE30,95,'BREAKEVEN_30PT')];s.positions={E:null,F:null,BE30:null}
 const x=merged(base(),s);assert.equal(x.active_trades.length,1);assert.equal(x.completed_trades.length,3)
 assert.deepEqual(x.completed_trades.map(t=>t.realized_pnl_inr),[1950,null,-325]);assert.equal(x.completed_trades[2].exit_reason,'BREAKEVEN_30PT');assert.equal(x.completed_trades[1].points_earned,null)
 assert.equal(x.daily_summary.by_strategy[d15Route('F')].unpriced_count,1);assert.equal(x.daily_summary.by_strategy[d15Route('F')].win_rate_pct,null)
 assert.equal(x.daily_summary.by_strategy[d15Route('E')].wins,1)
 assert.equal(x.daily_summary.by_strategy[d15Route('BE30')].losses,1)
})
test('wrong session, unsafe execution, corrupt identity, duplicates rejected; legacy preserved',()=>{
 const cases=[{...state(),session:'2026-12-31'},{...state(),broker_execution_enabled:true},{...state(),positions:{...state().positions,E:{...p('E'),trade_id:'legacy'}}},{...state(),trades:[close(p('E'),130)]},{...state(),available:false}]
 for(const s of cases){const x=merged(base(),s);assert.equal(x.active_trades.length,1);assert.equal(x.sources.adaptive_d15,'UNAVAILABLE')}
 const b={...base(),execution_enabled:true};assert.equal(merged(b),b)
})
test('missing original attribution never inferred from latest dynamic basket or wall',()=>{
 const s=state();s.positions.E.original_wall=null;s.latest={wall:{strike:25200}}
 assert.equal(merged(base(),s).active_trades[1].entry_attribution,null)
})
test('fresh live fetch uses undated API; historical fetch explicit date; abort passed on',async()=>{
 const original=globalThis.fetch,requested=[]
 globalThis.fetch=async(url,options)=>{requested.push([url,options.signal]);return {ok:true,json:async()=>state()}}
 try{const today=new Date().toLocaleDateString('sv-SE',{timeZone:'Asia/Kolkata'}),c=new AbortController()
  await fetchD15(today,c.signal);await fetchD15(day,c.signal,true)
  assert.equal(requested[0][0],'/api/nifty-three-strike-oi/adaptive');assert.equal(requested[1][0],'/api/nifty-three-strike-oi/adaptive?session_date='+day)
 }finally{globalThis.fetch=original}
})
