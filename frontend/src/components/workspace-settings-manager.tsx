"use client";

import { useState, type FormEvent } from "react";
import { useRouter } from "next/navigation";
import toast from "react-hot-toast";

export function WorkspaceSettingsManager({id,name}:{id:string;name:string}) {
  const router = useRouter();
  const [value,setValue] = useState(name);
  const [confirmation,setConfirmation] = useState("");
  const [busy,setBusy] = useState(false);
  async function submit(event:FormEvent, method:"PATCH"|"DELETE") {
    event.preventDefault();
    if (busy || (method === "DELETE" && confirmation !== name)) return;
    setBusy(true);
    try {
      const response = await fetch("/api/workspaces/"+id,{method,headers:{"Content-Type":"application/json"},body:JSON.stringify(method === "PATCH" ? {name:value} : {confirmation_name:confirmation})});
      if (response.status === 401) {router.replace("/login");return;}
      if (!response.ok) {
        const error = await response.json().catch(()=>null);
        toast.error(typeof error?.detail === "string" ? error.detail : "Could not update workspace.");return;
      }
      toast.success(method === "PATCH" ? "Workspace renamed." : "Workspace deleted.");
      if (method === "DELETE") router.replace("/dashboard");
      setConfirmation("");
      router.refresh();
    } catch {toast.error("Workspace service unavailable.");}
    finally {setBusy(false);}
  }
  return <>
    <section className="workspace-card">
      <h2>Workspace name</h2>
      <form onSubmit={event=>void submit(event,"PATCH")}>
        <label htmlFor="workspace-name">Organization name</label>
        <input id="workspace-name" value={value} maxLength={120} required onChange={event=>setValue(event.target.value)} disabled={busy}/>
        <button className="workspace-button" disabled={busy || !value.trim() || value.trim() === name}>Save changes</button>
      </form>
    </section>
    <section className="workspace-card">
      <h2>Delete workspace</h2>
      <p>All projects and members lose access. Future workspace renewals stop. Your Hookstride account stays active; retained billing and delivery records remain subject to retention policies.</p>
      <form onSubmit={event=>void submit(event,"DELETE")}>
        <label htmlFor="workspace-confirmation">Type <strong>{name}</strong> to confirm.</label>
        <input id="workspace-confirmation" value={confirmation} onChange={event=>setConfirmation(event.target.value)} autoComplete="off" spellCheck={false} disabled={busy}/>
        <button className="workspace-button workspace-button-danger" disabled={busy || confirmation !== name}>Delete workspace</button>
      </form>
    </section>
  </>;
}
