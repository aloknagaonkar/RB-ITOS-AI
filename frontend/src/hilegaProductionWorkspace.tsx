import {useEffect,useRef,useState} from 'react'
import {startLivePolling} from './hilegaLivePolling'
import './hilegaProductionWorkspace.css'

type Snapshot={broker_execution_port?:any;durable_execution?:any;allocation?:any;bridge_health?:any;broker_observation?:any;model:string;workspace_mode:string;source:string;label:string;generated_at:string;control:any;
 production_execution_enabled:boolean;strategy_worker_controlled:boolean;configuration:any;policy_id:string;strategy_version:string;
 readiness_checks:any[];positions:any[];orders:any[];closed_trades:any[];events:any[];last_reconciled_at?:string}
const money=(v:any)=>v===null||v===undefined?'Unavailable':Number(v).toLocaleString('en-IN',{style:'currency',currency:'INR'})
const fmt=(v:any)=>v===null||v===undefined?'—':String(v)
function requestId(){
 const a=crypto.getRandomValues(new Uint8Array(16));a[6]=(a[6]&15)|64;a[8]=(a[8]&63)|128
 const s=Array.from(a,x=>x.toString(16).padStart(2,'0')).join('')
 return `${s.slice(0,8)}-${s.slice(8,12)}-${s.slice(12,16)}-${s.slice(16,20)}-${s.slice(20)}`
}
async function call(token:string,body?:any,signal?:AbortSignal){
 const c=new AbortController();const abort=()=>c.abort();signal?.addEventListener('abort',abort,{once:true})
 const timer=window.setTimeout(abort,8000)
 try{
  const r=await fetch('/api/hilega-production/'+(body?'commands':'status'),{method:body?'POST':'GET',
   headers:{Authorization:'Bearer '+token,...(body?{'Content-Type':'application/json'}:{})},
   body:body?JSON.stringify(body):undefined,signal:c.signal,cache:'no-store'})
  const value=await r.json()
  if(!r.ok)throw new Error(typeof value.detail==='string'?value.detail:`Request failed (${r.status})`)
  return value
 }catch(e){if(c.signal.aborted)throw new Error(body?'Command acknowledgement unavailable. Check server state; do not assume it succeeded.':'Display connection timed out. Server controls are unaffected.');throw e}
 finally{window.clearTimeout(timer);signal?.removeEventListener('abort',abort)}
}
type PreviewRow = {
 offset:number
 instrument_key?:string|null
 lot_size?:number|null
 strike:number
 signal_premium:number|null
 ltp:number|null
 bid:number|null
 ask:number|null
 points:number|null
 quote_at:string|null
}
type Preview = {
 action:string
 sandbox_action?:string
 side:'CE'|'PE'|null
 expiry?:string
 signal_at?:string
 action_at?:string|null
 manual_buy_enabled?:boolean
 sandbox_buy_enabled?:boolean
 signalOnly?:boolean
 rows:PreviewRow[]
}

const quoteFields = ['ltp','ask','points'] as const
type QuoteField = typeof quoteFields[number]
type DisplayQuote = {value:number;at:string}
type PreviewDisplay = {
 preview:Preview
 ladder:PreviewRow[]
 quotes:Record<string,Partial<Record<QuoteField,DisplayQuote>>>
}
const strikeKey=(row:PreviewRow)=>row.instrument_key??String(row.strike)

function updatePreviewDisplay(previous:PreviewDisplay|null, preview:Preview):PreviewDisplay {
 const sameSignal=previous!==null&&!!preview.signal_at&&!!preview.side&&
  previous.preview.signal_at===preview.signal_at&&previous.preview.side===preview.side&&
  previous.preview.expiry===preview.expiry
 const ladder=preview.rows.length||!sameSignal?preview.rows:previous.ladder
 const quotes:PreviewDisplay['quotes']={}
 for(const row of ladder){
  const key=strikeKey(row)
  const fields={...(sameSignal?previous.quotes[key]:undefined)}
  const at=preview.rows.length?row.quote_at:null
  if(at&&Number.isFinite(Date.parse(at))){
   for(const field of quoteFields){
    const value=row[field]
    const prior=fields[field]
    if(typeof value==='number'&&Number.isFinite(value)&&(!prior||Date.parse(at)>=Date.parse(prior.at))){
     fields[field]={value,at}
    }
   }
  }
  quotes[key]=fields
 }
 return {preview,ladder,quotes}
}

type BuyTicket = {
 environment:"LIVE"|"SANDBOX"
 id:string
 strike:number
 side:string
 expiry:string
 lots:number
 reviewed_at:string
 estimated_debit:string
 signal_at:string
 offset:number
 preflight?:{ready:boolean;blocker:string|null}
 order:{quantity:number;price:number;instrument_token:string}
}

