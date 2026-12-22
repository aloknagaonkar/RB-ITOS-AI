const fs=require('fs'),ts=require('typescript'),assert=require('assert');
const raw=fs.readFileSync('src/hilegaCombinedDecisionRows.ts','utf8');
const code=ts.transpileModule(raw,{compilerOptions:{target:ts.ScriptTarget.ES2022,module:ts.ModuleKind.CommonJS}}).outputText;
const m={exports:{}};new Function('module','exports',code)(m,m.exports);
for(const file of process.argv.slice(2)){
  const data=JSON.parse(fs.readFileSync(file,'utf8'));
  const p=m.exports.combinedDecisionRows(data,[],true);
  assert.strictEqual(p.error,null,p.error);
  assert.strictEqual(data.selected.decision_candles.length,125);
  assert.strictEqual(p.rows.filter(x=>x.kind==='EXIT'&&x.reason.includes('E08_SPOT_TRAILING')).length,data.selected.e08_exits);
  for(const trade of data.selected.trades){
    const row=p.rows.find(x=>x.kind==='EXIT'&&x.tradeId===trade.trade_id);
    assert(row);assert.strictEqual(Date.parse(row.at),Date.parse(trade.exit_time));assert.ok(Number.isFinite(row.points)&&Number.isFinite(trade.points)&&Math.abs(row.points-trade.points)<=1e-8,'Trade point mismatch: '+trade.trade_id+' display='+row.points+' recorded='+trade.points);
    if(trade.exit_reasons.includes('E08_SPOT_TRAILING'))assert.strictEqual(row.exitPrice,Number(trade.e08.spot));
  }
  console.log('HISTORICAL_INTRABAR_PROJECTION_PASS',data.session,data.selected.e08_exits,p.rows.length);
}
