/* eslint-disable @typescript-eslint/ban-ts-comment */
// @ts-nocheck
'use client';

import { useState } from 'react';
import { Plus, Pause, Play, RefreshCw, Trash2, X, Copy, Webhook } from 'lucide-react';
import { DeliveryContractDialog } from './delivery-contract-dialog';
import { PollingDestinationCard } from './polling-destination-card';

const root = '/api/dashboard/live';
const card = 'p-4 rounded-xl bg-[#111113] border border-zinc-800/90 space-y-3';
const primary = 'inline-flex items-center gap-1.5 px-3.5 py-2 rounded-lg bg-indigo-600 hover:bg-indigo-500 text-xs font-medium text-white disabled:opacity-50';
const secondary = 'inline-flex items-center gap-1 px-2.5 py-1.5 rounded-lg bg-zinc-900 hover:bg-zinc-800 border border-zinc-700/80 text-xs text-zinc-200 disabled:opacity-50';
const field = 'w-full rounded-lg border border-zinc-800 bg-[#09090b] px-3 py-2 text-xs text-zinc-100';

export function LiveDestinations({projectId, initial, request}) {
  const [snapshot,setSnapshot] = useState(initial);
  const [dialog,setDialog] = useState(null);
  const [contractItem,setContractItem] = useState(null);
  const [secret,setSecret] = useState(null);
  const [busy,setBusy] = useState(false);
  const [error,setError] = useState('');
  const [stale,setStale] = useState(false);
  const [copied,setCopied] = useState(false);
  const capabilities = snapshot?.capabilities ?? {};
  const items = Array.isArray(snapshot?.results) ? snapshot.results : null;
  const allowed = action => !busy && !stale && capabilities[action] === true;
  async function load(page) {
    const params = new URLSearchParams({section:'destinations',project:projectId,page:String(page)});
    const next = await request(root+'?'+params);
    if (!Array.isArray(next?.results)) throw new Error('Destination inventory unavailable.');
    setSnapshot(next);setStale(false);
  }
  async function pageTo(page) {
    if (busy || page < 1) return;
    setBusy(true);setError('');
    try { await load(page); }
    catch (e) { setError(e.message || 'Could not load destinations.'); }
    finally { setBusy(false); }
  }
  function open(action, item) {
    setError('');
    setDialog({action,item,name:item?.name ?? '',url:item?.url ?? '',confirmation:'',transport:item?.transport??'http',signing_protocol:'hookstride_hmac'});
  }
  async function mutate(action,item,fields={}) {
    if (busy || stale) return;
    const capability = action === 'create' ? 'create' : action === 'delete' ? 'remove' : action === 'rotate' ? 'rotate' : 'edit';
    if (!allowed(capability)) return;
    setBusy(true);setError('');
    try {
      const result = await request(root,{method:'POST',body:JSON.stringify({
        destination_action:action,project_id:projectId,...(item ? {destination_id:item.id} : {}),...fields,
      })});
      if ((action === 'create' && fields.transport !== 'polling') || action === 'rotate') {
        if (typeof result?.signing_secret !== 'string' || !result.signing_secret) throw new Error('No signing secret was returned.');
        setSecret({name:result.destination?.name ?? item?.name, value:result.signing_secret});setCopied(false);
      }
      setDialog(null);
      try {
        const target = action === 'create' ? 1 : action === 'delete' && items?.length === 1 && snapshot.page > 1 ? snapshot.page - 1 : snapshot.page;
        await load(target || 1);
      } catch {
        setStale(true);
        setError('Change accepted, but the inventory could not refresh. Refresh before making another change.');
      }
    } catch(e) {setError(e.message || 'Destination operation failed.');}
    finally {setBusy(false);}
  }
  if (!items) return <p role="status" className={card}>Destination inventory unavailable.</p>;
  return <div className="space-y-4">
    <div className="flex flex-wrap items-center justify-between gap-3"><div><h2 className="text-sm font-semibold text-zinc-100">Outbound Destinations</h2><p className="text-xs text-zinc-400">{snapshot.count} registered destinations · Configure signing and automatic replay</p></div><button type="button" className={primary} disabled={!allowed('create')} onClick={()=>open('create')}><Plus className="w-3.5 h-3.5"/>Register Destination</button></div>
    {error && !dialog && <p role="alert" className={card+' text-xs text-rose-300'}>{error}</p>}
    {stale && <button className={secondary} onClick={()=>pageTo(snapshot.page||1)} disabled={busy}>Refresh destinations</button>}
    {secret && <div role="status" className="p-4 rounded-xl bg-amber-500/10 border border-amber-500/35 space-y-2"><div className="flex justify-between gap-3"><h3 className="text-sm font-semibold text-amber-200">Copy signing secret for {secret.name}</h3><button aria-label="Dismiss signing secret" type="button" onClick={()=>{setSecret(null);setCopied(false);}}><X className="w-4 h-4"/></button></div><p className="text-xs text-amber-300">This secret is shown only once. Store it securely before closing this section.</p><div className="flex flex-wrap gap-2 items-center"><code data-testid="one-time-destination-secret" className="select-all break-all text-xs bg-[#09090b] border border-zinc-800 rounded-lg p-2">{secret.value}</code><button className={secondary} onClick={async()=>{try{await navigator.clipboard.writeText(secret.value);setCopied(true);}catch{setError('Clipboard unavailable. Select and copy the secret manually.');}}}><Copy className="w-3.5 h-3.5"/>{copied?'Copied':'Copy Secret'}</button></div></div>}
    {!items.length && <div className="p-10 rounded-xl bg-[#111113] border border-dashed border-zinc-800 text-center space-y-2.5"><Webhook className="w-6 h-6 text-zinc-500 mx-auto"/><h3 className="text-sm font-semibold text-zinc-200">No outbound destinations yet</h3><p className="text-xs text-zinc-400">Register an HTTPS receiver endpoint to generate a signing secret.</p><button className={primary} disabled={!allowed('create')} onClick={()=>open('create')}>Register First Destination</button></div>}
    {items.map(item=>item.transport==='polling'?<PollingDestinationCard key={projectId+':'+item.id} projectId={projectId} item={{...item,status:item.is_active?'Active':'Paused'}} canEdit={allowed('edit')} onEdit={()=>open('edit',item)} onToggle={()=>mutate('status',item,{is_active:!item.is_active})}/>:<article key={item.id} className={card}>
      <div className="flex flex-wrap justify-between items-start gap-3"><div className="min-w-0"><div className="flex flex-wrap gap-2 items-center"><h3 className="text-sm font-semibold text-zinc-100">{item.name}</h3><span className={'text-xs rounded-md border px-2 py-0.5 '+(item.is_active?'text-emerald-300 border-emerald-500/30':'text-amber-300 border-amber-500/30')}>{item.is_active?'Active':'Paused'}</span></div><p className="font-mono text-xs text-zinc-400 mt-1 break-all">{item.url}</p></div><div className="flex flex-wrap gap-2">
        <button className={secondary} disabled={busy||stale} aria-label={'Configure delivery for '+item.name} onClick={()=>setContractItem(item)}>Delivery Format</button>
        <button className={secondary} disabled={!allowed('edit')} aria-label={'Edit destination '+item.name} onClick={()=>open('edit',item)}>Edit</button>
        <button className={secondary+' text-rose-300'} disabled={!allowed('remove')} aria-label={'Delete destination '+item.name} onClick={()=>open('delete',item)}><Trash2 className="w-3.5 h-3.5"/></button>
        <button className={secondary} disabled={!allowed('edit')} onClick={()=>mutate('status',item,{is_active:!item.is_active})}>{item.is_active?<Pause className="w-3.5 h-3.5"/>:<Play className="w-3.5 h-3.5"/>}{item.is_active?'Pause':'Resume'}</button>
      </div></div>
      <div className="p-3 rounded-lg bg-[#09090b] border border-zinc-800 flex flex-wrap items-center justify-between gap-3"><div><span className="block text-[10px] font-mono uppercase text-zinc-500">{item.signing_protocol==="standard_webhooks"?"Standard Webhooks Signing Secret":"HMAC Signing Secret"}</span><span className="text-xs text-zinc-400">Available only when created or rotated</span></div><button className={secondary} disabled={!allowed('rotate')} onClick={()=>open('rotate',item)}><RefreshCw className="w-3.5 h-3.5"/>Rotate Signing Secret</button></div>
      <div className="p-3 rounded-lg bg-[#09090b] border border-zinc-800 flex flex-wrap items-center gap-3"><button type="button" className={secondary} disabled={!allowed('edit') || item.auto_replay_available !== true || typeof item.auto_replay_enabled !== 'boolean'} onClick={()=>mutate('auto_replay',item,{auto_replay_enabled:!item.auto_replay_enabled})}>{item.auto_replay_available !== true?'Auto-Replay: Unavailable':item.auto_replay_enabled?'Auto-Replay: Enabled':'Auto-Replay: Off'}</button><span className="text-xs text-zinc-400">{item.auto_replay_available === true?'Automatic replay eligibility is determined by your backend plan.':'Automatic replay is not available for this destination.'}</span></div>
    </article>)}
    <div className="flex flex-wrap items-center justify-between gap-2 text-xs text-zinc-400"><span>Page {snapshot.page} · {snapshot.count} destinations</span><div className="flex gap-2"><button className={secondary} disabled={busy || !snapshot.hasPrevious} onClick={()=>pageTo(snapshot.page-1)}>Prev</button><button className={secondary} disabled={busy || !snapshot.hasNext} onClick={()=>pageTo(snapshot.page+1)}>Next</button></div></div>
    {contractItem && <DeliveryContractDialog key={contractItem.id} projectId={projectId} item={contractItem} request={request} close={()=>setContractItem(null)}/>}
    {dialog && <div className="fixed inset-0 z-50 bg-black/75 flex items-center justify-center p-4"><form role="dialog" aria-modal="true" aria-label={dialog.action==='create'?'Register Destination':dialog.action==='edit'?'Edit Destination':dialog.action==='rotate'?'Rotate Signing Secret':'Delete Destination'} className="w-full max-w-lg max-h-[90vh] overflow-y-auto rounded-xl bg-[#111113] border border-zinc-800 p-5 space-y-4" onSubmit={e=>{e.preventDefault();if(dialog.action==='create'||dialog.action==='edit')mutate(dialog.action,dialog.item,{name:dialog.name.trim(),...(dialog.transport==='polling'?(dialog.action==='create'?{transport:'polling'}:{}):{url:dialog.url.trim()}),...(dialog.action==='create'&&dialog.transport!=='polling'&&dialog.signing_protocol==='standard_webhooks'?{signing_protocol:'standard_webhooks'}:{})});else if(dialog.action==='delete'&&dialog.confirmation===dialog.item.name)mutate('delete',dialog.item,{confirmation_name:dialog.confirmation});else if(dialog.action==='rotate')mutate('rotate',dialog.item);}}>
      <div className="flex items-center justify-between"><h3 className="text-sm font-semibold text-zinc-100">{dialog.action==='create'?'Register Destination':dialog.action==='edit'?'Edit Destination':dialog.action==='rotate'?'Rotate Signing Secret':'Delete Destination'}</h3><button type="button" aria-label="Close destination dialog" disabled={busy} onClick={()=>setDialog(null)}><X className="w-4 h-4"/></button></div>
      {dialog.action==='create'||dialog.action==='edit'?<>{dialog.action==='create'&&allowed('pollingCreate')&&<label className="block text-xs text-zinc-400 space-y-1">Delivery Method<select className={field} value={dialog.transport} onChange={e=>setDialog({...dialog,transport:e.target.value})}><option value="http">HTTP Push</option><option value="polling">Polling Stream</option></select></label>}<label className="block text-xs text-zinc-400 space-y-1">Destination Name<input className={field} maxLength={120} required value={dialog.name} onChange={e=>setDialog({...dialog,name:e.target.value})}/></label>{dialog.transport!=='polling'&&<label className="block text-xs text-zinc-400 space-y-1">Receiver URL<input className={field} type="url" required maxLength={2048} placeholder="https://example.com/webhooks" value={dialog.url} onChange={e=>setDialog({...dialog,url:e.target.value})}/></label>}{dialog.action==='create'&&dialog.transport!=='polling'&&allowed('standardWebhooks')&&<label className="block text-xs text-zinc-400 space-y-1">Signing Protocol<select className={field} value={dialog.signing_protocol} onChange={e=>setDialog({...dialog,signing_protocol:e.target.value})}><option value="hookstride_hmac">Hookstride HMAC (default)</option><option value="standard_webhooks">Standard Webhooks (whsec_)</option></select></label>}</>:dialog.action==='delete'?<><p className="text-xs text-zinc-400">Delete {dialog.item.name}? Existing deliveries or routing references may prevent deletion. Type the destination name to confirm.</p><input aria-label="Confirm destination name" className={field} required value={dialog.confirmation} onChange={e=>setDialog({...dialog,confirmation:e.target.value})}/></>:<p className="text-xs text-zinc-400">Rotating the signing secret for {dialog.item.name} changes the credential your receiver uses to verify deliveries. Update your receiver with the new secret.</p>}
      {error && <p role="alert" className="text-xs text-rose-300">{error}</p>}
      <div className="flex justify-end gap-2"><button type="button" className={secondary} disabled={busy} onClick={()=>setDialog(null)}>Cancel</button><button type="submit" className={dialog.action==='delete'?'rounded-lg bg-rose-600 px-3 py-2 text-xs text-white disabled:opacity-50':primary} disabled={busy||(dialog.action==='delete'&&dialog.confirmation!==dialog.item.name)}>{busy?'Saving…':dialog.action==='create'?'Register Destination':dialog.action==='edit'?'Save Destination':dialog.action==='delete'?'Confirm Deletion':'Confirm Rotation'}</button></div>
    </form></div>}
  </div>;
}
