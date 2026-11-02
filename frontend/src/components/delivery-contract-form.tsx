"use client";

import { FormEvent, useState } from "react";

type Contract = {
  payload_format: string; field_map: Record<string, unknown>;
  auth_mode: string; credential_configured: boolean;
};

export function DeliveryContractForm({ initial, projectId, destinationId }: {
  initial: Contract; projectId: string; destinationId: string;
}) {
  const [format, setFormat] = useState(initial.payload_format);
  const [mapping, setMapping] = useState(JSON.stringify(initial.field_map, null, 2));
  const [mode, setMode] = useState(initial.auth_mode);
  const [credential, setCredential] = useState("");
  const [configured, setConfigured] = useState(initial.credential_configured);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  async function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault(); setError(""); setNotice(""); setBusy(true);
    let field_map: unknown = {};
    try {
      field_map = JSON.parse(mapping);
      if (!field_map || typeof field_map !== "object" || Array.isArray(field_map)) {
        throw new Error("Field mapping must be a JSON object.");
      }
    } catch (e) { setError((e as Error).message); setBusy(false); return; }
    try {
      const response = await fetch(
        "/api/control/projects/" + projectId + "/destinations/" + destinationId + "/delivery", {
          method: "POST", headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            payload_format: format, field_map, auth_mode: mode,
            ...(credential ? { credential } : {}),
          }),
        },
      );
      const payload = await response.json() as {
        credential_configured?: boolean; detail?: string;
      };
      if (!response.ok) throw new Error(payload.detail || "Invalid delivery configuration.");
      setConfigured(Boolean(payload.credential_configured));
      setCredential("");
      setNotice("Destination delivery contract saved.");
    } catch (e) { setError((e as Error).message); }
    finally { setBusy(false); }
  }
  return <form className="panel mt-7 max-w-3xl space-y-6 p-7" onSubmit={save}>
    {error && <div role="alert" className="error">{error}</div>}
    {notice && <div role="status" className="success">{notice}</div>}
    <label className="block"><span className="mb-2 block text-sm">Payload format</span>
      <select className="field" value={format} onChange={e=>setFormat(e.target.value)}>
        <option value="envelope">Standard signed envelope</option>
        <option value="raw">Original JSON payload</option>
        <option value="mapped">Mapped JSON payload</option>
      </select></label>
    {format==="mapped" && <label className="block"><span className="mb-2 block text-sm">Field map (JSON)</span>
      <textarea className="field min-h-36 font-mono text-sm" value={mapping}
        onChange={e=>setMapping(e.target.value)}/></label>}
    <label className="block"><span className="mb-2 block text-sm">Destination authorization</span>
      <select className="field" value={mode} onChange={e=>setMode(e.target.value)}>
        <option value="signed">Hookstride HMAC signed request</option>
        <option value="bearer">Bearer token + HMAC signed request</option>
        <option value="api_key">X-Api-Key + HMAC signed request</option>
      </select></label>
    {mode!=="signed" && <label className="block"><span className="mb-2 block text-sm">Credential</span>
      <input className="field" value={credential} type="password" autoComplete="off"
        placeholder={configured?"Already configured — leave blank to keep":"Paste receiver's token"}
        onChange={e=>setCredential(e.target.value)}/>
      <p className="muted mt-2 text-sm">The credential is encrypted at rest and never returned after saving.</p>
    </label>}
    <button className="btn" disabled={busy} type="submit">{busy?"Saving…":"Save delivery settings"}</button>
  </form>;
}
