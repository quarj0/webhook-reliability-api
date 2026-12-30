"use client";

import { FormEvent, useEffect, useState } from "react";
import { WorkspaceSAMLDomain } from "./workspace-saml-domain";
import type { WorkspaceTeam } from "@/lib/workspace-team";

type Configuration = {
  workspace_id: string;
  status: "unconfigured" | "draft" | "configured";
  runtime_available: boolean;
  idp_entity_id: string;
  idp_sso_url: string;
  certificate_sha256: string;
  certificate_expires_at: string;
  sp_metadata_url: string;
  sp_acs_url: string;
  sign_in_url: string;
};

const input = "w-full min-w-0 rounded-lg bg-[#09090b] border border-zinc-800 p-2.5 text-zinc-100";
const button = "px-3 py-2 rounded-lg bg-indigo-600 hover:bg-indigo-500 text-white disabled:opacity-50";
const base = (id: string) => "/api/control/workspaces/" + encodeURIComponent(id) + "/saml";

async function operation(url: string, method = "GET", payload?: unknown, signal?: AbortSignal) {
  const response = await fetch(url, {
    method, cache: "no-store", signal,
    ...(payload !== undefined ? { headers: { "Content-Type": "application/json" }, body: JSON.stringify(payload) } : {}),
  });
  const data = await response.json().catch(() => null);
  if (!response.ok) throw new Error(data?.detail ?? "Workspace SSO unavailable.");
  return data;
}

