"use client";

import { useState } from "react";
import type { IncomingSource, PreviewEnvironment } from "@/lib/local-preview";
import { eligiblePreviewSource, previewCommand } from "@/lib/local-preview";

export function LocalPreviewGuide({ projectId, sources, status = "ready", retry, environment }: {
  environment?: PreviewEnvironment;
  status?: "ready" | "checking" | "restricted" | "unavailable" | "session";
  retry?: () => void;
  projectId: string;
  sources: IncomingSource[];
}) {
  const [sourceId, setSourceId] = useState("");
  const [notice, setNotice] = useState("");
  const eligible = sources.filter(eligiblePreviewSource);
  const selected = eligible.find(source => source.id === sourceId);
  const command = selected && environment ? previewCommand(projectId, selected.id, environment) : null;

  async function copy() {
    if (!command) return;
    try {
      await navigator.clipboard.writeText(command);
      setNotice("Listener command copied.");
    } catch {
      setNotice("Clipboard unavailable. Select and copy the command.");
    }
  }

  const reason = status === "restricted"
    ? "Local forwarding needs an active forwarding service and an owner, admin or developer role."
    : status === "session"
      ? "Your session is no longer valid. Sign in again to verify local forwarding."
    : status === "unavailable"
      ? "Couldn’t verify local forwarding for this project yet."
      : !sources.length ? "Add an inbound source to start local forwarding."
      : !eligible.length ? "Local forwarding requires an active source. Choose a supported source or resume a paused one."
      : null;
  return (
    <section aria-label="Local Development" className="rounded-xl border border-zinc-800 bg-[#111113] p-5 space-y-3 text-xs text-zinc-300">
      <h3 className="text-sm font-semibold text-zinc-100">Local Development</h3>
      {status === "checking" ? <div role="status" aria-label="Checking local forwarding" className="hs-source-shimmer h-4 w-2/3 rounded" />
        : reason ? <div className="space-y-2"><p>{reason}</p>
          {status === "unavailable" && retry && <button type="button" className="text-indigo-300" onClick={retry}>Check again</button>}
        </div> : <>
      <p>Sign in with the Hookstride CLI for {environment === "production" ? "Production" : "development"}. Choose an active source on this page to receive newly verified events on your machine.</p>
      <label className="block">Development source
        <select className="block mt-2 w-full max-w-sm bg-[#09090b] rounded-lg border border-zinc-800 p-2" value={selected?.id??""} onChange={e=>{setSourceId(e.target.value);setNotice("");}}>
          <option value="">Choose a source</option>
          {eligible.map(source=><option key={source.id} value={source.id}>{source.name}</option>)}
        </select>
      </label>
      {command && <>
        {selected?.runtime === "go" && <p>Go forwarding previews newly accepted webhooks. Restart the listener after a delivery service restart.</p>}
        <p>Start a receiver at <code>127.0.0.1:8000/webhooks</code>, then run this command in your terminal.</p>
        <code className="block break-all rounded-lg bg-[#09090b] p-3 select-all">{command}</code>
        <button type="button" className="rounded-lg bg-indigo-600 text-white px-3 py-2" onClick={()=>void copy()}>Copy command</button>
        {notice&&<p role="status">{notice}</p>}
      </>}
      <p className="text-zinc-400">{environment === "production" ? "Production webhooks may contain sensitive customer data. Use a trusted receiver." : "Use test data only."} The listener receives a JSON envelope, not the original provider signature or authorization headers. Deduplicate by event ID. Press Ctrl+C to stop. Normal ingress usage applies.</p>
      </>}
    </section>
  );
}
