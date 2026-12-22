/* eslint-disable @typescript-eslint/ban-ts-comment */
// @ts-nocheck
'use client';
import {useState,useEffect} from 'react';
import {Search,X} from 'lucide-react';
import {DashboardTimestamp} from './dashboard-timestamp';
import {creditHoldStatus, eventStates, pollingStatus} from '@/lib/activity-read';
const root='/api/dashboard/live';
const card='rounded-xl bg-[#111113] border border-zinc-800/90 p-4 space-y-3';
const field='rounded-lg border border-zinc-800 bg-[#09090b] px-3 py-2 text-xs text-zinc-100';
const button='rounded-lg border border-zinc-700 bg-zinc-900 px-3 py-2 text-xs text-zinc-200 disabled:opacity-50';
const blank={q:'',status:'',origin:'',event_type:'',http_status:'',from_date:'',to_date:''};
const show=value=>value===null||value===undefined||value===''?'—':String(value);
export function LiveInspector({projectId,initial,request}){
  const [draft,setDraft]=useState(blank),[filters,setFilters]=useState(blank),[snapshot,setSnapshot]=useState(initial);
  const [busy,setBusy]=useState(false),[error,setError]=useState(''),[selected,setSelected]=useState(null);
  async function load(next,page){if(busy)return;setBusy(true);setError('');try{
    const params=new URLSearchParams({section:'logs',project:projectId,page:String(page)});
    for(const [k,v] of Object.entries(next))if(v)params.set(k,v);
    const data=await request(root+'?'+params);
    if(!Array.isArray(data?.results))throw Error('Delivery history unavailable.');
    setSnapshot(data);setFilters(next);
  }catch(e){setError(e.message||'Delivery history unavailable.');}finally{setBusy(false);}}
  const items=Array.isArray(snapshot?.results)?snapshot.results:null;
  const change=key=>e=>setDraft(prev=>({...prev,[key]:e.target.value}));
  return <div className="space-y-4">
    <form className={card} onSubmit={e=>{e.preventDefault();load(draft,1);}}>
      <div><h2 className="text-sm font-semibold">Delivery Inspector</h2><p className="text-xs text-zinc-400">Search and inspect backend-recorded deliveries and their attempts.</p></div>
      <div className="flex flex-wrap gap-2"><label className="flex flex-1 min-w-40 items-center gap-2"><Search className="w-4 h-4 text-zinc-500"/><input aria-label="Search deliveries" className={field+' w-full'} maxLength={120} placeholder="Event ID, type or destination" value={draft.q} onChange={change('q')}/></label><select aria-label="Delivery status" className={field} value={draft.status} onChange={change('status')}><option value="">All statuses</option>{eventStates.map(v=><option key={v} value={v}>{creditHoldStatus(v)??v}</option>)}</select><select aria-label="Event origin" className={field} value={draft.origin} onChange={change('origin')}><option value="">All origins</option>{['api','incoming','replay'].map(v=><option key={v} value={v}>{v}</option>)}</select></div>
      <details className="text-xs text-zinc-400"><summary className="cursor-pointer">More filters</summary><div className="grid grid-cols-1 sm:grid-cols-2 gap-2 mt-2">{[['event_type','Event type','text'],['http_status','HTTP status','text'],['from_date','From date','date'],['to_date','To date','date']].map(([k,label,type])=><label key={k} className="space-y-1"><span>{label}</span><input className={field+' w-full'} type={type} value={draft[k]} onChange={change(k)}/></label>)}</div></details>
      <div className="flex gap-2"><button className="rounded-lg bg-indigo-600 px-3 py-2 text-xs text-white disabled:opacity-50" disabled={busy} type="submit">Apply Filters</button><button type="button" className={button} disabled={busy} onClick={()=>{setDraft(blank);load(blank,1);}}>Clear Filters</button><button type="button" className={button} disabled={busy} onClick={()=>load(filters,snapshot?.page||1)}>Refresh</button></div>
    </form>
    {error&&<p role="alert" className={card+' text-xs text-rose-300'}>{error}</p>}
    <div className="rounded-xl border border-zinc-800 bg-[#111113] overflow-x-auto"><table className="w-full text-left text-xs"><thead className="text-zinc-500 uppercase"><tr>{['Event','Destination','Origin','Status','Attempts','Created'].map(h=><th key={h} className="p-3">{h}</th>)}</tr></thead><tbody className="divide-y divide-zinc-800">{items?.map(item=><tr key={item.id}><td className="p-3"><button className="text-indigo-300 hover:underline text-left" onClick={()=>setSelected(item.id)}>{item.event_type}<span className="block font-mono text-[10px] text-zinc-500 break-all">{item.id}</span></button></td><td className="p-3">{show(item.destination_name)}</td><td className="p-3">{show(item.origin)}</td><td className="p-3">{creditHoldStatus(item.status)??pollingStatus(item)??show(item.status)}</td><td className="p-3">{item.transport==='polling'?'—':show(item.attempt_count)}</td><td className="p-3"><DashboardTimestamp value={item.created_at}/></td></tr>)}</tbody></table>{!items?.length&&<p className="p-8 text-center text-xs text-zinc-500">{items?'No matching deliveries.':'Delivery history unavailable.'}</p>}</div>
    <div className="flex justify-between flex-wrap items-center gap-2 text-xs text-zinc-400"><span>Page {snapshot?.page??1} · {show(snapshot?.count)} deliveries</span><div className="flex gap-2"><button className={button} disabled={busy||!snapshot?.hasPrevious} onClick={()=>load(filters,snapshot.page-1)}>Prev</button><button className={button} disabled={busy||!snapshot?.hasNext} onClick={()=>load(filters,snapshot.page+1)}>Next</button></div></div>
    {selected&&<EventDetail key={selected} projectId={projectId} eventId={selected} request={request} close={()=>setSelected(null)}/>}
  </div>;
}
function EventDetail({projectId,eventId,request,close}){
  const [data,setData]=useState(null),[error,setError]=useState('');
  useEffect(()=>{const controller=new AbortController();request(root+'?'+new URLSearchParams({section:'event-detail',project:projectId,event:eventId}),{signal:controller.signal}).then(result=>{if(!controller.signal.aborted)setData(result);}).catch(e=>{if(!controller.signal.aborted)setError(e.message||'Event unavailable.');});return()=>controller.abort();},[projectId,eventId,request]);
  const event=data?.event;
  return <div className="fixed inset-0 z-50 bg-black/75 flex justify-end"><section role="dialog" aria-modal="true" aria-label="Delivery Details" className="w-full max-w-2xl bg-[#111113] border-l border-zinc-800 p-5 space-y-4 overflow-y-auto"><div className="flex justify-between items-start"><div><h3 className="text-sm font-semibold">Delivery Details</h3><p className="text-xs font-mono text-zinc-500 break-all">{eventId}</p></div><button aria-label="Close delivery details" onClick={close}><X className="w-4 h-4"/></button></div>
  {error&&<p role="alert" className="text-rose-300 text-xs">{error}</p>}{!data&&!error&&<p role="status" className="text-xs text-zinc-400">Loading delivery details…</p>}
  {event&&<><div className={card}><h4 className="font-semibold text-sm">{event.event_type}</h4><dl className="grid grid-cols-2 gap-2 text-xs">{[['Status',creditHoldStatus(event.status)??pollingStatus(event)??event.status],['Destination',event.destination_name],['Origin',event.origin],['Attempts',event.attempt_count],['Created',event.created_at],['Delivered',event.delivered_at],['Next attempt',event.next_attempt_at],['Last error',event.last_error]].map(([label,value])=><div key={label}><dt className="text-zinc-500">{label}</dt><dd className="break-all">{['Created','Delivered','Next attempt'].includes(label)?<DashboardTimestamp value={value}/>:show(value)}</dd></div>)}</dl></div>
  {creditHoldStatus(event.status)&&<div className={card}>
    <p className="text-xs">{event.status==='held_for_credits'?'Accepted and waiting for credits. No delivery has been attempted.':'Expired without delivery or charge. The payload was removed; the receipt is kept.'}</p>
    <p className="text-xs">{event.status==='held_for_credits'?'Expires':'Expired'}: <DashboardTimestamp value={event.credit_hold_expires_at}/></p>
  </div>}
  <div className={card}><h4 className="text-sm font-semibold">Payload (redacted)</h4><pre data-testid="event-payload" className="text-xs font-mono break-all whitespace-pre-wrap max-h-64 overflow-auto">{data.payload_json??'Unavailable'}</pre></div>
  {event.transport==='polling'&&event.polling?<div className={card}><h4 className="text-sm font-semibold">Polling progress</h4><p className="text-xs">Position: {event.polling.position} · Polled: {event.polling.polled_groups}/{event.polling.consumer_groups} · Acknowledged: {event.polling.acknowledged_groups}/{event.polling.consumer_groups}</p></div>:<div className={card}><h4 className="text-sm font-semibold">Delivery Attempts</h4>{data.attempts?.length?data.attempts.map((attempt,index)=><details key={index} className="rounded-lg border border-zinc-800 p-3 text-xs space-y-2"><summary>Attempt {show(attempt.attempt_number)} · HTTP {show(attempt.status_code)} · {show(attempt.duration_ms)} ms</summary><p>Created: <DashboardTimestamp value={attempt.created_at}/></p><p>Receiver response: {show(attempt.receiver_response_ms)} ms</p><p>Pre-dispatch: {show(attempt.internal_pre_dispatch_ms)} ms</p><p>Error: {show(attempt.error)}</p>{['request_headers','request_body','response_headers','response_body'].map(key=><div key={key}><p className="text-zinc-500">{key.replaceAll('_',' ')}</p><pre className="font-mono whitespace-pre-wrap break-all max-h-40 overflow-auto">{attempt[key]&&typeof attempt[key]==='object'?JSON.stringify(attempt[key],null,2):show(attempt[key])}</pre></div>)}</details>):<p className="text-xs text-zinc-400">No attempts recorded.</p>}</div>}</>}
  <p className="text-xs text-zinc-500">Replay is not connected here: the inspected Go control API currently exposes history as read-only.</p></section></div>;
}
