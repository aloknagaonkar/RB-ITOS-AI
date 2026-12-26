#!/usr/bin/env python3
"""Qualify and publish the historical E08 busy-retry UI without service restarts.

Only two reviewed frontend source files, new content-hashed assets, and
frontend/dist/index.html can be written. The old assets remain available.
No runtime, strategy, database, execution, credential or controller mutation.
"""
import argparse
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys
import tempfile
from urllib.request import build_opener, ProxyHandler, Request
from urllib.error import URLError

PINS = {'hilegaHistoricalReplay.tsx': '1cc950ea33667fcb8f921d587170c3a6f6d56baafaef26968a5a0d0d84980d5f', 'hilegaCombinedDecisionAudit.tsx': '20db6fa3b89a9cd36d335dbce4b42501e27cabea3a4c61f6635013f9af6cfbbd', 'hilegaCombinedDecisionRows.ts': '902ab1d61a8e4c59aa9875bff68d808e9409e2b7ccec1f7695c48e64197bac59'}
PAYLOAD = {'hilegaHistoricalReplay.tsx': b'import {useEffect,useMemo,useState,useRef} from \'react\'\nimport HilegaDecisionTable,{type HilegaAudit} from \'./hilegaDecisionTable\'\nimport {overlayDirectionalAuditReports} from \'./hilegaDirectionalAuditOverlay\'\nimport HilegaDirectionalReplayTrades from \'./hilegaDirectionalReplayTrades\'\nimport HilegaReplayTradeLedger from \'./hilegaReplayTradeLedger\'\nimport HilegaCombinedDecisionAudit from \'./hilegaCombinedDecisionAudit\'\nimport type {Json} from \'./hilegaCombinedDecisionRows\'\nimport \'./hilegaHistoricalReplay.css\'\nimport {requestHistoricalReplay} from \'./hilegaHistoricalReplayRequest\'\n\ntype Session={\n  session_date:string\n  source:\'PHASE7D\'|\'LIVE_SHADOW\'|\'SESSION_REPLAY\'|\'RESEARCH_120\'|string\n  source_id:string\n  status:string\n  evidence_level:\'FULL\'|\'STRATEGY\'|\'SUMMARY\'|\'PARTIAL\'|string\n  ce_available:boolean\n  expiry:string|null\n  available_sources:string[]\n}\ntype Response={\n  session_date:string;source:string;source_id:string;evidence_level:string;ce_available:boolean\n  input_comparison?:{local_net:number;validated_net:number}\n  strategy_version?:string\n  reports:HilegaAudit[];report_count:number;audit_chain_ok:boolean|null;audit_chain_issue:string|null\n  manifest:Record<string,any>;warning:string;available_sources:string[]\n  performance_summary?:Array<Record<string,any>>\n  comparison?:Record<string,any>\n  parity?:Record<string,any>\n  forward_confirmation_eligible?:boolean\n  zero_trade_session?:boolean\n}\nconst shortTime=(v:string)=>{\n  const d=new Date(v)\n  return Number.isNaN(d.getTime())?v:d.toLocaleTimeString(\'en-IN\',{hour:\'2-digit\',minute:\'2-digit\',hour12:false,timeZone:\'Asia/Kolkata\'})\n}\n\nexport default function HilegaHistoricalReplay(){\n  const loadSequence=useRef(0)\n  const [sessions,setSessions]=useState<Session[]>([])\n  const [selectedDate,setSelectedDate]=useState(\'\')\n  const [strategyVersion,setStrategyVersion]=useState<\'LIVE\'|\'CURRENT\'|\'V1\'|\'V2\'|\'V2_ALIGN\'|\'V2_ALIGN_LEGACY\'|\'PREVIOUS\'|\'COMBINED13\'|\'ROUTE_ONLY\'|\'NORMAL60\'|\'NORMAL60FOLLOW\'>(\'LIVE\')\n  const [data,setData]=useState<Response|null>(null)\n  const [combined,setCombined]=useState<Json|null>(null)\n  const [error,setError]=useState(\'\')\n  const [busy,setBusy]=useState(false)\n  const [waitingReplay,setWaitingReplay]=useState(false)\n  const [refreshing,setRefreshing]=useState(false)\n  const [step,setStep]=useState(false)\n  const [cursor,setCursor]=useState(0)\n  const [playing,setPlaying]=useState(false)\n  const [reviewCheckpoint,setReviewCheckpoint]=useState(\'\')\n  const [notes,setNotes]=useState<Record<string,{label:string;note:string}>>({})\n  const [note,setNote]=useState(\'\')\n  const [label,setLabel]=useState(\'Unreviewed\')\n\n  const reports=useMemo(()=>[...(data?.reports??[])].sort((a,b)=>a.checkpoint.localeCompare(b.checkpoint)),[data])\n  const selected=useMemo(()=>sessions.find(x=>x.session_date===selectedDate)??null,[sessions,selectedDate])\n\n  async function refreshSessions(silent=false){\n    if(!silent)setRefreshing(true)\n    try{\n      const r=await fetch(\'/api/live-shadow/hilega-historical/sessions\')\n      if(!r.ok)throw new Error(`Sessions HTTP ${r.status}`)\n      const body=await r.json()\n      const rows:Session[]=body.sessions??[]\n      setSessions(rows)\n      setSelectedDate(prev=>prev||(rows[0]?.session_date??\'\'))\n    }catch(e){if(!silent)setError(String(e))}\n    finally{if(!silent)setRefreshing(false)}\n  }\n\n  useEffect(()=>{\n    let active=true\n    const run=async()=>{\n      try{\n        const r=await fetch(\'/api/live-shadow/hilega-historical/sessions\')\n        if(!r.ok)throw new Error(`Sessions HTTP ${r.status}`)\n        const body=await r.json()\n        if(!active)return\n        const rows:Session[]=body.sessions??[]\n        setSessions(rows)\n        setSelectedDate(prev=>prev||(rows[0]?.session_date??\'\'))\n      }catch(e){if(active)setError(String(e))}\n    }\n    void run()\n    const id=window.setInterval(()=>void refreshSessions(true),60000)\n    return()=>{active=false;window.clearInterval(id)}\n  },[])\n\n  useEffect(()=>{setData(null);setCombined(null);setPlaying(false);setCursor(0);setError(\'\')},[selectedDate])\n\n  async function load(){\n    if(!selectedDate)return\n    const sequence=++loadSequence.current\n    setBusy(true);setWaitingReplay(false);setError(\'\');setPlaying(false);setData(null);setCombined(null);setCursor(0)\n    try{\n      const recorded=strategyVersion===\'LIVE\'\n      const current=strategyVersion===\'CURRENT\'\n      const frozen=strategyVersion===\'PREVIOUS\'\n      const encoded=encodeURIComponent(selectedDate)\n      if(current||recorded){\n        const cr=await requestHistoricalReplay(`/api/live-shadow/hilega-rsi-two-route/e08/combined-history/session?session_date=${encoded}&mode=${current?\'CURRENT\':\'RECORDED\'}`,()=>sequence===loadSequence.current,()=>setWaitingReplay(true))\n        if(!cr)return\n        if(sequence===loadSequence.current)setWaitingReplay(false)\n        if(cr.ok){\n          const result=cr.body as Json\n          if(result.session!==selectedDate||result.historical_replay!==true||result.chain_verified!==true||result.decision_parity!==true||result.execution_enabled!==false)\n            throw new Error(\'Invalid or mismatched historical E08 replay evidence.\')\n          if(sequence===loadSequence.current)setCombined(result)\n          return\n        }\n        const failure=cr.body\n        if(cr.status===429&&failure?.detail===\'E08_REPLAY_BUSY\')\n          throw new Error(\'Historical replay is still busy. Please select Reload session shortly; the evidence has not been rejected.\')\n        if(!(recorded&&cr.status===404&&failure.detail===\'NO_PRIMARY_RECORDED_SESSION\'))\n          throw new Error(`E08 historical replay: ${failure.detail??\'HTTP \'+cr.status}. Select Live Recorded or Previous Strategy for dates without matching E08 evidence.`)\n        // Only dates that did not actually run the integrated primary\n        // strategy may use the preserved native live-recorded route.\n      }\n      const comparison=strategyVersion===\'NORMAL60\'||strategyVersion===\'NORMAL60FOLLOW\'\n      const url=strategyVersion===\'ROUTE_ONLY\'\n        ? `/api/live-shadow/hilega-rsi-two-route/current-session?session_date=${encoded}`\n        : strategyVersion===\'COMBINED13\'\n        ? `/api/live-shadow/hilega-rsi-two-route/previous-combined-session?session_date=${encoded}`\n        : comparison\n        ? `/api/live-shadow/hilega-rsi-two-route/configuration-session?session_date=${encoded}&configuration=${strategyVersion===\'NORMAL60\'?\'NORMAL_BODY60\':\'NORMAL_BODY60_FOLLOWUP\'}`\n        : frozen\n        ? `/api/live-shadow/hilega-rsi-two-route/previous-session?session_date=${encoded}`\n        : recorded\n        ? `/api/live-shadow/hilega-historical/session?session_date=${encoded}&source=DIRECTIONAL_LIVE_SHADOW`\n        : `/api/live-shadow/hilega-historical/strategy-test?session_date=${encoded}&strategy=${encodeURIComponent(strategyVersion)}`\n      const r=await fetch(url)\n      if(!r.ok)throw new Error(`Session HTTP ${r.status}: ${await r.text()}`)\n      const body=await r.json() as Response\n      if(recorded && ![\'LIVE_SHADOW\',\'DIRECTIONAL_LIVE_SHADOW\',\'PHASE7D\'].includes(body.source))\n        throw new Error(\'No recorded live evidence for this date. Choose Current Strategy (Replay) or a Previous Strategy for a reconstruction; replay outcomes are not live records.\')\n      if(recorded){\n        const dr=await fetch(`/api/live-shadow/hilega-directional-candles/historical?session_date=${encodeURIComponent(selectedDate)}`)\n        if(dr.ok){\n          const directional=await dr.json()\n          const rows=(directional.rows??[]).filter((row:any)=>(body.reports??[]).some((report:any)=>report.checkpoint===row.bar_timestamp && (!report.strategy?.strategy_version || report.strategy.strategy_version===row.strategy_version)))\n          body.reports=overlayDirectionalAuditReports(body.reports??[],rows)\n          body.report_count=body.reports.length\n        }\n      }\n      // Keep recorded strategy versions and the selected evidence source intact.\n      if(sequence===loadSequence.current)setData(body)\n    }catch(e){if(sequence===loadSequence.current)setError(String(e))}finally{if(sequence===loadSequence.current){setBusy(false);setWaitingReplay(false)}}\n  }\n\n  useEffect(()=>{\n    if(selectedDate)void load()\n    return()=>{++loadSequence.current}\n  // A selected date is a complete replay request; no separate Load click is required.\n  // eslint-disable-next-line react-hooks/exhaustive-deps\n  },[selectedDate,strategyVersion])\n\n  useEffect(()=>{\n    if(!selectedDate||strategyVersion!==\'LIVE\'||selected?.status===\'COMPLETE\')return\n    const id=window.setInterval(()=>void load(),60000)\n    return()=>window.clearInterval(id)\n  // Active/partial recorded evidence refreshes automatically; completed days are immutable.\n  // eslint-disable-next-line react-hooks/exhaustive-deps\n  },[selectedDate,selected?.status,strategyVersion])\n\n  useEffect(()=>{\n    if(!playing||!step||!reports.length)return\n    const handle=window.setInterval(()=>setCursor(i=>Math.min(i+1,reports.length-1)),1200)\n    return()=>clearInterval(handle)\n  },[playing,step,reports.length])\n  useEffect(()=>{if(cursor>=reports.length-1)setPlaying(false)},[cursor,reports.length])\n\n  const until=step ? reports[cursor]?.checkpoint??\'\' : undefined\n  const reviewKey=`hime-review:${selectedDate}`\n  useEffect(()=>{\n    try{setNotes(JSON.parse(localStorage.getItem(reviewKey)??\'{}\'))}catch{setNotes({})}\n    setReviewCheckpoint(\'\')\n  },[reviewKey])\n  useEffect(()=>{\n    const saved=notes[reviewCheckpoint]\n    setNote(saved?.note??\'\');setLabel(saved?.label??\'Unreviewed\')\n  },[reviewCheckpoint,notes])\n  function save(){\n    if(!reviewCheckpoint)return\n    const next={...notes,[reviewCheckpoint]:{label,note}}\n    localStorage.setItem(reviewKey,JSON.stringify(next));setNotes(next)\n  }\n  function download(){\n    const blob=new Blob([JSON.stringify({session_date:selectedDate,source:data?.source,reviews:notes},null,2)],{type:\'application/json\'})\n    const href=URL.createObjectURL(blob)\n    const a=document.createElement(\'a\');a.href=href;a.download=`hilega-${selectedDate}-manual-review.json`;a.click();URL.revokeObjectURL(href)\n  }\n\n  return <section className="hime-replay" aria-label="Hilega historical replay">\n    <h3>Hilega-Milega \xc2\xb7 Session Replay</h3>\n    <p>Live Recorded shows the strategy that actually ran on the selected date. Current Strategy (Replay) uses verified recorded E08 20/20 inputs for the same entry and exit engine. Dates without matching E08 evidence cannot be replayed with fabricated spot triggers. Previous Strategy retains route-owned exits without E08, the earlier Hilega, WMA-gap, legacy alignment and frozen RSI choices. Backtests never submit orders or relabel live history.</p>\n\n    <div className="hime-controls">\n      <label>Session date <select aria-label="Hilega historical session" value={selectedDate} onChange={e=>setSelectedDate(e.target.value)}>\n        {!sessions.length&&<option value="">No Hilega sessions available</option>}\n        {sessions.map(s=><option value={s.session_date} key={s.session_date}>\n          {s.session_date} \xc2\xb7 {s.evidence_level} \xc2\xb7 {s.source}{s.ce_available?\' \xc2\xb7 CE\':\'\'}\n        </option>)}\n      </select></label>\n      <label>Strategy <select aria-label="Hilega historical strategy" value={[\'V1\',\'V2\',\'V2_ALIGN_LEGACY\',\'PREVIOUS\',\'COMBINED13\',\'ROUTE_ONLY\',\'NORMAL60\',\'NORMAL60FOLLOW\'].includes(strategyVersion)?\'PREVIOUS\':strategyVersion} onChange={e=>setStrategyVersion(e.target.value as \'LIVE\'|\'CURRENT\'|\'PREVIOUS\')}>\n        <option value="LIVE">Live Recorded</option>\n        <option value="CURRENT">Current Strategy (Replay) \xc2\xb7 E08 20/20</option>\n        <option value="PREVIOUS">Previous Strategy</option>\n      </select></label>\n      {[\'V1\',\'V2\',\'V2_ALIGN_LEGACY\',\'PREVIOUS\',\'COMBINED13\',\'ROUTE_ONLY\',\'NORMAL60\',\'NORMAL60FOLLOW\'].includes(strategyVersion)&&<label>Previous strategy <select aria-label="Previous Hilega strategy" value={strategyVersion} onChange={e=>setStrategyVersion(e.target.value as \'V1\'|\'V2\'|\'V2_ALIGN_LEGACY\'|\'PREVIOUS\'|\'COMBINED13\'|\'ROUTE_ONLY\'|\'NORMAL60\'|\'NORMAL60FOLLOW\')}>\n        <option value="ROUTE_ONLY">Route-owned exits (without E08)</option>\n        <option value="COMBINED13">Combined Hilega \xe2\x80\x94 previous live strategy (1.3.0)</option>\n        <option value="NORMAL60">Normal-only BODY60 (comparison)</option>\n        <option value="NORMAL60FOLLOW">Normal BODY60 + zone follow-up (comparison)</option>\n        <option value="PREVIOUS">RSI exit + EMA zones \xe2\x80\x94 Moderate every entry (1.1.0)</option>\n        <option value="V1">Hilega v1 (canonical historical replay)</option>\n        <option value="V2">WMA-gap V2 (historical observation)</option>\n        <option value="V2_ALIGN_LEGACY">Hilega alignment + dual exit (legacy)</option>\n      </select></label>}\n      {strategyVersion!==\'LIVE\'&&<label>Replay date <input aria-label="Historical replay date" type="date" value={selectedDate} onChange={e=>setSelectedDate(e.target.value)}/></label>}\n      {strategyVersion===\'CURRENT\'&&<span>Existing entry and route exits + E08 20/20 \xc2\xb7 verified timestamped input ledger</span>}\n      {strategyVersion===\'PREVIOUS\'&&<span>Reconstructed from local candles \xc2\xb7 preserved version 1.1.0</span>}\n      <button onClick={()=>void load()} disabled={!selectedDate||busy}>{waitingReplay?\'Waiting for replay\xe2\x80\xa6\':busy?\'Loading\xe2\x80\xa6\':\'Reload session\'}</button>\n      <button onClick={()=>void refreshSessions()} disabled={refreshing}>{refreshing?\'Refreshing\xe2\x80\xa6\':\'Refresh sessions\'}</button>\n    </div>\n\n    {selected&&<div className="hime-meta">\n      <span>Available source: {selected.source}</span>\n      <span>Evidence: {selected.evidence_level}</span>\n      <span>CE: {selected.ce_available?\'AVAILABLE\':\'NOT RECORDED\'}</span>\n      <span>Status: {selected.status}</span>\n    </div>}\n\n    {waitingReplay&&<p role="status">Another verified replay is running. Waiting for its worker slot; retrying automatically.</p>}\n    {error&&<p role="alert" className="hime-error">{error}</p>}\n\n    {combined&&<section className="panel">\n      <HilegaCombinedDecisionAudit key={selectedDate+\'-\'+strategyVersion} poll={{data:combined,err:\'\'}} reports={[]} primaryOnly historical/>\n    </section>}\n\n    {data&&<>\n      <div className="hime-meta">\n        <span>Session: {data.session_date}</span>\n        <span>Loaded from: {data.source}</span>\n        <span>Strategy: {data.strategy_version??strategyVersion}</span>\n        <span>Evidence: {data.evidence_level}</span>\n        {(strategyVersion===\'PREVIOUS\'||strategyVersion===\'COMBINED13\'||strategyVersion===\'ROUTE_ONLY\'||strategyVersion===\'NORMAL60\'||strategyVersion===\'NORMAL60FOLLOW\'||strategyVersion===\'CURRENT\')&&<span>Inputs: {data.manifest?.input_basis??\'LOCAL CANDLE CACHE\'} \xc2\xb7 Warmup sessions: {data.manifest?.warmup_sessions??\'see source manifest\'}</span>}\n        <span>CE: {data.ce_available?\'AVAILABLE\':\'NOT RECORDED\'}</span>\n        <span>Checkpoints: {reports.length}</span>\n        <span>Audit chain: {data.audit_chain_ok===null?\'N/A\':data.audit_chain_ok?\'PASS\':\'FAIL\'}</span>\n      </div>\n      {data.input_comparison&&<p className="hime-warning">Input comparison: local cache {data.input_comparison.local_net.toFixed(2)} points; validated research {data.input_comparison.validated_net.toFixed(2)} points. Select Validated research inputs to inspect the parity-tested trades. Different input histories can produce different prices and indicators.</p>}\n      <p className="hime-warning">{data.warning} {data.audit_chain_issue??\'\'}</p>\n\n      {data.parity?.status===\'PARITY_MISMATCH\'&&<section className="hime-performance" aria-label="Forward replay parity diagnostic">\n        <h4>Forward replay parity \xc2\xb7 ACTION REQUIRED</h4>\n        <p>Recorded live evidence contains {data.parity.recorded_live_signals} signals / {data.parity.recorded_live_completed} completed trades, while final-candle replay contains {data.parity.canonical_replay_signals} signals / {data.parity.canonical_replay_completed} completed trades. This session is diagnostic and is not counted as a valid zero-trade V1/V2 result.</p>\n        <div className="hime-performance-scroll"><table><thead><tr><th>Recorded time</th><th>Direction</th><th>Recorded live event</th><th>Replay match</th></tr></thead><tbody>\n          {(data.parity.recorded_live_entries??[]).map((row:any,index:number)=><tr key={`${row.timestamp}-${row.event_type}-${index}`}><td>{shortTime(row.timestamp)}</td><td>{row.direction}</td><td>{row.event_type}</td><td className="hime-loss">MISSING FROM FINAL-CANDLE REPLAY</td></tr>)}\n        </tbody></table></div>\n      </section>}\n\n      {data.performance_summary&&<section className="hime-performance" aria-label="Daily Nifty points performance">\n        <h4>Daily strategy performance \xc2\xb7 Nifty points (full session)</h4>\n        <div className="hime-performance-scroll"><table><thead><tr><th>Strategy</th><th>Signals</th><th>Entries</th><th>Denied</th><th>Wins / Losses</th><th>Points gained</th><th>Points lost</th><th>Net points</th><th>Gain / Loss</th><th>Win rate</th></tr></thead><tbody>\n          {data.performance_summary.map((m:any)=><tr key={m.strategy_id}><td><strong>{m.strategy_id}</strong>{m.available===false&&<small>Unavailable: {m.unavailable_reason}</small>}</td><td>{m.available===false?\'\xe2\x80\x94\':m.signals}</td><td>{m.available===false?\'\xe2\x80\x94\':m.entries}</td><td>{m.available===false?\'\xe2\x80\x94\':m.denied}</td><td>{m.available===false?\'\xe2\x80\x94\':`${m.winning_trades} / ${m.losing_trades}`}</td><td className="hime-gain">{m.available===false?\'\xe2\x80\x94\':Number(m.gross_points_gained).toFixed(2)}</td><td className="hime-loss">{m.available===false?\'\xe2\x80\x94\':Number(m.gross_points_lost).toFixed(2)}</td><td>{m.available===false?\'\xe2\x80\x94\':`${Number(m.net_points)>0?\'+\':\'\'}${Number(m.net_points).toFixed(2)}`}</td><td>{m.available===false?\'\xe2\x80\x94\':m.gain_loss_ratio===null?(Number(m.gross_points_gained)>0&&Number(m.gross_points_lost)===0?\'\xe2\x88\x9e\':\'\xe2\x80\x94\'):Number(m.gain_loss_ratio).toFixed(3)}</td><td>{m.available===false||m.win_rate_pct==null?\'\xe2\x80\x94\':`${Number(m.win_rate_pct).toFixed(2)}%`}</td></tr>)}\n        </tbody></table></div>\n        {data.comparison&&<p><strong>WMA-gap vs v1:</strong> {Number(data.comparison.candidate_net_delta_vs_v1)>=0?\'+\':\'\'}{Number(data.comparison.candidate_net_delta_vs_v1).toFixed(2)} points \xc2\xb7 Losses avoided {data.comparison.losses_avoided} \xc2\xb7 Winners denied {data.comparison.winners_denied}</p>}\n      </section>}\n\n      {data.evidence_level===\'SUMMARY\'&&<p className="hime-warning">\n        This 120-session research day contains entry/exit summary evidence only. It is selectable now, but full five-minute conditions and exact CE lifecycle require a richer recorded replay for that date.\n      </p>}\n\n      <div className="hime-controls">\n        <button onClick={()=>{setStep(false);setPlaying(false)}} aria-pressed={!step}>Full-session table</button>\n        <button onClick={()=>{setStep(true);setCursor(0);setPlaying(false)}} aria-pressed={step} disabled={!reports.length}>Candle-by-candle mode</button>\n        {step&&reports.length>0&&<>\n          <button onClick={()=>{setCursor(0);setPlaying(false)}}>Reset</button>\n          <button disabled={cursor===0} onClick={()=>{setCursor(i=>i-1);setPlaying(false)}}>\xe2\x97\x80 Previous</button>\n          <button disabled={cursor>=reports.length-1} onClick={()=>setPlaying(p=>!p)}>{playing?\'Pause\':\'Play\'}</button>\n          <button disabled={cursor>=reports.length-1} onClick={()=>{setCursor(i=>i+1);setPlaying(false)}}>Next \xe2\x96\xb6</button>\n          <label>Checkpoint <input aria-label="Replay checkpoint" type="range" min={0} max={Math.max(0,reports.length-1)} value={cursor} onChange={e=>{setCursor(Number(e.target.value));setPlaying(false)}} /></label>\n          <strong>{cursor+1}/{reports.length} \xc2\xb7 {shortTime(reports[cursor].checkpoint)} IST</strong>\n        </>}\n      </div>\n\n      {(strategyVersion===\'PREVIOUS\'||strategyVersion===\'COMBINED13\'||strategyVersion===\'ROUTE_ONLY\'||strategyVersion===\'NORMAL60\'||strategyVersion===\'NORMAL60FOLLOW\'||strategyVersion===\'CURRENT\'||strategyVersion===\'V2_ALIGN_LEGACY\') ? <HilegaReplayTradeLedger data={data} visibleUntil={until}/> : <>\n      {data?.source===\'RECOVERED_HISTORICAL_REPLAY\' ? <section className="panel"><h4>Recovered NIFTY trades \xc2\xb7 no option fills</h4><div style={{overflowX:\'auto\'}}><table><thead><tr><th>Direction</th><th>Signal candle</th><th>Decision</th><th>Entry time</th><th>Entry NIFTY</th><th>Exit candle</th><th>Exit NIFTY</th><th>Points</th><th>Canonical points</th></tr></thead><tbody>{((data as any).recovered_trades??[]).map((r:any)=><tr key={r.trade_id}><td>{r.direction}</td><td>{shortTime(r.entry_timestamp)}</td><td>{strategyVersion===\'V1\'?\'ENTRY\':r.candidate_decision}</td><td>{strategyVersion===\'V1\'?shortTime(r.entry_timestamp):r.candidate_entry_timestamp?shortTime(r.candidate_entry_timestamp):\'\xe2\x80\x94\'}</td><td>{strategyVersion===\'V1\'?Number(r.entry_price).toFixed(2):r.candidate_entry_price==null?\'\xe2\x80\x94\':Number(r.candidate_entry_price).toFixed(2)}</td><td>{shortTime(r.exit_timestamp)}</td><td>{Number(r.exit_price).toFixed(2)}</td><td>{strategyVersion===\'V1\'?Number(r.canonical_points).toFixed(2):r.candidate_points==null?\'Not entered\':Number(r.candidate_points).toFixed(2)}</td><td>{Number(r.canonical_points).toFixed(2)}</td></tr>)}</tbody></table></div><p>Denied V2 rows show the original canonical exit for comparison, not a V2 exit. Times are candle labels; no fees or slippage included.</p></section> : strategyVersion===\'LIVE\' ? <HilegaDirectionalReplayTrades sessionDate={selectedDate} /> : <p>Selected historical strategy: entries, exits and blocked signals are shown in the candle audit below.</p>}\n\n      </>}\n      <HilegaDecisionTable key={`${selectedDate}-${data.source}-${step?\'step\':\'full\'}`} reports={reports}\n        mode="HISTORICAL" visibleUntil={until}\n        emptyMessage={data.parity?.status===\'PARITY_MISMATCH\'\n          ? \'WMA-gap decision audit is blocked: recorded live signals were not materialized into the forward V1 control. Rebuild this forward session from authoritative recorded-live lifecycles.\'\n          : \'No Hilega strategy rows were recorded for this session.\'}\n        onSelected={setReviewCheckpoint}/>\n\n      <div className="hime-review"><h4>Manual review (separate from immutable audit)</h4>\n        <p>Selected checkpoint: {reviewCheckpoint?shortTime(reviewCheckpoint):\'Select View audit on a row\'}</p>\n        <label>Classification <select value={label} disabled={!reviewCheckpoint} onChange={e=>setLabel(e.target.value)}>\n          {[\'Unreviewed\',\'Correct\',\'Needs investigation\',\'Possible missed opportunity\',\'Possible incorrect entry or exit\',\'Data discrepancy\'].map(v=><option key={v}>{v}</option>)}\n        </select></label>\n        <textarea value={note} disabled={!reviewCheckpoint} onChange={e=>setNote(e.target.value)} placeholder="Compare the selected checkpoint with your external chart"/>\n        <button disabled={!reviewCheckpoint} onClick={save}>Save observation</button>\n        <button onClick={download}>Export reviews JSON</button>\n      </div>\n    </>}\n  </section>\n}\n\n', 'hilegaHistoricalReplayRequest.ts': b"/** Read-only historical replay request coordination.\n * Share an identical in-flight HTTP request and retry only the explicit\n * backend worker-slot response. Never reinterpret missing or invalid evidence.\n */\nexport type ReplayHttp={ok:boolean;status:number;body:Record<string,any>}\ntype Fetcher=(url:string,init:RequestInit)=>Promise<Response>\ntype Sleep=(ms:number)=>Promise<void>\nexport function createReplayRequester(fetcher:Fetcher=(url,init)=>fetch(url,init),\n  sleep:Sleep=ms=>new Promise<void>(resolve=>setTimeout(resolve,ms)),maxBusyRetries=45,delayMs=2500){\n  const pending=new Map<string,Promise<ReplayHttp>>()\n  function once(url:string):Promise<ReplayHttp>{\n    const existing=pending.get(url)\n    if(existing)return existing\n    const promise=(async()=>{\n      const controller=new AbortController()\n      const timeout=setTimeout(()=>controller.abort(),110_000)\n      try{\n        const r=await fetcher(url,{cache:'no-store',signal:controller.signal})\n        const body=await r.json().catch(()=>({detail:'HTTP '+r.status}))\n        return {ok:r.ok,status:r.status,body}\n      }finally{clearTimeout(timeout)}\n    })()\n    pending.set(url,promise)\n    const clear=()=>{if(pending.get(url)===promise)pending.delete(url)}\n    promise.then(clear,clear)\n    return promise\n  }\n  return async function request(url:string,active=()=>true,onBusy=()=>{}):Promise<ReplayHttp|null>{\n    for(let attempt=0;attempt<=maxBusyRetries;attempt++){\n      if(!active())return null\n      const result=await once(url)\n      if(!active())return null\n      if(result.status!==429||result.body?.detail!=='E08_REPLAY_BUSY')return result\n      if(attempt===maxBusyRetries) return result\n      onBusy()\n      await sleep(delayMs)\n    }\n    throw new Error('Unexpected replay retry state')\n  }\n}\nexport const requestHistoricalReplay=createReplayRequester()\n"}
AFTER = {'hilegaHistoricalReplay.tsx': 'e40b9ae04d29cdbee5a7a169a7a32872fcbe743c3064e456cf3c6610ad7790d0', 'hilegaHistoricalReplayRequest.ts': 'dca583897e27d064522de30d44174c30bddd087d7ce6eb1bf53d2049bac130d2'}
CASES = b''
OLD_INDEX_ASSET = 'assets/index-BtwT4rQL.js'
CONFIG = ("index.html","package.json","package-lock.json","tsconfig.json","vite.config.ts")
UNITS = ('hilega-api.service', 'hilega-closed-pause-recovery.service', 'hilega-display-subscriptions.service', 'hilega-lifecycle-reference.service', 'hilega-observation-analytics.service', 'hilega-observation-readiness.service', 'hilega-policy-observer.service', 'hilega-production-source-worker.service', 'hilega-upstox-sandbox.service', 'hilega-vwap-collector.service', 'hilega-worker.service', 'hilega-e08-independent-feed-capture-20261222.service', 'hilega-e08-primary-live-shadow-20261222.service')
HTTP = build_opener(ProxyHandler({}))
ROOT = "http://127.0.0.1:8123"
LIMIT = 20 * 1024 * 1024

