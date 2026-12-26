import {test} from 'node:test'
import assert from 'node:assert/strict'
const {startE08Polling,e08PollingDelay}=await import(process.env.E08_POLLING_MODULE || '../src/hilegaE08Polling.ts')
const at=s=>Date.parse(s+'+05:30')
test('market hours, weekends, explicit status and old completed session',()=>{
  const open=at('2026-12-28T09:15:00')
  assert.equal(e08PollingDelay(2500,undefined,open),2500)
  assert.equal(e08PollingDelay(5000,undefined,open),5000)
  for(const t of ['2026-12-28T09:14:59','2026-12-28T15:30:00','2026-12-26T11:00:00','2026-12-25T11:00:00'])
    assert.equal(e08PollingDelay(2500,undefined,at(t)),30000)
  assert.equal(e08PollingDelay(2500,undefined,at('2026-11-08T14:21:00')),2500)
  for(const status of ['CLOSED','NON_TRADING_DAY','SESSION_REVIEW_COMPLETE'])
    assert.equal(e08PollingDelay(5000,{value:{status,session:'2026-12-28'},at:open},open),30000)
  assert.equal(e08PollingDelay(2500,{value:{status:'SESSION_REVIEW_COMPLETE',session:'2026-12-23'},at:open},open),2500)
})
test('hidden initial state, resume, cancel pending timer, abort and cleanup without overlaps',async()=>{
  const timers=new Map();let seq=0
  const realSet=globalThis.setTimeout,realClear=globalThis.clearTimeout
  const doc=new EventTarget();doc.hidden=true
  globalThis.document=doc
  globalThis.setTimeout=(fn,ms)=>{timers.set(++seq,{fn,ms});return seq}
  globalThis.clearTimeout=id=>timers.delete(id)
  const show=value=>{doc.hidden=!value;doc.dispatchEvent(new Event('visibilitychange'))}
  const flush=async()=>{for(let i=0;i<5;i++)await Promise.resolve()}
  let calls=0,signal,finish,stop
  try{
    stop=startE08Polling(s=>{calls++;signal=s;return new Promise(resolve=>{finish=resolve})},2500)
    assert.equal(calls,0);assert.equal(timers.size,0)
    show(true);assert.equal(calls,1)
    show(false);assert.equal(signal.aborted,true)
    show(true);assert.equal(calls,1)
    finish({status:'CLOSED'});await flush()
    const next=[...timers.entries()].find(([,t])=>t.ms===0)
    assert.ok(next);timers.delete(next[0]);next[1].fn()
    assert.equal(calls,2)
    finish({status:'CLOSED'});await flush()
    assert.equal([...timers.values()][0].ms,30000)
    show(false);assert.equal(timers.size,0)
    show(true);assert.equal(calls,3)
    stop();assert.equal(signal.aborted,true)
    finish({});await flush();assert.equal(timers.size,0)
    show(false);show(true);assert.equal(calls,3)
  }finally{stop?.();globalThis.setTimeout=realSet;globalThis.clearTimeout=realClear;delete globalThis.document}
})
