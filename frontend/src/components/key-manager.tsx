"use client";

import toast from "react-hot-toast";
import { boundedBackendRead } from "@/lib/bounded-backend-read";

import { keyCapacity, keyIsActive } from "@/lib/api-key-capacity";
import { FormEvent, useEffect, useRef, useState } from "react";
import type { ApiKey } from "@/lib/types";
import { OneTimeSecretModal } from "@/components/one-time-secret-modal";
import { SettingsDialog } from "@/components/settings-dialog";
import styles from "./key-manager.module.css";

export function KeyManager({
  projectId,
  initialKeys,
  canManage = true,
  canEdit = false,
  activeLimit = null,
  observedAt,
}: {
  projectId: string;
  initialKeys: ApiKey[];
  canManage?: boolean;
  canEdit?: boolean;
  activeLimit?: number | null;
  observedAt?: number;
}) {
  const [keys, setKeys] = useState(initialKeys);
  const [now, setNow] = useState(observedAt ?? 0);
  useEffect(() => {
    const refresh = () => setNow(Date.now());
    refresh();
    const timer = window.setInterval(refresh, 30000);
    return () => window.clearInterval(timer);
  }, []);
  const capacity = keyCapacity(keys, activeLimit, now);
  const [name, setName] = useState("");
  const [days, setDays] = useState("90");
  const [secret, setSecret] = useState("");
  const [creating,setCreating]=useState(false);
  const [editing,setEditing]=useState<ApiKey|null>(null);
  const [editDays,setEditDays]=useState("");
  const [menu,setMenu]=useState<string|null>(null);
  const [query,setQuery]=useState("");
  const [filter,setFilter]=useState("all");

  const [busy, setBusy] = useState(false);
  const [unknown, setUnknown] = useState(false);
  const pending = useRef(false);

  async function create(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!canManage || pending.current || secret || unknown || capacity.atLimit) return;
    pending.current = true;
    setBusy(true);

    setSecret("");
    try {
      const response = await boundedBackendRead(signal => fetch("/api/projects/" + projectId + "/keys", {
        signal,
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ name, expires_days: Number(days) }),
      }), r => r.json(), 10000);
      const data = response?.data as {
        detail?: string;
        api_key?: ApiKey;
        key?: string;
      };
      if (!response?.ok || !data?.api_key || typeof data.key !== "string" || !data.key) {
        if (response && [400, 401, 403, 404, 429].includes(response.status)) { toast.error(response.status === 403 ? "Key creation denied. Check permissions and refresh the configured capacity." : "Could not issue API key."); return; }
        throw new Error("unconfirmed");
      }
      setKeys((old) => [data.api_key!, ...old]);
      setCreating(false);
      setSecret(data.key);
      setName("");
    } catch {
      setUnknown(true);
      toast.error("Key operation could not be confirmed. Reload key history before retrying.");
    } finally {
      pending.current = false;
      setBusy(false);
    }
  }
  async function revoke(keyId: string) {
    if (!canManage || pending.current || secret || unknown) return;
    if (
      !window.confirm(
        "Revoke this API key? This immediately disables its access.",
      )
    )
      return;
    pending.current = true;
    setBusy(true);

    try {
      const response = await boundedBackendRead(signal => fetch(
        "/api/projects/" + projectId + "/keys/" + keyId,
        { method: "DELETE", signal },
      ), async () => true, 10000);
      if (!response || response.status >= 500) throw new Error("unconfirmed");
      if (!response.ok) {
        toast.error("Could not revoke API key.");
        return;
      }
      setKeys((old) =>
        old.map((key) =>
          key.id === keyId ? { ...key, is_active: false } : key,
        ),
      );
    } catch {
      setUnknown(true);
      toast.error("Key operation could not be confirmed. Reload key history before retrying.");
    } finally {
      pending.current = false;
      setBusy(false);
    }
  }

  async function rotate(keyId: string) {
    if (!canManage || pending.current || secret || unknown) return;
    if (
      !window.confirm(
        "Rotate this key? The old key will immediately stop working.",
      )
    )
      return;
    pending.current = true;
    setBusy(true);

    setSecret("");
    try {
      const response = await boundedBackendRead(signal => fetch(
        "/api/projects/" + projectId + "/keys/" + keyId + "/rotate",
        {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({}),
          signal,
        },
      ), r => r.json(), 10000);
      const data = response?.data as {
        detail?: string;
        api_key?: ApiKey;
        key?: string;
      };
      if (!response?.ok || !data?.api_key || typeof data.key !== "string" || !data.key) {
        if (response && [400, 401, 403, 404, 409, 429].includes(response.status)) { toast.error("Could not rotate API key."); return; }
        throw new Error("unconfirmed");
      }
      setKeys((old) => [
        data.api_key!,
        ...old.map((item) =>
          item.id === keyId ? { ...item, is_active: false } : item,
        ),
      ]);
      setSecret(data.key);
      toast.success(
        "Replacement key issued. Update your application's environment.",
      );
    } catch {
      setUnknown(true);
      toast.error("Key operation could not be confirmed. Reload key history before retrying.");
    } finally {
      pending.current = false;
      setBusy(false);
    }
  }

  async function remove(keyId: string) {
    if (!canManage || pending.current || secret || unknown) return;
    if (
      !window.confirm(
        "Permanently delete this API key record? This cannot be undone.",
      )
    )
      return;
    pending.current = true;
    setBusy(true);

    setSecret("");
    try {
      const response = await boundedBackendRead(signal => fetch(
        "/api/projects/" + projectId + "/keys/" + keyId + "/delete",
        { method: "POST", signal },
      ), async () => true, 10000);
      if (!response || response.status >= 500) throw new Error("unconfirmed");
      if (!response.ok) {
        toast.error("Could not delete API key.");
        return;
      }
      setKeys((old) => old.filter((item) => item.id !== keyId));
      toast.success("API key permanently deleted. The action was audited.");
    } catch {
      setUnknown(true);
      toast.error("Key operation could not be confirmed. Reload key history before retrying.");
    } finally {
      pending.current = false;
      setBusy(false);
    }
  }

  async function edit(event:FormEvent<HTMLFormElement>){
    event.preventDefault();
    if(!editing||!canManage||!canEdit||pending.current||secret||unknown||!name.trim())return;
    pending.current=true;setBusy(true);
    try{
      const response=await boundedBackendRead(signal=>fetch("/api/projects/"+projectId+"/keys/"+editing.id,{
        signal,method:"PATCH",headers:{"Content-Type":"application/json"},
        body:JSON.stringify({name:name.trim(),...(editDays?{expires_days:Number(editDays)}:{})}),
      }),r=>r.json(),10000);
      if(!response||response.status>=500)throw new Error("unconfirmed");
      const data=response.data as ApiKey;
      if(!response.ok){toast.error("Could not edit this API key.");return;}
      if(!data||data.id!==editing.id||typeof data.masked_key!=="string")throw new Error("unconfirmed");
      setKeys(old=>old.map(key=>key.id===data.id?data:key));
      setEditing(null);toast.success("API key updated.");
    }catch{setUnknown(true);toast.error("Key update could not be confirmed. Reload keys before retrying.");}
    finally{pending.current=false;setBusy(false);}
  }
  const disabled=busy||unknown||Boolean(secret);
  const status=(key:ApiKey)=>keyIsActive(key,now)?"Active":key.is_active&&!key.revoked_at?"Expired":"Revoked";
  const date=(value:string|null)=>value?new Date(value).toLocaleDateString("en-GB",{day:"numeric",month:"short",year:"numeric",timeZone:"UTC"}):"—";
  const filtered=keys.filter(key=>(filter==="all"||status(key).toLowerCase()===filter)&&[key.name,key.masked_key].some(value=>value.toLowerCase().includes(query.trim().toLowerCase())));
  const lifetimes=[["7","7 days"],["30","30 days"],["90","90 days (recommended)"],["180","180 days"],["365","1 year"],["730","2 years"],["1095","3 years"],["3650","Up to 10 years (higher risk)"]];
  async function copyMasked(key:ApiKey){
    try{await navigator.clipboard.writeText(key.masked_key);toast.success("Masked key identifier copied.");}
    catch{toast.error("Could not copy the masked identifier.");}
  }
  return <section className={styles.manager+" hs-project-keys"} id="keys" aria-label="API key management">
    <div className={styles.toolbar}>
      <span className="workspace-muted">{capacity.active} active{activeLimit!==null?" · "+capacity.remaining+" slots available":""}</span>
      {canManage&&<button type="button" className="workspace-button" disabled={disabled||capacity.atLimit} onClick={()=>{setName("");setDays("90");setCreating(true);}}>+ Generate API key</button>}
    </div>
    {activeLimit!==null&&<p className="key-policy-note" aria-label="Active API key capacity">{capacity.active} of {activeLimit} active API keys · {capacity.remaining} available slots.{capacity.atLimit&&" Active keys can still be rotated."} Capacity is advisory and may change. <button type="button" className="workspace-back" disabled={busy||Boolean(secret)} onClick={()=>window.location.reload()}>Refresh capacity</button></p>}
    {unknown&&<p role="alert">Key operation unconfirmed. <button type="button" className="workspace-back" onClick={()=>window.location.reload()}>Reload keys</button></p>}
    <div className={styles.filters}>
      <label className="workspace-field"><span className="sr-only">Search API keys</span><input type="search" placeholder="Search API keys…" value={query} onChange={event=>setQuery(event.target.value)}/></label>
      <label className="workspace-field"><span className="sr-only">Key status</span><select value={filter} onChange={event=>setFilter(event.target.value)}><option value="all">All statuses</option><option value="active">Active</option><option value="expired">Expired</option><option value="revoked">Revoked</option></select></label>
    </div>
    <div className="workspace-scroll">
      <table className={"workspace-table "+styles.table} aria-label="API keys">
        <thead><tr><th scope="col">Name</th><th scope="col">Key identifier</th><th scope="col">Status</th><th scope="col">Last used</th><th scope="col">Expires</th><th scope="col">Created</th>{canManage&&<th scope="col"><span className="sr-only">Actions</span></th>}</tr></thead>
        <tbody>{filtered.map(key=><tr key={key.id}>
          <td><strong>{key.name}</strong></td>
          <td><div className={styles.identifier}><code>{key.masked_key}</code><button type="button" className={styles.iconButton} title="Copy masked identifier (not the secret)" aria-label={"Copy masked identifier for "+key.name} onClick={()=>void copyMasked(key)}>⧉</button></div></td>
          <td><span className="workspace-badge">{status(key)}</span></td><td>{date(key.last_used_at)}</td><td>{key.expires_at?date(key.expires_at):"No expiration"}</td><td>{date(key.created_at)}</td>
          {canManage&&<td><div className={styles.actions}><button type="button" className={styles.iconButton} aria-label={"Actions for "+key.name} aria-expanded={menu===key.id} disabled={disabled} onClick={()=>setMenu(menu===key.id?null:key.id)}>⋯</button>
          {menu===key.id&&<div className={styles.menu} onKeyDown={event=>{if(event.key==="Escape"){event.stopPropagation();setMenu(null);}}}>
            {keyIsActive(key,now)&&<>{canEdit&&<button type="button" onClick={()=>{setName(key.name);setEditDays("");setEditing(key);setMenu(null);}}>Edit API key</button>}<button type="button" onClick={()=>{setMenu(null);void rotate(key.id);}}>Rotate</button><button type="button" onClick={()=>{setMenu(null);void revoke(key.id);}}>Revoke</button></>}
            <button type="button" className={styles.danger} onClick={()=>{setMenu(null);void remove(key.id);}}>Delete</button>
          </div>}</div></td>}
        </tr>)}
        {!filtered.length&&<tr><td colSpan={canManage?7:6}>{keys.length?"No matching API keys.":"Generate an API key to authorize your application's requests."}</td></tr>}</tbody>
      </table>
    </div>
    <p className="workspace-muted">Showing {filtered.length} of {keys.length} keys. Full secrets are only available when issued or rotated.</p>
    {creating&&<SettingsDialog title="Generate API key" busy={busy} onClose={()=>setCreating(false)}>
      <form className={styles.form} onSubmit={create}>
        <label className="workspace-field">Key name<input required autoFocus maxLength={120} autoComplete="off" placeholder="Production API key" value={name} onChange={event=>setName(event.target.value)}/></label>
        <label className="workspace-field">Expires after<select aria-label="Key lifetime" value={days} onChange={event=>setDays(event.target.value)}>{lifetimes.map(([value,label])=><option key={value} value={value}>{label}</option>)}</select></label>
        <div className="workspace-actions"><button className="workspace-button" disabled={disabled||capacity.atLimit||!name.trim()}>{busy?"Generating…":"Generate API key"}</button><button type="button" className="workspace-button workspace-button-alt" disabled={busy} onClick={()=>setCreating(false)}>Cancel</button></div>
      </form>
    </SettingsDialog>}
    {editing&&canEdit&&<SettingsDialog title="Edit API key" busy={busy} onClose={()=>setEditing(null)}>
      <form className={styles.form} onSubmit={edit}>
        <label className="workspace-field">Key name<input required autoFocus maxLength={120} value={name} onChange={event=>setName(event.target.value)}/></label>
        <label className="workspace-field">Expiration<select value={editDays} onChange={event=>setEditDays(event.target.value)}><option value="">Keep current expiration</option>{lifetimes.map(([value,label])=><option key={value} value={value}>{label} from today</option>)}</select></label>
        <p className="workspace-muted">Changing the lifetime does not rotate the secret.</p>
        <div className="workspace-actions"><button className="workspace-button" disabled={disabled||!name.trim()}>Save changes</button><button type="button" className="workspace-button workspace-button-alt" disabled={busy} onClick={()=>setEditing(null)}>Cancel</button></div>
      </form>
    </SettingsDialog>}
    {secret&&<OneTimeSecretModal secret={secret} title="Save your API key" description="This key is shown only once. Store it in your backend secrets manager." copyLabel="Copy key" onDone={()=>setSecret("")}/>}
  </section>;
}