def need(ok, why):
    if not ok:
        raise RuntimeError(why)

def sha(data):
    return hashlib.sha256(data).hexdigest()

def regular(path):
    # No symlinks in the path to a file that will be read or modified.
    need(path.is_absolute() and path.resolve() == path, "UNEXPECTED_PATH_ALIAS:" + str(path))
    need(path.is_file() and not path.is_symlink(), "FILE_NOT_REGULAR:" + str(path))
    need(path.stat().st_size <= LIMIT, "FILE_TOO_LARGE:" + str(path))
    return path.read_bytes()

def snapshot(root):
    need(root.is_dir() and root.resolve() == root, "DIRECTORY_NOT_VERIFIED:" + str(root))
    result = {}
    for p in sorted(root.rglob("*")):
        need(not p.is_symlink(), "UNEXPECTED_SYMLINK:" + str(p))
        if p.is_file():
            result[p.relative_to(root).as_posix()] = sha(regular(p))
        else:
            need(p.is_dir(), "NONREGULAR_FRONTEND_ENTRY:" + str(p))
    return result

def atomic(path, data, mode):
    parent = path.parent
    need(parent.is_dir() and parent.resolve() == parent, "ATOMIC_PARENT_UNVERIFIED")
    fd, name = tempfile.mkstemp(prefix=".e08-ui-", dir=parent)
    tmp = Path(name)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            os.fchmod(f.fileno(), mode)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
        dfd = os.open(parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(dfd)
        finally:
            os.close(dfd)
    finally:
        if tmp.exists():
            tmp.unlink()

def emit(path, value):
    atomic(path, (json.dumps(value, indent=2, sort_keys=True) + "\n").encode(), 0o600)

def properties(unit, fields):
    proc = subprocess.run(["systemctl","--user","show",unit,"--no-pager",
                           *("-p"+x for x in fields)], capture_output=True,
                          text=True, timeout=10, check=True)
    result = dict(line.split("=",1) for line in proc.stdout.splitlines() if "=" in line)
    need(all(x in result for x in fields), "SERVICE_PROPERTIES_MISSING:" + unit)
    return result

def service_snapshot():
    return {u: properties(u, ("MainPID","ActiveState","SubState","NRestarts",
                              "ActiveEnterTimestampMonotonic","InvocationID")) for u in UNITS}

def get(path):
    # Read-only localhost check, with no proxy or credential forwarding.
    with HTTP.open(Request(ROOT + path, headers={"Cache-Control":"no-cache"}), timeout=15) as r:
        need(r.status == 200, "HTTP_NOT_OK:" + path)
        need(r.geturl() == ROOT+path, "HTTP_REDIRECT_REFUSED:" + path)
        data = r.read(LIMIT+1)
        need(len(data) <= LIMIT, "HTTP_RESOURCE_LIMIT:" + path)
        return data

def health():
    need(json.loads(get("/api/health")) == {"status":"ok","execution":"not_enabled"},
         "API_HEALTH_OR_EXECUTION_CHANGED")

def reference_manifest(repo, before, changes):
    pid = int(before["hilega-lifecycle-reference.service"]["MainPID"])
    need(pid > 0, "REFERENCE_PID_NOT_RUNNING")
    proc = Path("/proc")/str(pid)
    argv = [os.fsdecode(x) for x in (proc/"cmdline").read_bytes().split(b"\0") if x]
    # Require the actual read-only reference companion, not an assumed folder.
    need((proc/"cwd").resolve() == repo and argv.count("--package") == 1
         and argv.count("--watch") == 1 and argv.count("--repo") == 1
         and any(Path(x).name == "lifecycle_reference_service.py" for x in argv),
         "REFERENCE_PROCESS_IDENTITY_UNVERIFIED")
    need((repo/argv[argv.index("--repo")+1]).resolve() == repo, "REFERENCE_REPO_MISMATCH")
    package = (repo/argv[argv.index("--package")+1]).resolve()
    path = package/"manifest.json"
    data = regular(path)
    manifest = json.loads(data)
    need(manifest.get("model") == "HILEGA_OPERATIONAL_LIFECYCLE_PACKAGE_V1"
         and manifest.get("production_execution_enabled") is False
         and manifest.get("order_actions_available") is False
         and isinstance(manifest.get("runtime"), dict), "REFERENCE_AUTHORITY_UNVERIFIED")
    # Stop if any affected source or static file is pinned by the companion.
    for rel in manifest["runtime"]:
        p = Path(rel)
        need(not p.is_absolute() and ".." not in p.parts, "REFERENCE_PATH_INVALID")
        if rel in changes or any(rel.startswith(x+"/") for x in changes):
            raise RuntimeError("REFERENCE_RUNTIME_PIN_INTERSECTS_UI_UPDATE:" + rel)
    return path, sha(data)

RUNNER = "const fs=require('node:fs'),assert=require('node:assert/strict'),ts=require('typescript')\nconst code=ts.transpileModule(fs.readFileSync('src/hilegaHistoricalReplayRequest.ts','utf8'),{\n  compilerOptions:{target:ts.ScriptTarget.ES2022,module:ts.ModuleKind.CommonJS},reportDiagnostics:true})\nassert.equal((code.diagnostics??[]).filter(d=>d.category===ts.DiagnosticCategory.Error).length,0)\nconst m={exports:{}};new Function('module','exports',code.outputText)(m,m.exports)\nconst {createReplayRequester}=m.exports\nconst res=(status,body)=>({ok:status===200,status,json:async()=>body})\nasync function main(){\n  let calls=0,waits=0\n  const busyThenOK=createReplayRequester(async()=>++calls===1?res(429,{detail:'E08_REPLAY_BUSY'}):res(200,{chain_verified:true,selected:{e08_exits:5}}),async()=>{})\n  const r=await busyThenOK('/history',()=>true,()=>waits++)\n  assert.equal(calls,2);assert.equal(waits,1);assert.equal(r.body.selected.e08_exits,5)\n  let finish;calls=0\n  const shared=createReplayRequester(()=>{calls++;return new Promise(resolve=>finish=resolve)},async()=>{})\n  const a=shared('/same'),b=shared('/same')\n  assert.equal(calls,1);finish(res(200,{session:'2026-12-21'}))\n  assert.deepEqual(await a,await b)\n  let running=true;calls=0\n  const cancel=createReplayRequester(async()=>{calls++;return res(429,{detail:'E08_REPLAY_BUSY'})},async()=>{running=false})\n  assert.equal(await cancel('/old',()=>running),null);assert.equal(calls,1)\n  for(const [status,detail] of [[404,'NO_PRIMARY_RECORDED_SESSION'],[409,'NO_MATCHING_E08_20_20_LEDGER'],[429,'OTHER_LIMIT']]){\n    calls=0;const exact=createReplayRequester(async()=>{calls++;return res(status,{detail})},async()=>{})\n    const x=await exact('/history');assert.equal(x.status,status);assert.equal(x.body.detail,detail);assert.equal(calls,1)\n  }\n  calls=0;const exhausted=createReplayRequester(async()=>{calls++;return res(429,{detail:'E08_REPLAY_BUSY'})},async()=>{},2,0)\n  assert.equal((await exhausted('/history')).status,429);assert.equal(calls,3)\n  calls=0;const recover=createReplayRequester(async()=>{calls++;if(calls===1)throw Error('network');return res(200,{})},async()=>{})\n  await assert.rejects(recover('/history'),/network/);assert.equal((await recover('/history')).ok,true)\n  console.log('E08_REPLAY_BUSY_RETRY_REGRESSION_PASS: busy-then-success, shared request, cancellation, exact errors, bounded retry, network cleanup')\n}\nmain().catch(e=>{console.error(e);process.exitCode=1})\n"

BACKEND_PINS = {'hilega_e08_historical_primary_v1.py': '2bb99b2b01c3ccb96b5c5508c912302f0fac1e647c78a30daf10b612711a4f25', 'hilega_e08_shadow_api_v1.py': '704cf91f09612eba94b5ad0f05449921aa69be4d74df1ba7f212af9b9a49474b'}

def prepare(repo, report):
    front=repo/"frontend";source=front/"src"
    current=snapshot(source)
    for name,digest in PINS.items():
        need(current.get(name)==digest,"LIVE_FRONTEND_PIN_MISMATCH:"+name)
    for name,body in PAYLOAD.items():
        need(sha(body)==AFTER[name],"EMBEDDED_CANDIDATE_HASH_MISMATCH:"+name)
        if name not in PINS:
            need(name not in current and not (source/name).exists(),"NEW_SOURCE_ALREADY_EXISTS:"+name)
    candidate=dict(current);candidate.update(AFTER)
    out=report/"frontend";out.mkdir()
    shutil.copytree(source,out/"src")
    need(snapshot(out/"src")==current,"LIVE_SOURCE_CHANGED_DURING_COPY")
    configs={}
    for name in CONFIG:
        data=regular(front/name);configs[name]=sha(data);(out/name).write_bytes(data)
    if (front/"public").exists():
        snapshot(front/"public");shutil.copytree(front/"public",out/"public")
    for name,body in PAYLOAD.items():
        (out/"src"/name).write_bytes(body)
    need(snapshot(out/"src")==candidate,"CANDIDATE_SOURCE_TREE_MISMATCH")
    (out/"qualification-cases.cjs").write_bytes(CASES)
    (out/"qualification-runner.cjs").write_text(RUNNER)
    # Require the exact completed historical deployment and unchanged backend.
    receipt=json.loads(regular(Path.home()/"e08-historical-replay-cutover.gbfi1mrl/TRANSACTION.json"))
    need(receipt.get("phase")=="E08_HISTORICAL_REPLAY_DEPLOYMENT_PASS" and
         receipt.get("historical_api_verified") is True and receipt.get("broker_execution_enabled") is False,
         "CURRENT_HISTORICAL_RELEASE_NOT_VERIFIED")
    for name,digest in BACKEND_PINS.items():
        need(sha(regular(repo/"backend/market_lab"/name))==digest,"BACKEND_PIN_MISMATCH:"+name)
    health()
    npm=shutil.which("npm");node=shutil.which("node")
    need(npm and node,"NODE_OR_NPM_MISSING")
    env={k:os.environ[k] for k in ("HOME","PATH","LANG","LC_ALL","TMPDIR") if k in os.environ}
    for cmd in ([npm,"ci","--no-audit","--no-fund","--offline"],[node,"qualification-runner.cjs"],[npm,"run","build"]):
        subprocess.run(cmd,cwd=out,env=env,check=True,timeout=180)
    need(snapshot(out/"src")==candidate,"BUILD_SOURCE_CHANGED")
    need(snapshot(source)==current,"LIVE_SOURCE_CHANGED_DURING_BUILD")
    need(all(sha(regular(front/name))==digest for name,digest in configs.items()),"LIVE_CONFIG_CHANGED_DURING_BUILD")
    built=snapshot(out/"dist")
    need("index.html" in built,"BUILD_INDEX_MISSING")
    for rel in built:
        need(rel=="index.html" or re.fullmatch(r"assets/[A-Za-z0-9][A-Za-z0-9_.-]*-[A-Za-z0-9_-]{8,}\.(?:js|css)",rel),
             "UNEXPECTED_NONHASHED_BUILD_FILE:"+rel)
    index=regular(out/"dist"/"index.html")
    scripts=re.findall(rb'(?:src|href)="(/assets/[^"]+)"',index)
    need(scripts and all(x.decode()[1:] in built for x in scripts),"BUILD_INDEX_REFERENCES_MISSING_ASSETS")
    need(any(name.startswith("assets/hilegaHistoricalReplay-") and name.endswith(".js") for name in built),"HILEGA_HISTORICAL_UI_BUNDLE_MISSING")
    print("VM_HISTORICAL_REPLAY_BUSY_UI_QUALIFICATION_PASS",flush=True)
    return current,candidate,out/"dist",built,configs

def release(repo,report,current,candidate,build,assets,configs,apply):
    front=repo/"frontend";source=front/"src";dist=front/"dist";index=dist/"index.html"
    old_dist=snapshot(dist)
    need(all(sha(regular(repo/"backend/market_lab"/name))==digest for name,digest in BACKEND_PINS.items()),"BACKEND_CHANGED_AFTER_QUALIFICATION")
    old_index=regular(index);new_index=regular(build/"index.html")
    need(OLD_INDEX_ASSET.encode() in old_index and OLD_INDEX_ASSET in old_dist,"UNEXPECTED_CURRENT_LIVE_BUILD")
    for rel,digest in assets.items():
        if rel!="index.html":need(rel not in old_dist or old_dist[rel]==digest,"HASHED_ASSET_COLLISION:"+rel)
    before=service_snapshot()
    for unit in ("hilega-api.service","hilega-lifecycle-reference.service"):
        need(before[unit]["ActiveState"]=="active" and int(before[unit]["MainPID"])>0,"REQUIRED_SERVICE_NOT_RUNNING:"+unit)
    need((Path("/proc")/before["hilega-api.service"]["MainPID"]/"cwd").resolve()==repo,"API_WORKING_DIRECTORY_MISMATCH")
    health();need(get("/")==old_index,"LIVE_STATIC_INDEX_NOT_BOUND_TO_DISK")
    changes={"frontend/src/"+name for name in PAYLOAD}|{"frontend/dist/index.html"}
    changes.update("frontend/dist/"+rel for rel in assets if rel not in old_dist)
    reference,reference_sha=reference_manifest(repo,before,changes)
    print("LIVE_STATIC_BINDING_AND_REFERENCE_PINS_PASS",flush=True)
    old_sources={}
    backup=report/"previous-sources";backup.mkdir()
    for name in PAYLOAD:
        p=source/name
        if name in current:
            data=regular(p);mode=stat.S_IMODE(p.stat().st_mode)
            need(sha(data)==current[name],"SOURCE_CHANGED_BEFORE_BACKUP:"+name)
            (backup/name).write_bytes(data);old_sources[name]=(data,mode)
        else:
            need(not p.exists() and not p.is_symlink(),"NEW_SOURCE_PATH_APPEARED:"+name)
            old_sources[name]=(None,0o644)
    index_mode=stat.S_IMODE(index.stat().st_mode)
    (report/"previous-index.html").write_bytes(old_index)
    emit(report/"BEFORE.json",{"source_hashes":current,"candidate_hashes":candidate,"index_sha256":sha(old_index),"service_identity":before,
        "reference_manifest":str(reference),"reference_manifest_sha256":reference_sha,
        "previous_source_modes":{k:mode for k,(_,mode) in old_sources.items()},
        "previous_index_mode":index_mode,"old_dist":old_dist,"candidate_dist":assets})
    if not apply:
        print("E08_HISTORICAL_REPLAY_BUSY_UI_DEPLOYMENT_CHECK_PASS",flush=True)
        return
    need(snapshot(source)==current and snapshot(dist)==old_dist,"LIVE_FRONTEND_CHANGED_BEFORE_PUBLISH")
    need(all(sha(regular(front/k))==v for k,v in configs.items()),"LIVE_CONFIG_CHANGED_BEFORE_PUBLISH")
    need(service_snapshot()==before and sha(regular(reference))==reference_sha,"SERVICE_BINDING_CHANGED_BEFORE_PUBLISH")
    installed=set()
    print("===== PUBLISH QUALIFIED UI WITHOUT RESTARTS =====",flush=True)
    try:
        for rel,digest in assets.items():
            if rel=="index.html" or rel in old_dist:continue
            p=dist/rel
            need(not p.exists() and not p.is_symlink(),"ASSET_APPEARED:"+rel)
            data=regular(build/rel);need(sha(data)==digest,"BUILD_ASSET_CHANGED:"+rel)
            atomic(p,data,0o644)
        for rel,digest in assets.items():
            if rel!="index.html":need(sha(get("/"+rel))==digest,"ASSET_HTTP_MISMATCH:"+rel)
        need(snapshot(source)==current and regular(index)==old_index,"LIVE_SOURCE_OR_INDEX_CHANGED")
        need(service_snapshot()==before and sha(regular(reference))==reference_sha,"SERVICE_CHANGED_BEFORE_INDEX_SWITCH")
        for name,data in PAYLOAD.items():
            # Mark intent before atomic write so a failure after rename is rolled back.
            installed.add(name);atomic(source/name,data,old_sources[name][1])
        atomic(index,new_index,index_mode)
        need(get("/")==new_index,"NEW_INDEX_HTTP_MISMATCH")
        health()
        need(snapshot(source)==candidate,"LIVE_SOURCE_NOT_CANDIDATE")
        expected=dict(old_dist);expected.update(assets)
        need(snapshot(dist)==expected,"LIVE_DIST_NOT_EXPECTED")
        need(service_snapshot()==before,"PROTECTED_SERVICE_IDENTITY_CHANGED")
        need(sha(regular(reference))==reference_sha,"REFERENCE_MANIFEST_CHANGED")
        need(all(sha(regular(repo/"backend/market_lab"/name))==digest for name,digest in BACKEND_PINS.items()),"BACKEND_CHANGED_DURING_PUBLISH")
        result={"phase":"E08_HISTORICAL_REPLAY_BUSY_UI_DEPLOYMENT_PASS",
                "automatic_busy_retry":True,"duplicate_requests_coalesced":True,
                "changed_frontend_files":sorted(PAYLOAD),"static_http_verified":True,
                "protected_services_unchanged":True,"old_assets_preserved":True,
                "services_restarted":False,"backend_or_ledger_modified":False,
                "native_strategy_owner_mutation":False,"broker_execution_enabled_by_this_script":False,
                "browser_visual_verification_complete":False,"report_directory":str(report)}
        emit(report/"RESULT.json",result);print(json.dumps(result,indent=2),flush=True)
    except BaseException as exc:
        errors=[]
        for p,old,new,mode in [(index,old_index,new_index,index_mode)]+[(source/n,old_sources[n][0],PAYLOAD[n],old_sources[n][1]) for n in installed]:
            try:
                now=regular(p) if p.exists() else None
                if now==new:
                    if old is None:p.unlink()
                    else:atomic(p,old,mode)
                elif now!=old:raise RuntimeError("ROLLBACK_CONFLICT:"+str(p))
            except BaseException as err:errors.append(str(err))
        restored=False
        try:restored=snapshot(source)==current and regular(index)==old_index and get("/")==old_index
        except Exception:pass
        result={"phase":"E08_HISTORICAL_REPLAY_BUSY_UI_ROLLBACK" if restored and not errors else "ROLLBACK_REVIEW_REQUIRED",
                "previous_source_and_index_restored":restored,"cause":str(exc),"rollback_errors":errors,
                "old_and_new_hashed_assets_retained":True,"services_restarted":False}
        emit(report/"RESULT.json",result);print(json.dumps(result,indent=2),flush=True)
        raise

def main():
    ap=argparse.ArgumentParser(description=__doc__)
    mode=ap.add_mutually_exclusive_group(required=True)
    mode.add_argument("--check",action="store_true")
    mode.add_argument("--apply",action="store_true")
    args=ap.parse_args();os.umask(0o077)
    repo=Path.cwd().resolve()
    need(repo==Path.home()/"RB-ITOS-AI" and (repo/".git").exists(),"RUN_FROM_RB_ITOS_AI")
    os.environ["XDG_RUNTIME_DIR"]=f"/run/user/{os.getuid()}"
    os.environ["DBUS_SESSION_BUS_ADDRESS"]="unix:path="+os.environ["XDG_RUNTIME_DIR"]+"/bus"
    report=Path(tempfile.mkdtemp(prefix="e08-historical-replay-busy-ui.",dir=Path.home()))
    print("REPORT_DIRECTORY:",report,flush=True)
    lock=repo/".hilega-closed-rollout.lock"
    fd=os.open(lock,os.O_CREAT|os.O_RDWR|os.O_NOFOLLOW,0o600)
    with os.fdopen(fd,"r+") as guard:
        fcntl.flock(guard,fcntl.LOCK_EX|fcntl.LOCK_NB)
        print("===== ISOLATED FRONTEND QUALIFICATION =====",flush=True)
        current,candidate,build,assets,configs=prepare(repo,report)
        release(repo,report,current,candidate,build,assets,configs,args.apply)

if __name__=="__main__":
    try:main()
    except (RuntimeError,OSError,ValueError,subprocess.SubprocessError,URLError) as exc:
        print("DEPLOYMENT_STOPPED:",exc,file=sys.stderr,flush=True)
        sys.exit(1)
