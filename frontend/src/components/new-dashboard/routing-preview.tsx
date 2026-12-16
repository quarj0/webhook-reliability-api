'use client';
import { useState } from 'react';
import { matchesConditions, transformPayload, type Condition, type Mapping } from './routing-rules';
type Source = {id:string;name:string;status:string};
type Destination = {id:string;name:string;status:string};
type Connection = {id:string;sourceId:string;destinationId:string;eventFilter:string;contractMode:string;conditions?:Condition[];mapping?:Mapping};
export function matchesEventFilter(filter:string,eventType:string) {
  return filter.split(',').map(item=>item.trim()).filter(Boolean).some(pattern=>{
    if(pattern==='*')return true;
    if(pattern.endsWith('.*'))return eventType.startsWith(pattern.slice(0,-1));
    return pattern===eventType;
  });
}
export function RoutingPreview({sources,destinations,connections}:{sources:Source[];destinations:Destination[];connections:Connection[]}) {
  const [sourceId,setSourceId]=useState('');
  const [eventType,setEventType]=useState('');
  const [rawPayload,setRawPayload]=useState('{}');
  let payload:unknown;let payloadValid=true;try{if(rawPayload.length>64000)throw Error('Payload too large');payload=JSON.parse(rawPayload);}catch{payloadValid=false;}
  const source=sources.find(item=>item.id===sourceId);
  const matches=source&&source.status==='Active'&&eventType.trim()&&payloadValid?connections.filter(c=>c.sourceId===source.id&&matchesEventFilter(c.eventFilter,eventType.trim())&&matchesConditions(c.conditions||[],payload)):[];
  const field='w-full bg-[#09090b] border border-zinc-800 rounded-lg px-3 py-2 text-xs text-zinc-100';
  return <div className="p-4 rounded-xl bg-[#111113] border border-zinc-800/90 space-y-4">
    <div><h3 className="text-sm font-semibold text-zinc-100">Routing Rule Preview</h3><p className="mt-1 text-xs text-zinc-400">Evaluate saved source-to-destination connections before dispatch. No delivery is sent.</p></div>
    <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
      <label className="space-y-1 block text-xs text-zinc-400"><span>Routing source</span><select aria-label="Routing source" value={sourceId} onChange={e=>setSourceId(e.target.value)} className={field}><option value="">Select source</option>{sources.map(s=><option key={s.id} value={s.id}>{s.name}</option>)}</select></label>
      <label className="space-y-1 block text-xs text-zinc-400"><span>Routing event type</span><input aria-label="Routing event type" value={eventType} onChange={e=>setEventType(e.target.value)} placeholder="payment_intent.succeeded" className={field}/></label>
    </div>
    <label className="block space-y-1 text-xs text-zinc-400"><span>Routing payload (JSON)</span><textarea aria-label="Routing payload (JSON)" rows={3} className={field+' font-mono'} value={rawPayload} onChange={e=>setRawPayload(e.target.value)}/></label>
    <div className="space-y-2" aria-live="polite">{!payloadValid?<p role="alert" className="text-xs text-rose-300">Enter valid JSON (up to 64 KB).</p>:!source||!eventType.trim()?<p className="text-xs text-zinc-500">Select a source and enter an event type to evaluate the rules.</p>:matches.length===0?<p className="text-xs text-zinc-400">No matching routes.</p>:matches.map(c=>{const dest=destinations.find(d=>d.id===c.destinationId);return <div key={c.id} className="rounded-lg border border-zinc-800 p-3 text-xs space-y-2"><div className="flex flex-wrap items-center justify-between gap-2"><span className="text-zinc-100">{dest?.name||'Missing destination'}</span><span className="font-mono text-indigo-300">{c.contractMode}</span><span className={dest?.status==='Active'?'text-emerald-300':'text-amber-300'}>{dest?.status==='Active'?'Matched':'Unavailable'}</span></div><details><summary className="cursor-pointer text-zinc-400">Transformed payload</summary><pre className="mt-2 overflow-x-auto font-mono text-indigo-200">{JSON.stringify(transformPayload(payload,c.mapping||{},c.contractMode,eventType.trim()),null,2)}</pre></details></div>})}</div>
  </div>;
}
