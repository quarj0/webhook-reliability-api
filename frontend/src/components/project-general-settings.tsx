"use client";
import {useState,type FormEvent} from "react";
import {useRouter} from "next/navigation";
import {Pencil,Copy,Check} from "lucide-react";
import toast from "react-hot-toast";
import {SettingsDialog} from "@/components/settings-dialog";

export function SettingsIdentity({id,name,slug,workspaceId,workspaceName,active,canEditProject,canEditWorkspace}:{id:string;name:string;slug:string;workspaceId:string;workspaceName:string;active:boolean;canEditProject:boolean;canEditWorkspace:boolean}) {
  const router=useRouter();
  const [editing,setEditing]=useState<"project"|"workspace"|null>(null);
  const [value,setValue]=useState("");
  const [busy,setBusy]=useState(false);
  const [copied,setCopied]=useState(false);
  const original=editing==="workspace"?workspaceName:name;
  function edit(target:"project"|"workspace") {
    setValue(target==="workspace"?workspaceName:name);
    setEditing(target);
  }
  async function save(event:FormEvent) {
    event.preventDefault();
    if(busy||!editing||!value.trim()||value.trim()===original)return;
    setBusy(true);
    try {
      const url=editing==="workspace"?"/api/workspaces/"+workspaceId:"/api/control/projects/"+id;
      const response=await fetch(url,{method:"PATCH",headers:{"Content-Type":"application/json"},body:JSON.stringify({name:value.trim()})});
      if(response.status===401){router.replace("/login");return;}
      if(!response.ok){toast.error("Could not update the name. Check your permissions and try again.");return;}
      toast.success(editing==="workspace"?"Workspace name updated.":"Project name updated.");
      setEditing(null);
      router.refresh();
    }catch{toast.error("Could not reach settings. Try again.");}
    finally{setBusy(false);}
  }
  async function copy() {
    try {await navigator.clipboard.writeText(id);setCopied(true);toast.success("Project ID copied.");}
    catch {toast.error("Select the Project ID to copy it manually.");}
  }
  return <>
    <dl className="hs-settings-identity" aria-label="Project details">
      <dt>Project name</dt><dd><span>{name}</span>{canEditProject&&<button type="button" className="hs-settings-icon" aria-label="Edit project name" title="Edit project name" onClick={()=>edit("project")}><Pencil size={15}/></button>}</dd>
      <dt>Project slug</dt><dd><code>{slug}</code><small className="workspace-muted">Automatically generated</small></dd>
      <dt>Workspace</dt><dd><span>{workspaceName}</span>{canEditWorkspace&&<button type="button" className="hs-settings-icon" aria-label="Edit workspace name" title="Edit workspace name" onClick={()=>edit("workspace")}><Pencil size={15}/></button>}</dd>
      <dt>Project ID</dt><dd><code className="select-all">{id}</code><button type="button" className="hs-settings-icon" aria-label="Copy Project ID" title="Copy Project ID" onClick={()=>void copy()}>{copied?<Check size={15}/>:<Copy size={15}/>}</button></dd>
      <dt>Status</dt><dd>{active?"Active":"Inactive"}</dd>
    </dl>
    {editing&&<SettingsDialog title={editing==="workspace"?"Edit workspace name":"Edit project name"} busy={busy} onClose={()=>setEditing(null)}>
      <form onSubmit={event=>void save(event)}>
        <label className="workspace-field">{editing==="workspace"?"New workspace name":"New project name"}<input required autoFocus maxLength={120} value={value} onChange={event=>setValue(event.target.value)} disabled={busy}/></label>
        <div className="workspace-actions"><button className="workspace-button" disabled={busy||!value.trim()||value.trim()===original}>{busy?"Saving…":"Save changes"}</button><button type="button" className="workspace-button workspace-button-alt" disabled={busy} onClick={()=>setEditing(null)}>Cancel</button></div>
      </form>
    </SettingsDialog>}
  </>;
}
