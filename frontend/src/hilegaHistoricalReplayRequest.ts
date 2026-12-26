/** Read-only historical replay request coordination.
 * Share an identical in-flight HTTP request and retry only the explicit
 * backend worker-slot response. Never reinterpret missing or invalid evidence.
 */
export type ReplayHttp={ok:boolean;status:number;body:Record<string,any>}
type Fetcher=(url:string,init:RequestInit)=>Promise<Response>
type Sleep=(ms:number)=>Promise<void>
export function createReplayRequester(fetcher:Fetcher=(url,init)=>fetch(url,init),
  sleep:Sleep=ms=>new Promise<void>(resolve=>setTimeout(resolve,ms)),maxBusyRetries=45,delayMs=2500){
  const pending=new Map<string,Promise<ReplayHttp>>()
  function once(url:string):Promise<ReplayHttp>{
    const existing=pending.get(url)
    if(existing)return existing
    const promise=(async()=>{
      const controller=new AbortController()
      const timeout=setTimeout(()=>controller.abort(),110_000)
      try{
        const r=await fetcher(url,{cache:'no-store',signal:controller.signal})
        const body=await r.json().catch(()=>({detail:'HTTP '+r.status}))
        return {ok:r.ok,status:r.status,body}
      }finally{clearTimeout(timeout)}
    })()
    pending.set(url,promise)
    const clear=()=>{if(pending.get(url)===promise)pending.delete(url)}
    promise.then(clear,clear)
    return promise
  }
  return async function request(url:string,active=()=>true,onBusy=()=>{}):Promise<ReplayHttp|null>{
    for(let attempt=0;attempt<=maxBusyRetries;attempt++){
      if(!active())return null
      const result=await once(url)
      if(!active())return null
      if(result.status!==429||result.body?.detail!=='E08_REPLAY_BUSY')return result
      if(attempt===maxBusyRetries) return result
      onBusy()
      await sleep(delayMs)
    }
    throw new Error('Unexpected replay retry state')
  }
}
export const requestHistoricalReplay=createReplayRequester()
