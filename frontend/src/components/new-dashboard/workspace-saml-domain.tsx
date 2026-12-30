"use client";
import { DashboardDate } from "../dashboard-date";

import { FormEvent, useEffect, useState } from "react";

type Proof = {
  status: "unconfigured" | "pending" | "verified" | "renewing" | "expired";
  domain: string; txt_name: string; txt_value: string;
  proof_expires_at: string; verified_until: string;
};

export function WorkspaceSAMLDomain({ workspaceId }: { workspaceId: string }) {
  const path = "/api/control/workspaces/" + encodeURIComponent(workspaceId) + "/saml/domain";
  const [proof, setProof] = useState<Proof | null>(null);
  const [domain, setDomain] = useState("");
  const [notice, setNotice] = useState("");
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    const controller = new AbortController();
    fetch(path, { cache: "no-store", signal: controller.signal }).then(async response => {
      if (!response.ok) throw new Error("Domain discovery unavailable.");
      const value = await response.json();
      if (!controller.signal.aborted) { setProof(value); setDomain(value.domain); }
    }).catch(() => { if (!controller.signal.aborted) setNotice("Domain discovery unavailable."); });
    return () => controller.abort();
  }, [path]);
  async function update(method: "PUT" | "POST" | "DELETE") {
    if (busy) return;
    setBusy(true); setNotice("");
    try {
      const response = await fetch(path, { method, cache: "no-store", ...(method === "PUT" ?
        { headers: { "Content-Type": "application/json" }, body: JSON.stringify({ domain }) } : {}) });
      const value = await response.json();
      if (!response.ok) throw new Error(value.detail || "Domain discovery unavailable.");
      setProof(value); setDomain(value.domain);
    } catch (error) { setNotice(error instanceof Error ? error.message : "Domain discovery unavailable."); }
    finally { setBusy(false); }
  }
  const button = "px-3 py-2 rounded-lg bg-indigo-600 hover:bg-indigo-500 text-white disabled:opacity-50";
  return <section className="grid gap-2 border-t border-zinc-800 pt-3">
    <h3 className="font-semibold text-zinc-100">Company email domain discovery</h3>
    <p className="text-zinc-400">Verify one exact domain with a DNS TXT record. This only locates your identity provider; existing member binding and MFA still apply. Proof expires after 24 hours; verified access lasts up to 30 days and must be renewed.</p>
    {notice && <p role="status" className="text-zinc-300">{notice}</p>}
    {proof && <>
      <p className="text-zinc-300">Domain status: {proof.status}</p>
      <form className="grid gap-2" onSubmit={(e: FormEvent) => { e.preventDefault(); void update("PUT"); }}>
        <label className="text-zinc-400">Exact company email domain
          <input className="w-full min-w-0 rounded-lg bg-[#09090b] border border-zinc-800 p-2.5 text-zinc-100" required
            value={domain} maxLength={253} placeholder="company.com" disabled={busy}
            onChange={e => setDomain(e.target.value)} />
        </label>
        {(proof.status === "verified" || proof.status === "renewing") && <p className="text-zinc-400">Renewing this same domain keeps discovery available until the existing expiry. Changing domains removes the old association.</p>}
        <button className={button} disabled={busy} type="submit">Request DNS proof</button>
      </form>
      {(proof.status === "pending" || proof.status === "renewing") && <div className="grid gap-1 text-zinc-300 break-all">
        <p>TXT record name: <code>{proof.txt_name}</code></p>
        <p>TXT record value: <code>{proof.txt_value}</code></p>
        <p>Proof expires: <DashboardDate value={proof.proof_expires_at}/></p>
        <button className={button} disabled={busy} onClick={() => void update("POST")}>Verify DNS record</button>
      </div>}
      {(proof.status === "verified" || proof.status === "renewing") && <p className="text-zinc-300">Verified until: <DashboardDate value={proof.verified_until}/></p>}
      {proof.status !== "unconfigured" && <button className="px-3 py-2 rounded-lg border border-rose-800/90 text-rose-300 disabled:opacity-50" disabled={busy}
        onClick={() => void update("DELETE")}>Remove domain discovery</button>}
    </>}
  </section>;
}
