"use client";

import { useEffect, useRef, useState } from "react";
import { Check, Copy } from "lucide-react";

export type DestinationIdCopy = (value: string, id: string) => Promise<boolean>;

export function DestinationIdRow({ id, name, copyToClipboard }: {
  id: string; name: string; copyToClipboard?: DestinationIdCopy;
}) {
  const [status, setStatus] = useState<"idle" | "copied" | "failed">("idle");
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null);
  useEffect(() => () => { if (timer.current) clearTimeout(timer.current); }, []);
  async function copy() {
    if (timer.current) clearTimeout(timer.current);
    try {
      if (copyToClipboard) {
        if (!await copyToClipboard(id, "destination-id:" + id)) throw Error("Clipboard unavailable");
      } else await navigator.clipboard.writeText(id);
      setStatus("copied");
      timer.current = setTimeout(() => setStatus("idle"), 1800);
    } catch {
      setStatus("failed");
    }
  }
  return (
    <div className="mt-1 flex min-w-0 max-w-full items-center gap-1.5 text-[11px] text-zinc-400">
      <span className="shrink-0">Destination ID</span>
      <code data-testid="destination-id" className="min-w-0 break-all font-mono text-zinc-300">{id}</code>
      <button type="button" aria-label={"Copy destination ID for " + name}
        title={status === "copied" ? "Copied destination ID" : "Copy destination ID"}
        onClick={() => void copy()}
        className="shrink-0 rounded p-1 hover:bg-zinc-800 focus-visible:outline-2 focus-visible:outline-indigo-400">
        {status === "copied"
          ? <Check className="w-3.5 h-3.5 text-emerald-400" aria-hidden="true" />
          : <Copy className="w-3.5 h-3.5" aria-hidden="true" />}
      </button>
      <span className="sr-only" role="status">{status === "copied" ? "Destination ID copied" :
        status === "failed" ? "Clipboard unavailable. Select and copy the destination ID manually." : ""}</span>
    </div>
  );
}
