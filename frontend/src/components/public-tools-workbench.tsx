"use client";

import { useState } from "react";
import { DeveloperTool } from "@/components/developer-tool";
import { developerTools } from "@/lib/acquisition";
import "@/components/acquisition.css";

export function PublicToolsWorkbench() {
  const [selected, setSelected] = useState<string>("webhook-signature-verifier");
  return (
    <section className="mb-8 rounded-2xl border border-zinc-800 bg-[#111114] p-5" aria-label="Local webhook tool workbench">
      <div className="mb-5 flex flex-wrap gap-2" aria-label="Select a local developer tool">
        {developerTools.map(tool => (
          <button type="button" key={tool.slug} aria-pressed={selected === tool.slug} onClick={() => setSelected(tool.slug)}
            className={`rounded-lg border px-3 py-2 text-xs font-medium ${selected === tool.slug ? "border-orange-500 bg-orange-500/20 text-orange-300" : "border-zinc-700 text-zinc-300"}`}>
            {tool.title}
          </button>
        ))}
      </div>
      <p className="mb-4 text-sm text-zinc-400">
        {selected.includes("signature") ? "Hookstride v1 signature format over the exact timestamp and raw body. Digest matching does not check timestamp freshness or authenticate a live event." :
          selected.includes("retry") ? "Illustrative capped backoff, not the runtime’s retry schedule." :
          selected.includes("idempotency") ? "Generate and persist a key with the logical event; reuse it for retries." :
          "Check JSON syntax locally; valid JSON is not necessarily a valid API request."}
      </p>
      <DeveloperTool key={selected} kind={selected} />
    </section>
  );
}
