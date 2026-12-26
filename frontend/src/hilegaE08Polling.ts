// UI-only polling. No broker, collector or strategy control calls.
const ist = new Intl.DateTimeFormat('en-GB', {
  timeZone: 'Asia/Kolkata', year: 'numeric', month: '2-digit', day: '2-digit',
  weekday: 'short', hour: '2-digit', minute: '2-digit', hourCycle: 'h23',
})
// Matches the repository's reviewed 2026 warmup calendar. Unknown years use
// regular IST hours + explicit API status; no unreviewed holidays are guessed.
const holidays2026=new Set(['01-15','01-26','03-03','03-26','03-31','04-03','04-14',
  '05-01','05-28','06-26','09-14','10-02','10-20','11-10','11-24','12-25'])
type Reading = { value: unknown; at: number }
function parts(ms: number) {
  const fields = Object.fromEntries(ist.formatToParts(ms).map(p => [p.type,p.value]))
  return { day: fields.year+'-'+fields.month+'-'+fields.day,
    minute: Number(fields.hour)*60+Number(fields.minute), weekday: fields.weekday }
}
function explicitlyClosed(reading: Reading|undefined, now: number) {
  if (!reading || !reading.value || typeof reading.value !== 'object') return false
  const x = reading.value as Record<string, unknown>
  const session = x.session_date ?? x.session ?? x.date
  // Previous-day completed reviews must not throttle today's opening.
  if (parts(reading.at).day !== parts(now).day ||
      (typeof session === 'string' && session !== parts(now).day)) return false
  const market = x.market_status ?? x.marketStatus ?? x.data_status
  return [market,x.status].some(s => s === 'CLOSED' || s === 'NON_TRADING_DAY' ||
    s === 'MARKET_CLOSED' || s === 'SESSION_REVIEW_COMPLETE')
}
export function e08PollingDelay(activeMs: number, reading?: Reading, now=Date.now()) {
  const p = parts(now)
  const special=p.day==='2026-11-08'
  const nonTrading=!special&&(p.weekday==='Sat'||p.weekday==='Sun'||
    (p.day.startsWith('2026-')&&holidays2026.has(p.day.slice(5))))
  if(nonTrading||p.minute<(special?860:555)||p.minute>=930||explicitlyClosed(reading,now))return 30000
  return activeMs
}
export function startE08Polling(run: (signal:AbortSignal,canPublish:()=>boolean)=>Promise<unknown>, activeMs:number, immediate=true) {
  let stopped=false, pending=false, request:AbortController|undefined
  let generation=0
  let wake:ReturnType<typeof setTimeout>|undefined
  let reading:Reading|undefined
  const clearWake=()=>{clearTimeout(wake);wake=undefined}
  const poll=async()=>{
    if(stopped||document.hidden)return
    if(request){pending=true;return}
    clearWake()
    const current=new AbortController()
    request=current
    const token=++generation
    const canPublish=()=>!stopped&&!document.hidden&&token===generation
    const timeout=setTimeout(()=>current.abort(),8000)
    try{
      const value=await run(current.signal,canPublish)
      if(!current.signal.aborted)reading={value,at:Date.now()}
    }catch{
      // Consumer owns UI error handling; the scheduler continues after errors.
    }finally{
      clearTimeout(timeout)
      request=undefined
      if(!stopped&&!document.hidden){
        const delay=pending?0:e08PollingDelay(activeMs,reading)
        pending=false
        wake=setTimeout(()=>{void poll()},delay)
      }
    }
  }
  const visibility=()=>{
    clearWake()
    if(document.hidden){generation++;pending=false;request?.abort()}
    else void poll()
  }
  document.addEventListener('visibilitychange',visibility)
  if(immediate) void poll()
  else if(!document.hidden) wake=setTimeout(()=>{void poll()},e08PollingDelay(activeMs))
  return ()=>{
    stopped=true;pending=false;clearWake();request?.abort()
    document.removeEventListener('visibilitychange',visibility)
  }
}
