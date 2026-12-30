import {patternText,oiRoute,type EntryAttribution} from './niftyOiTradeAttribution'
const n=(v:any)=>typeof v==='number'&&Number.isFinite(v)?v.toLocaleString('en-IN',{maximumFractionDigits:2}):'Unavailable'
const l=(v:any)=>typeof v==='number'&&Number.isFinite(v)?n(v/100000)+' L':'Unavailable'
const word=(v:any)=>typeof v==='string'?v.replaceAll('_',' '):'Unavailable'
const tm=(v:any)=>typeof v==='string'&&Number.isFinite(Date.parse(v))?new Date(v).toLocaleTimeString('en-IN',{timeZone:'Asia/Kolkata',hour12:false})+' IST':'Unavailable'
const evidence=(s:string)=>({MATCHED_ENTRY_SNAPSHOT:'Matched original entry snapshot',RECONSTRUCTED_EXACT_RETRY:'Reconstructed from exact retry observation',RULE_DERIVED_FROM_RECORDED_ENTRY:'Rule-derived from recorded entry and original SL; snapshot detail not recovered',RECORDED_ENTRY_DECISION:'Recorded independent entry decision'} as Record<string,string>)[s]??'Unavailable'
export function EntryAudit({a,route,compact=false}:{a?:EntryAttribution|null;route:string;compact?:boolean}){
 if(!oiRoute(route))return <small>Independent HILEGA strategy</small>
 if(!a)return <small>Entry pattern evidence unavailable</small>
 const quadrant=a.quadrants?.traded??a.quadrants?.PE?.itm
 return <div style={{minWidth:compact?0:170,fontSize:'inherit'}}>
 <b style={{color:a.side==='CE'?'#8cddd0':'#f6a5ad'}}>{patternText(a)}</b>
 {compact&&<small style={{display:'block'}}>Entry spot {n(a.entry_spot)} · Original SL {n(a.original_stop)} · Target {a.target==null?'Trailing / no fixed target':n(a.target)}</small>}
 <details style={{marginTop:4}}><summary style={{cursor:'pointer'}}>Why this trade?</summary>
 <div style={{display:'grid',gap:3,marginTop:5,whiteSpace:'normal',minWidth:190}}>
 <small>{evidence(a.source)}</small>
 <small>Entry {tm(a.entry_time)} · Decision {tm(a.signal_time)} · Observation #{a.observation_id}</small>
 <small>{a.wall_type} {n(a.wall_level)} · Distance {n(a.wall_distance)} pts</small>
 <small>Wall OI {l(a.wall?.oi??a.wall?.oi_now)} · Change {l(a.wall?.change??a.wall?.oi_change)}</small>
 <small>Cricket {a.signal?.label??'Unavailable'} · PCR {n(a.pcr)} · Net OI {l(a.net_oi)}</small>
 <small>Verified 3m body: O {n(a.body?.open)} · C {n(a.body?.close)} · End {tm(a.body?.candle_end)}</small>
 <small>Traded ITM quadrant: {word(quadrant?.quadrant)}</small>
 {a.trigger_level!=null&&<small>{a.trigger_kind}: {n(a.trigger_level)} (separate from wall)</small>}
 <small>Original SL {n(a.original_stop)} · Target {a.target==null?'Trailing / no fixed target':n(a.target)}</small>
 {a.reason&&<small>{word(a.reason)}</small>}
 {a.gates&&Object.entries(a.gates).map(([k,v]:[string,any])=><small key={k}>{word(k)}: {typeof v==='boolean'?(v?'PASS':'FAIL'):word(v?.status)}</small>)}
 {a.wall_persistence&&<small>Fixed-wall OI fall 2/3: {a.wall_persistence.oi_fall_2of3===true?'PASS':'Unavailable / not passed'}</small>}
 </div></details>
 </div>
}