function ManualTradePreview({clock,token,sandbox=false}:{clock:number;token:string;sandbox?:boolean}){
 const title=sandbox?'Sandbox Trade Preview':'Manual Trade Preview'
 const [display,setDisplay]=useState<PreviewDisplay|null>(null)
 const preview=display?.preview??null
 const [previewError,setPreviewError]=useState('')
 const failed=!!previewError
 const [buyPending,setBuyPending]=useState(false)
 const [lots,setLots]=useState(1)
 const [buyMessage,setBuyMessage]=useState('')
 const [sandboxFeedbackKey,setSandboxFeedbackKey]=useState<string|null>(null)
 const [checking,setChecking]=useState(false)
 const [autoError,setAutoError]=useState('')
 const [ladderReview,setLadderReview]=useState<{
  signal_at:string;lots:number;rows:Record<string,{ticket:BuyTicket|null;blocker:string|null}>
 }|null>(null)
 const canPreflight=useRef(false)
 const submitting=useRef(false)
 async function confirmBuy(body:object, selected?:{instrumentKey:string;offset:number;signalAt:string;lots:number}){
  if(submitting.current)return
  submitting.current=true
  setBuyPending(true)
  setSandboxFeedbackKey(selected?.instrumentKey??null)
  setBuyMessage(selected?'Preparing Sandbox order…':'')
  try{
   if(selected){
    const reviewed=await fetch('/api/hilega-production/manual-sandbox-buy/review-ladder',{
     method:'POST',headers:{Authorization:'Bearer '+token,'Content-Type':'application/json'},
     signal:AbortSignal.timeout(30000),
     body:JSON.stringify({signal_at:selected.signalAt,lots:selected.lots}),
    }).then(async response=>({ok:response.ok,result:await response.json()}))
     .catch(()=>null)
    if(!reviewed?.ok){
     const detail=reviewed?.result?.detail
     setBuyMessage(typeof detail==='string'?detail.replaceAll('_',' '):'Sandbox order unavailable. No order was submitted.')
     return
    }
    const row=reviewed.result.rows?.[selected.offset]
    const ticket:BuyTicket|undefined=row?.ticket
    if(reviewed.result.signal_at!==selected.signalAt||reviewed.result.lots!==selected.lots||
       !ticket||ticket.environment!=='SANDBOX'||ticket.lots!==selected.lots||
       ticket.order.instrument_token!==selected.instrumentKey||ticket.preflight?.ready!==true){
     setBuyMessage(typeof row?.blocker==='string'?row.blocker.replaceAll('_',' '):'Selected Sandbox contract unavailable. No order was submitted.')
     return
    }
    body={ticket_id:ticket.id,confirmation:'CONFIRM_SANDBOX_BUY'}
    setBuyMessage('Submitting Sandbox order…')
   }
   const response=await fetch('/api/hilega-production/'+(sandbox?'manual-sandbox-buy':'manual-buy')+'/confirm',{
    method:'POST',headers:{Authorization:'Bearer '+token,'Content-Type':'application/json'},
    body:JSON.stringify(body),signal:AbortSignal.timeout(20000),
   })
   const result=await response.json()
   if(!response.ok){
    if(response.status>=500)throw new Error()
    setBuyMessage(typeof result.detail==='string'?result.detail.replaceAll('_',' '):'Order check failed.')
   }else if(result.status==='ACKNOWLEDGED_NOT_FILLED'){
    setBuyMessage((sandbox?'Upstox Sandbox':'Upstox')+' accepted order '+result.order_id+'. Fill unconfirmed.')
   }else{
    setBuyMessage('Submission outcome unresolved. Check the order book for the selected environment before trying again.')
   }
  }catch{
   setBuyMessage('Submission outcome unresolved. Check the order book for the selected environment before trying again.')
  }finally{
   setLadderReview(null)
   submitting.current=false
   setBuyPending(false)
  }
 }
 useEffect(()=>{
  setDisplay(null)
  setPreviewError('')
  setLadderReview(null)
  const controller=new AbortController()
  async function fetchInitialSignal(){
   try{
    const response=await fetch('/api/hilega-production/manual-trade-preview?signal_only=true',{
     headers:{Authorization:'Bearer '+token},
     signal:AbortSignal.any([controller.signal,AbortSignal.timeout(25000)]),cache:'no-store',
    })
    if(!response.ok)return
    const value:Preview=await response.json()
    if(!controller.signal.aborted){
     setDisplay(previous=>previous??updatePreviewDisplay(null,{...value,rows:[],signalOnly:true}))
    }
   }catch{
    // The full preview reports connection errors.
   }
  }
  let firstPoll=true
  const stop=startLivePolling(async()=>{
   if(firstPoll){
    firstPoll=false
    void fetchInitialSignal()
   }
   const deadline=AbortSignal.timeout(30000)
   try{
    const response=await fetch('/api/hilega-production/manual-trade-preview',{
     headers:{Authorization:'Bearer '+token},
     signal:AbortSignal.any([controller.signal,deadline]),cache:'no-store',
    })
    if(response.status===401||response.status===403)throw new Error('Workspace access denied. Reconnect with the workspace control key.')
    if(!response.ok)throw new Error(`Trade preview returned HTTP ${response.status}.`)
    const value:Preview=await response.json()
    if(!controller.signal.aborted){setDisplay(previous=>updatePreviewDisplay(previous,value));setPreviewError('')}
   }catch(error){
    if(!controller.signal.aborted)setPreviewError(deadline.aborted?'Trade preview timed out. Retrying…':
     error instanceof Error?error.message:'Trade preview unavailable. Retrying…')
   }
  },2000)
  return()=>{controller.abort();stop()}
 },[token])

 const orderEnabled=sandbox?preview?.sandbox_buy_enabled:preview?.manual_buy_enabled
 const age=(value?:string|null)=>value?clock-Date.parse(value):Infinity
 const fresh=(row:PreviewRow)=>!failed&&age(row.quote_at)>=0&&age(row.quote_at)<=10000
 const atm=preview?.rows.find(row=>row.offset===0)
 const actionAge=age(preview?.action_at)
 const candidate=sandbox?(preview?.sandbox_action??preview?.action):preview?.action
 const activeBuy=candidate?.startsWith('BUY ')
 const action=!failed&&actionAge>=0&&(activeBuy||(atm&&fresh(atm)&&actionAge<=120000))?candidate:'WAIT'
 const signalAt=preview?.signalOnly?undefined:preview?.signal_at
 useEffect(()=>{
  canPreflight.current=!!orderEnabled&&!failed&&!!action?.startsWith('BUY ')&&
   !!preview?.rows.some(row=>row.ask&&fresh(row))
 })
 useEffect(()=>{
  setLadderReview(null)
  setChecking(false)
  setAutoError('')
  if(sandbox||!signalAt||!orderEnabled||buyPending)return
  const controller=new AbortController()
  const stop=startLivePolling(async()=>{
   if(!canPreflight.current||submitting.current||controller.signal.aborted)return
   setChecking(true)
   const deadline=AbortSignal.timeout(30000)
   try{
    const response=await fetch('/api/hilega-production/'+(sandbox?'manual-sandbox-buy':'manual-buy')+'/review-ladder',{
     method:'POST',
     headers:{Authorization:'Bearer '+token,'Content-Type':'application/json'},
     signal:AbortSignal.any([controller.signal,deadline]),
     body:JSON.stringify({signal_at:signalAt,lots}),
    })
    const result=await response.json()
    if(controller.signal.aborted||submitting.current)return
    if(!response.ok)throw new Error(typeof result.detail==='string'?result.detail.replaceAll('_',' '):'Order checks unavailable.')
    if(result.signal_at!==signalAt||result.lots!==lots)throw new Error('Unexpected order checks.')
    setLadderReview(result)
    setAutoError('')
   }catch(error){
    if(!controller.signal.aborted){
     setLadderReview(null)
     setAutoError(deadline.aborted?'Order checks timed out. Retrying…':
      error instanceof Error?error.message:'Order checks unavailable.')
    }
   }finally{
    if(!controller.signal.aborted)setChecking(false)
   }
  },8000)
  return()=>{controller.abort();stop()}
 },[sandbox,signalAt,orderEnabled,lots,token,buyPending])
 const signalTime=preview?.signal_at?new Date(preview.signal_at).toLocaleTimeString('en-IN',{
  timeZone:'Asia/Kolkata',hour12:false,
 }):'—'
 return <section className="up-panel" aria-label={title}>
  <h2>{title}</h2>
  <p role="status"><strong>{failed?'Unavailable':preview?action:'Loading…'}</strong>
   {preview?.side&&<> · {preview.side} · Expiry {preview.expiry} · Entry signal {signalTime} IST</>}
  </p>
  {failed?<p role="alert">{previewError}</p>:preview?.signalOnly&&preview.side?<p>Loading strike quotes…</p>:preview&&!preview.side?<p>No confirmed entry this session.</p>:preview&&!display?.ladder.length&&<p>Strike ladder unavailable.</p>}
  {preview&&!failed&&<p>{sandbox?(orderEnabled?'Confirmed orders go to Upstox Sandbox and use no real funds.':'Sandbox Buy is unavailable. Check the sandbox token.'):(orderEnabled?'Manual Buy submits one live intraday limit order after confirmation.':'Manual Buy is disabled.')}</p>}
  {orderEnabled&&<label>Lots{' '}
   <select value={lots} disabled={buyPending} onChange={event=>setLots(Number(event.target.value))}>
    <option value={1}>1</option>
    <option value={2}>2</option>
   </select>
  </label>}
  <p role="status" aria-live="polite">{buyMessage}</p>
  {orderEnabled&&autoError&&<p role="status">{autoError}</p>}
  {!!display?.ladder.length&&preview&&<div className="up-scroll"><table><thead><tr>
   <th>Strike</th><th>Signal premium</th><th>LTP</th><th>Est. premium ({lots} {lots===1?'lot':'lots'}, excl. fees)</th><th>Points since signal</th><th>Quote freshness</th>{orderEnabled&&<th>Order</th>}
  </tr></thead><tbody>{display.ladder.map(row=>{
   const key=strikeKey(row)
   const current=preview.rows.find(candidate=>strikeKey(candidate)===key)
   const live=!!current&&fresh(current)
   const quotes=display.quotes[key]??{}
   const savedTimes=quoteFields.flatMap(field=>quotes[field]?[Date.parse(quotes[field].at)]:[])
   const lastAt=savedTimes.length?new Date(Math.max(...savedTimes)).toISOString():null
   const retained=quoteFields.some(field=>quotes[field]&&(!live||current?.[field]==null||
    quotes[field]?.at!==current.quote_at))
   const displayValue=(field:QuoteField, multiplier=1)=>{
    const quote=quotes[field]
    if(!quote)return 'Unavailable'
    const stale=!live||current?.[field]==null||quote.at!==current.quote_at
    const value=field==='points'?`${quote.value>0?'+':''}${quote.value.toFixed(2)}`:money(quote.value*multiplier)
    return <span title={stale?`Last received ${new Date(quote.at).toLocaleTimeString('en-IN',{timeZone:'Asia/Kolkata'})} IST`:undefined}>
     {value}{stale&&<small> · Last</small>}
    </span>
   }
   const sandboxReady=!!signalAt&&!!row.instrument_key&&live&&!!current?.ask&&
    !!action?.startsWith('BUY ')&&!buyPending
   const result=ladderReview?.signal_at===signalAt&&ladderReview?.lots===lots?ladderReview?.rows[row.offset]:undefined
   const order=result?.ticket
   const orderAge=age(order?.reviewed_at)
   const ready=!!order&&order.environment===(sandbox?'SANDBOX':'LIVE')&&order.preflight?.ready===true&&orderAge>=0&&orderAge<=45000&&
    !!live&&!!current?.ask&&order.order.instrument_token===current.instrument_key&&order.order.price===current.ask&&
    !!action?.startsWith('BUY ')&&!buyPending
   const blocker=ready?'Ready':buyPending?'Submitting order…':autoError?'See order checks above':
    !action?.startsWith('BUY ')?'Waiting for a Buy signal':!live||!current?.ask?'Waiting for a fresh ask':
    result?.blocker?.replaceAll('_',' ')??(checking?'Checking…':order?'Waiting for a matching review':'Waiting for checks')
   return <tr key={key}>
    <td>{row.strike} {preview.side} {row.offset===0&&<strong>ATM</strong>}</td>
    <td>{money(row.signal_premium)}</td><td>{displayValue('ltp')}</td>
    <td>{row.lot_size?displayValue('ask',row.lot_size*lots):'Unavailable'}</td>
    <td>{displayValue('points')}</td>
    <td>{retained&&lastAt?`Last received · ${Math.max(0,age(lastAt)/1000).toFixed(1)}s old`:
     live?`${(age(current.quote_at)/1000).toFixed(1)}s old`:'STALE / UNAVAILABLE'}</td>
    {orderEnabled&&<td>
     {sandbox?<><button type="button" className="up-confirm-ready"
      style={{opacity:1}} disabled={!sandboxReady}
      aria-label={`Sandbox Buy ${row.strike} ${preview.side}`}
      onClick={()=>{
       if(!sandboxReady||!signalAt||!row.instrument_key)return
       void confirmBuy({}, {instrumentKey:row.instrument_key,offset:row.offset,signalAt,lots})
      }}>{buyPending&&sandboxFeedbackKey===row.instrument_key?'Buying…':'Sandbox Buy'}</button>
      {sandboxFeedbackKey===row.instrument_key&&buyMessage&&<div>{buyMessage}</div>}
      {!sandboxReady&&!buyPending&&<div>{
       !action?.startsWith('BUY ') ? 'Waiting for a Buy signal' :
       !live||!current?.ask ? 'Waiting for a fresh quote' : 'Contract unavailable'
      }</div>}</>:<>
     {order&&<div>{order.lots} {order.lots===1?'lot':'lots'} · Qty {order.order.quantity} · Limit {money(order.order.price)} · Est. debit {money(order.estimated_debit)}</div>}
     <button className={ready?'up-confirm-ready':undefined} disabled={!ready}
      aria-label={`Confirm ${sandbox?'Sandbox':'Live'} Buy ${row.strike} ${preview.side}`}
      onClick={()=>{if(ready&&order)void confirmBuy({ticket_id:order.id,confirmation:sandbox?'CONFIRM_SANDBOX_BUY':'CONFIRM_BUY'})}}>Confirm {sandbox?'Sandbox':'Live'} Buy</button>
     <div>{blocker}</div></>}
    </td>}
   </tr>
  })}</tbody></table></div>}
 </section>
}

