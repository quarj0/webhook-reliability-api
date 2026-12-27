'use client';
import { DashboardDate } from "../dashboard-date";
import { PlanUpgradeNotice, usePlanRestriction } from "./plan-upgrade";
import { useRef, useState, type FormEvent, type Dispatch, type SetStateAction } from 'react';
import {liveRequest} from './live-dashboard-api';
import {type ChannelRow, parseMultiChannelCredentials} from '@/lib/notification-channels';
import { Plus, Trash2, Pencil, X } from 'lucide-react';

type ChannelType='email'|'slack'|'discord'|'teams'|'pagerduty'|'webhook';
type Channel={id:string;type:ChannelType;target:string;enabled:boolean;failure:boolean;recovery:boolean;lastTestAt?:string};
const labels:Record<ChannelType,string>={email:'Email',slack:'Slack',discord:'Discord',teams:'Microsoft Teams',pagerduty:'PagerDuty',webhook:'Custom Webhook'};
const field='w-full rounded-lg bg-[#09090b] border border-zinc-800 px-3 py-2 text-xs text-zinc-100';
const primary='inline-flex items-center gap-1.5 rounded-lg bg-indigo-600 px-3 py-2 text-xs text-white hover:bg-indigo-500 disabled:opacity-50';
const secondary='inline-flex items-center gap-1.5 rounded-lg bg-zinc-900 border border-zinc-700 px-3 py-2 text-xs text-zinc-200 hover:bg-zinc-800 disabled:opacity-50';
type Live = {root:string; channels?:ChannelRow[]; failure?:{enabled:boolean;recipient_email?:string}; recovery?:{enabled:boolean}; refresh:()=>void};
export function AlertChannels({live,channels:preview,setChannels,environment,plan}:{live?:Live;channels:Channel[];setChannels:Dispatch<SetStateAction<Channel[]>>;environment:string;plan:string}){
  const customAlertsLocked=usePlanRestriction("custom_webhook_alerts");
  const [draft,setDraft]=useState<Channel|null>(null);
  const [message,setMessage]=useState('');
  const [remove,setRemove]=useState<Channel|null>(null);
  const pendingLock=useRef(new Set<string>());
  const [pending,setPending]=useState<ReadonlySet<string>>(()=>new Set());
  const channels:Channel[]=live ? (live.channels??[]).filter(row=>row.configured).map(row=>({
    id:row.kind,type:row.kind,enabled:row.enabled,target:row.kind==='email'?live.failure?.recipient_email||'Verified owner email':'',
    failure:live.failure?.enabled===true,recovery:live.recovery?.enabled===true
  })) : preview;
  const available=live?.channels?.find(row=>row.eligible&&!row.configured);
  const entitled=(type:ChannelType)=>live ? live.channels?.some(row=>row.kind===type&&row.eligible) : type==='email'||plan==='team'||(plan==='flex'&&['slack','discord','teams'].includes(type));
  async function write(token:string, operation:()=>Promise<unknown>,success="Notification settings saved."){
    if(!live||pendingLock.current.has(token))return;
    pendingLock.current.add(token);
    setPending(new Set(pendingLock.current));
    try{
      await operation();
      setDraft(null);
      setMessage(success);
    }catch(error){
      const status=(error as {status?:number}).status;
      if(status===429 && error instanceof Error)setMessage(error.message);
      else if(success==="Test email queued.")setMessage("Could not confirm the test email. Check your inbox before retrying.");
      else setMessage("Could not confirm the change. Check the refreshed settings before retrying.");
    }
    finally{
      pendingLock.current.delete(token);
      setPending(new Set(pendingLock.current));
      live.refresh();
    }
  }
  function saveLive(channel:Channel,form:HTMLFormElement){
    if(!live)return;
    const kind=channel.type;
    const url=channel.target.trim();
    const body=parseMultiChannelCredentials(kind,kind==='pagerduty'?{routing_key:url}:kind==='webhook'?
      {url,secret:new FormData(form).get('secret')}:{url});
    if(kind!=='email'&&!body){setMessage('Check the channel credentials. Webhook secrets require 32–256 printable characters without spaces.');return;}
    void write(kind, async()=>{
      if(kind==='email'){
        const update=async(path:string,enabled:boolean)=>{
          const result=await liveRequest(path,{method:'PUT',body:JSON.stringify({enabled})});
          if(result?.enabled!==enabled)throw Error();
        };
        if(live.failure && channel.failure!==live.failure.enabled)await update(live.root,channel.failure);
        if(live.recovery && channel.recovery!==live.recovery.enabled)await update(live.root.replace(/alerts$/,'recovery-alerts'),channel.recovery);
      }else{
        await liveRequest(live.root+'/channels/'+kind,{method:'PUT',body:JSON.stringify(body)});
      }
    });
  }
  const patch=(id:string,update:Partial<Channel>)=>setChannels(prev=>prev.map(c=>c.id===id?{...c,...update}:c));
  function save(e:FormEvent<HTMLFormElement>){e.preventDefault();if(!draft)return;if(live)return saveLive(draft,e.currentTarget);const target=draft.target.trim();if(!entitled(draft.type)){setMessage('Upgrade to configure this channel.');return;}if(!target||(!draft.failure&&!draft.recovery)){setMessage('Enter a destination and select at least one notification type.');return;}if(draft.type==='email'&&!/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(target)){setMessage('Enter a valid email address.');return;}if(draft.type!=='email'){try{const u=new URL(target);if(u.protocol!=='https:'||u.username||u.password)throw Error();}catch{setMessage('Enter a valid HTTPS integration URL.');return;}}if(channels.some(c=>c.id!==draft.id&&c.type===draft.type&&c.target.toLowerCase()===target.toLowerCase())){setMessage('This notification channel already exists.');return;}setChannels(prev=>prev.some(c=>c.id===draft.id)?prev.map(c=>c.id===draft.id?{...draft,target}:c):[...prev,{...draft,target}]);setDraft(null);setMessage('Notification settings saved.');}
  return <div className={live?"space-y-4 p-4 bg-[#111113] rounded-xl border border-zinc-800":"space-y-4"}>
    <div className="flex flex-wrap items-center justify-between gap-3"><div><h2 className="text-sm font-semibold text-zinc-100">Notification Channels</h2><p className="mt-1 text-xs text-zinc-400">Configure failure and recovery notifications for this project.</p></div><button type="button" disabled={!!live&&(!available||pending.has(available.kind)||(!live.failure?.enabled&&!live.recovery?.enabled))} className={primary} onClick={()=>{setMessage('');setDraft({id:crypto.randomUUID(),type:available?.kind??'email',target:'',enabled:true,failure:live?!!live.failure?.enabled:true,recovery:live?!!live.recovery?.enabled:true});}}><Plus className="w-4 h-4"/>Add Channel</button></div>
    {environment==="Testing"&&<div className="space-y-2"><PlanUpgradeNotice feature="slack_alerts" showBillingLink={!customAlertsLocked}/><PlanUpgradeNotice feature="custom_webhook_alerts"/></div>}
    {message&&!draft&&<p role="status" className="text-xs text-indigo-300">{message}</p>}
    {!channels.length&&<div className="p-6 rounded-xl border border-dashed border-zinc-800 text-center text-xs text-zinc-400">{live&&!live.channels?<div className="h-6 rounded bg-zinc-800 motion-safe:animate-pulse"/>:"No notification channels configured."}</div>}
    <div className="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-3 gap-4">{channels.map(c=><div key={c.id} className="p-4 rounded-xl bg-[#111113] border border-zinc-800/90 space-y-3 min-w-0"><div className="flex items-center justify-between gap-2"><h3 className="text-xs font-semibold text-zinc-100">{labels[c.type]}</h3><span className={"rounded px-2 py-1 font-mono text-[11px] "+(c.enabled&&entitled(c.type)?"bg-emerald-500/10 text-emerald-400":"bg-zinc-800 text-zinc-400")}>{!entitled(c.type)?'Upgrade required':c.enabled?'Active':'Paused'}</span></div><p className="font-mono text-xs text-zinc-400 break-all">{c.type==='email'?c.target:live&&c.type==='pagerduty'?'Configured routing key':c.target.startsWith('#')?c.target:'Configured HTTPS endpoint'}</p><p className="text-xs text-zinc-400">{[c.failure?'Failure':'',c.recovery?'Recovery':''].filter(Boolean).join(' · ')}</p><div className="flex flex-wrap gap-2"><button type="button" disabled={pending.has(c.type)||(!entitled(c.type)&&!c.enabled)} className={secondary} onClick={()=>live?void write(c.type, ()=>liveRequest(live.root+'/channels/'+c.type,{method:'PATCH',body:JSON.stringify({enabled:!c.enabled})})):patch(c.id,{enabled:!c.enabled})}>{c.enabled?'Pause':'Resume'}</button><button type="button" className={secondary} onClick={()=>{setMessage('');setDraft({...c});}}><Pencil className="w-3 h-3"/>Edit</button><button type="button" className={secondary} disabled={!!live} title={live?"Channel deletion is unavailable. Pause this channel instead.":undefined} onClick={()=>setRemove(c)}><Trash2 className="w-3 h-3"/>Delete</button><button type="button" disabled={!entitled(c.type)||!c.enabled||pending.has(c.type)||(live?c.type!=='email'||!live.failure?.enabled:environment!=='Testing')} className={secondary} onClick={()=>{if(live)return void write(c.type, async()=>{const result=await liveRequest(live.root+'/test',{method:'POST'});if(!result?.queued)throw Error();},'Test email queued.');patch(c.id,{lastTestAt:new Date().toISOString()});setMessage('Test notification simulated; no external notification sent.');}}>Send test notification</button></div>{c.lastTestAt&&<p className="text-xs text-zinc-500">Last simulated test: <DashboardDate value={c.lastTestAt}/></p>}</div>)}</div>
    {draft&&<div className="fixed inset-0 z-50 bg-black/75 flex items-center justify-center p-4"><form role="dialog" aria-modal="true" aria-label="Configure notification channel" onSubmit={save} className="max-h-[90vh] overflow-y-auto w-full max-w-md rounded-xl bg-[#111113] border border-zinc-800 p-5 space-y-4"><div className="flex justify-between"><h3 className="text-sm font-semibold text-zinc-100">Configure notification channel</h3><button type="button" aria-label="Close channel form" onClick={()=>setDraft(null)}><X className="w-4 h-4"/></button></div><label className="block text-xs text-zinc-400 space-y-1"><span>Channel type</span><select disabled={!!live&&channels.some(c=>c.id===draft.id)} aria-label="Channel type" className={field} value={draft.type} onChange={e=>setDraft({...draft,type:e.target.value as ChannelType,target:''})}>{Object.entries(labels).map(([type,label])=><option key={type} value={type} disabled={!entitled(type as ChannelType)||!!live&&channels.some(c=>c.type===type)}>{label}</option>)}</select></label><label className="block text-xs text-zinc-400 space-y-1"><span>Notification destination</span><input aria-label="Notification destination" required className={field} readOnly={!!live&&draft.type==='email'} autoComplete="off" type={live?(draft.type==='email'?'text':'password'):draft.type==='email'?'email':'url'} value={draft.target} onChange={e=>setDraft({...draft,target:e.target.value})}/></label>{live&&draft.type==='webhook'&&<label className="block text-xs">Signing secret<input className={field} type="password" name="secret" autoComplete="off" required/></label>}
      <fieldset disabled={!!live&&draft.type!=='email'} className="space-y-2 text-xs text-zinc-300"><legend className="text-zinc-400">{live?'Notifications across all project channels':'Notifications'}</legend><label className="flex items-center gap-2"><input type="checkbox" disabled={!!live&&typeof live.failure?.enabled!=="boolean"} checked={draft.failure} onChange={e=>setDraft({...draft,failure:e.target.checked})}/>Delivery failure</label>{(!live||live.recovery)&&<label className="flex items-center gap-2"><input type="checkbox" checked={draft.recovery} onChange={e=>setDraft({...draft,recovery:e.target.checked})}/>Delivery recovery</label>}</fieldset>{environment==="Testing"&&<><PlanUpgradeNotice feature="slack_alerts" showBillingLink={!customAlertsLocked} onBeforeBilling={()=>setDraft(null)}/><PlanUpgradeNotice feature="custom_webhook_alerts" onBeforeBilling={()=>setDraft(null)}/></>}{message&&<p role="alert" className="text-xs text-rose-300">{message}</p>}<div className="flex justify-end gap-2"><button type="button" className={secondary} onClick={()=>setDraft(null)}>Cancel</button><button type="submit" disabled={pending.has(draft.type)||!entitled(draft.type)} className={primary}>Save Channel</button></div></form></div>}
    {remove&&<div className="fixed inset-0 z-50 bg-black/75 flex items-center justify-center p-4"><div role="dialog" aria-modal="true" aria-label="Delete notification channel" className="w-full max-w-md rounded-xl bg-[#111113] border border-zinc-800 p-5 space-y-4"><h3 className="text-sm font-semibold text-zinc-100">Delete notification channel?</h3><p className="text-xs text-zinc-400">This removes the configured channel from this project.</p><div className="flex justify-end gap-2"><button type="button" className={secondary} onClick={()=>setRemove(null)}>Cancel</button><button type="button" className="rounded-lg bg-rose-600 text-xs px-3 py-2 text-white" onClick={()=>{setChannels(prev=>prev.filter(c=>c.id!==remove.id));setRemove(null);}}>Confirm Deletion</button></div></div></div>}
  </div>;
}
