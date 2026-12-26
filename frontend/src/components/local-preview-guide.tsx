"use client";

import { useState } from "react";
import type { IncomingSource } from "@/lib/local-preview";
import { eligiblePreviewSource, previewCommand } from "@/lib/local-preview";

export function LocalPreviewGuide({ projectId, sources }: {
  projectId: string;
  sources: IncomingSource[];
}) {
  const [sourceId, setSourceId] = useState("");
  const [notice, setNotice] = useState("");
  const eligible = sources.filter(eligiblePreviewSource);
  const selected = eligible.find(source => source.id === sourceId);
  const command = selected ? previewCommand(projectId, selected.id) : null;

  async function copy() {
    if (!command) return;
    try {
      await navigator.clipboard.writeText(command);
      setNotice("Listener command copied.");
    } catch {
      setNotice("Clipboard unavailable. Select and copy the command.");
    }
  }

  if (!eligible.length) return null;
  return (
    <details className="rounded-xl border border-zinc-800 bg-[#111113] p-5 space-y-3 text-xs text-zinc-300">
      <summary className="cursor-pointer text-sm font-semibold text-zinc-100">Local forwarding</summary>
      <p>Run the Hookstride CLI signed in to development. Choose an active source on this page to receive newly verified events on your machine.</p>
      <label className="block">Development source
        <select className="block mt-2 w-full max-w-sm bg-[#09090b] rounded-lg border border-zinc-800 p-2" value={selected?.id??""} onChange={e=>{setSourceId(e.target.value);setNotice("");}}>
          <option value="">Choose a source</option>
          {eligible.map(source=><option key={source.id} value={source.id}>{source.name}</option>)}
        </select>
      </label>
      {command && <>
        <p>Start a receiver at <code>127.0.0.1:8000/webhooks</code>, then run this command in your terminal.</p>
        <code className="block break-all rounded-lg bg-[#09090b] p-3 select-all">{command}</code>
        <button type="button" className="rounded-lg bg-indigo-600 text-white px-3 py-2" onClick={()=>void copy()}>Copy command</button>
        {notice&&<p role="status">{notice}</p>}
      </>}
      <p className="text-zinc-400">Use test data only. The listener receives a JSON envelope, not the original provider signature or authorization headers. Deduplicate by event ID. Press Ctrl+C to stop. Normal ingress usage applies.</p>
    </details>
  );
}
