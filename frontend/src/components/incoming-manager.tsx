"use client";

import { FormEvent, useState } from "react";

import type {
  IncomingBinding, IncomingRegistrationKey, IncomingRoute, IncomingSource,
} from "@/lib/console-entities";
import type { Destination } from "@/lib/types";

const providers = ["custom", "paystack", "github", "stripe"] as const;
type Reply = { detail?: string; id?: string; signing_secret?: string; key?: string; created?: boolean; default_route?: IncomingRoute };

export function IncomingManager({ projectId, canManage, destinations,
  initialSources, initialRoutes, initialBindings, initialKeys,
}: {
  projectId: string; canManage: boolean; destinations: Destination[];
  initialSources: IncomingSource[]; initialRoutes: IncomingRoute[];
  initialBindings: IncomingBinding[]; initialKeys: IncomingRegistrationKey[];
}) {
  const [sources, setSources] = useState(initialSources);
  const [routes, setRoutes] = useState(initialRoutes);
  const [bindings, setBindings] = useState(initialBindings);
  const [keys, setKeys] = useState(initialKeys);
  const [sourceName, setSourceName] = useState("");
  const [defaultDestinationId, setDefaultDestinationId] = useState("");
  const [referencePath, setReferencePath] = useState("");
  const [provider, setProvider] = useState<string>("custom");
  const [routing, setRouting] = useState<string>("rules");
  const [secret, setSecret] = useState("");
  const [sourceId, setSourceId] = useState("");
  const [destinationId, setDestinationId] = useState("");
  const [pattern, setPattern] = useState("*");
  const [matchPath, setMatchPath] = useState("");
  const [matchValue, setMatchValue] = useState("");
  const [reference, setReference] = useState("");
  const [keyName, setKeyName] = useState("");
  const [expiresDays, setExpiresDays] = useState("90");
  const [newCredential, setNewCredential] = useState("");
  const [notice, setNotice] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [editingSource, setEditingSource] = useState<string | null>(null);
  const [newProviderSecret, setNewProviderSecret] = useState("");
  const root = "/api/control/projects/" + projectId + "/incoming/";
  const ingestOrigin = process.env.NEXT_PUBLIC_HOOKSTRIDE_INGEST_ORIGIN?.replace(/\/$/, "");

  async function act(route: string, payload: Record<string, unknown>): Promise<Reply> {
    const response = await fetch(root + route, {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    const body = await response.json() as Reply;
    if (!response.ok) throw new Error(body.detail || "The incoming integration request failed.");
    return body;
  }

  async function createSource(event: FormEvent<HTMLFormElement>) {
    event.preventDefault(); setBusy(true); setError(""); setNotice(""); setNewCredential("");
    try {
      if (routing === "rules" && !defaultDestinationId) {
        throw new Error("Select a destination for incoming events.");
      }
      const payload = { name: sourceName, provider, routing, signing_secret: secret,
        reference_path: referencePath,
        ...(routing === "rules" ? { default_destination: defaultDestinationId } : {}) };
      const response = await act("sources", payload);
      if (!response.id) throw new Error("No source was returned.");
      setSources(old=>[{ id: response.id!, name: sourceName, provider, routing,
        reference_path: "", is_active: provider !== "stripe" || Boolean(secret),
        created_at: new Date().toISOString() }, ...old]);
      setNewCredential(response.signing_secret ?? "");
      if (response.default_route) setRoutes(old => [response.default_route!, ...old]);
      setSourceName(""); setSecret(""); setReferencePath(""); setDefaultDestinationId("");
      setNotice(provider === "stripe" && !secret
        ? "Source created inactive. Set the provider secret after registering its ingest URL."
        : "Incoming source created.");
    } catch (e) { setError((e as Error).message); } finally { setBusy(false); }
  }

  async function updateSecret(source: IncomingSource) {
    const value = newProviderSecret.trim();
    if (!value || busy) return;
    setBusy(true); setError(""); setNotice(""); setNewCredential("");
    try {
      await act("sources/" + source.id + "/secret", { signing_secret: value });
      setSources(old => old.map(item => item.id === source.id ? { ...item, is_active: true } : item));
      setNotice("Provider verification secret saved and source activated.");
      setNewProviderSecret(""); setEditingSource(null);
    } catch (e) { setError((e as Error).message); } finally { setBusy(false); }
  }

  async function createRoute(event: FormEvent<HTMLFormElement>) {
    event.preventDefault(); setBusy(true); setError(""); setNotice("");
    try {
      const result = await act("routes", {
        source: sourceId, endpoint: destinationId, event_pattern: pattern,
        match_path: matchPath, match_value: matchValue,
      });
      if (!result.id) throw new Error("No route was returned.");
      setRoutes(old => [...old, { id: result.id!, source: sourceId, endpoint: destinationId,
        event_pattern: pattern, match_path: matchPath, match_value: matchValue,
        is_active: true }]);
      setMatchPath(""); setMatchValue(""); setNotice("Event route created.");
    } catch (e) { setError((e as Error).message); } finally { setBusy(false); }
  }

  async function createBinding(event: FormEvent<HTMLFormElement>) {
    event.preventDefault(); setBusy(true); setError(""); setNotice("");
    try {
      const result = await act("bindings", {
        source: sourceId, endpoint: destinationId, reference,
      });
      if (!result.id) throw new Error("No binding was returned.");
      setBindings(old => [...old, { id: result.id!, source: sourceId,
        endpoint: destinationId, reference }]);
      setReference(""); setNotice("Reference registered for this source.");
    } catch (e) { setError((e as Error).message); } finally { setBusy(false); }
  }

  async function issueKey(event: FormEvent<HTMLFormElement>) {
    event.preventDefault(); setBusy(true); setError(""); setNotice(""); setNewCredential("");
    try {
      const result = await act("registration-keys", {
        source: sourceId, endpoint: destinationId, name: keyName,
        expires_days: Number(expiresDays),
      });
      if (!result.id || !result.key) throw new Error("No credential was returned.");
      setNewCredential(result.key);
      setKeys(old=>[...old,{ id: result.id!, source: sourceId, endpoint: destinationId,
        name: keyName, masked_key: "Issued (shown above once)", is_active: true,
        expires_at: new Date(Date.now()+Number(expiresDays)*86400000).toISOString() }]);
      setKeyName(""); setNotice("Registration credential issued.");
    } catch (e) { setError((e as Error).message); } finally { setBusy(false); }
  }

  async function revoke(key: IncomingRegistrationKey) {
    if (!window.confirm("Revoke this registration key immediately?")) return;
    setBusy(true); setError(""); setNotice("");
    try {
      await act("registration-keys/"+key.id+"/revoke", {});
      setKeys(old=>old.map(item=>item.id===key.id ? { ...item, is_active: false }:item));
      setNotice("Registration key revoked.");
    } catch (e) { setError((e as Error).message); } finally { setBusy(false); }
  }

  const selected = sources.find(item=>item.id===sourceId);
  return <div className="workspace-panels">
    {error && <p role="alert" className="inline-error">{error}</p>}
    {notice && <p role="status" className="toast">{notice}</p>}
    {newCredential && <div role="status" className="workspace-note">
      <strong>Save this secret now; it will not be shown again.</strong>
      <div className="mt-3 flex flex-wrap gap-3"><code className="workspace-secret" id="issued-incoming-secret">{newCredential}</code>
        <button type="button" className="workspace-button workspace-button-alt" data-copy="issued-incoming-secret">Copy</button></div>
    </div>}
    <section className="workspace-card">
      <h2 className="">Incoming sources</h2>
      <p className="muted my-3 text-sm">The webhook gateway verifies the original request body and provider signature.</p>
      {canManage && <form onSubmit={createSource} className="mt-6 grid gap-3 md:grid-cols-2">
        <label><span className="mb-2 block text-sm">Source name</span>
          <input className="field" maxLength={120} required value={sourceName} onChange={e=>setSourceName(e.target.value)} placeholder="Paystack production"/></label>
        <label><span className="mb-2 block text-sm">Provider</span>
          <select className="field" value={provider} onChange={e=>setProvider(e.target.value)}>{providers.map(x=><option key={x} value={x}>{x}</option>)}</select></label>
        <label><span className="mb-2 block text-sm">Routing mode</span>
          <select className="field" value={routing} onChange={e=>setRouting(e.target.value)}>
            <option value="rules">Event rules</option><option value="reference">Reference binding</option></select></label>
        {routing === "rules" && <label><span className="mb-2 block text-sm">Default destination</span>
          <select className="field" required value={defaultDestinationId}
            onChange={e=>setDefaultDestinationId(e.target.value)}>
            <option value="">Select a destination</option>
            {destinations.filter(d=>d.is_active).map(d=><option key={d.id} value={d.id}>{d.name}</option>)}
          </select>
          {!destinations.some(d=>d.is_active) && <a className="guide-link text-sm" href={"/dashboard/projects/"+projectId+"/destinations"}>Add a destination first →</a>}
        </label>}
        <label><span className="mb-2 block text-sm">Provider signing secret {provider==="stripe"?"(can be added later)":""}</span>
          <input className="field" type="password" value={secret} onChange={e=>setSecret(e.target.value)} placeholder="Paste the secret from your provider"/></label>
        <label className="md:col-span-2"><span className="mb-2 block text-sm">Reference JSON field (optional)</span>
          <input className="field" maxLength={160} value={referencePath} onChange={e=>setReferencePath(e.target.value)} placeholder="data.reference"/></label>
        <button className="btn md:col-span-2" disabled={busy}>Create incoming source</button>
      </form>}
      <div className="workspace-scroll"><table className="workspace-table"><thead><tr><th>Source</th><th>Provider</th><th>Ingest URL path</th><th>Status</th></tr></thead><tbody>
        {sources.map(src=><tr key={src.id}><td><strong>{src.name}</strong><br/><span className="muted text-xs">{src.routing}</span></td>
          <td>{src.provider}</td><td className="break-all font-mono text-xs">
            {ingestOrigin || "<YOUR_DJANGO_API_ORIGIN>"}{"/ingest/v1/"+src.id+"/"}
          </td><td>{src.is_active?"Active":"Inactive"} {canManage && src.provider!=="custom" &&
          (editingSource === src.id
            ? <span className="incoming-secret-editor"><label className="sr-only" htmlFor={"secret-"+src.id}>Provider secret</label>
                <input id={"secret-"+src.id} type="password" autoComplete="off" maxLength={255}
                  placeholder="Provider signing secret" value={newProviderSecret}
                  onChange={e=>setNewProviderSecret(e.target.value)}/>
                <button type="button" className="workspace-button workspace-button-alt" disabled={busy || !newProviderSecret.trim()} onClick={()=>void updateSecret(src)}>Save</button>
                <button type="button" className="workspace-button workspace-button-alt" onClick={()=>{setEditingSource(null);setNewProviderSecret("");}}>Cancel</button>
              </span>
            : <button type="button" disabled={busy} className="workspace-button workspace-button-alt" onClick={()=>{setEditingSource(src.id);setNewProviderSecret("");}}>Set secret</button>)}</td></tr>)}
        {sources.length===0 && <tr><td className="muted" colSpan={4}>No incoming sources yet.</td></tr>}
      </tbody></table></div>
    </section>
    {canManage && <section className="workspace-card">
      <h2 className="text-xl font-bold">Route and reference configuration</h2>
      <p className="muted mt-2 text-sm">Select a source and an active destination from this project.</p>
      <div className="mt-5 grid gap-4 md:grid-cols-2">
        <label><span className="mb-2 block text-sm">Source</span><select className="field" value={sourceId} onChange={e=>setSourceId(e.target.value)}>
          <option value="">Select a source</option>{sources.map(src=><option value={src.id} key={src.id}>{src.name} ({src.routing})</option>)}
        </select></label>
        <label><span className="mb-2 block text-sm">Destination</span><select className="field" value={destinationId} onChange={e=>setDestinationId(e.target.value)}>
          <option value="">Select a destination</option>{destinations.filter(d=>d.is_active).map(d=><option value={d.id} key={d.id}>{d.name}</option>)}
        </select></label>
      </div>
      {selected?.routing==="rules" && <form onSubmit={createRoute} className="mt-5 flex flex-wrap items-end gap-3">
        <label className="min-w-56 flex-1"><span className="mb-2 block text-sm">Event pattern</span>
          <input className="field" required maxLength={160} value={pattern} onChange={e=>setPattern(e.target.value)} placeholder="payment.*"/></label>
        <label className="min-w-40 flex-1"><span className="mb-2 block text-sm">Match JSON path (optional)</span>
          <input className="field" value={matchPath} maxLength={160} onChange={e=>setMatchPath(e.target.value)} placeholder="data.state"/></label>
        <label className="min-w-36 flex-1"><span className="mb-2 block text-sm">Match value</span>
          <input className="field" value={matchValue} maxLength={255} onChange={e=>setMatchValue(e.target.value)} placeholder="confirmed"/></label>
        <button disabled={busy || !destinationId || Boolean(matchPath)!==Boolean(matchValue)} className="workspace-button">Add event route</button>
      </form>}
      {selected?.routing==="reference" && <div className="mt-5 space-y-5">
        <form onSubmit={createBinding} className="flex flex-wrap items-end gap-3">
          <label className="min-w-56 flex-1"><span className="mb-2 block text-sm">Trusted reference</span>
            <input className="field" required maxLength={255} value={reference} onChange={e=>setReference(e.target.value)} placeholder="booking-123"/></label>
          <button className="workspace-button" disabled={busy || !destinationId}>Bind reference</button>
        </form>
        <form onSubmit={issueKey} className="flex flex-wrap items-end gap-3">
          <label className="min-w-56 flex-1"><span className="mb-2 block text-sm">Registration key name</span>
            <input className="field" required maxLength={120} value={keyName} onChange={e=>setKeyName(e.target.value)} placeholder="Booking application"/></label>
          <label><span className="mb-2 block text-sm">Expiry (days)</span>
            <input type="number" min={1} max={365} className="field w-28" required
              value={expiresDays} onChange={e=>setExpiresDays(e.target.value)}/></label>
          <button className="workspace-button workspace-button-alt" disabled={busy || !destinationId}>Issue reference registration key</button>
        </form>
      </div>}
    </section>}
    <section className="workspace-card"><h2 className="">Event routing rules</h2>
      <div className="workspace-scroll"><table className="workspace-table"><thead><tr><th>Source</th><th>Destination</th><th>Pattern</th></tr></thead><tbody>
        {routes.map(r=><tr key={r.id}><td>{sources.find(s=>s.id===r.source)?.name||r.source}</td><td>{destinations.find(d=>d.id===r.endpoint)?.name||r.endpoint}</td><td>{r.event_pattern}</td></tr>)}
        {routes.length===0&&<tr><td className="muted" colSpan={3}>No rules yet.</td></tr>}
      </tbody></table></div>
    </section>
    <section className="workspace-card"><h2 className="">Reference bindings</h2>
      <div className="workspace-scroll"><table className="workspace-table"><thead><tr><th>Source</th><th>Reference</th><th>Destination</th></tr></thead><tbody>
        {bindings.map(b=><tr key={b.id}><td>{sources.find(s=>s.id===b.source)?.name||b.source}</td><td>{b.reference}</td><td>{destinations.find(d=>d.id===b.endpoint)?.name||b.endpoint}</td></tr>)}
        {bindings.length===0&&<tr><td className="muted" colSpan={3}>No trusted reference bindings.</td></tr>}
      </tbody></table></div>
    </section>
    <section className="workspace-card"><h2 className="">Registration credentials</h2>
      <div className="workspace-scroll"><table className="workspace-table"><thead><tr><th>Name</th><th>Masked key</th><th>Expires</th><th>Action</th></tr></thead><tbody>
        {keys.map(k=><tr key={k.id}><td>{k.name}</td><td><code className="text-xs">{k.masked_key}</code></td>
          <td>{new Date(k.expires_at).toLocaleDateString("en-GB")}</td><td>{k.is_active && canManage &&
            <button className="workspace-button workspace-button-danger" disabled={busy} onClick={()=>void revoke(k)}>Revoke</button>}</td></tr>)}
        {keys.length===0&&<tr><td className="muted" colSpan={4}>No registration credentials issued.</td></tr>}
      </tbody></table></div>
    </section>
  </div>;
}