type SandboxOrder = {
 id:string
 order_id:string|null
 strike:number
 side:string
 expiry:string
 quantity:number
 submission_status:string
 broker_status:string|null
 filled_quantity:number|null
 average_price:number|null
 verification:string
}

function SandboxOrders({token}:{token:string}){
 const [orders,setOrders]=useState<SandboxOrder[]|null>(null)
 const [pending,setPending]=useState(false)
 const [error,setError]=useState('')
 async function refresh(){
  setPending(true)
  setError('')
  setOrders(null)
  try{
   const response=await fetch('/api/hilega-production/manual-sandbox-buy/orders',{
    headers:{Authorization:'Bearer '+token},signal:AbortSignal.timeout(15000),cache:'no-store',
   })
   if(!response.ok)throw new Error()
   const value=await response.json()
   setOrders(value.orders)
  }catch{setError('Sandbox order status is unavailable.')}
  finally{setPending(false)}
 }
 return <section className="up-panel">
  <h2>Sandbox manual orders &amp; fills</h2>
  <button disabled={pending} onClick={()=>void refresh()}>{pending?'Checking Sandbox…':'Refresh Sandbox orders'}</button>
  {error&&<p role="status">{error}</p>}
  {orders?.length===0&&<p>No submitted manual Sandbox Buy orders.</p>}
  {!!orders?.length&&<div className="up-scroll"><table><thead><tr>
   <th>Contract</th><th>Sandbox order ID</th><th>Status</th><th>Filled / requested</th><th>Average fill</th>
  </tr></thead><tbody>{orders.map(order=><tr key={order.id}>
   <td>{order.strike} {order.side} · {order.expiry}</td><td>{fmt(order.order_id)}</td>
   <td>{order.broker_status??order.submission_status}{order.verification!=='VERIFIED'&&' · Fill unverified'}</td>
   <td>{fmt(order.filled_quantity)} / {order.quantity}</td><td>{money(order.average_price)}</td>
  </tr>)}</tbody></table></div>}
 </section>
}

