/** Bounded read-only audit retry. Bad evidence never becomes a success. */
export async function requestVerifiedAudit(
  url:string, signal:AbortSignal, fetcher:typeof fetch=fetch,
  sleep:(ms:number,signal:AbortSignal)=>Promise<void>=abortableSleep,
):Promise<any>{
  for(let attempt=0;attempt<=4;attempt++){
    if(signal.aborted)throw new DOMException('Cancelled','AbortError')
    const r=await fetcher(url,{signal,cache:'no-store'})
    const body=await r.json().catch(()=>null)
    if(signal.aborted)throw new DOMException('Cancelled','AbortError')
    if(r.ok){if(!body||typeof body!=='object')throw Error('Invalid audit response');return body}
    if(r.status===503&&body?.detail==='E08_AUDIT_BUSY'&&attempt<4){
      await sleep([750,1250,2000,3000][attempt],signal);continue
    }
    const reason=r.headers.get('X-E08-Audit-Reason')
    throw Error('Verified audit HTTP '+r.status+(reason?' · '+reason:body?.detail==='E08_AUDIT_BUSY'?' · Reader busy':''))
  }
  throw Error('Audit retry limit reached')
}
function abortableSleep(ms:number,signal:AbortSignal){
  return new Promise<void>((resolve,reject)=>{
    if(signal.aborted){reject(new DOMException('Cancelled','AbortError'));return}
    const abort=()=>{clearTimeout(timer);signal.removeEventListener('abort',abort);reject(new DOMException('Cancelled','AbortError'))}
    const timer=setTimeout(()=>{signal.removeEventListener('abort',abort);resolve()},ms)
    signal.addEventListener('abort',abort,{once:true})
  })
}
