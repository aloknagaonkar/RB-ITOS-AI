const fs=require('node:fs'),assert=require('node:assert/strict'),ts=require('typescript')
const code=ts.transpileModule(fs.readFileSync('src/hilegaHistoricalReplayRequest.ts','utf8'),{
  compilerOptions:{target:ts.ScriptTarget.ES2022,module:ts.ModuleKind.CommonJS},reportDiagnostics:true})
assert.equal((code.diagnostics??[]).filter(d=>d.category===ts.DiagnosticCategory.Error).length,0)
const m={exports:{}};new Function('module','exports',code.outputText)(m,m.exports)
const {createReplayRequester}=m.exports
const res=(status,body)=>({ok:status===200,status,json:async()=>body})
async function main(){
  let calls=0,waits=0
  const busyThenOK=createReplayRequester(async()=>++calls===1?res(429,{detail:'E08_REPLAY_BUSY'}):res(200,{chain_verified:true,selected:{e08_exits:5}}),async()=>{})
  const r=await busyThenOK('/history',()=>true,()=>waits++)
  assert.equal(calls,2);assert.equal(waits,1);assert.equal(r.body.selected.e08_exits,5)
  let finish;calls=0
  const shared=createReplayRequester(()=>{calls++;return new Promise(resolve=>finish=resolve)},async()=>{})
  const a=shared('/same'),b=shared('/same')
  assert.equal(calls,1);finish(res(200,{session:'2026-12-21'}))
  assert.deepEqual(await a,await b)
  let running=true;calls=0
  const cancel=createReplayRequester(async()=>{calls++;return res(429,{detail:'E08_REPLAY_BUSY'})},async()=>{running=false})
  assert.equal(await cancel('/old',()=>running),null);assert.equal(calls,1)
  for(const [status,detail] of [[404,'NO_PRIMARY_RECORDED_SESSION'],[409,'NO_MATCHING_E08_20_20_LEDGER'],[429,'OTHER_LIMIT']]){
    calls=0;const exact=createReplayRequester(async()=>{calls++;return res(status,{detail})},async()=>{})
    const x=await exact('/history');assert.equal(x.status,status);assert.equal(x.body.detail,detail);assert.equal(calls,1)
  }
  calls=0;const exhausted=createReplayRequester(async()=>{calls++;return res(429,{detail:'E08_REPLAY_BUSY'})},async()=>{},2,0)
  assert.equal((await exhausted('/history')).status,429);assert.equal(calls,3)
  calls=0;const recover=createReplayRequester(async()=>{calls++;if(calls===1)throw Error('network');return res(200,{})},async()=>{})
  await assert.rejects(recover('/history'),/network/);assert.equal((await recover('/history')).ok,true)
  console.log('E08_REPLAY_BUSY_RETRY_REGRESSION_PASS: busy-then-success, shared request, cancellation, exact errors, bounded retry, network cleanup')
}
main().catch(e=>{console.error(e);process.exitCode=1})
