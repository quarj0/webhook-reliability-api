/* eslint-disable @typescript-eslint/ban-ts-comment */
// @ts-nocheck
'use client';

import { useState } from 'react';
import { Plus, Copy, X, KeyRound } from 'lucide-react';
import { ReferenceRouting } from './reference-routing';

const root='/api/dashboard/live';
const card='rounded-xl bg-[#111113] border border-zinc-800/90 p-4 space-y-3';
const field='w-full rounded-lg border border-zinc-800 bg-[#09090b] px-3 py-2 text-xs text-zinc-100';
const primary='inline-flex items-center gap-1.5 rounded-lg bg-indigo-500 px-3.5 py-2 text-xs font-medium text-white hover:bg-indigo-400 disabled:opacity-50';
const secondary='inline-flex items-center gap-1.5 rounded-lg border border-zinc-700 bg-zinc-900 px-3 py-2 text-xs text-zinc-200 disabled:opacity-50';
const providers=[['custom','Custom HMAC'],['stripe','Stripe'],['paystack','Paystack'],['github','GitHub'],['shopify','Shopify']];
const labels=Object.fromEntries(providers);
export function LiveIngress({projectId,section,initial,request}){
  const [snapshot,setSnapshot]=useState(initial);
  const [dialog,setDialog]=useState(null);
  const [busy,setBusy]=useState(false);
  const [error,setError]=useState('');
  const [stale,setStale]=useState(false);
  const [secret,setSecret]=useState(null);
  const [query,setQuery]=useState('');
  const capabilities=snapshot?.capabilities??{};
  const sources=Array.isArray(snapshot?.sources)?snapshot.sources:[];
  const destinations=(Array.isArray(snapshot?.destinations)?snapshot.destinations:[]).filter(d=>d.is_active===true);
  const routes=Array.isArray(snapshot?.routes)?snapshot.routes:[];
  const selectedSource=sources.find(s=>s.id===dialog?.source_id);
  const can=action=>!busy&&!stale&&capabilities[action]===true;
  const open=(action,src)=>{setError('');setDialog({action,name:'',provider:'custom',signing_secret:'',source_id:src?.id??sources.find(s=>s.is_active&&s.routing==='rules')?.id??'',destination_id:'',event_pattern:'*',conditionsText:'{"mode":"all","rules":[{"path":"data.currency","op":"eq","value":"USD"}]}'});};
  async function load(page=snapshot.destinationPage||1){
    const result=await request(root+'?'+new URLSearchParams({section,project:projectId,page:String(page)}));
    if(!Array.isArray(result?.sources)||!Array.isArray(result?.routes)||!Array.isArray(result?.destinations))throw new Error('Ingress inventory unavailable.');
    setSnapshot(result);setStale(false);
  }
  async function pageTo(page){if(busy||page<1)return;setBusy(true);setError('');try{await load(page);if(dialog)setDialog(prev=>prev?{...prev,destination_id:''}:prev);}catch(e){setError(e.message||'Could not load destinations.');}finally{setBusy(false);}}
  async function submit(e){
    e.preventDefault();if(!dialog||busy||stale)return;
    const action=dialog.action;
    if(!can(action==='create_source'?'createSource':action==='provider_secret'?'updateSecret':action==='create_condition_route'?'createConditions':'createRoute'))return;
    let payload;
    if(action==='create_source'){
      payload={name:dialog.name.trim(),provider:dialog.provider,...(dialog.provider!=='custom'&&dialog.signing_secret?{signing_secret:dialog.signing_secret}:{}),...(dialog.destination_id?{default_destination:dialog.destination_id}:{})};
    }else if(action==='provider_secret'){payload={source_id:dialog.source_id,signing_secret:dialog.signing_secret};}
    else{
      payload={source_id:dialog.source_id,destination_id:dialog.destination_id,event_pattern:dialog.event_pattern.trim()};
      if(action==='create_condition_route'){try{payload.conditions=JSON.parse(dialog.conditionsText);}catch{setError('Enter valid conditions JSON.');return;}}
    }
    setBusy(true);setError('');
    try{
      const result=await request(root,{method:'POST',body:JSON.stringify({ingress_action:action,project_id:projectId,...payload})});
      if(action==='create_source'&&dialog.provider==='custom'&&typeof result?.signing_secret==='string')setSecret({name:result.source?.name??dialog.name,value:result.signing_secret});
      setDialog(null);
      try{await load();}catch{setStale(true);setError('Change accepted, but the inventory could not refresh. Refresh before another change.');}
    }catch(e){setError(e.message||'Operation failed.');}
    finally{setBusy(false);}
  }
  const filtered=sources.filter(s=>[s.name,s.provider,s.id].some(x=>String(x).toLowerCase().includes(query.toLowerCase())));
  if(!Array.isArray(snapshot?.sources)||!Array.isArray(snapshot?.routes))return <p role="status" className={card}>Ingress inventory unavailable.</p>;
  return <div className="space-y-4">
    {error&&!dialog&&<p role="alert" className={card+' text-rose-300 text-xs'}>{error}</p>}
    {stale&&<button className={secondary} disabled={busy} onClick={()=>pageTo(snapshot.destinationPage||1)}>Refresh ingress</button>}
    {secret&&<div role="status" className="p-4 rounded-xl bg-amber-500/10 border border-amber-500/35 space-y-2"><div className="flex justify-between"><h3 className="text-sm font-semibold text-amber-200">Copy signing secret for {secret.name}</h3><button aria-label="Dismiss source secret" onClick={()=>setSecret(null)}><X className="w-4 h-4"/></button></div><p className="text-xs text-amber-300">Shown only once. Save securely before leaving this section.</p><code data-testid="one-time-source-secret" className="select-all break-all text-xs">{secret.value}</code><button className={secondary} onClick={async()=>{try{await navigator.clipboard.writeText(secret.value);}catch{setError('Clipboard unavailable. Copy the secret manually.');}}}><Copy className="w-3.5 h-3.5"/>Copy Secret</button></div>}
    {section==='sources'&&<><div className={card}><div className="flex flex-wrap items-center justify-between gap-3"><div><h2 className="text-sm font-semibold text-zinc-100">Inbound Webhook Sources ({sources.length})</h2><p className="text-xs text-zinc-400">Dedicated ingestion URLs and provider signature verification</p></div><button className={primary} disabled={!can('createSource')} onClick={()=>open('create_source')}><Plus className="w-3.5 h-3.5"/>New Source</button></div><input className={field} aria-label="Filter sources" placeholder="Filter sources by name, ID or provider…" value={query} onChange={e=>setQuery(e.target.value)}/></div>
    <div className="grid grid-cols-1 md:grid-cols-2 gap-4">{filtered.map(src=><article key={src.id} className={card}><div className="flex flex-wrap justify-between gap-2"><div><h3 className="text-sm font-semibold text-zinc-100">{src.name}</h3><p className="text-xs text-indigo-300">{labels[src.provider]??src.provider}</p></div><span className={'text-xs '+(src.is_active?'text-emerald-300':'text-amber-300')}>{src.is_active?'Active':'Inactive'}</span></div><p className="text-xs font-mono text-zinc-500 break-all">{src.id}</p><div className="p-2.5 rounded-lg bg-[#09090b] border border-zinc-800 flex items-center gap-2"><code className="text-xs break-all flex-1">{src.ingest_url??'Ingestion URL unavailable'}</code>{src.ingest_url&&<button aria-label={'Copy ingestion URL for '+src.name} onClick={async()=>{try{await navigator.clipboard.writeText(src.ingest_url);}catch{setError('Clipboard unavailable.');}}}><Copy className="w-3.5 h-3.5"/></button>}</div><p className="text-xs text-zinc-400">Routing: {src.routing} · {routes.filter(r=>r.source===src.id).length} configured routes</p>{src.provider!=='custom'&&providers.some(p=>p[0]===src.provider)&&<button className={secondary} disabled={!can('updateSecret')} onClick={()=>open('provider_secret',src)}><KeyRound className="w-3.5 h-3.5"/>Configure Signing Secret</button>}</article>)}</div>
    {!filtered.length&&<p className={card+' text-xs text-zinc-400'}>No matching inbound sources.</p>}</>}
    <div className={card}><div className="flex flex-wrap justify-between items-center gap-3"><div><h2 className="text-sm font-semibold">Active Source-to-Destination Connections</h2><p className="text-xs text-zinc-400">Event filters and backend-supported conditions</p></div><div className="flex gap-2"><button className={primary} disabled={!can('createRoute')||!sources.some(s=>s.is_active&&s.routing==='rules')} onClick={()=>open('create_route')}><Plus className="w-3.5 h-3.5"/>Add Connection</button><button className={secondary} disabled={!can('createConditions')||!sources.some(s=>s.is_active&&s.routing==='rules'&&s.advanced_conditions)} onClick={()=>{const src=sources.find(s=>s.is_active&&s.routing==='rules'&&s.advanced_conditions);open('create_condition_route',src);}}>Add Conditional Route</button></div></div><div className="overflow-x-auto"><table className="w-full text-left text-xs"><thead className="text-zinc-500 uppercase"><tr>{['Source','Destination','Event Filter','Conditions','Status'].map(h=><th key={h} className="p-3">{h}</th>)}</tr></thead><tbody className="divide-y divide-zinc-800">{routes.map(route=><tr key={route.id}><td className="p-3">{sources.find(s=>s.id===route.source)?.name??route.source}</td><td className="p-3">{snapshot.destinations.find(d=>d.id===route.endpoint)?.name??route.endpoint}</td><td className="p-3 font-mono text-indigo-300">{route.event_pattern}</td><td className="p-3 break-all">{route.conditions?.rules?.length?JSON.stringify(route.conditions):route.match_path?route.match_path+' = '+route.match_value:'—'}</td><td className="p-3">{route.is_active?'Active':'Inactive'}</td></tr>)}</tbody></table>{!routes.length&&<p className="p-5 text-center text-xs text-zinc-500">No connections configured.</p>}</div><p className="text-xs text-zinc-500">Destination names outside the current inventory page are shown as IDs. Unsupported route editing, deletion and transformations are not connected.</p></div>
    {section==='routing'&&<ReferenceRouting projectId={projectId} request={request}/>}
    {dialog&&<div className="fixed inset-0 z-50 bg-black/75 flex items-center justify-center p-4"><form role="dialog" aria-modal="true" aria-label={dialog.action==='create_source'?'New Source':dialog.action==='provider_secret'?'Configure Signing Secret':'Create Connection'} className="w-full max-w-lg max-h-[90vh] overflow-y-auto rounded-xl bg-[#111113] border border-zinc-800 p-5 space-y-4" onSubmit={submit}><div className="flex justify-between"><h3 className="text-sm font-semibold">{dialog.action==='create_source'?'New Source':dialog.action==='provider_secret'?'Configure Signing Secret':'Create Connection'}</h3><button type="button" aria-label="Close ingress dialog" disabled={busy} onClick={()=>setDialog(null)}><X className="w-4 h-4"/></button></div>
    {dialog.action==='create_source'&&<><label className="block text-xs space-y-1">Source Name<input className={field} required maxLength={120} value={dialog.name} onChange={e=>setDialog({...dialog,name:e.target.value})}/></label><label className="block text-xs space-y-1">Provider<select className={field} value={dialog.provider} onChange={e=>setDialog({...dialog,provider:e.target.value,signing_secret:'',destination_id:''})}>{providers.map(([id,label])=><option key={id} value={id} disabled={id==='shopify'&&!snapshot.shopifyAvailable}>{label}{id==='shopify'&&!snapshot.shopifyAvailable?' (Unavailable)':''}</option>)}</select></label></>}
    {(dialog.action==='provider_secret'||dialog.action==='create_source'&&dialog.provider!=='custom')&&<label className="block text-xs space-y-1">Provider Signing Secret<input className={field} type="password" autoComplete="new-password" required={dialog.action==='provider_secret'||dialog.provider!=='stripe'} maxLength={255} value={dialog.signing_secret} onChange={e=>setDialog({...dialog,signing_secret:e.target.value})}/>{dialog.action==='create_source'&&dialog.provider==='stripe'&&<span className="text-zinc-400">Optional during setup. The source remains inactive until configured.</span>}</label>}
    {(dialog.action==='create_route'||dialog.action==='create_condition_route')&&<><label className="block text-xs space-y-1">Source<select className={field} required value={dialog.source_id} onChange={e=>setDialog({...dialog,source_id:e.target.value})}>{sources.filter(s=>s.is_active&&s.routing==='rules'&&(dialog.action!=='create_condition_route'||s.advanced_conditions)).map(s=><option key={s.id} value={s.id}>{s.name}</option>)}</select></label><label className="block text-xs space-y-1">Event Filter<input className={field} required maxLength={160} value={dialog.event_pattern} onChange={e=>setDialog({...dialog,event_pattern:e.target.value})}/>{selectedSource?.provider==='shopify'&&<span className="text-zinc-400">Use * or shopify.event.</span>}</label></>}
    {dialog.action!=='provider_secret'&&<><label className="block text-xs space-y-1">Destination<select aria-label="Destination" className={field} required={dialog.action!=='create_source'||dialog.provider==='shopify'} value={dialog.destination_id} onChange={e=>setDialog({...dialog,destination_id:e.target.value})}><option value="">{dialog.action==='create_source'&&dialog.provider!=='shopify'?'No default destination':'Select destination'}</option>{destinations.map(d=><option key={d.id} value={d.id}>{d.name}</option>)}</select></label><div className="flex items-center gap-2 text-xs text-zinc-400"><button type="button" className={secondary} disabled={busy||!snapshot.hasPrevious} onClick={()=>pageTo(snapshot.destinationPage-1)}>Prev</button>Destination page {snapshot.destinationPage}<button type="button" className={secondary} disabled={busy||!snapshot.hasNext} onClick={()=>pageTo(snapshot.destinationPage+1)}>Next</button></div></>}
    {dialog.action==='create_condition_route'&&<label className="block text-xs space-y-1">Conditions JSON<textarea className={field+' font-mono'} rows={6} maxLength={4096} required value={dialog.conditionsText} onChange={e=>setDialog({...dialog,conditionsText:e.target.value})}/><span className="text-zinc-400">Use all/any, with 1–5 eq or exists rules.</span></label>}
    {error&&<p role="alert" className="text-xs text-rose-300">{error}</p>}<div className="flex justify-end gap-2"><button type="button" className={secondary} disabled={busy} onClick={()=>setDialog(null)}>Cancel</button><button className={primary} type="submit" disabled={busy}>{busy?'Saving…':dialog.action==='create_source'?'Create Source':dialog.action==='provider_secret'?'Save Signing Secret':'Save Connection'}</button></div></form></div>}
  </div>;
}