type SandboxTrade = {
 id:string
 strike:number
 side:string
 expiry:string
 status:string
 remaining?:number
 average_entry?:number
 average_exit?:number
 bid?:number
 realised_gross?:number
 unrealised_gross?:number
 can_exit:boolean
}
type SandboxExit = {id:string;strike:number;side:string;expiry:string;order:{quantity:number;price:number}}

function SandboxTradeView({token,section}:{token:string;section:string}){
 const [trades,setTrades]=useState<SandboxTrade[]|null>(null)
 const [ticket,setTicket]=useState<SandboxExit|null>(null)
 const [pending,setPending]=useState(false)
 const [message,setMessage]=useState('')
 async function request(step:'trades'|'review'|'confirm', body?:object){
  setPending(true)
  setMessage('')
  try{
   const response=await fetch('/api/hilega-production/manual-sandbox-sell/'+step,{
    method:body?'POST':'GET',
    headers:{Authorization:'Bearer '+token,...(body?{'Content-Type':'application/json'}:{})},
    body:body?JSON.stringify(body):undefined,signal:AbortSignal.timeout(20000),cache:'no-store',
   })
   const result=await response.json()
   if(!response.ok)throw new Error(response.status<500&&typeof result.detail==='string'?result.detail.replaceAll('_',' '):'Request unavailable.')
   if(step==='trades')setTrades(result.trades)
   if(step==='review')setTicket(result)
   if(step==='confirm'){
    setTrades(null)
    setMessage(result.order_id?'Sandbox accepted exit '+result.order_id+'. Refresh to verify fills.':'Sandbox exit outcome unresolved. Reconcile before retrying.')
   }
  }catch(error){
   if(step==='trades'||step==='confirm')setTrades(null)
   setMessage(step==='confirm'?'Sandbox exit: '+(error as Error).message+' Refresh to verify status.':(error as Error).message)
  }finally{
   if(step==='confirm')setTicket(null)
   setPending(false)
  }
 }
 const visible=trades?.filter(trade=>section==='Closed trades'?trade.status==='CLOSED':
  section==='Active positions'?trade.status!=='CLOSED':true)
 return <section className="up-panel">
  <h2>Sandbox {section}</h2>
  <p>Based on the five most recent manual Sandbox Buy orders. P&amp;L excludes charges.</p>
  <button disabled={pending||!!ticket} onClick={()=>void request('trades')}>{pending?'Checking Sandbox…':'Refresh Sandbox trades'}</button>
  {message&&<p role="status">{message}</p>}
  {ticket&&<section className="up-panel" aria-label="Review Sandbox Sell">
   <h3>Review Sandbox Sell</h3>
   <p>{ticket.strike} {ticket.side} · Expiry {ticket.expiry} · Quantity {ticket.order.quantity} · Limit {money(ticket.order.price)}</p>
   <button disabled={pending} onClick={()=>void request('confirm',{ticket_id:ticket.id,confirmation:'CONFIRM_SANDBOX_SELL'})}>Confirm Sandbox Sell</button>
   <button disabled={pending} onClick={()=>setTicket(null)}>Cancel review</button>
  </section>}
  {visible?.length===0&&<p>No matching trades in the recent Sandbox orders.</p>}
  {!!visible?.length&&<div className="up-scroll"><table><thead><tr>
   <th>Contract</th><th>Status</th><th>Remaining</th><th>Average entry</th><th>Average exit</th><th>Bid at refresh</th>
   <th>Realised gross</th><th>Unrealised gross</th>{section==='Active positions'&&<th>Exit</th>}
  </tr></thead><tbody>{visible.map(trade=><tr key={trade.id}>
   <td>{trade.strike} {trade.side} · {trade.expiry}</td><td>{trade.status.replaceAll('_',' ')}</td>
   <td>{fmt(trade.remaining)}</td><td>{money(trade.average_entry)}</td><td>{money(trade.average_exit)}</td>
   <td>{money(trade.bid)}</td><td>{money(trade.realised_gross)}</td><td>{money(trade.unrealised_gross)}</td>
   {section==='Active positions'&&<td><button disabled={!trade.can_exit||pending||!!ticket}
    onClick={()=>void request('review',{trade_id:trade.id})}>Review Sandbox Sell</button></td>}
  </tr>)}</tbody></table></div>}
 </section>
}

