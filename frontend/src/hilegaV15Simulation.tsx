import {useState} from 'react'
import HilegaSimulatedEventAudit from './hilegaSimulatedEventAudit'

type Check={selected_route?:string|null;blockers?:string[]}
type Audit={decision_time:string;frame:Record<string,number|string|null>;owner_before?:string|null;owner_after?:string|null;entry_evaluation:Record<string,Check>;events:Array<{event:string;side:string;fill:number;reasons?:string[]}>;exit_evaluation?:unknown}
type Trade={trade_id:string;route_name:string;side:string;entry_time:string;exit_time:string;entry_price:number;exit_price:number;points:number;exit_reasons:string[];peak_positive_points:number}
export type Simulation={session_date:string;strategy_version:string;price_path:string;warning:string;summary:{trades:number;wins:number;losses:number;breakeven:number;win_rate_pct:number|null;profit_factor:number|null;net_points:number;modeled_net_inr_lot65:number;max_drawdown_intrabar_inr:number;e08_exits:number};trades:Trade[];audit:Audit[]}
const number=(v:number|null|undefined)=>v==null?'—':v.toFixed(2)
const rupees=(v:number)=>v.toLocaleString('en-IN',{style:'currency',currency:'INR'})
const time=(v:string)=>new Date(v).toLocaleTimeString('en-IN',{hour:'2-digit',minute:'2-digit',hour12:false,timeZone:'Asia/Kolkata'})
const check=(v:Check|undefined)=>(v?.selected_route??(v?.blockers??[]).join(' · '))||'—'

export default function HilegaV15Simulation({data}:{data:Simulation}){
  const [cursor,setCursor]=useState<number|null>(null)
  const s=data.summary
  const visible=cursor===null?data.audit:data.audit.slice(0,cursor+1)
  const trades=cursor===null?data.trades:data.trades.filter(t=>new Date(t.exit_time)<=new Date(data.audit[cursor].decision_time))
  return <section className="hime-performance">
    <h4>HILEGA V1.5.0 + E08 20/20 · {data.session_date} · {data.price_path}</h4>
    <p className="hime-warning">{data.warning} Historical simulation only — never recorded live evidence.</p>
    <div className="hime-meta"><span>Completed {s.trades}</span><span>Wins / losses {s.wins} / {s.losses}</span><span>Win rate {number(s.win_rate_pct)}%</span><span>PF {number(s.profit_factor)}</span><span>Net spot points {number(s.net_points)}</span><span>Modeled P&amp;L {rupees(s.modeled_net_inr_lot65)}</span><span>Max intrabar drawdown {rupees(s.max_drawdown_intrabar_inr)}</span><span>E08 exits {s.e08_exits}</span></div>
    <p>Summary covers the complete session. Step mode limits the tables to the selected candle boundary.</p>
    <div className="hime-controls"><button onClick={()=>setCursor(null)} aria-pressed={cursor===null}>Full session</button><button onClick={()=>setCursor(0)} disabled={!data.audit.length} aria-pressed={cursor!==null}>Candle-by-candle</button>
      {cursor!==null&&<><button disabled={cursor===0} onClick={()=>setCursor(Math.max(0,cursor-1))}>Previous</button><button disabled={cursor>=data.audit.length-1} onClick={()=>setCursor(Math.min(data.audit.length-1,cursor+1))}>Next</button><span>{cursor+1}/{data.audit.length} · {time(data.audit[cursor].decision_time)} IST</span></>}
    </div>
    <h4>Modeled completed trades</h4>
    <div className="hime-performance-scroll"><table><thead><tr><th>Route</th><th>Side</th><th>Entry IST / spot</th><th>Exit IST / spot</th><th>Peak MFE</th><th>Spot points</th><th>Modeled ₹</th><th>Exit reason</th></tr></thead><tbody>
    {trades.map(t=><tr key={t.trade_id}><td>{t.route_name}</td><td>{t.side}</td><td>{time(t.entry_time)} / {number(t.entry_price)}</td><td>{time(t.exit_time)} / {number(t.exit_price)}</td><td>{number(t.peak_positive_points)}</td><td className={t.points>=0?'hime-gain':'hime-loss'}>{number(t.points)}</td><td>{rupees(t.points*65)}</td><td>{t.exit_reasons.join(' · ')}</td></tr>)}
    {!trades.length&&<tr><td colSpan={8}>No completed trades at this checkpoint.</td></tr>}
    </tbody></table></div>
    <h4>3-minute decision audit</h4>
    <div className="hime-performance-scroll"><table><thead><tr><th>Checkpoint IST</th><th>Spot close</th><th>CE checks</th><th>PE checks</th><th>Native owner before / after</th><th>Native events</th><th>Modeled E08 exits since previous boundary</th><th>Details</th></tr></thead><tbody>
    {visible.map((a,i)=>{
      const exits=data.trades.filter(t=>t.exit_reasons.includes('E08_SPOT_TRAILING')&&t.exit_time<a.decision_time&&(!i||t.exit_time>=visible[i-1].decision_time))
      return <tr key={a.decision_time}><td>{time(a.decision_time)}</td><td>{typeof a.frame.close==='number'?number(a.frame.close):'—'}</td><td>{check(a.entry_evaluation.CE)}</td><td>{check(a.entry_evaluation.PE)}</td><td>{a.owner_before??'NONE'} / {a.owner_after??'NONE'}</td><td>{a.events.map(e=>[e.event,e.side,...(e.reasons??[])].join(' ')).join(' · ')||'—'}</td><td>{exits.map(t=>time(t.exit_time)+' '+t.side+' @ '+number(t.exit_price)).join(' · ')||'—'}</td><td><details><summary>View checks</summary><pre style={{maxWidth:420,maxHeight:320,overflow:'auto'}}>{JSON.stringify(a,null,2)}</pre></details></td></tr>
    })}
    </tbody></table></div>
    <HilegaSimulatedEventAudit data={data}/>
  </section>
}
