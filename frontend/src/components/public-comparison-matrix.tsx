"use client";

import React, { useState } from "react";
import Link from "next/link";
import { Check, Minus, ShieldCheck, X } from "lucide-react";

import { PublicShell } from "@/components/public-shell";

type CellKind = "supported" | "not_offered" | "neutral" | "verify";

interface ComparisonCell {
  kind: CellKind;
  note: string;
}

interface ComparisonRow {
  capability: string;
  hookstride: ComparisonCell;
  svix: ComparisonCell;
  hookdeck: ComparisonCell;
}

// Vendor allowances are published for the named product, not directly comparable
// units. The linked official pricing pages describe metering and current terms.
const MATRIX: ComparisonRow[] = [
  {
    capability: "Inbound + Outbound in one layer",
    hookstride: { kind: "supported", note: "100+ source catalog + fan-out; enabled sources vary" },
    svix: { kind: "neutral", note: "Dispatch for sending; Ingest for receiving" },
    hookdeck: { kind: "neutral", note: "Event Gateway inbound; Outpost outbound" },
  },
  {
    capability: "Free monthly allowance",
    hookstride: { kind: "supported", note: "50,000 events / mo (published list allowance)" },
    svix: { kind: "supported", note: "Up to 50,000 messages / mo" },
    hookdeck: { kind: "supported", note: "Up to 10,000 Event Gateway events / mo" },
  },
  {
    capability: "Prepaid / zero-overage billing",
    hookstride: { kind: "supported", note: "Flex USD 2.99 / 25k; Team USD 16.99 / 30 days (list prices)" },
    svix: { kind: "neutral", note: "Paid plans meter usage above included messages" },
    hookdeck: { kind: "neutral", note: "Event Gateway paid plans meter usage" },
  },
  {
    capability: "CLI & local forwarding",
    hookstride: { kind: "supported", note: "CLI with JSON output and local forwarding" },
    svix: { kind: "neutral", note: "Svix CLI for sending; Play for testing" },
    hookdeck: { kind: "supported", note: "CLI forwards events to localhost" },
  },
  {
    capability: "DLQ & replay ergonomics",
    hookstride: { kind: "supported", note: "Manual replay; per-destination Auto-Replay where enabled" },
    svix: { kind: "supported", note: "Retries and replay on Svix Ingest" },
    hookdeck: { kind: "supported", note: "Event retries, issues and bookmarks" },
  },
  {
    capability: "Self-host / SAML SSO / mTLS",
    hookstride: { kind: "verify", note: "Ask support about enterprise SAML SSO, mTLS and hosting" },
    svix: { kind: "verify", note: "Check enterprise and deployment options" },
    hookdeck: { kind: "verify", note: "Check Event Gateway SAML plan and Outpost hosting" },
  },
];

function MatrixCell({ kind, note }: ComparisonCell) {
  const styles =
    kind === "supported"
      ? "border-emerald-500/30 bg-emerald-500/10 text-emerald-300"
      : kind === "not_offered"
        ? "border-rose-500/30 bg-rose-500/10 text-rose-300"
        : kind === "verify"
          ? "border-zinc-700 bg-zinc-900 text-zinc-400"
          : "border-zinc-700/80 bg-zinc-900/80 text-zinc-300";

  const label =
    kind === "supported"
      ? "Included"
      : kind === "not_offered"
        ? "Not offered"
        : kind === "verify"
          ? "Verify"
          : "Model differs";

  return (
    <div className="space-y-1">
      <span
        className={`inline-flex items-center gap-1 rounded-full border px-2 py-0.5 font-mono text-[10px] ${styles}`}
      >
        {kind === "supported" && <Check className="h-3 w-3" />}
        {kind === "not_offered" && <X className="h-3 w-3" />}
        {(kind === "neutral" || kind === "verify") && <Minus className="h-3 w-3" />}
        {label}
      </span>
      <p className="text-xs text-zinc-300">{note}</p>
    </div>
  );
}