const tradingModes = ['Automated Live Trading','Manual Live Trading','Sandbox Trading'] as const
type TradingMode = typeof tradingModes[number]
const manualSections = ['Trade Preview','Orders & fills','Active positions','Closed trades','P&L'] as const

function ManualTradingMode({sandbox,clock,token}:{sandbox:boolean;clock:number;token:string}){
 const [section,setSection]=useState<typeof manualSections[number]>('Trade Preview')
 const label=sandbox?'Sandbox':'Manual Live'
 return <>
  <nav className="up-tabs" aria-label={label+' functions'}>{manualSections.map(name=>
   <button key={name} aria-pressed={section===name} onClick={()=>setSection(name)}>{name}</button>
  )}</nav>
  {section==='Trade Preview'&&<ManualTradePreview clock={clock} token={token} sandbox={sandbox}/>}
  {section==='Orders & fills'&&(sandbox?<SandboxOrders token={token}/>:<section className="up-panel">
   <h2>Manual Live orders &amp; fills</h2><p>Check the Upstox live order book for order status and fills. Dashboard reconciliation is pending.</p>
  </section>)}
  {sandbox&&(section==='Active positions'||section==='Closed trades'||section==='P&L')&&<SandboxTradeView key={section} token={token} section={section}/>}
  {(!sandbox&&(section==='Closed trades'||section==='Active positions'||section==='P&L'))&&<section className="up-panel">
   <h2>{label} {section}</h2>
   <p>{section==='P&L'?'Realised and unrealised P&L are unavailable until entry and exit fills are linked.':'Broker position and exit reconciliation are pending.'}</p>
  </section>}
 </>
}

