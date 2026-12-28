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
