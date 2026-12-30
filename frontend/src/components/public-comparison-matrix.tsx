"use client";

import { useState } from "react";
import Link from "next/link";
import { Check, Minus, X } from "lucide-react";

import { PublicShell } from "@/components/public-shell";
import { FLEX_PACKS } from "@/lib/billing-catalog";

type CellKind = "supported" | "plan" | "not_offered" | "neutral" | "verify";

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

const flexSummary = FLEX_PACKS.map(
  (pack) => `${pack.credits / 1000}k/$${pack.priceUsd}`,
).join(" · ");

// Competitor notes reflect publicly listed terms as of December 2026; units and
// product boundaries differ across vendors.
const MATRIX: ComparisonRow[] = [
  {
    capability: "Inbound + Outbound in one layer",
    hookstride: {
      kind: "supported",
      note: "100+ source catalog + fan-out",
    },
    svix: {
      kind: "neutral",
      note: "Dispatch for sending; Stream and Ingest for receiving",
    },
    hookdeck: {
      kind: "neutral",
      note: "Event Gateway inbound; Outpost outbound",
    },
  },
  {
    capability: "Free monthly allowance",
    hookstride: {
      kind: "plan",
      note: "50,000 credits / mo",
    },
    svix: {
      kind: "supported",
      note: "Up to 50,000 messages / mo; provider counting rules apply",
    },
    hookdeck: {
      kind: "supported",
      note: "10,000 Event Gateway events / mo (3-day retention); Outpost 50k free",
    },
  },
  {
    capability: "Prepaid / zero-overage billing",
    hookstride: {
      kind: "plan",
      note: `Flex packs (${flexSummary}); Team $35/mo (250k + bands); Custom from $100/mo; no automatic postpaid overages`,
    },
    svix: {
      kind: "neutral",
      note: "Basic from $20/mo & Pro from $490/mo include 50k, then PAYG ($0.0001/msg)",
    },
    hookdeck: {
      kind: "neutral",
      note: "Event Gateway Team from $39/mo + metered events; Outpost PAYG $10/M",
    },
  },
  {
    capability: "CLI & developer workflow",
    hookstride: {
      kind: "plan",
      note: "CLI with JSON output, project management and delivery inspection",
    },
    svix: { kind: "neutral", note: "Svix CLI for sending; Play for testing" },
    hookdeck: { kind: "supported", note: "CLI forwards events to localhost" },
  },
  {
    capability: "DLQ & replay ergonomics",
    hookstride: {
      kind: "supported",
      note: "Manual replay, bulk replay & Auto-Replay on recovery (tier-gated)",
    },
    svix: {
      kind: "supported",
      note: "Retries are free; replay supported across Svix workflows",
    },
    hookdeck: {
      kind: "supported",
      note: "Retries are free; event retries, issues and bookmarks",
    },
  },
  {
    capability: "Portal branding & custom domains",
    hookstride: {
      kind: "plan",
      note: "White-label on Flex+; optional $5/yr hosting on Flex; one customer-owned portal subdomain on Team+",
    },
    svix: {
      kind: "neutral",
      note: "Embeddable UI on Free; unbranded portal on Pro ($490+/mo)",
    },
    hookdeck: {
      kind: "neutral",
      note: "White-label & custom UI options vary by plan/Outpost",
    },
  },
  {
    capability: "SAML SSO & mTLS",
    hookstride: {
      kind: "plan",
      note: "Inbound/outbound mTLS on Flex+; SAML SSO with domain discovery on Team+",
    },
    svix: {
      kind: "verify",
      note: "Google Workspace SSO on tiers; SAML/enterprise terms vary",
    },
    hookdeck: {
      kind: "verify",
      note: "SAML/OIDC & SCIM on Growth ($499+/mo) and Enterprise",
    },
  },
];

function MatrixCell({ kind, note }: ComparisonCell) {
  const styles =
    kind === "supported"
      ? "border-emerald-500/30 bg-emerald-500/10 text-emerald-300"
      : kind === "plan"
        ? "border-orange-500/30 bg-orange-500/10 text-orange-300"
        : kind === "not_offered"
        ? "border-rose-500/30 bg-rose-500/10 text-rose-300"
        : kind === "verify"
          ? "border-zinc-700 bg-zinc-900 text-zinc-400"
          : "border-zinc-700/80 bg-zinc-900/80 text-zinc-300";

  const label =
    kind === "supported"
      ? "Included"
      : kind === "plan"
        ? "Plan details"
        : kind === "not_offered"
        ? "Not offered"
        : kind === "verify"
          ? "Verify"
          : "Model differs";

  return (
    <div className="space-y-1">
      {kind !== "plan" && <span
        className={`inline-flex items-center gap-1 rounded-full border px-2 py-0.5 font-mono text-[10px] ${styles}`}
      >
        {kind === "supported" && <Check className="h-3 w-3" />}
        {kind === "not_offered" && <X className="h-3 w-3" />}
        {(kind === "neutral" || kind === "verify") && (
          <Minus className="h-3 w-3" />
        )}
        {label}
      </span>}
      <p className="text-xs text-zinc-300">{note}</p>
    </div>
  );
}

export function PublicComparisonMatrix() {
  const [focus, setFocus] = useState<"all" | "cost" | "inbound">("all");

  const visibleRows = MATRIX.filter((row) => {
    if (focus === "cost") {
      return (
        row.capability.includes("allowance") ||
        row.capability.includes("billing") ||
        row.capability.includes("domains")
      );
    }
    if (focus === "inbound") {
      return (
        row.capability.includes("Inbound") ||
        row.capability.includes("CLI") ||
        row.capability.includes("DLQ") ||
        row.capability.includes("SAML")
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
            Compare webhook infrastructure, pricing models and developer workflows. Billing units and service boundaries differ by provider. See our{" "}
            <Link href="/billing-policy" className="text-orange-400 hover:text-orange-300">billing policy</Link>.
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

        <section
          aria-label="Capability comparison"
          tabIndex={0}
          className="min-w-0 overflow-x-auto rounded-2xl border border-zinc-800/90 bg-[#111113]"
        >
          <table className="min-w-full divide-y divide-zinc-800/80 text-left text-xs">
            <thead className="bg-[#0c0c0e] font-mono text-[10px] uppercase text-zinc-400">
              <tr>
                <th className="px-4 py-3">Capability</th>
                <th className="px-4 py-3 text-orange-300">HookStride</th>
                <th className="px-4 py-3">
                  <Link href="/compare/svix" aria-label="Hookstride vs Svix">
                    Svix
                  </Link>
                </th>
                <th className="px-4 py-3">
                  <Link
                    href="/compare/hookdeck"
                    aria-label="Hookstride vs Hookdeck"
                  >
                    Hookdeck
                  </Link>
                </th>
              </tr>
            </thead>
            <tbody className="divide-y divide-zinc-800/60">
              {visibleRows.map((row) => (
                <tr key={row.capability} className="align-top">
                  <td className="px-4 py-3.5 font-medium text-zinc-100">
                    {row.capability}
                  </td>
                  <td className="px-4 py-3.5 bg-orange-500/5">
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
        <section aria-label="Detailed comparisons" className="flex flex-wrap items-center gap-x-6 gap-y-3 text-xs">
          <Link href="/compare/build-vs-buy" className="text-orange-400 underline">Build vs. buy</Link>
          <Link href="/compare/hook0" className="text-orange-400 underline">Hookstride vs Hook0</Link>
          <Link href="/pricing" className="font-mono text-orange-400 hover:text-orange-300">
            Estimate your workload →
          </Link>
        </section>
      </main>
    </PublicShell>
  );
}
