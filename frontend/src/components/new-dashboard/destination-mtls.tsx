"use client";
import { DashboardDate } from "../dashboard-date";

import { useEffect, useRef, useState, type FormEvent } from "react";
import { X } from "lucide-react";
import { parseDestinationMTLS, type DestinationMTLSMetadata } from "@/lib/destination-mtls";

const secondary = "rounded-lg border border-zinc-700 px-3 py-2 text-xs text-zinc-200 disabled:opacity-50";
const primary = "rounded-lg bg-indigo-600 px-3.5 py-2 text-xs font-medium text-white disabled:opacity-50";
const field = "w-full rounded-lg border border-zinc-800 bg-[#09090b] px-3 py-2 font-mono text-xs text-zinc-100";
function reauthenticate(status: number) {
  if (status !== 401) return false;
  // Clear credentials and scoped UI before signing in again.
  // eslint-disable-next-line @next/next/no-location-assign-relative-destination
  window.location.assign("/login");
  return true;
}
const labels: Record<DestinationMTLSMetadata["state"],string> = {
  not_configured: "Not configured", prepared: "Certificate prepared", revoked: "Revoked",
  expired: "Expired", receiver_changed: "Receiver URL changed",
};

export function DestinationMTLS({projectId, destinationId, destinationName, onClose}: {
  projectId: string; destinationId: string; destinationName: string; onClose: () => void;
}) {
  const [metadata,setMetadata] = useState<DestinationMTLSMetadata|null>(null);
  const [busy,setBusy] = useState(true);
  const [error,setError] = useState("");
  const [confirmation,setConfirmation] = useState(false);
  const [notice,setNotice] = useState("");
  const pending = useRef(false);
  const alive = useRef(false);
  const url = `/api/projects/${projectId}/destinations/${destinationId}/mtls`;
  useEffect(() => {
    alive.current = true;
    const controller=new AbortController();
    fetch(url,{cache:"no-store",credentials:"same-origin",signal:controller.signal})
      .then(async response => {
        if (!controller.signal.aborted && reauthenticate(response.status)) return;
        const parsed = response.ok ? parseDestinationMTLS(await response.json()) : null;
        if (!controller.signal.aborted) {
          setMetadata(parsed);
          setError(parsed ? "" : "Client certificate settings are unavailable.");
        }
      })
      .catch(() => { if (!controller.signal.aborted) setError("Client certificate settings are unavailable."); })
      .finally(() => { if (!controller.signal.aborted) setBusy(false); });
    return () => { alive.current=false; controller.abort(); };
  },[url]);

  async function mutate(method: "PUT"|"DELETE", data?: {certificate_pem:string;private_key_pem:string}) {
    if(pending.current) return;
    pending.current=true;
    setBusy(true); setError(""); setNotice("");
    try {
      const response=await fetch(url,{
        method,cache:"no-store",credentials:"same-origin",signal:AbortSignal.timeout(10000),
        ...(data ? {headers:{"Content-Type":"application/json"},body:JSON.stringify(data)} : {}),
      });
      if (!alive.current || reauthenticate(response.status)) return;
      const parsed=response.ok ? parseDestinationMTLS(await response.json()) : null;
      if (!alive.current) return;
      if (!parsed || (method==="PUT" && parsed.state!=="prepared") || (method==="DELETE" && parsed.state!=="revoked")) {
        setMetadata(null);
        setError(response.status===403
          ? "Sign in again using your authenticator and confirm your workspace’s mTLS entitlement."
          : "Certificate change could not be confirmed. Reopen settings to verify the stored status.");
      } else {
        setMetadata(parsed);
        setNotice(parsed.required
          ? method==="PUT" ? "Certificate replaced. The mTLS requirement remains; verify delivery before relying on it." : "Stored identity revoked. Required mutual TLS delivery stays blocked."
          : method==="PUT" ? "Certificate prepared. Delivery authentication has not changed." : "Stored client identity revoked.");
      }
    } catch {
      if(alive.current) {setMetadata(null);setError("Certificate change could not be confirmed. Reopen settings to verify status.");}
    } finally {
      pending.current=false;
      if(alive.current) {setBusy(false);setConfirmation(false);}
    }
  }

  function prepare(event:FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if(!metadata?.entitled||pending.current) return;
    const cert=event.currentTarget.elements.namedItem("certificate_pem") as HTMLTextAreaElement;
    const key=event.currentTarget.elements.namedItem("private_key_pem") as HTMLTextAreaElement;
    const data={certificate_pem:cert.value,private_key_pem:key.value};
    cert.value="";key.value="";
    void mutate("PUT",data);
  }

  return <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/75 p-4">
    <section role="dialog" aria-modal="true" aria-label="Client certificate settings"
      className="max-h-[90vh] w-full max-w-lg overflow-y-auto space-y-4 rounded-xl border border-zinc-800 bg-[#111113] p-5">
      <div className="flex items-center justify-between gap-3">
        <h3 className="text-sm font-semibold text-zinc-100">Client certificate · {destinationName}</h3>
        <button type="button" disabled={busy} aria-label="Close certificate settings" onClick={onClose}><X className="h-4 w-4 text-zinc-400"/></button>
      </div>
      <p className="text-xs text-zinc-400">{metadata?.required ? "Mutual TLS is required for this receiver. Signed-only fallback is blocked. Successful runtime delivery has not been verified here." : "Prepare an optional mTLS client identity. This does not activate mutual TLS or alter normal signed delivery."}</p>
      {metadata && <>
        <p className="text-xs text-zinc-200">Status: {labels[metadata.state]}</p>
        {metadata.fingerprint && <p className="text-xs text-zinc-400">Certificate SHA-256: <code className="break-all">{metadata.fingerprint}</code></p>}
        {metadata.valid_until && <p className="text-xs text-zinc-400">Expires <DashboardDate value={metadata.valid_until}/></p>}
        {!metadata.entitled && <p className="text-xs text-zinc-400">An active Flex, Team or eligible Custom plan is required to prepare or rotate a client certificate.</p>}
        {metadata.entitled && <form onSubmit={prepare} className="space-y-3">
          <label className="block space-y-1 text-xs text-zinc-400">PEM certificate chain
            <textarea name="certificate_pem" required maxLength={65536} rows={3} autoComplete="off" spellCheck={false} disabled={busy} className={field}/>
          </label>
          <label className="block space-y-1 text-xs text-zinc-400">Matching PEM private key
            <textarea name="private_key_pem" required maxLength={32768} rows={3} autoComplete="off" spellCheck={false} disabled={busy} className={field+" [-webkit-text-security:disc]"}/>
          </label>
          <button type="submit" className={primary} disabled={busy}>{metadata.state==="prepared"?"Prepare replacement certificate":"Prepare certificate"}</button>
        </form>}
        {metadata.state!=="not_configured" && metadata.state!=="revoked" &&
          <div className="flex flex-wrap gap-2 justify-end">
            {confirmation ? <>
              <button type="button" className={secondary} onClick={()=>setConfirmation(false)} disabled={busy}>Cancel revocation</button>
              <button type="button" className={secondary} onClick={()=>void mutate("DELETE")} disabled={busy}>Confirm revocation</button>
            </> : <button type="button" className={secondary} disabled={busy} onClick={()=>setConfirmation(true)}>Revoke certificate</button>}
          </div>
        }
      </>}
      {notice && <p role="status" className="text-xs text-zinc-200">{notice}</p>}
      {error && <p role="alert" className="text-xs text-rose-300">{error}</p>}
      {busy && <p className="text-xs text-zinc-400">Checking certificate status…</p>}
      <div className="flex justify-end"><button type="button" className={secondary} disabled={busy} onClick={onClose}>Done</button></div>
    </section>
  </div>;
}
