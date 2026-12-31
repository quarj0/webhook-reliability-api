"use client";

import { useState } from "react";
import Link from "next/link";
import {
  ArrowRight,
  Check,
  Copy,
  ShieldCheck,
  RotateCcw,
  Terminal,
  CheckCircle2,
  ExternalLink,
} from "lucide-react";

import { PublicShell } from "@/components/public-shell";
import { publicSourcePositioningHeadline } from "@/lib/public-source-positioning";
import { FLEX_PACKS } from "@/lib/billing-catalog";

const CODE_SNIPPETS = {
  curl: `# Development API v2 example. Use a development project delivery key.
curl -X POST 'https://api-dev.hookstride.com/api/v2/events/' \\
  -H "Authorization: Bearer $HOOKSTRIDE_DEV_API_KEY" \\
  -H 'Content-Type: application/json' \\
  -H 'Idempotency-Key: order-1042-paid' \\
  -d '{
    "endpoint": "DESTINATION_UUID",
    "event_type": "order.paid",
    "payload": { "order_id": "1042", "amount": 4900, "currency": "usd" }
  }'`,
  cli: `# Published CLI 1.2.0 (API v1 production, API v2 development)
uv tool install hookstride-cli
hookstride --version

# With your configured credentials and project selection
hookstride --env production events send DESTINATION_UUID \\
  --type order.paid --payload-file ./order.json \\
  --idempotency-key order-1042-paid --wait`,
  verify: `import { createHmac, timingSafeEqual } from "node:crypto";

// Hookstride headers: X-Webhook-Timestamp and X-Webhook-Signature
export function verify(rawBody: Buffer, timestamp: string, signature: string, secret: string) {
  const seconds = Number(timestamp);
  if (!Number.isInteger(seconds) || Math.abs(Date.now()/1000-seconds) > 300) return false;
  const expected = "v1=" + createHmac("sha256", secret)
    .update(timestamp + ".").update(rawBody).digest("hex");
  const actual = Buffer.from(signature);
  const correct = Buffer.from(expected);
  return actual.length === correct.length && timingSafeEqual(actual, correct);
}`,
};

const LIFECYCLE_STAGES = [
  {
    id: "accepted",
    label: "1. Accepted",
    status: "202 Accepted",
    color: "text-orange-400 border-orange-500/40 bg-orange-500/10",
    title: "Durable Intake, Credits & Idempotency",
    detail:
      "Events are persisted transactionally before delivery. Duplicate Idempotency-Keys are absorbed without extra charges.",
    meta: "Durable acceptance • Stable event identity",
  },
  {
    id: "queued",
    label: "2. Queued",
    status: "Async Worker",
    color: "text-sky-400 border-sky-500/40 bg-sky-500/10",
    title: "Isolated Multi-Tenant Routing",
    detail:
      "Accepted events route to configured destinations for asynchronous delivery. Funded deliveries continue when credits run out; new requests may be rejected until allowance is available.",
    meta: "Funded delivery • No surprise overages",
  },
  {
    id: "retrying",
    label: "3. Retrying",
    status: "HTTP 429 / 503",
    color: "text-amber-300 border-amber-500/40 bg-amber-500/10",
    title: "Smart Backoff & Retry-After",
    detail:
      "Transient network drops, 429 throttling, and 5xx outages trigger automatic exponential backoff while honoring Retry-After. Automatic retries and recovery replays use no extra credits.",
    meta: "Zero extra charge for automatic retries",
  },
  {
    id: "dlq",
    label: "4. DLQ / Replay",
    status: "Recovered",
    color: "text-emerald-400 border-emerald-500/40 bg-emerald-500/10",
    title: "Manual, Bulk & Auto-Replay",
    detail:
      "Retained failures can be inspected and replayed. Expired credit holds are not delivered or charged; overflow returns a retryable response.",
    meta: "7–90d retention · Custom up to 360d",
  },
];

