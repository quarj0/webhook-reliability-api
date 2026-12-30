'use client';

import { useEffect, useRef } from "react";

type Pending = { method:"email"|"totp"; action:"copy"|"reveal"|"rotate"; challenge?:string };

export function DestinationSecretStepupDialog({pending,code,setCode,error,start,submit,close,busy,returnFocus}:{
  pending:Pending;code:string;setCode:(value:string)=>void;error:string;
  start:()=>void;submit:()=>void;close:()=>void;busy:boolean;returnFocus?:HTMLElement|null;
}) {
  const dialog=useRef<HTMLDialogElement>(null);
  const initial=useRef<HTMLButtonElement>(null);
  const input=useRef<HTMLInputElement>(null);
  const restore=useRef(returnFocus);
  useEffect(()=>{
    const node=dialog.current;
    if(!node)return;
    const previous=restore.current??document.activeElement;
    node.showModal();
    initial.current?.focus();
    return ()=>{
      if(node.open)node.close();
      if(previous instanceof HTMLElement && previous.isConnected)previous.focus();
    };
  },[]);
  useEffect(()=>{
    if(pending.challenge)input.current?.focus();
  },[pending.challenge]);
  const length=pending.method==="totp"?6:8;
  return <dialog ref={dialog} aria-labelledby="destination-stepup-title"
    className="m-auto w-[calc(100%_-_2rem)] max-w-sm rounded-xl border border-zinc-800 bg-[#111113] p-5 text-zinc-100 backdrop:bg-black/70"
    onCancel={event=>{event.preventDefault();if(!busy)close();}}>
    <form className="space-y-4" onSubmit={event=>{
      event.preventDefault();if(busy)return;
      if(pending.challenge)submit();else start();
    }}>
      <h2 id="destination-stepup-title" className="text-base font-semibold">Verify signing-secret action</h2>
      <p className="text-xs text-zinc-400">
        {pending.method==="totp" ? "Use your current authenticator code." : "Request a one-time code sent to your verified account email."}
        {" "}This verifies only your requested {pending.action} action.
      </p>
      {pending.challenge && <label className="block text-xs text-zinc-300">
        Verification code
        <input ref={input} type="password" inputMode="numeric" autoComplete="one-time-code"
          maxLength={length} value={code} onChange={event=>setCode(event.target.value.replace(/[^0-9]/g,""))}
          className="mt-1 w-full rounded border border-zinc-700 bg-[#09090b] p-2 text-zinc-100"/>
      </label>}
      {error && <p role="alert" className="text-xs text-amber-300">{error}</p>}
      <div className="flex justify-end gap-2">
        <button type="button" disabled={busy} onClick={close}
          className="rounded border border-zinc-700 px-3 py-2 text-xs text-zinc-300">Cancel</button>
        <button ref={initial} type="submit" disabled={busy || (!!pending.challenge && code.length!==length)}
          className="rounded bg-indigo-600 px-3 py-2 text-xs text-white disabled:opacity-50">
          {busy?"Verifying…":pending.challenge?"Verify and "+pending.action:pending.method==="email"?"Send verification code":"Continue with authenticator"}
        </button>
      </div>
    </form>
  </dialog>;
}