export function PublicComparisonMatrix() {
  const [focus, setFocus] = useState<"all" | "cost" | "inbound">("all");

  const visibleRows = MATRIX.filter((row) => {
    if (focus === "cost") {
      return row.capability.includes("allowance") || row.capability.includes("billing");
    }
    if (focus === "inbound") {
      return (
        row.capability.includes("Inbound") ||
        row.capability.includes("CLI") ||
        row.capability.includes("DLQ")
      );
    }
    return true;
  });

  return (
    <PublicShell>

      <main id="main" className="mx-auto max-w-6xl space-y-10 px-4 py-14 sm:px-6">
        <section className="max-w-3xl space-y-3">
          <span className="font-mono text-[11px] uppercase tracking-wider text-orange-400">
            Architecture &amp; Pricing Comparison
          </span>
          <h1 className="text-3xl font-bold tracking-tight text-zinc-50 sm:text-4xl">
            HookStride vs. Svix vs. Hookdeck
          </h1>
          <p className="text-sm leading-relaxed text-zinc-400">
            Compare capabilities, allowances, and pricing models before choosing a webhook platform.
          </p>
        </section>

        <div className="flex flex-wrap gap-2">
          {(
            [
              { id: "all", label: "All capabilities" },
              { id: "cost", label: "Pricing & quotas" },
              { id: "inbound", label: "Routing & DX" },
            ] as const
          ).map((tab) => (
            <button
              key={tab.id}
              type="button"
              aria-pressed={focus === tab.id}
              onClick={() => setFocus(tab.id)}
              className={`rounded-lg border px-3 py-1.5 font-mono text-xs cursor-pointer ${
                focus === tab.id
                  ? "border-orange-500/40 bg-orange-500/20 text-orange-200"
                  : "border-zinc-800 bg-[#111113] text-zinc-400 hover:text-zinc-100"
              }`}
            >
              {tab.label}
            </button>
          ))}
        </div>

        <section aria-label="Capability comparison" tabIndex={0} className="min-w-0 overflow-x-auto rounded-2xl border border-zinc-800/90 bg-[#111113]">
          <table className="min-w-full divide-y divide-zinc-800/80 text-left text-xs">
            <thead className="bg-[#0c0c0e] font-mono text-[10px] uppercase text-zinc-400">
              <tr>
                <th className="px-4 py-3">Capability</th>
                <th className="px-4 py-3 text-orange-300">HookStride</th>
                <th className="px-4 py-3"><Link href="/compare/svix" aria-label="Hookstride vs Svix">Svix</Link></th>
                <th className="px-4 py-3"><Link href="/compare/hookdeck" aria-label="Hookstride vs Hookdeck">Hookdeck</Link></th>
              </tr>
            </thead>
            <tbody className="divide-y divide-zinc-800/60">
              {visibleRows.map((row) => (
                <tr key={row.capability} className="align-top">
                  <td className="px-4 py-3.5 font-medium text-zinc-100">
                    {row.capability}
                  </td>
                  <td className="px-4 py-3.5 bg-indigo-500/3">
                    <MatrixCell {...row.hookstride} />
                  </td>
                  <td className="px-4 py-3.5">
                    <MatrixCell {...row.svix} />
                  </td>
                  <td className="px-4 py-3.5">
                    <MatrixCell {...row.hookdeck} />
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </section>

        <section className="flex flex-wrap items-center justify-between gap-4 rounded-xl border border-zinc-800/90 bg-[#111113] p-5 text-xs text-zinc-400">
          <div className="flex items-center gap-2.5">
            <ShieldCheck className="h-4 w-4 text-emerald-400 shrink-0" />
            <span>
              Usage units and pricing tiers differ. Check the official <a className="underline" href="https://www.svix.com/pricing/">Svix pricing</a> and <a className="underline" href="https://hookdeck.com/pricing">Hookdeck pricing</a> for current terms, and confirm enterprise requirements directly. Explore the <Link className="underline" href="/pricing#custom-planning">proposed Custom capacity estimate</Link> (not a purchasable offer). See also <Link className="underline" href="/compare/build-vs-buy">build vs. buy</Link> and <Link className="underline" href="/compare/hook0">Hookstride vs Hook0</Link>.
            </span>
          </div>
          <Link href="/pricing" className="font-mono text-orange-400 hover:text-orange-300">
            Estimate your workload →
          </Link>
        </section>
      </main>
    </PublicShell>
  );
}
