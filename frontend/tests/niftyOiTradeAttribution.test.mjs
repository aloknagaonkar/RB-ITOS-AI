import {test} from 'node:test'
import assert from 'node:assert/strict'
import {readFileSync} from 'node:fs'
const path=new URL('../src/niftyOiTradeAttribution.ts',import.meta.url)
let m
try{const ts=(await import('typescript')).default;const js=ts.transpileModule(readFileSync(path,'utf8'),{compilerOptions:{target:ts.ScriptTarget.ES2022,module:ts.ModuleKind.ES2022}}).outputText;m=await import('data:text/javascript;base64,'+Buffer.from(js).toString('base64'))}
catch(e){if(e.code!=='ERR_MODULE_NOT_FOUND')throw e;m=await import(path.href)}
const {attachAttribution,patternText}=m
const day='2026-12-30',entry=day+'T09:48:44+05:30'
const t={trade_id:day+'-E-90978',strategy_route:'Row E',side:'CE',entry_spot:25468.7,entry_time:entry,entry_price:231.5}
const a={trade_id:t.trade_id,session:day,admission:'ENTRY_MODELED',pattern:'Farsh Bounce',wall_level:25450,wall_distance:18.7,entry_spot:t.entry_spot,entry_time:entry,entry_price:231.5,side:'CE',source:'RECONSTRUCTED_EXACT_RETRY'}
const view={model:'NIFTY_OI_TRADE_ATTRIBUTION_V1',session:day,observation_only:true,broker_execution_enabled:false,entries:{[t.trade_id]:a}}
const base={session_date:day,observation_only:true,execution_enabled:false,active_trades:[t],completed_trades:[t]}
test('original wall on active and completed trade, no mutation',()=>{const b=attachAttribution(base,view);assert.equal(patternText(b.active_trades[0].entry_attribution),'Farsh Bounce from 25,450');assert.equal(b.completed_trades[0].entry_attribution.wall_level,25450);assert.equal(t.entry_attribution,undefined)})
test('wrong session, identity, entry or unsafe evidence never matched',()=>{for(const v of [{...view,session:'2026-12-29'},{...view,broker_execution_enabled:true},{...view,entries:{[t.trade_id]:{...a,entry_time:day+'T09:45:00+05:30'}}},{...view,entries:{[t.trade_id]:{...a,pattern:'Pre-Chhat Toota (CEC)'}}}])assert.equal(attachAttribution(base,v).active_trades[0].entry_attribution,null)})
test('HILEGA remains independent and missing evidence not inferred',()=>{const b=attachAttribution({...base,active_trades:[{...t,strategy_route:'HILEGA Normal'}]},view);assert.equal(b.active_trades[0].entry_attribution,null);assert.equal(attachAttribution(base,null).active_trades[0].entry_attribution,null)})
