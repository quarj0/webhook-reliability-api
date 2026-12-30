'use client';
import { liveRequest } from './live-dashboard-api';
import { accountSupportHeader, accountSupportValue } from '@/lib/dashboard-support-scope';
import { useEffect, useState, type Dispatch, type SetStateAction, type FormEvent } from 'react';
type Ticket={id:string;subject:string;message:string;projectId:string;createdAt:string;status:string;reference?:string;updated_at?:string;email_required?:boolean};
const field='w-full rounded-lg bg-[#09090b] border border-zinc-800 px-3 py-2 text-xs text-zinc-100';
import { HumanSupportThread } from "../human-support-thread";
export function SupportTickets({live=false,tickets:preview,setTickets,projectId,environment}:{live?:boolean;tickets:Ticket[];setTickets:Dispatch<SetStateAction<Ticket[]>>;projectId:string;environment:string}){
  const [thread,setThread]=useState("");
  const [open,setOpen]=useState(false);
  const [subject,setSubject]=useState('');
  const [message,setMessage]=useState('');
  const [rows,setRows]=useState<Ticket[]>([]);
  const [busy,setBusy]=useState(false);
  const [notice,setNotice]=useState('');
  const [version,refresh]=useState(0);
  const [page,setPage]=useState(1);
  const [next,setNext]=useState<number|null>(null);
  const [loading,setLoading]=useState(live);
  const tickets=live?rows:preview;
  useEffect(()=>{
    if(!live)return;
    const controller=new AbortController();
    liveRequest('/api/support/human?page='+page,{signal:controller.signal}).then(data=>{
      if(!Array.isArray(data?.tickets))throw Error();
      if(!controller.signal.aborted){setRows(data.tickets);setNext(data.next_page??null);}
    }).catch(()=>{if(!controller.signal.aborted)setNotice('Could not refresh tickets.');})
      .finally(()=>{if(!controller.signal.aborted)setLoading(false);});
    return ()=>controller.abort();
  },[live,version,page]);
  async function write(ticket?:Ticket){
    if(busy)return;
    setBusy(true);
    setNotice('');
    try {
      const result=await liveRequest(ticket?'/api/support/human?ticket='+encodeURIComponent(ticket.id):'/api/support/tickets',{
        method:'POST',headers:{[accountSupportHeader]:accountSupportValue},
        body:JSON.stringify(ticket?{action:'reopen',version:ticket.updated_at}:
          {subject:subject.trim(),description:message.trim(),category:'technical',inbox_version:1})
      });
      if(!ticket){
        if(!result?.reference)throw Error('Ticket creation could not be confirmed.');
        setNotice('Ticket '+result.reference);
        setPage(1);setOpen(false);setSubject('');setMessage('');
      }
      refresh(v=>v+1);
    }catch(error){setNotice(error instanceof Error?error.message:'Ticket update failed.');}
    finally{setBusy(false);}
  }
  function create(e:FormEvent){e.preventDefault();if(!subject.trim()||!message.trim())return;if(live)return void write();setTickets(prev=>[{id:crypto.randomUUID(),subject:subject.trim(),message:message.trim(),projectId,createdAt:new Date().toISOString(),status:'Open'},...prev]);setOpen(false);setSubject('');setMessage('');}
  if(live && thread) return <div className="rounded-xl border border-zinc-800 bg-[#111113] p-4 min-w-0"><HumanSupportThread initialTicket={thread} onBack={()=>{setThread("");refresh(v=>v+1);}} /></div>;
  return <div className="p-5 rounded-xl bg-[#111113] border border-zinc-800/90 space-y-4 min-w-0"><h3 className="text-sm font-semibold text-zinc-100">Support Tickets</h3><p className="text-xs text-zinc-400">{live?'Recent support tickets for your account.':<>Create and track support requests in {environment}. Requests are stored locally until support is connected.</>}</p><button type="button" onClick={()=>setOpen(true)} className="w-full py-2 rounded-lg bg-indigo-600 text-xs font-medium text-white">Create Support Ticket</button><div className="space-y-3">{!open&&notice&&<p role="status" className="text-xs">{notice}</p>}{loading?<div className="h-12 rounded bg-zinc-800 motion-safe:animate-pulse"/>:tickets.length===0?<p className="text-xs text-zinc-500">No support tickets.</p>:tickets.map(ticket=><div key={ticket.id} className="rounded-lg border border-zinc-800 p-3 space-y-2 text-xs"><div className="flex flex-wrap justify-between gap-2"><span className="font-medium text-zinc-100 break-words">{ticket.subject}</span><span className="text-indigo-300">{ticket.status}</span></div><p className="text-zinc-400 whitespace-pre-wrap break-words">{ticket.message}</p><p className="text-zinc-500">{ticket.reference ?? 'HS-'+ticket.id.slice(0,8).toUpperCase()}</p>{live && !ticket.email_required && <button className="text-indigo-300 mr-3" onClick={()=>setThread(ticket.id)}>View conversation</button>}{live?(ticket.status==='resolved'&&!ticket.email_required&&<button type="button" disabled={busy} className="text-indigo-300" onClick={()=>void write(ticket)}>Reopen ticket</button>):<button type="button" className="text-indigo-300" onClick={()=>setTickets(prev=>prev.map(t=>t.id===ticket.id?{...t,status:t.status==='Open'?'Closed':'Open'}:t))}>{ticket.status==='Open'?'Close ticket':'Reopen ticket'}</button>}</div>)}</div>{live&&(next||page>1)&&<div className="flex justify-between text-xs text-indigo-300">
    <button disabled={page===1||loading} onClick={()=>{setLoading(true);setPage(page-1);}}>Previous</button>
    <button disabled={!next||loading} onClick={()=>{if(next){setLoading(true);setPage(next);}}}>Next</button>
  </div>}{open&&<div className="fixed inset-0 z-50 bg-black/75 flex items-center justify-center p-4"><form role="dialog" aria-modal="true" aria-label="Create Support Ticket" onSubmit={create} className="w-full max-w-md rounded-xl bg-[#111113] border border-zinc-800 p-5 space-y-4"><h3 className="text-sm font-semibold text-zinc-100">Create Support Ticket</h3><label className="block space-y-1 text-xs text-zinc-400"><span>Subject</span><input required minLength={live?5:1} maxLength={120} className={field} value={subject} onChange={e=>setSubject(e.target.value)}/></label><label className="block space-y-1 text-xs text-zinc-400"><span>Message</span><textarea required minLength={live?15:1} rows={5} maxLength={4000} className={field} value={message} onChange={e=>setMessage(e.target.value)}/></label>{notice&&<p role="status" className="text-xs">{notice}</p>}<div className="flex justify-end gap-2"><button type="button" className="px-3 py-2 rounded-lg border border-zinc-700 text-xs" onClick={()=>setOpen(false)}>Cancel</button><button type="submit" disabled={busy} className="px-3 py-2 rounded-lg bg-indigo-600 text-xs text-white">Save Ticket</button></div></form></div>}</div>;
}
