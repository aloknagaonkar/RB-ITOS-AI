import {useState} from 'react'
import {recordedMetrics,through,type RecordedView} from './hilegaRecordedReplaySummary'

const n=(v:number|null|undefined)=>v==null?'—':v===Infinity?'∞':v.toFixed(2)
const money=(v:number|null)=>v===null?'—':v.toLocaleString('en-IN',{style:'currency',currency:'INR'})
const time=(v:string)=>new Date(v).toLocaleTimeString('en-IN',{hour:'2-digit',minute:'2-digit',second:'2-digit',hour12:false,timeZone:'Asia/Kolkata'})
const ver=(v:string)=>v.match(/(?:^|-)\d+\.\d+\.\d+(?:-|$)/)?.[0].replace(/-/g,'')??v

export default function HilegaRecordedReplayCard({view,day,visibleUntil}:{view:RecordedView;day:string;visibleUntil?:string}){
  const [cursor,setCursor]=useState<number|null>(null)
  const combined=view.basis==='E08'
  const index=cursor===null?null:Math.min(cursor,view.checkpoints.length-1)
  const until=combined&&index!==null&&index>=0?view.checkpoints[index].decision_time:visibleUntil
  const trades=through(view.trades,until)
  const m=recordedMetrics(view.trades)
  const hasPrices=m.count>0||(!view.unpriced&&combined)
  const audit=combined?(index===null?view.checkpoints:view.checkpoints.slice(0,index+1)):[]
  return <section className="hime-performance" aria-label="Live recorded trade summary">
    <h4>HILEGA {ver(view.version)}{combined?' + E08 20/20':''} · {day} · Live Recorded</h4>
    <p className="hime-warning">{combined?'Verified recorded causal ledger; original shadow entries and exits.':'Original recorded native directional events only; no E08 replay or inferred route.'} Modeled NIFTY spot points × 65 (not option P&amp;L or broker fills). No fees/slippage.</p>
    {view.error?<p role="status">{view.error} No simulation or fabricated fills substituted.</p>:<>
      <div className="hime-meta">
        <span>Completed {m.count} priced</span><span>Wins / losses {m.wins} / {m.losses}{m.breakeven?' · Flat '+m.breakeven:''}</span><span>Win rate {m.winRate==null?'—':n(m.winRate)+'%'}</span><span>PF {n(m.profitFactor)}</span><span>Net spot points {hasPrices?n(m.net):'—'}</span><span>Modeled P&amp;L {money(hasPrices?m.pnl:null)}</span><span>Max closed-trade drawdown {money(hasPrices?m.drawdown:null)}</span>{combined&&<span>E08 exits {m.e08}</span>}{view.unpriced>0&&<span>Unpriced / unresolved exits {view.unpriced}</span>}
      </div>
      <p>Summary covers recorded priced exits for the selected session. Step mode limits the table to the selected candle boundary. {combined?(view.verified?'Strict session continuity verified.':'Strict full-session tape continuity was not certified.'):'Native recorded coverage may be partial; missing MFE is shown as —.'} Intrabar drawdown is not inferred.</p>
      {combined&&<div className="hime-controls"><button onClick={()=>setCursor(null)} aria-pressed={cursor===null}>Full session</button><button onClick={()=>setCursor(0)} disabled={!view.checkpoints.length} aria-pressed={cursor!==null}>Candle-by-candle</button>
      {index!==null&&index>=0&&<><button disabled={index===0} onClick={()=>setCursor(Math.max(0,index-1))}>Previous</button><button disabled={index>=view.checkpoints.length-1} onClick={()=>setCursor(Math.min(view.checkpoints.length-1,index+1))}>Next</button><span>{index+1}/{view.checkpoints.length} · {time(until!)} IST</span></>}</div>}
      <h4>Recorded completed trades{until?' · through '+time(until)+' IST':''}</h4>
      <div className="hime-performance-scroll"><table><thead><tr><th>Route</th><th>Side</th><th>Entry IST / spot</th><th>Exit IST / spot</th><th>Peak MFE</th><th>Spot points</th><th>Modeled ₹</th><th>Exit reason</th></tr></thead><tbody>
        {trades.map(t=><tr key={t.id}><td>{t.route}</td><td>{t.side}</td><td>{time(t.entryTime)} / {n(t.entry)}</td><td>{time(t.exitTime)} / {n(t.exit)}</td><td>{n(t.mfe)}</td><td className={t.points>=0?'hime-gain':'hime-loss'}>{n(t.points)}</td><td>{money(t.points*65)}</td><td>{t.reason}</td></tr>)}
        {!trades.length&&<tr><td colSpan={8}>No priced recorded completed trades at this checkpoint.</td></tr>}
      </tbody></table></div>
      {combined&&<><h4>3-minute decision audit</h4><div className="hime-performance-scroll"><table><thead><tr><th>Checkpoint IST</th><th>Spot close</th><th>CE checks</th><th>PE checks</th><th>Native owner before / after</th><th>Native events</th><th>Recorded E08 exits since previous boundary</th><th>Details</th></tr></thead><tbody>
        {audit.map((a,i)=>{
          const lower=i?Date.parse(audit[i-1].decision_time):-Infinity
          const exits=view.trades.filter(t=>t.reason.includes('E08_SPOT_TRAILING')&&Date.parse(t.exitTime)>lower&&Date.parse(t.exitTime)<=Date.parse(a.decision_time))
          const check=(s:string)=>a.entry_evaluation?.[s]?.selected_route??(a.entry_evaluation?.[s]?.blockers??[]).join(' · ')
          return <tr key={a.decision_time}><td>{time(a.decision_time)}</td><td>{typeof a.frame?.close==='number'?n(a.frame.close):'—'}</td><td>{check('CE')||'—'}</td><td>{check('PE')||'—'}</td><td>{a.owner_before??'NONE'} / {a.owner_after??'NONE'}</td><td>{Array.isArray(a.events)?a.events.map((e:any)=>[e.event,e.side,...(Array.isArray(e.reasons)?e.reasons:[])].join(' ')).join(' · ')||'—':'—'}</td><td>{exits.map(t=>time(t.exitTime)+' '+t.side+' @ '+n(t.exit)).join(' · ')||'—'}</td><td><details><summary>View checks</summary><pre style={{maxWidth:420,maxHeight:320,overflow:'auto'}}>{JSON.stringify(a,null,2)}</pre></details></td></tr>
        })}
        {!audit.length&&<tr><td colSpan={8}>No recorded decision audit checkpoints available.</td></tr>}
      </tbody></table></div></>}
    </>}
  </section>
}
