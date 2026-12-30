'use client';
import { useState, type FormEvent } from 'react';
import { X } from 'lucide-react';

type Kind = 'source' | 'destination';
type Item = { id: string; name: string; url?: string; transport?: string; deduplication?: boolean | null };
type Values = { name:string;url:string;transport?:string;deduplication:boolean };
const field='w-full rounded-lg bg-[#09090b] border border-zinc-800 px-3 py-2 text-xs text-zinc-100';
export function ResourceEditDialog({kind,item,onCancel,onSave,deduplicationReadOnly=false,saving=false}:{kind:Kind;item:Item;onCancel:()=>void;onSave:(values:Values)=>void;deduplicationReadOnly?:boolean;saving?:boolean}){
  const [name,setName]=useState(item.name);
  const [url,setUrl]=useState(item.url||'');
  const [deduplication,setDeduplication]=useState(item.deduplication??true);
  const [error,setError]=useState('');
  function submit(e:FormEvent){e.preventDefault();if(saving)return;if(!name.trim()){setError('Enter a display name.');return;}if(kind==='destination'&&item.transport!=='polling'){try{const target=new URL(url.trim());if(target.protocol!=='https:'||target.username||target.password)throw Error();}catch{setError('Enter an HTTPS receiver URL without embedded credentials.');return;}}onSave({name,url,transport:item.transport,deduplication});}
  return <div className="fixed inset-0 z-50 bg-black/75 flex items-center justify-center p-4"><form role="dialog" aria-modal="true" aria-label={'Edit '+kind} onSubmit={submit} onKeyDown={e=>{if(e.key==='Escape'){e.preventDefault();onCancel();}}} className="w-full max-w-md max-h-[90dvh] overflow-y-auto rounded-xl bg-[#111113] border border-zinc-800 p-5 space-y-4">
    <div className="flex items-center justify-between gap-2"><h3 className="text-sm font-semibold text-zinc-100">Edit {kind}</h3><button type="button" aria-label="Close editor" onClick={onCancel}><X className="w-4 h-4"/></button></div>
    <label className="block space-y-1 text-xs text-zinc-400"><span>Display name</span><input autoFocus required maxLength={120} className={field} value={name} onChange={e=>setName(e.target.value)}/></label>
    {kind==='destination'?(item.transport==='polling'?null:<label className="block space-y-1 text-xs text-zinc-400"><span>HTTPS receiver URL</span><input required type="url" className={field} value={url} onChange={e=>setUrl(e.target.value)}/></label>):<label className="flex items-center gap-2 text-xs text-zinc-300"><input type="checkbox" checked={deduplicationReadOnly&&item.deduplication==null?false:deduplication} disabled={deduplicationReadOnly} ref={node=>{if(node)node.indeterminate=deduplicationReadOnly&&item.deduplication==null;}} title={deduplicationReadOnly?'Deduplication settings are unavailable from the backend.':undefined} onChange={e=>setDeduplication(e.target.checked)}/>Enable deduplication</label>}
    {error&&<p role="alert" className="text-xs text-rose-300">{error}</p>}
    <p className="text-xs text-zinc-500">Existing delivery history is not rewritten. Changes affect this project's configuration.</p>
    <div className="flex justify-end gap-2"><button type="button" className="rounded-lg border border-zinc-700 px-3 py-2 text-xs" onClick={onCancel}>Cancel</button><button type="submit" disabled={saving} className="rounded-lg bg-indigo-600 px-3 py-2 text-xs font-medium text-white">Save Changes</button></div>
  </form></div>;
}
