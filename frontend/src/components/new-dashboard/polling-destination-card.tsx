'use client';
import { DashboardDate } from '../dashboard-date';
import { DestinationIdRow, type DestinationIdCopy } from './destination-id-row';

import { useRef, useState } from 'react';

type Group = {id:string;name:string;acknowledged_position:string;delivered_position:string;retained_backlog:string;lag:string;oldest_unacknowledged_age_seconds:number|null;last_fetch_at:string|null;last_ack_at:string|null;retention_gap:boolean};
type Inventory = {group_limit:number;group_count:number;retained_from:string;next_position:string;groups:Group[]};
type Credential = {id:string;prefix:string;allow_read:boolean;allow_ack:boolean;expires_at:string;revoked_at:string|null};
type Issued = {token:string;id:string;prefix:string};
const button='px-2.5 py-1.5 rounded-lg border border-zinc-800 text-xs disabled:opacity-50';
const ago=(seconds:number|null)=>seconds===null?"—":seconds<60?seconds+"s":seconds<3600?Math.floor(seconds/60)+"m":seconds<86400?Math.floor(seconds/3600)+"h":Math.floor(seconds/86400)+"d";
const timestamp=(value:string|null)=>value===null?"Never":<DashboardDate value={value}/>;
const field='w-full rounded-lg bg-[#09090b] border border-zinc-800 px-3 py-2 text-xs text-zinc-100';
async function responseData(response:Response) {
  if (!response.ok) {
    if (response.status===404) throw Error('The stream has not been published or is unavailable. Refresh after configuration sync.');
    throw Error(response.status===409?'The consumer group or credential limit was reached.':'Polling management is temporarily unavailable.');
  }
  return response.status===204?null:response.json();
}

