"use client";

import { useState, type FormEvent } from "react";
import { useRouter } from "next/navigation";
import toast from "react-hot-toast";
import { DashboardWorkspaceProfile } from "@/components/dashboard-workspace-panels";
import { SettingsDialog } from "@/components/settings-dialog";

export function WorkspaceSettingsManager({id,name}:{id:string;name:string}) {
  const router = useRouter();
  const [value,setValue] = useState(name);
  const [confirmation,setConfirmation] = useState("");
  const [busy,setBusy] = useState(false);
  const [open,setOpen] = useState(false);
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
      if (method === "DELETE") {setOpen(false);router.replace("/dashboard");}
      setConfirmation("");
      router.refresh();
    } catch {toast.error("Workspace service unavailable.");}
    finally {setBusy(false);}
  }
  return <DashboardWorkspaceProfile
    name={value} onNameChange={setValue} onSave={event => void submit(event, "PATCH")}
    disabled={busy || !value.trim() || value.trim() === name}
    details={[
      { caption: "Delivery Data Plane", value: "Unavailable" },
      { caption: "Tenant Isolation", value: "Workspace-scoped projects" },
      { caption: "Default Protection", value: "Managed per project" },
    ]}
    lifecycle={<details><summary>Delete workspace</summary>
      <p>All projects and members lose access. Future workspace renewals stop. Your Hookstride account stays active; retained billing and delivery records remain subject to retention policies.</p>
      <button type="button" className="workspace-button workspace-button-danger" disabled={busy} onClick={()=>{setConfirmation("");setOpen(true);}}>Delete workspace</button>
      {open && <SettingsDialog title="Delete workspace" busy={busy} onClose={()=>setOpen(false)}>
        <p>All projects and members will lose access to <strong>{name}</strong>. Your Hookstride account stays active.</p>
        <form onSubmit={event=>void submit(event,"DELETE")}>
          <label className="workspace-field" htmlFor="workspace-confirmation">Type <strong>{name}</strong> to confirm deletion.
            <input id="workspace-confirmation" value={confirmation} onChange={event=>setConfirmation(event.target.value)} autoComplete="off" spellCheck={false} disabled={busy} autoFocus/>
          </label>
          <div className="workspace-actions">
            <button type="submit" className="workspace-button workspace-button-danger" disabled={busy || confirmation !== name}>{busy?"Deleting…":"Delete workspace"}</button>
            <button type="button" className="workspace-button workspace-button-alt" disabled={busy} onClick={()=>setOpen(false)}>Cancel</button>
          </div>
        </form>
      </SettingsDialog>}
    </details>}
  />;
}
