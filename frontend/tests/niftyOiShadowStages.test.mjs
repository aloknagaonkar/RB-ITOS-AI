import test from 'node:test'
import assert from 'node:assert/strict'
import {createRequire} from 'node:module'
import {readFileSync} from 'node:fs'
const require=createRequire(import.meta.url)
let M
try{
 const ts=require('typescript')
 const source=readFileSync(new URL('../src/niftyOiShadowStages.ts',import.meta.url),'utf8')
 const js=ts.transpileModule(source,{compilerOptions:{target:ts.ScriptTarget.ES2022,module:ts.ModuleKind.ESNext}}).outputText
 M=await import('data:text/javascript;base64,'+Buffer.from(js).toString('base64'))
}catch(e){if(e.code!=='MODULE_NOT_FOUND')throw e;M=await import('../src/niftyOiShadowStages.ts')}
const day='2026-12-28',time=day+'T11:03:00+05:30',entry=day+'T11:03:12+05:30'
const snap={time,observation_id:100,recommendations:{ITM:{action:'BUY CALL (CE)'},ATM:{action:'NO TRADE / WAIT'}}}
const state={session:day,observation_only:true,positions:{E:null,F:null},decisions:[]}
const monitor={session_date:day,observation_only:true,execution_enabled:false,market_status:'OPEN',sources:{row_f_be30:'AVAILABLE'},active_trades:[],be30_status:{}}
const view=(overrides={})=>M.shadowStages({day,today:day,status:'AVAILABLE',mode:'ITM',snap,state,monitor,...overrides})
const position=(v)=>({variant:v,trade_id:day+'-'+v+'-102',side:'CE',strike:25300,entry_at:entry,observation_id:102})
test('conditional is not an entry; ITM shadow independent of ATM display',()=>{
 assert.deepEqual(view().map(r=>r.stage),[3,3,3])
 assert.deepEqual(view({mode:'ATM'}).map(r=>r.stage),[3,3,3])
})
test('retry snapshot linked by slot, new open entry must match recorded observation',()=>{
 const s={...state,positions:{E:position('E'),F:null},decisions:[{time,observation_id:102,statuses:{E:'ENTRY_MODELED',F:'BLOCKED'}}]}
 const rows=view({state:s})
 assert.equal(rows[0].stage,4);assert.match(rows[0].detail,/retry snapshot #102/);assert.match(rows[0].contract,/25,300 CE/)
 assert.equal(rows[1].label,'ENTRY BLOCKED')
 const later={...snap,time:day+'T11:06:00+05:30'}
 assert.equal(view({state:s,snap:later})[0].stage,5)
})
test('no open position cannot become stage 4 from old entry decision',()=>{
 const s={...state,decisions:[{time,observation_id:100,statuses:{E:'ENTRY_MODELED',F:'UNAVAILABLE'},eligibility_reason:'candle_body'}]}
 const rows=view({state:s})
 assert.equal(rows[0].label,'NO OPEN POSITION');assert.equal(rows[1].label,'EVIDENCE UNAVAILABLE')
 assert.match(rows[1].detail,/Candle missing/)
})
test('BE30 independent current position and same-slot recorded decision',()=>{
 const p={strategy_route:'Row F BE30',trade_id:day+'-row_f_be30_shadow-102',entry_time:entry,side:'CE',contract:'NIFTY 25300 CE',be_armed:false}
 const m={...monitor,active_trades:[p],be30_status:{last_decision_at:time,last_decision:'ENTRY_MODELED'}}
 assert.equal(view({monitor:m})[2].stage,4)
 assert.equal(view({monitor:{...m,be30_status:{last_decision_at:time,last_decision:'ACTIVE'}}})[2].stage,5)
 assert.equal(view({monitor:{...m,session_date:'2026-12-23'}})[2].label,'STATE UNAVAILABLE')
 assert.equal(view({monitor:{...m,execution_enabled:true}})[2].stage,1)
})
test('replay, stale session and unavailable feed never show live entry',()=>{
 for(const args of [{status:'REPLAY'},{day:'2026-12-23'},{status:'UNAVAILABLE'}])assert.deepEqual(view(args).map(r=>r.stage),[1,1,1])
 assert.equal(view({state:null,monitor:null})[0].label,'STATE UNAVAILABLE')
})
test('legacy commentary removes scale-out without changing levels',()=>{
 assert.equal(M.cleanLegacyExitCopy('Spot SL 25330 (No Trail on 1 lot; book 50% at +25p on 2 lots) | Target 25400 (15:15 exit).'),'Spot SL 25330 | Target 25400 (15:15 exit).')
})

test('only verified current open positions make the snapshot secondary',()=>{
 assert.equal(M.hasRecordedShadowPosition(view()),false)
 const s={...state,positions:{E:position('E'),F:null},decisions:[{time,observation_id:102,statuses:{E:'ENTRY_MODELED',F:'WAIT'}}]}
 assert.equal(M.hasRecordedShadowPosition(view({state:s})),true)
 assert.equal(M.hasRecordedShadowPosition(view({state:s,snap:{...snap,time:day+'T11:06:00+05:30'}})),true)
 assert.equal(M.hasRecordedShadowPosition(view({state:s,status:'REPLAY'})),false)
 assert.equal(M.hasRecordedShadowPosition(view({state:{...s,positions:{E:null,F:null}}})),false)
})
test('snapshot confidence explains the existing CE/PE classification without upgrading it',()=>{
 assert.match(M.snapshotConfidenceExplanation('BUY PUT (PE)','MEDIUM CONFIDENCE'),/net OI passed.*Put OI unwinding.*not confirmed/)
 assert.match(M.snapshotConfidenceExplanation('BUY CALL (CE)','MEDIUM CONFIDENCE'),/Call OI unwinding.*not confirmed/)
 assert.match(M.snapshotConfidenceExplanation('BUY CALL (CE)','HIGH CONFIDENCE'),/Call OI unwinding confirmed/)
 assert.match(M.snapshotConfidenceExplanation('BUY PUT (PE)','HIGH CONFIDENCE'),/Put OI unwinding confirmed/)
 assert.match(M.snapshotConfidenceExplanation('BUY PUT (PE)','HIGH CONFIDENCE'),/not a win probability or entry confirmation/)
 assert.equal(M.snapshotConfidenceExplanation('NO TRADE / WAIT',null),null)
 assert.equal(M.snapshotConfidenceExplanation('TRADE NEARING · GET READY','PRE-ALERT'),null)
 assert.equal(M.snapshotConfidenceExplanation('BUY PUT (PE)','UNKNOWN'),null)
})
