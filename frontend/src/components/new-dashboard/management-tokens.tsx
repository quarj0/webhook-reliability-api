"use client";

import {useEffect, useRef, useState} from "react";
import Link from "next/link";
import {DashboardDate} from "../dashboard-date";
import {parseManagementPage,type ManagementCredential} from "@/lib/management-tokens";
import {liveRequest} from "./live-dashboard-api";

const root="/api/control/security/management-token";
const field="rounded-lg border border-zinc-800 bg-zinc-900 px-3 py-2 disabled:opacity-50";

export function ManagementTokens(){
  const [page,setPage]=useState(1);
  const [revision,refresh]=useState(0);
  const [rows,setRows]=useState<ManagementCredential[]>();
  const [more,setMore]=useState(false);
  const [secret,setSecret]=useState("");
  const pendingLock=useRef(new Set<string>());
  const [pending,setPending]=useState<ReadonlySet<string>>(()=>new Set());
  const [error,setError]=useState("");
  const [denial,setDenial]=useState<number|null>(null);
  const alive=useRef(false);
  useEffect(()=>{alive.current=true;return()=>{alive.current=false;};},[]);
  useEffect(()=>{
    const controller=new AbortController();
    const signal=controller.signal;
    liveRequest(root+"s?page="+page,{signal}).then(data=>{
      if(signal.aborted)return;
      const parsed=parseManagementPage(data,page,50);
      if(!parsed)throw Error();
      setRows(parsed.tokens);setMore(parsed.has_more);setDenial(null);setError("");
    }).catch((failure:unknown)=>{
      if(signal.aborted)return;
      const status=typeof failure==="object"&&failure!==null&&"status" in failure?failure.status:null;
      setRows(undefined);setMore(false);
      if(status===401||status===403){
        setSecret("");setDenial(status);
        setError(status===401?"Sign in again to view your account credentials.":"Management tokens require an enabled authenticator and an MFA-verified sign-in.");
      }else{
        setDenial(null);
        setError(status===429?"Too many requests. Try again shortly.":"Management token history is temporarily unavailable.");
      }
    });
    return ()=>controller.abort();
  },[page,revision]);
  function reload(value:number){
    setRows(undefined);
    setError("");setDenial(null);
    setPage(value);
    refresh(v=>v+1);
  }
  async function write(body:object,id?:string){
    const token=id??"create";
    if(pendingLock.current.has(token)||secret||!rows||denial)return;
    if(id&&!window.confirm("Revoke this token? Applications using it will lose access."))return;
    pendingLock.current.add(token);
    setPending(new Set(pendingLock.current));
    setError("");
    try{
      const result=await liveRequest(id?root+"s/"+encodeURIComponent(id)+"/revoke":root,{method:"POST",body:JSON.stringify(body)});
      if(!alive.current)return;
      if(id){
        if(result.credential?.id!==id||result.credential.status!=="revoked")throw Error();
      }else{
        if(typeof result.token!=="string"||!result.token)throw Error();
        setSecret(result.token);
      }
      reload(id?page:1);
    }catch(failure:unknown){
      if(!alive.current)return;
      const status=typeof failure==="object"&&failure!==null&&"status" in failure?failure.status:null;
      setRows(undefined);setMore(false);
      if(status===401||status===403){setSecret("");setDenial(status);setError("Sign in with your authenticator before managing credentials.");}
      else setError("Change unconfirmed. Refresh the list before retrying.");
    }finally{
      pendingLock.current.delete(token);
      if(alive.current)setPending(new Set(pendingLock.current));
    }
  }
  return <details className="rounded-xl border border-zinc-800 bg-[#111113] p-5 space-y-3 text-xs">
    <summary className="cursor-pointer font-semibold text-sm">Account management tokens</summary>
    <p className="text-zinc-400">These existing management tokens inherit your account permissions across projects. MFA is required.</p>
    {secret?<div className="space-y-2"><p>Copy this token now. It will only appear once.</p><code className="block break-all select-all">{secret}</code><button className={field} onClick={()=>setSecret("")}>Done</button></div>:
    rows&&!denial?<form className="flex gap-2 flex-wrap items-center" onSubmit={e=>{
      e.preventDefault();
      const data=new FormData(e.currentTarget);
      void write({label:String(data.get("label")).trim(),expires_days:Number(data.get("days"))});
    }}>
      <input className={field} name="label" aria-label="Token name" placeholder="Token name" maxLength={80} required/>
      <label>Expires in <input className={field+" w-20"} name="days" type="number" defaultValue={30} min={1} max={365} required/> days</label>
      <button className={field} disabled={pending.has("create")||!rows}>Create token</button>
    </form>:null}
    {error&&<div role="alert" className="space-y-2 text-zinc-300"><p>{error}</p>{denial===403&&<p>Turn on two-step verification in Authentication &amp; MFA below if needed, then sign in again. Your existing tokens are unchanged.</p>}{denial?<Link href="/login" className="text-indigo-300 underline">Sign in again</Link>:<button onClick={()=>reload(page)} className="text-indigo-300 underline">Refresh</button>}</div>}
    {!rows&&!error&&<div className="h-6 motion-safe:animate-pulse bg-zinc-800 rounded"/>}
    {rows?.length===0&&<p>No management tokens.</p>}
    {rows?.map(row=><div key={row.id} className="flex flex-wrap gap-3 items-center border-t border-zinc-800 pt-3">
      <span>{row.name}</span><code>{row.masked_token}</code><span>{row.status}</span><span>Expires <DashboardDate value={row.expires_at}/></span>
      {row.status==="active"&&<button className="ml-auto text-rose-300" disabled={pending.has(row.id)||!!secret} onClick={()=>void write({},row.id)}>Revoke</button>}
    </div>)}
    {rows&&page>1&&<button className={field} onClick={()=>reload(page-1)}>Previous</button>}
    {rows&&more&&<button className={field} onClick={()=>reload(page+1)}>Next</button>}
  </details>;
}