export function PollingDestinationCard({projectId,item,canEdit,onEdit,onToggle,copyToClipboard}:{
  projectId:string;item:{id:string;name:string;status:string};canEdit:boolean;onEdit:()=>void;onToggle:()=>void;copyToClipboard?:DestinationIdCopy;
}) {
  const [open,setOpen]=useState(false);
  const [inventory,setInventory]=useState<Inventory|null>(null);
  const [group,setGroup]=useState<Group|null>(null);
  const [credentials,setCredentials]=useState<Credential[]>([]);
  const [cursor,setCursor]=useState<string|null>(null);
  const [secret,setSecret]=useState<Issued|null>(null);
  const [name,setName]=useState('');
  const [confirmation,setConfirmation]=useState('');
  const [ack,setAck]=useState(true);
  const [expiry,setExpiry]=useState(90);
  const [busy,setBusy]=useState(false);
  const busyRef=useRef(false);
  const [error,setError]=useState('');
  const [copied,setCopied]=useState(false);
  const active=item.status==='Active';
  const base='/api/dashboard/polling';
  const scope={project:projectId,destination:item.id};
  async function loadInventory() {
    const result=await responseData(await fetch(base+'?'+new URLSearchParams(scope),{cache:'no-store'}));
    setInventory(result as Inventory);
  }
  async function loadCredentials(g:Group,after?:string) {
    const result=await responseData(await fetch(base+'?'+new URLSearchParams({...scope,consumer:g.id,...(after?{cursor:after}:{})}),{cache:'no-store'}));
    setGroup(g);setCredentials(prev=>after?[...prev,...result.results]:result.results);setCursor(result.next_cursor);
  }
  async function run(operation:()=>Promise<void>) {
    if (busyRef.current) return;
    busyRef.current=true;setBusy(true);setError('');
    try { await operation(); } catch(e){setError(e instanceof Error?e.message:'Polling operation failed.');}
    finally{busyRef.current=false;setBusy(false);}
  }
  async function mutate(action:string,fields:Record<string,unknown>) {
    return responseData(await fetch(base,{method:'POST',headers:{'Content-Type':'application/json'},cache:'no-store',
      body:JSON.stringify({...scope,action,...fields})}));
  }
  function choose(g:Group) {
    setSecret(null);setConfirmation('');void run(()=>loadCredentials(g));
  }
  function register() {
    if(!canEdit||!active||!name.trim())return;
    void run(async()=>{await mutate('create-group',{name:name.trim()});setName('');await loadInventory();});
  }
  function issue(credentialId?:string) {
    if(!group||!canEdit||!active||!Number.isInteger(expiry)||expiry<1||expiry>365)return;
    void run(async()=>{
      const result=await mutate(credentialId?'rotate':'issue',{consumer:group.id,expires_days:expiry,
        ...(credentialId?{credential:credentialId}:{allow_read:true,allow_ack:ack})});
      setSecret(result as Issued);setCopied(false);
      await loadCredentials(group);
    });
  }
  return <article className="p-4 rounded-xl bg-[#111113] border border-zinc-800/90 space-y-3">
    <div className="flex flex-wrap items-start justify-between gap-3">
      <div className="min-w-0 max-w-full"><div className="flex flex-wrap gap-2 items-center"><h3 className="text-sm font-semibold text-zinc-100">{item.name}</h3>
        <span className="rounded-md border border-indigo-500/30 text-indigo-200 px-2 py-0.5 text-xs">Polling Stream</span>
        <span className="rounded-md border border-zinc-700 text-xs px-2 py-0.5">{item.status}</span></div>
        <p className="text-xs text-zinc-400 mt-1">Your workers pull retained events over HTTPS. No public receiver or HTTP signing key.</p>
        <DestinationIdRow id={item.id} name={item.name} copyToClipboard={copyToClipboard}/>
      </div>
      <div className="flex gap-2 flex-wrap">
        <button className={button} disabled={!canEdit||busy} onClick={onEdit}>Edit</button>
        <button className={button} disabled={!canEdit||busy} onClick={onToggle}>{active?'Pause':'Resume'}</button>
        <button className={button} disabled={busy} onClick={()=>{if(open){setOpen(false);setSecret(null);setGroup(null);setInventory(null);setCredentials([]);return;}setOpen(true);void run(loadInventory);}}>
          {open?'Close Consumers':'Manage Consumers'}
        </button>
      </div>
    </div>
    {open&&<div className="rounded-lg border border-zinc-800 bg-[#09090b] p-3 space-y-3 text-xs">
      {error&&<p role="alert" className="text-rose-300">{error}</p>}
      <button type="button" className={button} disabled={busy} onClick={()=>void run(loadInventory)}>Refresh Consumers</button>
      {inventory&&<>
        <p className="text-zinc-300">{inventory.group_count} / {inventory.group_limit} consumer groups</p>
        {inventory.groups.map(g=><div key={g.id} className="flex flex-wrap items-center justify-between gap-2 border-b border-zinc-800 pb-2">
          <div><span className="font-medium text-zinc-100">{g.name}</span><p className="text-zinc-400">Retained backlog: {g.retained_backlog} · Lag: {g.lag} · Committed position: {g.acknowledged_position}</p>
          <p className="text-zinc-400">Oldest unacknowledged: {ago(g.oldest_unacknowledged_age_seconds)} · Last fetch: {timestamp(g.last_fetch_at)} · Last ack: {timestamp(g.last_ack_at)}</p>
          {g.retention_gap&&<p className="text-amber-300">Retention gap: this group is behind retained data.</p>}</div>
          <button type="button" className={button} disabled={busy} onClick={()=>choose(g)}>Credentials</button>
        </div>)}
        {canEdit&&active&&inventory.group_count<inventory.group_limit&&<div className="flex flex-wrap gap-2">
          <input aria-label="Consumer group name" maxLength={120} className={field+' flex-1 min-w-32'} value={name} onChange={e=>setName(e.target.value)} placeholder="Consumer group name" />
          <button type="button" className={button} disabled={busy||!name.trim()} onClick={register}>Add Consumer Group</button>
        </div>}
      </>}
      {group&&<div className="space-y-3 border-t border-zinc-800 pt-3">
        <h4 className="font-medium">{group.name}: consumer credentials</h4>
        <details className="border border-zinc-800 rounded-md p-3 space-y-2">
          <summary className="cursor-pointer text-zinc-300">Worker connection</summary>
          <p className="text-zinc-400">Use your Hookstride public API origin and a consumer credential, not a project API key. Workers in this group claim disjoint batches of up to 10 events for 60 seconds. Acknowledge each successfully processed delivery with its returned lease ID and position.</p>
          <p className="font-mono break-all text-zinc-300">POST /api/v2/polling/{projectId}/{item.id}/{group.id}/poll/</p>
          <code className="block text-zinc-400">{'{"limit":10}'}</code>
          <p className="font-mono break-all text-zinc-300">POST /api/v2/polling/{projectId}/{item.id}/{group.id}/ack/</p>
          <code className="block text-zinc-400">{'{"lease_id":"<returned lease ID>","position":"1"}'}</code>
          <p className="text-zinc-500">Send Authorization: Bearer &lt;consumer credential&gt; with both requests. Use the actual lease ID and string position returned by poll. Unacknowledged claims expire and become available to another worker without an extra intake charge. The committed group position advances only across contiguous acknowledgements.</p>
        </details>
        {secret&&<div role="status" className="rounded-md p-3 bg-amber-500/10 border border-amber-500/30 space-y-2">
          <p>Copy this credential now. It will not be shown again.</p><code className="select-all break-all block">{secret.token}</code>
          <button type="button" className={button} onClick={async()=>{try{await navigator.clipboard.writeText(secret.token);setCopied(true);}catch{setError('Clipboard unavailable. Copy the displayed credential manually.');}}}>{copied?'Copied':'Copy Credential'}</button>
          <button type="button" className={button} onClick={()=>setSecret(null)}>Dismiss</button>
        </div>}
        {credentials.map(k=><div key={k.id} className="border border-zinc-800 rounded-md p-2 space-y-1">
          <p className="font-mono">{k.prefix}</p>
          <p className="text-zinc-400">{[k.allow_read?'Read events':null,k.allow_ack?'Acknowledge events':null].filter(Boolean).join(' · ')} · {k.revoked_at?'Revoked':new Date(k.expires_at)<=new Date()?'Expired':<>Expires <DashboardDate value={k.expires_at}/></>}</p>
          {!k.revoked_at&&canEdit&&<div className="flex gap-2 flex-wrap">
            <button type="button" className={button} disabled={busy||!active||new Date(k.expires_at)<=new Date()} onClick={()=>{if(window.confirm('Rotate and revoke this existing credential?'))issue(k.id);}}>Rotate</button>
            <button type="button" className={button} disabled={busy} onClick={()=>{if(window.confirm('Revoke this consumer credential?'))void run(async()=>{await mutate('revoke',{consumer:group.id,credential:k.id});setSecret(null);await loadCredentials(group);});}}>Revoke</button>
          </div>}
        </div>)}
        {cursor&&<button type="button" className={button} disabled={busy} onClick={()=>void run(()=>loadCredentials(group,cursor))}>More Credentials</button>}
        {canEdit&&active&&<div className="p-2 border border-zinc-800 rounded-md space-y-2">
          <label className="flex gap-2"><input type="checkbox" checked disabled/> Read events (required to claim leases)</label>
          <label className="flex gap-2"><input type="checkbox" checked={ack} onChange={e=>setAck(e.target.checked)}/> Acknowledge events</label>
          <label className="block">Expires in days<input aria-label="Credential expiry in days" type="number" min={1} max={365} className={field} value={expiry} onChange={e=>setExpiry(Number(e.target.value))}/></label>
          <button type="button" className={button} disabled={busy||expiry<1||expiry>365} onClick={()=>issue()}>Issue Consumer Credential</button>
        </div>}
        {canEdit&&<div className="space-y-2"><p className="text-zinc-400">Deleting a group revokes its credentials and removes only its own progress. Retained stream events are not deleted.</p>
          <input aria-label="Confirm consumer group name" className={field} value={confirmation} onChange={e=>setConfirmation(e.target.value)} placeholder={'Type '+group.name+' to confirm'} />
          <button type="button" className={button+' text-rose-300'} disabled={busy||confirmation!==group.name} onClick={()=>void run(async()=>{await mutate('delete-group',{consumer:group.id,confirmation_name:confirmation});setGroup(null);setSecret(null);setCredentials([]);setConfirmation('');await loadInventory();})}>Delete Consumer Group</button>
        </div>}
      </div>}
    </div>}
  </article>;
}
