import test from 'node:test'
import assert from 'node:assert/strict'
import {readFileSync} from 'node:fs'
import {createRequire} from 'node:module'
const require=createRequire(import.meta.url)
let M
try {
  const ts=require('typescript')
  const text=readFileSync(new URL('../src/hilegaSimulatedEventRows.ts',import.meta.url),'utf8')
  const js=ts.transpileModule(text,{compilerOptions:{module:ts.ModuleKind.ESNext,target:ts.ScriptTarget.ES2022}}).outputText
  M=await import('data:text/javascript;base64,'+Buffer.from(js).toString('base64'))
} catch(e) {
  if(e.code!=='MODULE_NOT_FOUND')throw e
  M=await import('../src/hilegaSimulatedEventRows.ts')
}
const day='2026-12-22'
const at=t=>day+'T'+t+':00+05:30'
const trade=(id,side,start,end,entry,exit,e08)=>({trade_id:id,side,route_name:'Normal Route',entry_time:at(start),exit_time:at(end),entry_price:entry,exit_price:exit,points:(exit-entry)*(side==='CE'?1:-1),entry_fill_basis:'NEXT_MINUTE_OPEN',exit_fill_basis:e08?'MODELED_1M_OHLC_PATH':'NEXT_MINUTE_OPEN',exit_reasons:[e08?'E08_SPOT_TRAILING':'QUALIFIED_OPPOSITE_ENTRY'],peak_positive_points:35})
const ev=(t,kind)=>({event:kind,side:t.side,trade_id:t.trade_id,fill:kind==='ENTRY'?t.entry_price:t.exit_price})
const candle=(t,before,after,events=[],close=24990)=>({decision_time:at(t),owner_before:before,owner_after:after,frame:{open:25000,close},events,entry_evaluation:{CE:{checks:{a:true}},PE:{checks:{a:false}}}})
const fixture=()=>{
 const a=trade('a','CE','09:30','09:34',25000,25015,true)
 const b=trade('b','PE','09:36','09:39',25015,25010,false)
 const c=trade('c','CE','09:39','09:39',25010,25020,true)
 return {model:'HILEGA_V15_E08_20_20_OHLC_SIMULATION_V1',session_date:day,status:'COMPLETE',profile:'20/20',price_path:'OHLC',recorded_live:false,observation_only:true,execution_enabled:false,tick_continuity_verified:false,summary:{trades:3,e08_exits:2},trades:[a,b,c],audit:[candle('09:27',null,null),candle('09:30',null,'CE',[ev(a,'ENTRY')]),candle('09:33','CE','CE',[],25035),candle('09:36',null,'PE',[ev(b,'ENTRY')]),candle('09:39','PE','CE',[ev(b,'EXIT'),ev(c,'ENTRY')]),candle('09:42',null,null)]}
}
test('all modeled events and flat/active candles, distinct intrabar trigger minute',()=>{
 const d=fixture(),r=M.simulatedEventRows(d)
 assert.equal(r.error,null)
 assert.deepEqual(r.rows.map(x=>x.kind),['FLAT','ENTRY','ACTIVE','EXIT','ENTRY','EXIT','ENTRY','EXIT','FLAT'])
 assert.equal(r.rows[2].points,35)
 const e=r.rows[3];assert.equal(e.at,at('09:34'));assert.equal(e.audit,undefined);assert.equal(e.trade.peak_positive_points,35);assert.equal(e.points,15)
 assert.deepEqual(r.rows.slice(5,8).map(x=>[x.kind,x.at]),[['EXIT',at('09:39')],['ENTRY',at('09:39')],['EXIT',at('09:39')]])
 assert.equal(r.rows[5].audit,d.audit[4])
 assert.equal(r.rows[7].reason,'E08_SPOT_TRAILING')
})
test('OLHC uses selected path without changing inputs',()=>{
 const d=fixture();d.price_path='OLHC';const before=JSON.stringify(d);assert.equal(M.simulatedEventRows(d).error,null);assert.equal(JSON.stringify(d),before)
})
test('rejects live evidence, execution, wrong profile and invalid date',()=>{
 for(const overrides of [{recorded_live:true},{execution_enabled:true},{profile:'15/15'},{session_date:'2026-12-23'}])assert.ok(M.simulatedEventRows({...fixture(),...overrides}).error)
})
test('reject missing entries, changed fill, owner and mismatched counts',()=>{
 for(const tamper of [d=>d.audit[1].events=[],d=>d.audit[1].events[0].fill=9,d=>d.audit[2].owner_after='PE',d=>d.summary.e08_exits=1,d=>d.trades[0].points=99]){
  const d=fixture();tamper(d);assert.ok(M.simulatedEventRows(d).error)
 }
})
test('zero-trade session shows flat decisions, no invented exits',()=>{
 const d=fixture();d.trades=[];d.summary={trades:0,e08_exits:0};d.audit=[candle('09:27',null,null)]
 assert.deepEqual(M.simulatedEventRows(d).rows.map(x=>x.kind),['FLAT'])
})