export default function HilegaProductionWorkspace({onOpenStrategy}:{onOpenStrategy:()=>void}){
 const [draft,setDraft]=useState(''),[token,setToken]=useState(''),[data,setData]=useState<Snapshot|null>(null)
 const [error,setError]=useState(''),[busy,setBusy]=useState(false),[received,setReceived]=useState(0),[clock,setClock]=useState(Date.now())
 const [mode,setMode]=useState<TradingMode>('Manual Live Trading')
 const [tab,setTab]=useState('Overview'),[message,setMessage]=useState('')
 useEffect(()=>{const t=window.setInterval(()=>setClock(Date.now()),1000);return()=>window.clearInterval(t)},[])
 useEffect(()=>{
  if(!token||mode!=='Automated Live Trading')return
  let active=true;const controller=new AbortController()
  const stop=startLivePolling(async()=>{
   try{const value=await call(token,undefined,controller.signal)
    if(value.model!=='HILEGA_PRODUCTION_WORKSPACE_V1')throw new Error('Unexpected workspace response')
    if(active){setData(previous=>previous?.control&&value.control&&previous.control.version>value.control.version?previous:value);setReceived(Date.now());setError('')}
   }catch(e){if(active)setError((e as Error).message)}
  },2000)
  return()=>{active=false;controller.abort();stop()}
 },[token,mode])
 const stale=!!error||!received||clock-received>10000
 const broker=data?.broker_observation
 const brokerFresh=!!broker&&!stale&&broker.status==='LIVE_READ_ONLY'&&Number.isFinite(Date.parse(broker.generated_at))&&clock-Date.parse(broker.generated_at)>=0&&clock-Date.parse(broker.generated_at)<=90000
 const bridgeHealth=data?.bridge_health
 const allocation=data?.allocation
 const allocationReady=!allocation?.required||allocation?.ready===true
 const bridgeReady=!bridgeHealth?.required||bridgeHealth?.healthy===true
 const sim=data?.workspace_mode==='SIMULATION_ONLY'
 const durable=data?.durable_execution
 const stopPending=durable?.stop_requested===true
 const canCommand=sim&&!stale&&!busy
 const action=async(name:string,positionId?:string)=>{
  if(!data||busy||!sim||(!['pause','flatten'].includes(name)&&stale))return
  if(['exit','flatten'].includes(name)&&!window.confirm('SIMULATION ONLY: '+(name==='exit'?'exit selected simulated position?':'flatten simulated positions and pause?')))return
  setBusy(true);setMessage('Awaiting backend acknowledgement…')
  try{
   const value=await call(token,{action:name,request_id:requestId(),expected_version:data.control?.version,
    session_date:data.control?.session_date,position_id:positionId??null,confirmation:'SIMULATION_ONLY'})
   setData(previous=>previous?.control&&value.snapshot.control&&previous.control.version>value.snapshot.control.version?previous:value.snapshot);setReceived(Date.now());setError('');setMessage('Backend acknowledged: '+value.snapshot.label)
  }catch(e){setMessage('Command not confirmed: '+(e as Error).message)}finally{setBusy(false)}
 }
 return <div className="up-production">
  <nav className="up-tabs" aria-label="Trading mode">{tradingModes.map(name=>
   <button key={name} aria-pressed={mode===name} onClick={()=>setMode(name)}>{name}</button>
  )}</nav>
  {mode==='Automated Live Trading'&&<div className="up-warning"><strong>AUTOMATED LIVE SUBMISSION DISABLED</strong>
   <p>Preparation and simulator controls are available below.</p></div>}
  <div className="up-auth">
   <label>Workspace control key<input type="password" autoComplete="off" value={draft} onChange={e=>setDraft(e.target.value)} placeholder="Enter locally configured control key"/></label>
   <button disabled={!draft||busy} onClick={()=>{setToken(draft);setDraft('');setData(null);setReceived(0);setError('')}}>Connect</button>
   {token&&<button onClick={()=>{setToken('');setData(null);setReceived(0);setMessage('')}}>Disconnect display</button>}
   <small>Key stays in page memory; never in URL or browser storage. Use HTTPS or an SSH tunnel.</small>
  </div>
  {mode==='Automated Live Trading'&&error&&<div role="alert" className="up-warning">{error}</div>}
  {token&&mode==='Automated Live Trading'&&<div className={'up-status '+(stale?'up-stale':'')} role="status">
   <strong>{stale?'DISPLAY DISCONNECTED / STALE':data?.label}</strong>
   <span>Mode: {data?.source??'Awaiting server'}</span><span>Last received: {received?new Date(received).toLocaleTimeString():'—'}</span>
   <span>Reconciled: {data?.last_reconciled_at?new Date(data.last_reconciled_at).toLocaleTimeString():'Not verified'}</span>
  </div>}
  {token&&mode!=='Automated Live Trading'&&<ManualTradingMode
   key={mode} sandbox={mode==='Sandbox Trading'} clock={clock} token={token}/>}
  {data&&mode==='Automated Live Trading'&&<>
   <div className="up-controls">
    <button disabled={!sim||busy} onClick={()=>void action('pause')}>Do not trade today — SIM</button>
    <button disabled={!canCommand||stopPending||!bridgeReady||!allocationReady||data.control?.mode==='ARMED'} onClick={()=>void action('resume')}>Start — next fresh signal — SIM</button>
    <button disabled={!sim||busy} onClick={()=>void action('flatten')}>Exit all &amp; stop today — SIM</button>
    <button disabled={!canCommand} onClick={()=>void action('reconcile')}>Reconcile simulator</button>
    <button onClick={onOpenStrategy}>Open Hilega decision audit</button>
   </div>
   <p role="status">{message}</p>
   <section className="up-panel" aria-label="Durable simulator controls"><strong>Durable simulator controls: {stale?'DISPLAY STALE':stopPending?'STOP REQUESTED — cleanup acknowledgement pending':durable?'ACTIVE':'Awaiting server'}</strong>
    <p>Reservation and entry intent commit together. Stop request: {fmt(durable?.stop_generation)} · Handled: {fmt(durable?.handled_generation)}. Established positions remain open on Pause; use Exit all to close them. Simulation only.</p>
   </section>
   <section className="up-panel" aria-label="Simulator bridge health"><strong>Simulator bridge: {stale?'DISPLAY STALE':bridgeHealth?.status??'NOT_ENABLED'}</strong>
    <p>Heartbeat age: {fmt(bridgeHealth?.heartbeat_age_seconds)}s · Source age: {fmt(bridgeHealth?.source_age_seconds)}s · PID: {fmt(bridgeHealth?.pid)} · Instance: {fmt(bridgeHealth?.instance)}</p>
    <p>Entry health required: {bridgeHealth?.required?'Yes':'No — optional reader not enabled'}. A healthy process does not arm trading. Recovery requires explicit Resume; exits remain available.</p>
   </section>
   <section className="up-panel" aria-label="Simulator allocation"><strong>Simulator allocation: {stale?'DISPLAY STALE':allocation?.status??'Awaiting server'}</strong>
    <p>SYNTHETIC CASH ONLY · Cash: {money(allocation?.synthetic_available_cash)} · 50% cap: {money(allocation?.half_cash_cap)} · Held: {money(allocation?.held_total)} · Remaining: {money(allocation?.remaining_capacity)}</p>
    <p>Funds age: {fmt(allocation?.funds_age_seconds)}s · Buffer per entry: {money(allocation?.buffer_per_entry)}. Single instrument only. Real broker funds and allocation approval remain pending.</p>
   </section>
   <section className="up-panel" aria-label="Consolidated broker execution port"><strong>Broker execution port: {stale?'DISPLAY STALE':data.broker_execution_port?.transport_gate??'Awaiting server'}</strong>
    <p>Library version: {fmt(data.broker_execution_port?.version)}. Current execution route remains the existing simulator. Live broker routing and real funds are not connected. No production activation is available.</p>
   </section>
   <nav className="up-tabs" aria-label="Automated trading functions">{['Overview','Simulator positions','Simulator orders & fills','Closed simulator trades','P&L','Execution settings','Readiness & audit'].map(t=>
    <button key={t} aria-pressed={tab===t} onClick={()=>setTab(t)}>{t}</button>
   )}</nav>
   {tab==='P&L'&&<section className="up-panel"><h2>Automated Live P&amp;L</h2>
    <p>Unavailable while automated live execution is disabled.</p></section>}
   {tab==='Overview'&&<section className="up-panel"><h2>Account overview</h2>
    <p>Simulator controls and broker observations are separate. Broker observations cannot submit orders or update the simulator ledger.</p>
    <h3>Upstox account — read-only evidence</h3>
    <p role="status"><strong>{stale?'DISPLAY STALE':brokerFresh?'LIVE_READ_ONLY':broker?.status==='LIVE_READ_ONLY'?'STALE':broker?.status??'NOT_ENABLED'}</strong> · Snapshot: {fmt(broker?.generated_at)} · Server age: {fmt(broker?.age_seconds)} seconds</p>
    <p>Net cash available to trade: <strong>{brokerFresh?money(broker?.funds?.cash_available_to_trade):'Unknown'}</strong> · 50% preview: {brokerFresh?money(broker?.funds?.half_cash_preview):'Unknown'} · Cash mapping pending account comparison; allocation is not approved.</p>
    <p>Pledged margin (excluded from preview): {brokerFresh?money(broker?.funds?.pledge_available_to_trade):'Unknown'}. Broker P&amp;L and strategy ownership: not validated.</p>
    <table><thead><tr><th>Read-only check</th><th>Status</th><th>Error</th></tr></thead><tbody>{(broker?.checks??[]).map((c:any)=><tr key={c.check}><td>{c.check}</td><td>{c.status}</td><td>{c.error??'—'} {c.provider_code??''}</td></tr>)}</tbody></table>
    <p>Account snapshot diagnostics: {brokerFresh?fmt(broker?.diagnostics?.status):'Unknown'}. {(broker?.diagnostics?.issues??[]).join(', ')}</p>
    <h3>Broker positions — account-wide, read-only</h3>
    {!brokerFresh||broker?.positions===null?<p>Exposure unknown or stale. No flat-account claim is made.</p>:<><div className="up-scroll"><table><thead><tr><th>Instrument</th><th>Product</th><th>Quantity</th></tr></thead><tbody>{broker.positions.map((p:any,i:number)=><tr key={i}><td>{p.instrument_token}</td><td>{p.product}</td><td>{p.quantity}</td></tr>)}</tbody></table></div><p>{broker.positions.length===0?'No position rows returned at this snapshot.':'Positions are not attributed to this strategy.'}</p></>}
    <p>Broker orders / trade fills: {brokerFresh?`${broker?.orders?.length??'Unknown'} / ${broker?.trades?.length??'Unknown'}`:'Unknown'}. These are account-wide observations, not production execution approval.</p>
    <dl><dt>Policy</dt><dd>{data.policy_id}</dd><dt>Version</dt><dd>{data.strategy_version}</dd><dt>Entry control</dt><dd>{data.control?.mode??'DISABLED'}</dd></dl>
    <h3>Blocked trades — hypothetical outcome</h3><p>Not implemented in this milestone. No hypothetical results are included in real P&amp;L.</p>
   </section>}
   {tab==='Simulator positions'&&<section className="up-panel"><h2>Simulator positions — no live prices</h2><div className="up-scroll"><table><thead><tr><th>Instrument</th><th>Filled / remaining</th><th>Average entry</th><th>Broker discrepancy</th><th>Live P&amp;L</th><th>Action</th></tr></thead><tbody>{data.positions.map(p=><tr key={p.position_id}><td>{p.instrument}</td><td>{p.filled_quantity} / {p.remaining_quantity}</td><td>{money(p.average_entry)}</td><td>{p.reconciliation_required?'Review required; observed '+p.external_observed_quantity:'—'}</td><td>Unavailable</td><td><button disabled={!canCommand||p.reconciliation_required} onClick={()=>void action('exit',p.position_id)}>Exit — SIM</button></td></tr>)}</tbody></table></div>{!data.positions.length&&<p>No simulated positions. Real broker exposure has not been checked.</p>}</section>}
      {tab==='Simulator orders & fills'&&<section className="up-panel"><h2>Simulator order ledger</h2><div className="up-scroll"><table><thead><tr><th>Intent / broker ID</th><th>Instrument</th><th>Side</th><th>Quantity / filled</th><th>Status</th><th>Average</th></tr></thead><tbody>{data.orders.map(o=><tr key={o.id}><td><code>{o.id}</code><br/><code>{fmt(o.order_id)}</code></td><td>{o.instrument}</td><td>{o.side}</td><td>{o.quantity} / {o.filled}</td><td>{o.status}</td><td>{money(o.average_price)}</td></tr>)}</tbody></table></div>{!data.orders.length&&<p>No simulator orders.</p>}</section>}
   {tab==='Closed simulator trades'&&<section className="up-panel"><h2>Closed simulator positions</h2>{data.closed_trades.map(p=><p key={p.position_id}>{p.instrument} · {p.filled_quantity} filled · remaining {p.remaining_quantity} · simulated fills only</p>)}{!data.closed_trades.length&&<p>No reconciled closed simulator trades. Realised production P&amp;L is unavailable.</p>}</section>}
   {tab==='Execution settings'&&<section className="up-panel"><h2>Agreed initial settings — preview only</h2><dl><dt>Strike offsets</dt><dd>{data.configuration.strike_offsets.join(', ')}</dd><dt>Lots per strike</dt><dd>{data.configuration.lots_per_strike}</dd><dt>Cash cap</dt><dd>50% of available trading cash, excluding noncash collateral</dd><dt>Daily loss limit</dt><dd>UNSET</dd></dl><p>Editing and production activation are not available. Live instrument mapping and cash validation remain pending. Central simulator reservations support one instrument; multi-leg execution is unavailable.</p></section>}
   {tab==='Readiness & audit'&&<section className="up-panel"><h2>Production readiness — NOT CLEARED</h2><table><thead><tr><th>Check</th><th>Status</th></tr></thead><tbody>{data.readiness_checks.map(r=><tr key={r.check}><td>{r.check}</td><td>{r.status}</td></tr>)}</tbody></table><h3>Lifecycle events — latest 200</h3>{data.events.slice().reverse().map(e=><details key={e.sequence}><summary>#{e.sequence} · {e.type} · {e.at}</summary><pre>{JSON.stringify(e,null,2)}</pre></details>)}</section>}
  </>}
 </div>
}
