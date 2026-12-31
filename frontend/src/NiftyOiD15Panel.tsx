import {useEffect,useState} from 'react'
type Position = {trade_id:string;side:string;strike:number;expiry:string;entry_at:string;entry_ltp:number;entry_spot:number;stop:number;target:number;entry_base:number;setup?:string;original_wall?:{strike:number};exit_at?:string;exit_reason?:string;exit_ltp?:number|null;itm_pnl?:number|null;be_armed?:boolean;last_sample_spot?:number;last_sample_ltp?:number|null;last_sample_at?:string}
type Decision={time:string;status:string;reason?:string|null;base?:number;spot?:number;pcr?:number;net_oi?:number;net_change?:number;signal?:{direction:string;score:number}|null;quadrant?:{quadrant:string};statuses?:Record<string,string>;recommendation?:{reason:string};wall?:{strike:number}}
type View={model:string;policy:string;session:string;status:string;available:boolean;fresh:boolean;observation_only:boolean;broker_execution_enabled:boolean;opening_base?:number;basket?:{base:number;pending:number;shifts:number}|null;latest?:Decision;positions:Record<string,Position|null>;trades:Position[];shifts:{time:string;old:number;new:number;verified_close:number}[];quote_age_seconds?:number}
const fmt=(x?:number|null)=>typeof x==='number'&&Number.isFinite(x)?x.toLocaleString('en-IN',{maximumFractionDigits:2}):'—'
const range=(x?:number)=>x==null?'—':fmt(x)+' / '+fmt(x+50)+' / '+fmt(x+100)
const ist=(t:string)=>new Date(t).toLocaleTimeString('en-IN',{timeZone:'Asia/Kolkata',hour12:false})
const names:Record<string,string>={E:'Row E · Adaptive',F:'Row F · Adaptive',BE30:'Row F BE30 · Adaptive'}
export default function NiftyOiD15Panel({sessionDate}:{sessionDate:string}){
  const [view,setView]=useState<View|null>(null)
  useEffect(()=>{
    let alive=true;let timer:number|undefined;let c:AbortController|undefined
    setView(null)
    const read=async()=>{
      c=new AbortController();const timeout=window.setTimeout(()=>c?.abort(),10000)
      try{const r=await fetch('/api/nifty-three-strike-oi/adaptive'+(sessionDate?'?session_date='+encodeURIComponent(sessionDate):''),{cache:'no-store',signal:c.signal});if(!r.ok)throw Error()
        const s:View=await r.json()
        const day=sessionDate||new Date().toLocaleDateString('sv-SE',{timeZone:'Asia/Kolkata'})
        if(s.model!=='NIFTY_OI_D15_FORWARD_V1'||s.policy!=='FCW_D15_2|LADDER|NONE'||s.session!==day||!s.observation_only||s.broker_execution_enabled!==false)throw Error()
        if(alive)setView(s)
      }catch{if(alive)setView(null)}finally{window.clearTimeout(timeout);if(alive)timer=window.setTimeout(read,5000)}
    };void read();return()=>{alive=false;c?.abort();window.clearTimeout(timer)}
  },[sessionDate])
  const v=view;const d=v?.latest;const b=v?.basket
  const live=!!v?.fresh&&!sessionDate
  return <section className="panel oi-card" style={{marginBottom:16}}>
    <h3>OI Strategy · Adaptive basket</h3>
    <div className="oi-pills"><span className="oi-pill oi-positive">FCW_D15_2 · Ladder PCR</span><span className={'oi-pill '+(live?'oi-positive':'oi-warning')}>{v?.status.replaceAll('_',' ')??'EVIDENCE UNAVAILABLE'}</span><span className="oi-pill">Shadow only · no broker execution</span></div>
    <div className="oi-kpis"><div><small>Opening basket</small><strong>{range(v?.opening_base)}</strong></div><div><small>Active basket</small><strong>{range(b?.base)}</strong></div><div><small>Shift confirmation</small><strong>{Math.abs(b?.pending??0)}/2 {b?.pending?(b.pending>0?'UP':'DOWN'):''}</strong></div><div><small>Recorded shifts</small><strong>{v?.shifts.length??0}</strong></div></div>
    <p>Automatic shift after two consecutive verified 3-minute closes beyond the basket by more than 15 points. Ladder PCR and original entry / exit rules retained; no fixed-wall hold filter.</p>
    {d&&<p>Last boundary {ist(d.time)} · Spot {fmt(d.spot)} · Ladder PCR {fmt(d.pcr)} · Net OI {fmt(d.net_oi==null?null:d.net_oi/100000)} L · Cricket {d.signal?.direction??'—'} {d.signal?.score??''} · {d.status} {d.reason??''}</p>}
    <div className="oi-scroll"><table><thead><tr><th>Strategy</th><th>Recorded status</th><th>Original setup / wall</th><th>Contract / entry</th><th>Spot SL / target</th><th>Sampled LTP / spot</th></tr></thead><tbody>{Object.keys(names).map(k=>{const p=v?.positions[k];return <tr key={k}><td>{names[k]}</td><td>{p?(live?'ACTIVE SHADOW':'RECORDED OPEN · NOT LIVE'):live?(d?.statuses?.[k]??'WAIT'):'NO LIVE CONFIRMATION'}</td><td>{p?.setup??'—'} {fmt(p?.original_wall?.strike)}</td><td>{p?<>{fmt(p.strike)} {p.side} · {p.expiry}<br/>{ist(p.entry_at)} · ₹{fmt(p.entry_ltp)} · spot {fmt(p.entry_spot)}</>:'—'}</td><td>{p?fmt(p.stop)+' / '+fmt(p.target):'—'} {k==='BE30'&&p?(p.be_armed?' · BE armed':' · BE not armed'):''}</td><td>{p&&p.last_sample_at&&live&&Date.now()-Date.parse(p.last_sample_at)>=0&&Date.now()-Date.parse(p.last_sample_at)<=25000?<>₹{fmt(p.last_sample_ltp)} / {fmt(p.last_sample_spot)}<br/> {ist(p.last_sample_at)}</>:'—'}</td></tr>})}</tbody></table></div>
    <details><summary>Basket shift history ({v?.shifts.length??0})</summary>{v?.shifts.map(x=><p key={x.time}>{ist(x.time)} · {range(x.old)} → {range(x.new)} · close {fmt(x.verified_close)}</p>)}</details>
    <details><summary>Recorded adaptive exits ({v?.trades.length??0})</summary><div className="oi-scroll"><table><thead><tr><th>Trade</th><th>Setup / wall</th><th>Entry / exit IST</th><th>Exit reason</th><th>Sampled P&amp;L</th></tr></thead><tbody>{v?.trades.map(p=><tr key={p.trade_id}><td>{fmt(p.strike)} {p.side} · {p.trade_id}</td><td>{p.setup} {fmt(p.original_wall?.strike)}</td><td>{ist(p.entry_at)} / {p.exit_at?ist(p.exit_at):'—'}</td><td>{p.exit_reason}</td><td>{p.itm_pnl==null?'UNPRICED':'₹'+fmt(p.itm_pnl)}</td></tr>)}</tbody></table></div></details>
    <small>Recorded shadow evidence only. Historical or stale data cannot confirm a new live entry. Legacy locked comparison is shown separately below.</small>
  </section>
}
