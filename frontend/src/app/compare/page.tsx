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

const MATRIX: ComparisonRow[] = [
  {
    capability: "Inbound + Outbound in one layer",
    hookstride: { kind: "supported", note: "100+ live sources + fan-out" },
    svix: { kind: "neutral", note: "Outbound-first; Ingest secondary" },
    hookdeck: { kind: "neutral", note: "Gateway-first; Outpost separate" },
  },
  {
    capability: "Free monthly allowance",
    hookstride: { kind: "supported", note: "50,000 events / mo" },
    svix: { kind: "supported", note: "Up to 50,000 msgs / mo" },
    hookdeck: { kind: "neutral", note: "10,000 included events" },
  },
  {
    capability: "Prepaid / zero-overage billing",
    hookstride: { kind: "supported", note: "Flex $2.99 / 25k; Team $16.99" },
    svix: { kind: "neutral", note: "Metered PAYG on paid plans" },
    hookdeck: { kind: "neutral", note: "Metered usage on paid plans" },
  },
  {
    capability: "CLI & local forwarding",
    hookstride: { kind: "supported", note: "Included with JSON output" },
    svix: { kind: "neutral", note: "Play/CLI & SDK tooling" },
    hookdeck: { kind: "supported", note: "CLI local tunnel" },
  },
  {
    capability: "DLQ & replay ergonomics",
    hookstride: { kind: "supported", note: "Manual + per-dest Auto-Replay" },
    svix: { kind: "supported", note: "Replay API & portal controls" },
    hookdeck: { kind: "supported", note: "Issues, bulk retry & bookmarks" },
  },
  {
    capability: "Self-host / SAML SSO / mTLS",
    hookstride: { kind: "not_offered", note: "Not currently offered" },
    svix: { kind: "verify", note: "Check tier & enterprise docs" },
    hookdeck: { kind: "verify", note: "Check tier & enterprise docs" },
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

export default function HookstrideComparePage() {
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

      <main className="mx-auto max-w-6xl space-y-10 px-4 py-14 sm:px-6">
        <section className="max-w-3xl space-y-3">
          <span className="font-mono text-[11px] uppercase tracking-wider text-orange-400">
            Architecture &amp; Pricing Comparison
          </span>
          <h1 className="text-3xl font-bold tracking-tight text-zinc-50 sm:text-4xl">
            HookStride vs. Svix vs. Hookdeck
          </h1>
          <p className="text-sm leading-relaxed text-zinc-400">
            An accurate breakdown of capabilities, quotas, and current gaps so teams can
            evaluate fit without guesswork.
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

        <section className="overflow-x-auto rounded-2xl border border-zinc-800/90 bg-[#111113]">
          <table className="min-w-full divide-y divide-zinc-800/80 text-left text-xs">
            <thead className="bg-[#0c0c0e] font-mono text-[10px] uppercase text-zinc-400">
              <tr>
                <th className="px-4 py-3">Capability</th>
                <th className="px-4 py-3 text-orange-300">HookStride</th>
                <th className="px-4 py-3">Svix</th>
                <th className="px-4 py-3">Hookdeck</th>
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
              Third-party pricing and plan details reflect public listings verified in
              December 2026; confirm enterprise requirements directly with each vendor.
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
