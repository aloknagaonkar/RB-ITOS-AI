import test from 'node:test'
import assert from 'node:assert/strict'
import {readFileSync} from 'node:fs'
import {createRequire} from 'node:module'
const require=createRequire(import.meta.url)
let M
try {
  const ts=require('typescript')
  const text=readFileSync(new URL('../src/hilegaNativeCandleRows.ts',import.meta.url),'utf8')
  const js=ts.transpileModule(text,{compilerOptions:{module:ts.ModuleKind.ESNext,target:ts.ScriptTarget.ES2022}}).outputText
  M=await import('data:text/javascript;base64,'+Buffer.from(js).toString('base64'))
} catch(e) {
  if(e.code!=='MODULE_NOT_FOUND')throw e
  M=await import('../src/hilegaNativeCandleRows.ts')
}
const day='2026-12-28',at=t=>day+'T'+t+':00+05:30'
const row=(t,extras={})=>({session_date:day,strategy_id:M.NATIVE_ID,strategy_version:M.NATIVE_VERSION,decision_interval_minutes:3,directional_evidence:true,audit_status:'PROCESSED',decision_timestamp:at(t),...extras})
const feed=(rows,extras={})=>({mode:'LIVE',session_date:day,display_strategy_version:M.NATIVE_VERSION,rows,...extras})
test('native feed advances independently, latest first, no mutation',()=>{
 const input=feed([row('10:15'),row('10:18')]);const before=JSON.stringify(input)
 assert.deepEqual(M.nativeCandleRows(input,day).map(r=>r.decision_timestamp),[at('10:18'),at('10:15')])
 assert.equal(JSON.stringify(input),before)
})
test('reject older sessions, version, historical and unrecorded rows',()=>{
 for(const changes of [{mode:'HISTORICAL'},{session_date:'2026-12-23'},{display_strategy_version:'1.4'}])
 assert.deepEqual(M.nativeCandleRows(feed([row('10:18')],changes),day),[])
 const bad=[{strategy_version:'1.4'},{strategy_id:'E08'},{decision_interval_minutes:5},{directional_evidence:false},{audit_status:'UNAVAILABLE'},{decision_timestamp:'2026-12-23T10:18:00+05:30'},{manual_exit:{}},{decision_timestamp:null}]
 for(const changes of bad)assert.deepEqual(M.nativeCandleRows(feed([row('10:18',changes)]),day),[])
})
test('reconstructed is never labeled original live',()=>{
 assert.equal(M.nativeEvidenceLabel(row('10:18')),'RECORDED NATIVE')
 for(const changes of [{reconstructed:true},{audit_status:'RECOVERED'}]){
  const r=row('10:15',changes);assert.equal(M.nativeCandleRows(feed([r]),day).length,1)
  assert.match(M.nativeEvidenceLabel(r),/NOT ORIGINAL LIVE/)
 }
})
test('empty and midnight rollover remain empty',()=>{
 assert.deepEqual(M.nativeCandleRows(null,day),[])
 assert.deepEqual(M.nativeCandleRows(feed([row('10:18')]),'2026-12-29'),[])
 assert.equal(M.istDay(new Date('2026-12-28T19:00:00Z')),'2026-12-29')
})
const e08={session:day,strategy_version:M.NATIVE_VERSION,strategy_mode:'HILEGA_LIVE_SHADOW_ROUTE_EXITS_PLUS_E08_20_20',observation_only:true,execution_enabled:false,shared_native_owner_mutation:false,active_profile:'20/20',enabled:true,status:'VALIDATING_ACTIVE_MODEL_EXITS',selected:{owner:'NONE'}}
test('only current compatible active E08 report appears in live audit',()=>{
 const valid={data:e08,err:''}
 assert.equal(M.currentE08Poll(valid,day),valid)
 for(const patch of [{session:'2026-12-23'},{session:'2026-12-29'},{strategy_version:'1.4.0'},{strategy_mode:'other'},{observation_only:false},{execution_enabled:true},{shared_native_owner_mutation:true},{active_profile:'40/20'},{enabled:false}]){
  const result=M.currentE08Poll({data:{...e08,...patch},err:''},day)
  assert.equal(result.data,null);assert.ok(result.err)
 }
 assert.equal(M.currentE08Poll(valid,'2026-12-29').data,null)
 assert.deepEqual(M.currentE08Poll({data:null,err:'HTTP 503'},day),{data:null,err:'HTTP 503'})
})
test('native decision filter separates actual entries, exits, active and flat without E08',()=>{
 const rows=[{action:'BULLISH_ENTRY',owner_after:'BULLISH'},{action:'BEARISH_EXIT',owner_after:'NONE'},{action:'BULLISH_ACTIVE',owner_after:'BULLISH'},{action:'WAIT',owner_after:'NONE'}]
 assert.deepEqual(M.filterNativeDecisions(rows,'ALL'),rows)
 for(const [i,kind] of ['ENTRY','EXIT','ACTIVE','FLAT'].entries())assert.deepEqual(M.filterNativeDecisions(rows,kind),[rows[i]])
 assert.equal(M.nativeDecisionKind({action:'BEARISH_ENTRY',owner_after:'BEARISH'}),'ENTRY')
})

test('detailed audit preserves recorded CE/PE, exit, event and other checks without mutation',()=>{
 const r=row('10:33',{wma_gap_checks:[{direction:'BULLISH',status:'WAIT',frame:{rsi5:15}},{direction:'BEARISH',status:'ENTRY'}],strategy_steps:[{label:'Active strategy',status:'INFO'},{label:'BULLISH · Gate',status:'FAIL'},{label:'BEARISH · Gate',status:'PASS'},{label:'Exit · midpoint',status:'FAIL'}],exit_validation:{action:'CONTINUE'},event_details:[{event_type:'ENTRY',entry_price:25326,points:null}]})
 const before=JSON.stringify(r),d=M.nativeAuditDetail(r)
 assert.equal(d.evaluations.length,2)
 assert.deepEqual(d.groups.map(g=>g.steps.length),[1,1,1,1])
 assert.deepEqual(d.counts,{pass:1,fail:2,info:1})
 assert.equal(d.exit.action,'CONTINUE')
 assert.equal(d.events[0].points,null)
 assert.equal(JSON.stringify(r),before)
})
test('missing and malformed evidence remains unavailable, not invented',()=>{
 const d=M.nativeAuditDetail({wma_gap_checks:[null,4],strategy_steps:[null,{status:'PASS'}],exit_validation:[],event_details:null})
 assert.equal(d.stepCount,0)
 assert.equal(d.evaluations.length,0)
 assert.equal(d.exit,null)
 assert.equal(d.events.length,0)
})
test('active/flat rows cannot invent E08 exits or infer entry from gate statuses',()=>{
 const r=row('10:36',{action:'BEARISH_ACTIVE',owner_after:'BEARISH',strategy_steps:[{label:'BEARISH · Gate',status:'PASS'}]})
 const d=M.nativeAuditDetail(r)
 assert.equal(M.nativeDecisionKind(r),'ACTIVE')
 assert.equal(d.events.length,0)
 assert.equal(d.exit,null)
 assert.equal(d.counts.pass,1)
})
