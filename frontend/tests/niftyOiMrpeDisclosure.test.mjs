import {test} from 'node:test'
import assert from 'node:assert/strict'
import {readFileSync} from 'node:fs'
const path=new URL('../src/niftyOiMrpeDisclosure.ts',import.meta.url)
let m
try{const ts=(await import('typescript')).default;const js=ts.transpileModule(readFileSync(path,'utf8'),{compilerOptions:{target:ts.ScriptTarget.ES2022,module:ts.ModuleKind.ES2022}}).outputText;m=await import('data:text/javascript;base64,'+Buffer.from(js).toString('base64'))}
catch(e){if(e.code!=='ERR_MODULE_NOT_FOUND')throw e;m=await import(path.href)}
const {patternKey,togglePattern,summarizePattern}=m
const attempt=(n,count,invalidation=null)=>({attempt:n,invalidation,steps:Array.from({length:5},(_,i)=>({stage:i+1,evidence:i<count?{observation_id:i+1}:null}))})
const p=(count,overrides={})=>({id:'MP-001',direction:'BEARISH',state:'ACTIVE',active:count>0,stage:count,steps:['1','2','3','4','5'],attempts:count?[attempt(1,count)]:[],...overrides})
test('all collapsed initially; multiple independent cards and session keys',()=>{
 const a=patternKey('2026-12-31','BEARISH','MP-001'),b=patternKey('2026-12-31','BULLISH','MP-002'),c=patternKey('2026-12-30','BEARISH','MP-001')
 const empty=new Set(),opened=togglePattern(empty,a),both=togglePattern(opened,b)
 assert.equal(empty.size,0);assert.ok(both.has(a)&&both.has(b)&&!both.has(c));assert.deepEqual([...togglePattern(both,a)],[b])
 assert.ok(opened.has(a)&&!opened.has(b))
 assert.equal(patternKey('2026-12-31','BEARISH',p(4).id),a)
})
test('live progress statuses come from current verified ACKs',()=>{
 for(const [n,label] of [[0,'Not started'],[1,'Developing'],[2,'Developing'],[3,'Developing'],[4,'Active'],[5,'Confirmed']]){
  const r=summarizePattern(p(n),true);assert.equal(r.label,label);assert.equal(r.count,n);assert.equal(r.liveDetected,n>0)
 }
})
test('stale and replay evidence never becomes live pattern detection',()=>{
 for(const [fresh,historical] of [[false,false],[false,true],[true,true]]){
  const r=summarizePattern(p(5),fresh,historical);assert.equal(r.liveDetected,false);assert.equal(r.count,5);assert.notEqual(r.tone,'positive')
 }
})
test('invalidation and re-arm preserve current attempt rather than old progress',()=>{
 const bad=attempt(1,4,{event:'INVALIDATED_REARM'})
 const a=summarizePattern(p(4,{attempts:[bad],active:false,stage:0}),true)
 assert.equal(a.label,'Invalidated');assert.equal(a.liveDetected,false)
 const b=summarizePattern(p(2,{attempts:[bad,attempt(2,2)]}),true)
 assert.equal(b.count,2);assert.equal(b.attempt,2);assert.equal(b.rearmed,true);assert.equal(b.label,'Developing')
})
test('inconsistent evidence or inactive projection cannot show active',()=>{
 assert.equal(summarizePattern(p(4,{stage:5}),true).liveDetected,false)
 assert.equal(summarizePattern(p(4,{active:false}),true).label,'Not active')
 const x=p(4);x.attempts[0].steps[0].evidence=null;x.attempts[0].steps[4].evidence={};assert.equal(summarizePattern(x,true).liveDetected,false)
})
