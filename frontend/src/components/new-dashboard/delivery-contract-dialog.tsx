/* eslint-disable @typescript-eslint/ban-ts-comment */
// @ts-nocheck
'use client';

import { useEffect, useState } from 'react';
import { X } from 'lucide-react';
import { PlanUpgradeNotice, usePlanRestriction } from './plan-upgrade';
const root='/api/dashboard/live';
const input='w-full rounded-lg border border-zinc-800 bg-[#09090b] px-3 py-2 text-xs text-zinc-100';
const secondary='rounded-lg border border-zinc-700 bg-zinc-900 px-3 py-2 text-xs text-zinc-200 disabled:opacity-50';
const primary='rounded-lg bg-indigo-600 px-3.5 py-2 text-xs text-white disabled:opacity-50';

export function DeliveryContractDialog({projectId,item,request,close}){
  const [state,setState]=useState(null);
  const [format,setFormat]=useState('envelope');
  const [mapping,setMapping]=useState('{}');
  const [sample,setSample]=useState('{"order":{"id":"sample-123"}}');
  const [eventType,setEventType]=useState('order.created');
  const [preview,setPreview]=useState(null);
  const [busy,setBusy]=useState(false);
  const [error,setError]=useState('');
  const [notice,setNotice]=useState('');
  const transformLocked=usePlanRestriction('payload_transformations');
  const restrictedFormat=transformLocked&&format!=='envelope';
  useEffect(()=>{
    const controller=new AbortController();
    request(root+'?'+new URLSearchParams({section:'delivery-contract',project:projectId,destination:item.id}),{signal:controller.signal}).then(data=>{
      if(controller.signal.aborted)return;
      if(!data?.contract)throw new Error('Delivery format unavailable.');
      setState(data);setFormat(data.contract.payload_format);setMapping(data.contract.field_map_json);
    }).catch(e=>{if(!controller.signal.aborted)setError(e.message||'Delivery format unavailable.');});
    return ()=>controller.abort();
  },[projectId,item.id,request]);
  async function submit(action){
    if(busy||!state||restrictedFormat||(action==='save'?!state.canSave:!state.canPreview))return;
    let fieldMap;
    try{
      fieldMap=format==='mapped'?JSON.parse(mapping):{};
      if(!fieldMap||typeof fieldMap!=='object'||Array.isArray(fieldMap))throw Error('Use a JSON object for the field map.');
      if(action==='preview')JSON.parse(sample);
    }catch(e){setError(e.message||'Invalid JSON.');return;}
    setBusy(true);setError('');setNotice('');setPreview(null);
    try{
      const result=await request(root,{method:'POST',body:JSON.stringify({contract_action:action,project_id:projectId,destination_id:item.id,payload_format:format,field_map_json:format==='mapped'?mapping:'{}',...(action==='preview'?{event_type:eventType,payload_json:sample}:{})})});
      if(action==='save'){
        if(!result?.contract)throw Error('No saved contract was returned.');
        setState(prev=>({...prev,contract:result.contract}));setFormat(result.contract.payload_format);setMapping(result.contract.field_map_json);setNotice('Delivery format saved.');
      }else{
        if(typeof result?.body!=='string')throw Error('Preview unavailable.');
        setPreview(result);
      }
    }catch(e){setError(e.message||'Delivery format operation failed.');}
    finally{setBusy(false);}
  }
  return <div className="fixed inset-0 z-50 bg-black/75 flex items-center justify-center p-4"><div role="dialog" aria-modal="true" aria-label="Delivery Format" className="w-full max-w-xl max-h-[90vh] overflow-y-auto rounded-xl bg-[#111113] border border-zinc-800 p-5 space-y-4">
    <div className="flex justify-between gap-3"><div><h3 className="text-sm font-semibold">Delivery Format</h3><p className="text-xs text-zinc-400 break-all">{item.name}</p></div><button aria-label="Close delivery format" disabled={busy} onClick={close}><X className="w-4 h-4"/></button></div>
    {!state&&!error&&<p role="status" className="text-xs text-zinc-400">Loading current delivery format…</p>}
    {state&&<><p className="text-xs text-zinc-400">Receiver authentication: {state.contract.auth_mode}. This editor does not change authentication or signing secrets.</p>
    <label className="block text-xs space-y-1">Payload Format<select className={input} disabled={busy||!state.canSave} value={format} onChange={e=>{setFormat(e.target.value);setPreview(null);setNotice('');}}><option value="envelope">Signed envelope</option><option value="raw" disabled={transformLocked}>Raw JSON payload</option><option value="mapped" disabled={transformLocked}>Mapped JSON fields</option></select></label>
    {format==='mapped'&&<label className="block text-xs space-y-1">Field Map JSON<textarea className={input+' font-mono'} rows={5} maxLength={4096} disabled={busy||!state.canSave||restrictedFormat} value={mapping} onChange={e=>{setMapping(e.target.value);setPreview(null);setNotice('');}}/><span className="text-zinc-400">Example: {"{\"order_id\":\"payload.order.id\"}"}. Use payload paths, event.id, event.type, event.created_at, or scalar constants.</span></label>}
    <PlanUpgradeNotice feature="payload_transformations" onBeforeBilling={close}/>
    <p className="text-xs text-zinc-500">Raw and mapped formats are subject to backend plan eligibility. Existing delivery snapshots are not changed.</p>
    {state.canPreview&&<section className="rounded-lg border border-zinc-800 p-3 space-y-3"><h4 className="text-xs font-semibold">Non-delivering preview</h4><label className="block text-xs space-y-1">Sample Event Type<input className={input} value={eventType} maxLength={160} disabled={busy} onChange={e=>{setEventType(e.target.value);setPreview(null);}}/></label><label className="block text-xs space-y-1">Sample Payload<textarea className={input+' font-mono'} rows={4} maxLength={16384} disabled={busy} value={sample} onChange={e=>{setSample(e.target.value);setPreview(null);}}/></label><button className={secondary} disabled={busy||restrictedFormat} onClick={()=>submit('preview')}>Preview Payload</button>{preview&&<div><p className="text-xs text-zinc-400">{preview.bytes} bytes · backend preview</p><pre data-testid="delivery-preview" className="text-xs font-mono whitespace-pre-wrap break-all max-h-64 overflow-auto rounded-lg bg-[#09090b] p-3">{preview.body}</pre></div>}</section>}
    </>}
    {error&&<p role="alert" className="text-xs text-rose-300">{error}</p>}{notice&&<p role="status" className="text-xs text-emerald-300">{notice}</p>}
    <div className="flex justify-end gap-2"><button className={secondary} disabled={busy} onClick={close}>Close</button><button className={primary} disabled={busy||!state?.canSave||restrictedFormat} onClick={()=>submit('save')}>{busy?'Working…':'Save Delivery Format'}</button></div>
  </div></div>;
}
