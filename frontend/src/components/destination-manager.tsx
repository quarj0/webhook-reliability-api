"use client";

import { FormEvent, useState } from "react";
import Link from "next/link";

import type { Destination } from "@/lib/types";

type SecretResponse = { destination?: Destination; signing_secret?: string; detail?: string };
type Feedback = { detail?: string; [key: string]: unknown };
function errorMessage(body: Feedback, fallback: string) {
  const detail = body.detail;
  if (typeof detail === "string") return detail;
  const first = Object.values(body).flat().find(value => typeof value === "string");
  return typeof first === "string" ? first : fallback;
}

export function DestinationManager({ projectId, initial, canManage }: {
  projectId: string; initial: Destination[]; canManage: boolean;
}) {
  const [items, setItems] = useState(initial);
  const [name, setName] = useState("");
  const [url, setUrl] = useState("");
  const [secret, setSecret] = useState("");
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [busy, setBusy] = useState(false);
  const base = "/api/projects/" + projectId + "/destinations";

  async function create(event: FormEvent<HTMLFormElement>) {
    event.preventDefault(); setBusy(true); setSecret(""); setError(""); setNotice("");
    try {
      const response = await fetch(base, {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ name, url }),
      });
      const data = await response.json() as SecretResponse;
      if (!response.ok || !data.destination) {
        setError(errorMessage(data, "Could not create destination.")); return;
      }
      setItems(previous => [data.destination!, ...previous]);
      setSecret(data.signing_secret ?? "");
      setName(""); setUrl("");
    } catch { setError("Could not connect to the destination service."); }
    finally { setBusy(false); }
  }

  async function toggle(item: Destination) {
    setBusy(true); setError(""); setNotice(""); setSecret("");
    try {
      const response = await fetch(base + "/" + item.id, {
        method: "PATCH", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ is_active: !item.is_active }),
      });
      const data = await response.json() as Destination & Feedback;
      if (!response.ok || !data.id) { setError(errorMessage(data, "Could not update destination.")); return; }
      setItems(items => items.map(current => current.id === item.id ? data : current));
      setNotice(item.is_active ? "Destination paused." : "Destination activated.");
    } catch { setError("Could not connect to the destination service."); }
    finally { setBusy(false); }
  }

  async function rotate(item: Destination) {
    if (!window.confirm("Rotate the signing secret? The old secret will stop verifying deliveries.")) return;
    setBusy(true); setError(""); setNotice(""); setSecret("");
    try {
      const response = await fetch(base + "/" + item.id + "/rotate-secret", { method: "POST" });
      const data = await response.json() as SecretResponse;
      if (!response.ok || !data.signing_secret) { setError(errorMessage(data, "Could not rotate secret.")); return; }
      setSecret(data.signing_secret);
      setNotice("Secret rotated. Update your receiver's verification secret.");
    } catch { setError("Could not connect to the destination service."); }
    finally { setBusy(false); }
  }

  return <section>
    {error && <p role="alert" className="error mb-5">{error}</p>}
    {notice && <p role="status" className="success mb-5">{notice}</p>}
    {secret && <div className="success mb-5" role="status">
      <strong>Save this signing secret now.</strong><p className="mt-2 text-sm">It is not retrievable later; you can rotate it if necessary.</p>
      <div className="mt-3 flex flex-wrap items-center gap-3"><code className="break-all">{secret}</code><button className="underline" onClick={()=>void navigator.clipboard.writeText(secret)}>Copy</button></div>
    </div>}
    {canManage && <form className="panel mb-7 grid gap-4 p-6 md:grid-cols-[1fr_2fr_auto] md:items-end" onSubmit={create}>
      <label><span className="mb-2 block text-sm muted">Destination name</span><input className="field" maxLength={120} required value={name} onChange={e=>setName(e.target.value)} placeholder="Booking receiver"/></label>
      <label><span className="mb-2 block text-sm muted">HTTPS webhook URL</span><input type="url" className="field" required value={url} onChange={e=>setUrl(e.target.value)} placeholder="https://example.com/webhooks"/></label>
      <button className="btn" type="submit" disabled={busy}>Add destination</button>
    </form>}
    <div className="panel overflow-x-auto">
      <table className="table"><thead><tr><th>Destination</th><th>URL</th><th>Status</th>{canManage && <th>Actions</th>}</tr></thead>
        <tbody>{items.map(item=><tr key={item.id}>
          <td><span className="font-semibold">{item.name}</span><br/><code className="muted text-xs">{item.id}</code></td>
          <td className="max-w-xs break-all text-sm">{item.url}</td>
          <td><span className={item.is_active ? "text-emerald-300" : "text-amber-300"}>{item.is_active ? "Active" : "Paused"}</span></td>
          {canManage && <td className="whitespace-nowrap"><button className="mr-4 text-sm underline" disabled={busy} onClick={()=>void toggle(item)}>{item.is_active ? "Pause" : "Resume"}</button><button className="text-sm underline" disabled={busy} onClick={()=>void rotate(item)}>Rotate secret</button> <Link className="ml-3 text-sm underline" href={"/dashboard/projects/"+projectId+"/destinations/"+item.id+"/delivery"}>Delivery settings</Link></td>}
        </tr>)}
        {items.length === 0 && <tr><td colSpan={canManage ? 4 : 3} className="muted">No destinations yet.</td></tr>}
      </tbody></table>
    </div>
  </section>;
}
