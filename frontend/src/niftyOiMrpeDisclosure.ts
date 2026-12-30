// Presentation only: never used for engine admission or strategy execution.
export type DisclosureAttempt={attempt:number;invalidation?:unknown;steps:{stage:number;evidence:unknown}[]}
export type DisclosurePattern={id:string;direction:string;state:string;active:boolean;stage:number;steps:string[];attempts:DisclosureAttempt[]}
export const patternKey=(session:string,direction:string,id:string)=>JSON.stringify([session,direction,id])
export function togglePattern(open:ReadonlySet<string>,key:string){
  const next=new Set(open)
  if(next.has(key))next.delete(key);else next.add(key)
  return next
}
export function summarizePattern(p:DisclosurePattern,fresh:boolean,historical=false){
  const latest=p.attempts.at(-1)
  const total=p.steps.length
  const verified=new Set((latest?.steps||[]).filter(t=>!!t.evidence&&Number.isInteger(t.stage)&&t.stage>=1&&t.stage<=total).map(t=>t.stage))
  const count=verified.size
  const invalidated=!!latest?.invalidation
  const liveDetected=fresh&&!historical&&!invalidated&&p.active===true&&count>0&&p.stage===count&&Array.from({length:count},(_,i)=>i+1).every(i=>verified.has(i))
  const rearmed=(latest?.attempt||1)>1&&!invalidated&&p.attempts.some(a=>!!a.invalidation)
  const state=historical
    ? {label:invalidated?'Recorded · invalidated':'Historical record',tone:invalidated?'negative':'muted'}
    : !fresh
      ? {label:'Evidence unavailable',tone:'muted'}
      : invalidated
        ? {label:'Invalidated',tone:'negative'}
        : liveDetected
          ? count===total?{label:'Confirmed',tone:'positive'}:p.id==='MP-001'&&count>=4?{label:'Active',tone:'positive'}:{label:'Developing',tone:'warning'}
          : count===0?{label:'Not started',tone:'muted'}:{label:'Not active',tone:'muted'}
  return {...state,count,total,verified,liveDetected,rearmed,invalidated,attempt:latest?.attempt||1}
}