const HOME_PLANS = [
  {
    name: "Free",
    price: "$0",
    cadence: "/ mo",
    sub: "50,000 credits / month",
    note: "1 project • 7-day retention",
    href: "/login?signup=1",
    highlight: false,
  },
  {
    name: "Flex",
    price: "$5",
    cadence: " prepaid",
    sub: "25,000 credits / pack",
    note: "Carry-forward credits • 30-day retention • mTLS & white-label portal",
    href: "/pricing#flex-packs",
    highlight: false,
  },
  {
    name: "Team",
    price: "$35",
    cadence: "/ mo",
    sub: "250,000 credits / 30 days",
    note: "Graduated bands • 90-day retention • SAML SSO & one customer-owned portal domain",
    href: "/pricing#team-calculator",
    highlight: true,
  },
  {
    name: "Custom",
    price: "From $100",
    cadence: "/ mo",
    sub: "1,000,000 credits / month",
    note: "Up to 50 projects • 7–360d retention • Priority support & up to 200/s",
    href: "/pricing#custom-configurator",
    highlight: false,
  },
] as const;

export default function HookstrideHomePage() {
  const [activeTab, setActiveTab] = useState<"curl" | "cli" | "verify">("curl");
  const [copied, setCopied] = useState(false);
  const [activeStageId, setActiveStageId] = useState("accepted");

  const activeStage =
    LIFECYCLE_STAGES.find((s) => s.id === activeStageId) ?? LIFECYCLE_STAGES[0];

  const handleCopy = async () => {
    try {
      await navigator.clipboard.writeText(CODE_SNIPPETS[activeTab]);
      setCopied(true);
      setTimeout(() => setCopied(false), 2000);
    } catch {
      setCopied(false);
    }
  };

  const flexSummary = FLEX_PACKS.map(
    (pack) => `${pack.credits / 1000}k/$${pack.priceUsd}`,
  ).join(" · ");

  return (
    <PublicShell>
      <main id="main" className="mx-auto max-w-6xl px-4 sm:px-6">
        {/* Hero Section */}
        <section className="grid grid-cols-1 items-center gap-10 py-16 lg:grid-cols-12 lg:py-24">
          <div className="space-y-6 lg:col-span-6">
            <div className="inline-flex items-center gap-2 rounded-full border border-emerald-500/25 bg-emerald-500/10 px-3 py-1 font-mono text-[11px] text-emerald-300">
              <span className="h-1.5 w-1.5 rounded-full bg-emerald-400" />
              Start free • Prepaid, zero surprise overages
            </div>

            <h1 className="text-4xl font-bold tracking-tight text-zinc-50 sm:text-5xl">
              Webhook infrastructure for{" "}
              <span className="text-orange-400">both directions.</span>
            </h1>

            <p className="max-w-xl text-sm leading-relaxed text-zinc-400 sm:text-base">
              <Link className="text-orange-400 underline" href="/integrations">{publicSourcePositioningHeadline}</Link>.
              The catalog includes provider integrations, Standard Webhooks and custom HMAC.
              Send signed outbound events and recover failed deliveries with automatic
              retries and replay, without running your own queue workers.
            </p>

            <div className="flex flex-wrap items-center gap-3 pt-1">
              <Link
                href="/login?signup=1"
                className="inline-flex items-center gap-1.5 rounded-lg bg-orange-500 px-5 py-2.5 text-sm font-medium text-zinc-950 shadow-sm shadow-orange-500/20 hover:bg-orange-400"
              >
                Start building free
                <ArrowRight className="h-4 w-4" />
              </Link>
              <Link
                href="/docs"
                className="inline-flex items-center gap-1.5 rounded-lg border border-zinc-800 bg-[#111113] px-5 py-2.5 text-sm font-medium text-zinc-200 hover:bg-zinc-900"
              >
                Explore docs
                <ExternalLink className="h-3.5 w-3.5 text-zinc-400" />
              </Link>
            </div>

            <div className="flex flex-wrap items-center gap-x-5 gap-y-2 pt-2 font-mono text-[11px] text-zinc-500">
              <span className="flex items-center gap-1.5">
                <CheckCircle2 className="h-3.5 w-3.5 text-emerald-500" />
                HMAC-SHA256 signing
              </span>
              <span className="flex items-center gap-1.5">
                <CheckCircle2 className="h-3.5 w-3.5 text-emerald-500" />
                Idempotent intake
              </span>
              <span className="flex items-center gap-1.5">
                <CheckCircle2 className="h-3.5 w-3.5 text-emerald-500" />
                CLI &amp; console
              </span>
            </div>
          </div>

          {/* Interactive Code Switcher */}
          <div className="overflow-hidden rounded-2xl border border-zinc-800/90 bg-[#111113] shadow-2xl lg:col-span-6">
            <div className="flex flex-wrap items-center justify-between border-b border-zinc-800/90 bg-[#0c0c0e] px-3 py-2">
              <div className="flex min-w-0 flex-wrap items-center gap-1">
                {(
                  [
                    { id: "curl", label: "cURL" },
                    { id: "cli", label: "Hookstride CLI" },
                    { id: "verify", label: "Verify (Node)" },
                  ] as const
                ).map((tab) => (
                  <button
                    key={tab.id}
                    type="button"
                    aria-pressed={activeTab === tab.id}
                    onClick={() => {
                      setActiveTab(tab.id);
                      setCopied(false);
                    }}
                    className={`rounded-md px-2.5 py-1 font-mono text-[11px] transition-colors cursor-pointer ${
                      activeTab === tab.id
                        ? "border border-orange-500/30 bg-orange-500/20 text-orange-300"
                        : "text-zinc-500 hover:text-zinc-200"
                    }`}
                  >
                    {tab.label}
                  </button>
                ))}
              </div>
              <button
                type="button"
                onClick={handleCopy}
                className="inline-flex items-center gap-1 rounded-md border border-zinc-800 bg-zinc-900 px-2.5 py-1 font-mono text-[11px] text-zinc-300 hover:bg-zinc-800 cursor-pointer"
              >
                {copied ? (
                  <>
                    <Check className="h-3 w-3 text-emerald-400" />
                    Copied
                  </>
                ) : (
                  <>
                    <Copy className="h-3 w-3" />
                    Copy
                  </>
                )}
              </button>
            </div>
            <pre className="max-w-full overflow-x-auto p-4 font-mono text-[12px] leading-relaxed text-zinc-300" tabIndex={0} aria-label="Webhook code example">
              <code>{CODE_SNIPPETS[activeTab]}</code>
            </pre>
          </div>
        </section>

        {/* Interactive Delivery Lifecycle */}
        <section
          id="lifecycle"
          className="space-y-6 border-t border-zinc-800/80 py-16"
        >
          <div className="max-w-2xl space-y-2">
            <span className="font-mono text-[11px] uppercase tracking-wider text-orange-400">
              Delivery Lifecycle
            </span>
            <h2 className="text-2xl font-semibold tracking-tight text-zinc-100">
              From accepted event to recovered delivery.
            </h2>
            <p className="text-sm text-zinc-400">
              Explore event intake, automatic retries and replay, including credit metering and delivery continuity.
            </p>
          </div>

          <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
            {LIFECYCLE_STAGES.map((stage) => {
              const selected = stage.id === activeStageId;
              return (
                <button
                  key={stage.id}
                  type="button"
                  aria-pressed={selected}
                  onClick={() => setActiveStageId(stage.id)}
                  className={`rounded-xl border p-4 text-left transition-all cursor-pointer ${
                    selected
                      ? "border-orange-500/60 bg-[#141418] shadow-lg"
                      : "border-zinc-800/90 bg-[#111113] hover:border-zinc-700"
                  }`}
                >
                  <div className="flex items-center justify-between gap-2">
                    <span className="font-mono text-xs font-semibold text-zinc-100">
                      {stage.label}
                    </span>
                    <span
                      className={`rounded-full border px-2 py-0.5 font-mono text-[10px] ${stage.color}`}
                    >
                      {stage.status}
                    </span>
                  </div>
                  <p className="mt-2 text-xs text-zinc-400">{stage.title}</p>
                </button>
              );
            })}
          </div>

          <div className="flex flex-col justify-between gap-4 rounded-xl border border-zinc-800/90 bg-[#111113] p-5 sm:flex-row sm:items-center">
            <div className="max-w-2xl space-y-1.5">
              <h3 className="text-sm font-semibold text-zinc-100">
                {activeStage.title}
              </h3>
              <p className="text-xs leading-relaxed text-zinc-400">
                {activeStage.detail}
              </p>
            </div>
            <span className="shrink-0 rounded-lg border border-zinc-800 bg-[#09090b] px-3 py-1.5 font-mono text-[11px] text-zinc-300">
              {activeStage.meta}
            </span>
          </div>
        </section>

        {/* Three Focused Pillars */}
        <section className="grid grid-cols-1 gap-4 border-t border-zinc-800/80 py-16 md:grid-cols-3">
          {[
            {
              icon: ShieldCheck,
              title: "Inbound Gateway & Verification",
              desc: "Verify provider webhooks, Standard Webhooks and custom HMAC events before routing them to one or more services.",
            },
            {
              icon: RotateCcw,
              title: "Built-In Resilience & Replay",
              desc: "Automatic retries, retained failures, and paid-plan recovery replay.",
            },
            {
              icon: Terminal,
              title: "Developer-First Tooling",
              desc: "Project-scoped hashed API keys with one-time secret reveal, rotation, CLI JSON output, and terminal automation.",
            },
          ].map((pillar) => {
            const Icon = pillar.icon;
            return (
              <div
                key={pillar.title}
                className="space-y-3 rounded-xl border border-zinc-800/90 bg-[#111113] p-5"
              >
                <div className="flex h-9 w-9 items-center justify-center rounded-lg border border-orange-500/25 bg-orange-500/10 text-orange-400">
                  <Icon className="h-4 w-4" />
                </div>
                <h3 className="text-sm font-semibold text-zinc-100">
                  {pillar.title}
                </h3>
                <p className="text-xs leading-relaxed text-zinc-400">
                  {pillar.desc}
                </p>
              </div>
            );
          })}
        </section>

        {/* Compact 4-Tier Pricing Preview */}
        <section
          id="pricing"
          className="scroll-mt-24 space-y-6 border-t border-zinc-800/80 py-16"
        >
          <div className="flex flex-wrap items-end justify-between gap-4">
            <div className="space-y-1">
              <span className="font-mono text-[11px] uppercase tracking-wider text-orange-400">
                Credit billing
              </span>
              <h2 className="text-2xl font-semibold tracking-tight text-zinc-100">
                No postpaid overage surprises.
              </h2>
              <p className="text-xs text-zinc-400">
                Flex packs: {flexSummary}. See our{" "}
                <Link href="/billing-policy" className="text-orange-400 hover:text-orange-300">billing policy</Link>.
              </p>
            </div>
            <Link
              href="/pricing"
              className="inline-flex items-center gap-1 font-mono text-xs text-orange-400 hover:text-orange-300"
            >
              Open full pricing &amp; calculator
              <ArrowRight className="h-3.5 w-3.5" />
            </Link>
          </div>

          <div
            id="plan-comparison"
            className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4"
          >
            {HOME_PLANS.map((tier) => (
              <Link
                key={tier.name}
                href={tier.href}
                className={`flex flex-col justify-between space-y-2 rounded-xl border p-5 transition-colors ${
                  tier.highlight
                    ? "border-orange-500/50 bg-[#141418] hover:border-orange-400"
                    : "border-zinc-800/90 bg-[#111113] hover:border-zinc-700"
                }`}
              >
                <div className="space-y-2">
                  <div className="flex items-center justify-between">
                    <span className="text-sm font-semibold text-zinc-100">
                      {tier.name}
                    </span>
                    {tier.highlight && (
                      <span className="rounded bg-orange-500/15 px-2 py-0.5 font-mono text-[10px] text-orange-300">
                        Popular
                      </span>
                    )}
                  </div>
                  <div className="flex items-baseline gap-1 font-mono text-2xl font-bold text-zinc-50">
                    <span>{tier.price}</span>
                    <span className="text-xs font-normal text-zinc-400">
                      {tier.cadence}
                    </span>
                  </div>
                  <p className="font-mono text-xs text-emerald-400">
                    {tier.sub}
                  </p>
                  <p className="pt-1 text-xs text-zinc-400">{tier.note}</p>
                </div>
              </Link>
            ))}
          </div>
        </section>
      </main>
    </PublicShell>
  );
}