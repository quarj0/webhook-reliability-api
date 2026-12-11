"use client";
import {useState,type FormEvent} from "react";
import {useRouter} from "next/navigation";
import toast from "react-hot-toast";

export function ProjectGeneralSettings({id,name,slug}:{id:string;name:string;slug:string}) {
  const router = useRouter();
  const [nextName,setName] = useState(name);
  const [nextSlug,setSlug] = useState(slug);
  const [busy,setBusy] = useState(false);
  async function save(event:FormEvent) {
    event.preventDefault();
    if (busy) return;
    setBusy(true);
    try {
      const response = await fetch("/api/control/projects/"+id,{method:"PATCH",headers:{"Content-Type":"application/json"},body:JSON.stringify({name:nextName.trim(),slug:nextSlug.trim()})});
      if (response.status === 401) {router.replace("/login");return;}
      if (!response.ok) {toast.error("Could not save project. Check the name and unique slug.");return;}
      toast.success("Project settings saved.");
      router.refresh();
    } catch {toast.error("Project settings unavailable.");}
    finally {setBusy(false);}
  }
  return <form className="workspace-form-grid" onSubmit={event=>void save(event)}>
    <label className="workspace-field">Project name<input required maxLength={120} value={nextName} onChange={event=>setName(event.target.value)} disabled={busy}/></label>
    <label className="workspace-field">Project slug<input required maxLength={80} pattern="[a-zA-Z0-9_-]+" value={nextSlug} onChange={event=>setSlug(event.target.value)} disabled={busy}/></label>
    <button className="workspace-button" disabled={busy || !nextName.trim() || !nextSlug.trim() || (nextName===name && nextSlug===slug)}>{busy?"Saving…":"Save changes"}</button>
  </form>;
}