export function WorkspaceSAMLSettings({ team }: { team: WorkspaceTeam }) {
  const id = team.id;
  const [config, setConfig] = useState<Configuration | null>(null);
  const [entity, setEntity] = useState("");
  const [url, setUrl] = useState("");
  const [certificate, setCertificate] = useState("");
  const [membership, setMembership] = useState("");
  const [subject, setSubject] = useState("");
  const [bound, setBound] = useState<boolean | null>(null);
  const [status, setStatus] = useState("Loading enterprise SSO…");
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    const controller = new AbortController();
    operation(base(id), "GET", undefined, controller.signal).then(value => {
      if (controller.signal.aborted || value.workspace_id !== id) return;
      setConfig(value); setEntity(value.idp_entity_id); setUrl(value.idp_sso_url); setStatus("");
    }).catch(error => {
      if (!controller.signal.aborted) setStatus(error.message);
    });
    return () => controller.abort();
  }, [id]);

  useEffect(() => {
    if (!membership || !config?.certificate_sha256) return;
    const controller = new AbortController();
    operation(base(id) + "/members/" + membership, "GET", undefined, controller.signal).then(value => {
      if (!controller.signal.aborted && value.membership_id === membership) setBound(value.bound === true);
    }).catch(() => { if (!controller.signal.aborted) setBound(null); });
    return () => controller.abort();
  }, [id, membership, config?.certificate_sha256]);

  async function save(e: FormEvent) {
    e.preventDefault();
    if (busy || !config) return;
    setBusy(true); setStatus("");
    try {
      const value = await operation(base(id), "PUT", {
        idp_entity_id: entity, idp_sso_url: url, idp_signing_certificate: certificate,
      });
      if (value.workspace_id !== id) throw new Error("Unexpected workspace response.");
      setConfig(value); setCertificate(""); setMembership(""); setBound(null); setSubject("");
      setStatus("IdP settings saved. Confirm the persistent member bindings before sign-in.");
    } catch (error) { setStatus(error instanceof Error ? error.message : "Settings unavailable."); }
    finally { setBusy(false); }
  }

  async function bind(e: FormEvent) {
    e.preventDefault();
    if (!membership || busy || bound === null || !team.members.some(row => row.id === membership)) return;
    setBusy(true); setStatus("");
    try {
      const value = await operation(base(id) + "/members/" + membership, "PUT", { subject });
      if (!value.bound || value.membership_id !== membership) throw new Error("Binding was not confirmed.");
      setBound(true); setSubject(""); setStatus("Persistent SSO subject bound to this member.");
    } catch (error) { setStatus(error instanceof Error ? error.message : "Binding unavailable."); }
    finally { setBusy(false); }
  }

  async function revoke() {
    if (!membership || busy || !bound) return;
    setBusy(true); setStatus("");
    try {
      await operation(base(id) + "/members/" + membership, "DELETE");
      setBound(false); setStatus("Member SSO access revoked.");
    } catch (error) { setStatus(error instanceof Error ? error.message : "Revocation unavailable."); }
    finally { setBusy(false); }
  }

  return (
    <div className="p-5 rounded-xl bg-[#111113] border border-zinc-800/90 space-y-3 text-xs">
      <div className="flex flex-wrap justify-between gap-2">
        <h2 className="text-sm font-semibold text-zinc-100">Enterprise SAML SSO</h2>
        <span className="font-mono text-zinc-400">{config?.runtime_available ? "Configured" : config ? "Provisioning pending" : "Access not confirmed"}</span>
      </div>
      {status && (status.startsWith("Enterprise SSO requires an eligible Team plan") ?
        <div role="status" className="rounded-lg border border-indigo-500/30 bg-indigo-500/[0.07] p-3 space-y-2">
          <p className="text-xs font-semibold text-zinc-100">Enterprise SSO requires plan and security verification</p>
          <p className="leading-relaxed text-zinc-400">An active Team plan or approved Custom agreement, workspace ownership and fresh authenticator sign-in are required. This response does not identify which requirement is missing.</p>
          <a className="inline-flex min-h-10 items-center rounded-lg border border-indigo-400/40 bg-indigo-500/15 px-3 text-indigo-100 focus-visible:outline-2 focus-visible:outline-indigo-400" href="/dashboard?section=support">View SSO support</a>
        </div> : <p role="status" className="text-zinc-400">{status}</p>)}
      {config && <>
        <p className="text-zinc-400">Workspace ID: <code className="break-all">{id}</code>. Only persistent IdP subjects assigned to existing members can use SSO; Hookstride MFA remains required.</p>
        {config.sp_metadata_url && <div className="space-y-1 text-zinc-300 break-all">
          <div>SP entity ID and metadata URL: <code>{config.sp_metadata_url}</code></div>
          <div>Assertion consumer URL: <code>{config.sp_acs_url}</code></div>
          {config.sign_in_url && <div>Sign-in URL: <code>{config.sign_in_url}</code></div>}
        </div>}
        <form className="grid gap-2" onSubmit={save}>
          <label className="text-zinc-400">IdP entity ID<input className={input} value={entity} onChange={e => setEntity(e.target.value)} required maxLength={1024}/></label>
          <label className="text-zinc-400">IdP SSO URL<input className={input} type="url" value={url} onChange={e => setUrl(e.target.value)} required maxLength={2048}/></label>
          <label className="text-zinc-400">Public signing certificate (PEM)<textarea className={input} value={certificate} onChange={e => setCertificate(e.target.value)} required maxLength={16384} rows={3} spellCheck={false}/></label>
          {config.certificate_sha256 && <p className="text-zinc-400 break-all">Current certificate SHA-256: {config.certificate_sha256}</p>}
          {config.certificate_sha256 && <p className="text-amber-300">Changing IdP settings or certificate revokes existing SSO bindings and sessions.</p>}
          <button className={button} disabled={busy} type="submit">Save IdP settings</button>
        </form>
        {config.runtime_available && <WorkspaceSAMLDomain key={id + config.certificate_sha256 + config.idp_entity_id + config.idp_sso_url} workspaceId={id} />}
        {config.certificate_sha256 && <form className="grid gap-2 border-t border-zinc-800 pt-3" onSubmit={bind}>
          <h3 className="font-semibold text-zinc-100">Assign persistent IdP subject</h3>
          <label className="text-zinc-400">Existing member<select className={input}
            value={membership} required disabled={busy} onChange={e => { setMembership(e.target.value); setBound(null); setSubject(""); }}>
            <option value="">Select member</option>
            {team.members.map(row => <option key={row.id} value={row.id}>{row.email}</option>)}
          </select></label>
          <label className="text-zinc-400">Persistent NameID (exact IdP identifier, not the user's email)<input
            className={input} value={subject} required disabled={busy} maxLength={512} onChange={e => setSubject(e.target.value)}/></label>
          <p className="text-zinc-400">{bound === true ? "Bound" : bound === false ? "Not bound" : "Select a member to view binding status."}</p>
          <div className="flex flex-wrap gap-2">
            <button className={button} disabled={busy || bound === null || !membership || !subject} type="submit">Bind member</button>
            <button className="px-3 py-2 rounded-lg border border-rose-800/90 text-rose-300 disabled:opacity-50" disabled={busy || !bound} type="button" onClick={revoke}>Revoke SSO access</button>
          </div>
        </form>}
      </>}
    </div>
  );
}

// Ordinary invitation management must never implicitly probe privileged SSO settings.
export function WorkspaceSSOPanel({ team }: { team: WorkspaceTeam }) {
  const [open, setOpen] = useState(false);
  return <div className="space-y-3">
    <div className="p-5 rounded-xl bg-[#111113] border border-zinc-800/90 flex flex-wrap items-center justify-between gap-3">
      {!open && <h2 className="text-sm font-semibold text-zinc-100">Enterprise SAML SSO</h2>}
      <button type="button" aria-expanded={open} className="px-3 py-2 rounded-lg border border-zinc-700 text-zinc-200" onClick={() => setOpen(value => !value)}>{open ? 'Close SSO settings' : 'Open SSO settings'}</button>
    </div>
    {open && <WorkspaceSAMLSettings team={team} />}
  </div>;
}
