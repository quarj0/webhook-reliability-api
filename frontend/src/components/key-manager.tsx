"use client";

import { FormEvent, useState } from "react";
import type { ApiKey } from "@/lib/types";

export function KeyManager({ projectId, initialKeys }: { projectId: string; initialKeys: ApiKey[] }) {
  const [keys, setKeys] = useState(initialKeys);
  const [name, setName] = useState("");
  const [days, setDays] = useState("90");
  const [secret, setSecret] = useState("");
  const [notice, setNotice] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  async function create(event: FormEvent<HTMLFormElement>) {
    event.preventDefault(); setBusy(true); setError(""); setSecret("");
    try {
      const response = await fetch("/api/projects/" + projectId + "/keys", { method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ name, expires_days: Number(days) }) });
      const data = await response.json() as { detail?: string; api_key?: ApiKey; key?: string };
      if (!response.ok || !data.api_key || !data.key) { setError(data.detail || "Could not issue API key."); return; }
      setKeys(old=>[data.api_key!,...old]); setSecret(data.key); setName("");
    } catch { setError("The API key service is unavailable."); }
    finally { setBusy(false); }
  }
  async function revoke(keyId: string) {
    if (!window.confirm("Revoke this API key? This immediately disables its access.")) return;
    setBusy(true); setError("");
    try {
      const response = await fetch("/api/projects/" + projectId + "/keys/" + keyId, { method: "DELETE" });
      if (!response.ok) { setError("Could not revoke API key."); return; }
      setKeys(old=>old.map(key=>key.id===keyId?{...key,is_active:false}:key));
    } catch { setError("Could not connect to the API key service."); }
    finally { setBusy(false); }
  }


  async function rotate(keyId: string) {
    if (!window.confirm("Rotate this key? The old key will immediately stop working.")) return;
    setBusy(true); setError(""); setNotice(""); setSecret("");
    try {
      const response = await fetch("/api/projects/" + projectId + "/keys/" + keyId + "/rotate", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ expires_days: Number(days) }),
      });
      const data = await response.json() as { detail?: string; api_key?: ApiKey; key?: string };
      if (!response.ok || !data.api_key || !data.key) {
        setError(data.detail || "Could not rotate API key."); return;
      }
      setKeys(old => [data.api_key!, ...old.map(item =>
        item.id === keyId ? { ...item, is_active: false } : item
      )]);
      setSecret(data.key);
      setNotice("Replacement key issued. Update your application's environment.");
    } catch { setError("The API key service is unavailable."); }
    finally { setBusy(false); }
  }

  async function remove(keyId: string) {
    if (!window.confirm("Permanently delete this API key record? This cannot be undone.")) return;
    setBusy(true); setError(""); setNotice(""); setSecret("");
    try {
      const response = await fetch("/api/projects/" + projectId + "/keys/" + keyId + "/delete", { method: "POST" });
      if (!response.ok) { setError("Could not delete API key."); return; }
      setKeys(old => old.filter(item => item.id !== keyId));
      setNotice("API key permanently deleted. The action was audited.");
    } catch { setError("The API key service is unavailable."); }
    finally { setBusy(false); }
  }

  return <section className="mt-8">
    <h2 className="mb-4 text-2xl font-bold">API keys</h2>
    {secret && <div className="success mb-5" role="status"><p className="font-semibold">New key issued. Copy it now; it will not be shown again.</p>
      <div className="mt-3 flex flex-wrap gap-3"><code className="break-all text-sm">{secret}</code><button className="underline" onClick={()=>navigator.clipboard.writeText(secret)}>Copy</button></div></div>}
    {error && <p className="error mb-5" role="alert">{error}</p>}
    {notice && <p className="success mb-5" role="status">{notice}</p>}
    <form onSubmit={create} className="panel mb-5 flex flex-wrap items-end gap-3 p-5">
      <label className="min-w-[180px] flex-1"><span className="mb-2 block text-sm muted">Key name</span><input className="field" required maxLength={120} placeholder="Production integration" value={name} onChange={e=>setName(e.target.value)}/></label>
      <label><span className="mb-2 block text-sm muted">Expiry (days, 1–3650)</span><input className="field w-36" type="number" min={1} max={3650} required value={days} onChange={e=>setDays(e.target.value)}/></label>
      <button className="btn" disabled={busy} type="submit">Create key</button>
    </form>
    <div className="panel overflow-x-auto"><table className="table"><thead><tr><th>Name</th><th>Key</th><th>Status</th><th>Action</th></tr></thead><tbody>
      {keys.map(key=><tr key={key.id}><td>{key.name}</td><td><code className="text-sm">{key.masked_key}</code></td><td>{key.is_active?"Active":"Revoked"}</td><td className="whitespace-nowrap">{key.is_active && <>
        <button className="mr-3 text-sm underline" disabled={busy} onClick={()=>void rotate(key.id)}>Rotate</button>
        <button className="mr-3 text-sm text-amber-300 underline" disabled={busy} onClick={()=>void revoke(key.id)}>Revoke</button>
      </>}
      <button className="text-sm text-rose-300 underline" disabled={busy} onClick={()=>void remove(key.id)}>Delete</button></td></tr>)}
      {keys.length===0&&<tr><td colSpan={4} className="muted">No API keys issued.</td></tr>}
    </tbody></table></div>
  </section>;
}
