"use client";

import { useState } from "react";
import { Check, Copy } from "lucide-react";
import { languageSdkExamples, languageSdkSetup } from "@/data/language-sdk-examples";

export function LanguageSdkExamples() {
  const [copiedKey, setCopiedKey] = useState<string | null>(null);

  async function copy(value: string, key: string) {
    try {
      await navigator.clipboard.writeText(value);
      setCopiedKey(key);
      window.setTimeout(() => setCopiedKey((current) => current === key ? null : current), 1600);
    } catch {
      setCopiedKey(null);
    }
  }

  return (
    <div className="space-y-2.5">
      {languageSdkExamples.map(({ id, name, runtime, code }) => {
        const setup = languageSdkSetup[id];
        return (
          <details key={id} id={`sdk-${id}`} className="rounded-xl border border-zinc-800/90 bg-[#111113]">
            <summary className="cursor-pointer px-4 py-3 text-sm font-medium text-zinc-100">
              {name} <span className="ml-2 font-mono text-[11px] text-zinc-500">{runtime}</span>
            </summary>
            <div className="space-y-3 border-t border-zinc-800/80 bg-[#0c0c0e] p-4">
              <p className="text-xs text-zinc-400">{setup.note}</p>
              {setup.commands.map(([label, command], index) => {
                const key = `${id}-setup-${index}`;
                const isCopied = copiedKey === key;
                return (
                  <div key={label}>
                    <div className="mb-1 font-mono text-[10px] uppercase text-zinc-500">
                      {label}
                    </div>
                    <div className="relative">
                      <pre className="overflow-x-auto rounded-lg border border-zinc-800 bg-[#09090b] p-3 pr-12 font-mono text-xs text-zinc-300">
                        <code>{command}</code>
                      </pre>
                      <button
                        type="button"
                        onClick={() => void copy(command, key)}
                        aria-label={`Copy ${name} ${label} command`}
                        title={isCopied ? "Copied" : "Copy command"}
                        className="absolute right-2 top-2 rounded p-1 text-zinc-400 transition-colors hover:bg-zinc-800 hover:text-zinc-100 focus-visible:outline focus-visible:outline-2 focus-visible:outline-orange-400"
                      >
                        {isCopied ? <Check className="h-3.5 w-3.5" aria-hidden="true" /> : <Copy className="h-3.5 w-3.5" aria-hidden="true" />}
                      </button>
                    </div>
                  </div>
                );
              })}
              <div>
                <div className="mb-1 font-mono text-[10px] uppercase text-zinc-500">
                  {name} example
                </div>
                <div className="relative">
                  <pre className="overflow-x-auto rounded-lg border border-zinc-800 bg-[#09090b] p-3 pr-12 font-mono text-xs text-emerald-300">
                    <code>{code}</code>
                  </pre>
                  <button
                    type="button"
                    onClick={() => void copy(code, `${id}-example`)}
                    aria-label={`Copy ${name} example`}
                    title={copiedKey === `${id}-example` ? "Copied" : "Copy example"}
                    className="absolute right-2 top-2 rounded p-1 text-zinc-400 transition-colors hover:bg-zinc-800 hover:text-zinc-100 focus-visible:outline focus-visible:outline-2 focus-visible:outline-orange-400"
                  >
                    {copiedKey === `${id}-example` ? <Check className="h-3.5 w-3.5" aria-hidden="true" /> : <Copy className="h-3.5 w-3.5" aria-hidden="true" />}
                  </button>
                </div>
              </div>
            </div>
          </details>
        );
      })}
    </div>
  );
}
