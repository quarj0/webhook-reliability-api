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
import { djangoDocsExamples } from "@/data/django-docs-examples";
import { CurrencyControls, DisplayCurrencyProvider, DisplayPrice, CurrencySettlementNote } from "@/components/display-currency";
import { usePublicPricingOffer, pricingBasisNote } from "@/components/use-public-pricing-offer";

const CODE_SNIPPETS = {
  curl: `curl -X POST 'https://api.hookstride.com/api/v1/events/' \\
  -H "Authorization: Bearer $HOOKSTRIDE_API_KEY" \\
  -H 'Content-Type: application/json' \\
  -H 'Idempotency-Key: order-1042-paid' \\
  -d '{
    "endpoint": "DESTINATION_UUID",
    "event_type": "order.paid",
    "payload": { "order_id": "1042", "amount": 4900, "currency": "usd" }
  }'`,
  cli: `# Install the CLI, then use an existing control token
uv tool install hookstride-cli
export HOOKSTRIDE_CONTROL_TOKEN="your_control_token"
hookstride --env production projects list
hookstride --env production events list`,
  verify: djangoDocsExamples['guide-receive-express'].replaceAll("__HOOKSTRIDE_BASE_URL__", "https://api.hookstride.com"),
};

const LIFECYCLE_STAGES = [
  {
    id: "accepted",
    label: "1. Accepted",
    status: "201 Created",
    color: "text-orange-400 border-orange-500/40 bg-orange-500/10",
    title: "Durable Intake & Idempotency",
    detail:
      "Events are persisted transactionally before any delivery attempt. Duplicate Idempotency-Keys are safely absorbed without double-billing or duplicate forwarding.",
    meta: "Durable acceptance • Stable event identity",
  },
  {
    id: "queued",
    label: "2. Queued",
    status: "Async Worker",
    color: "text-sky-400 border-sky-500/40 bg-sky-500/10",
    title: "Isolated Multi-Tenant Routing",
    detail:
      "Accepted events are routed to their configured destination or destinations, and asynchronous delivery happens separately from your application request.",
    meta: "Fan-out ready • JSON envelope or passthrough",
  },
  {
    id: "retrying",
    label: "3. Retrying",
    status: "HTTP 429 / 503",
    color: "text-amber-300 border-amber-500/40 bg-amber-500/10",
    title: "Smart Backoff & Retry-After",
    detail:
      "Transient network drops, 429 throttling, and 5xx outages trigger automatic exponential backoff while honoring downstream Retry-After headers.",
    meta: "Zero extra event charge for automatic retries",
  },
  {
    id: "dlq",
    label: "4. DLQ / Replay",
    status: "Recovered",
    color: "text-emerald-400 border-emerald-500/40 bg-emerald-500/10",
    title: "Manual replay",
    detail:
      "Retained failed deliveries can be inspected and manually replayed.",
    meta: "7–90 day retained history depending on plan",
  },
];

export default function HookstrideHomePage() {
  const offer = usePublicPricingOffer();
  const [activeTab, setActiveTab] = useState<"curl" | "cli" | "verify">("curl");
  const [copied, setCopied] = useState(false);
  const [activeStageId, setActiveStageId] = useState("accepted");

  const activeStage =
    LIFECYCLE_STAGES.find((s) => s.id === activeStageId) ?? LIFECYCLE_STAGES[0];

  const handleCopy = async () => {
    await navigator.clipboard.writeText(CODE_SNIPPETS[activeTab]);
    setCopied(true);
    setTimeout(() => setCopied(false), 2000);
  };

  return (
    <PublicShell>
      {/* Navigation */}

      <main id="main" className="mx-auto max-w-6xl px-4 sm:px-6">
        {/* Hero Section */}
        <section id="about" className="scroll-mt-28 grid grid-cols-1 items-center gap-10 py-16 lg:grid-cols-12 lg:py-24">
          <div className="space-y-6 lg:col-span-6">
            <div className="inline-flex items-center gap-2 rounded-full border border-emerald-500/25 bg-emerald-500/10 px-3 py-1 font-mono text-[11px] text-emerald-300">
              <span className="h-1.5 w-1.5 rounded-full bg-emerald-400" />
              {offer.freeAllowance.toLocaleString("en-US")} free event units / month{!offer.live ? " (list estimate)" : ""} • Prepaid, zero surprise overages
            </div>

            <h1 className="text-4xl font-bold tracking-tight text-zinc-50 sm:text-5xl">
              Webhook infrastructure for{" "}
              <span className="text-orange-400">both directions.</span>
            </h1>

            <p className="max-w-xl text-sm leading-relaxed text-zinc-400 sm:text-base">
              Send signed outbound events, verify incoming webhooks from Stripe,
              Paystack, and GitHub, and recover failed deliveries with automatic
              retries and DLQ replay—without running your own queue workers.
            </p>

            <div className="flex flex-wrap items-center gap-3 pt-1">
              <Link
                href="/login?signup=1"
                className="inline-flex items-center gap-1.5 rounded-lg bg-orange-500 px-5 py-2.5 text-sm font-medium text-white shadow-sm shadow-indigo-500/20 hover:bg-orange-400"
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
                CLI local forwarding
              </span>
            </div>
          </div>

          {/* Interactive Code Switcher */}
          <div id="getting-started" className="scroll-mt-28 overflow-hidden rounded-2xl border border-zinc-800/90 bg-[#111113] shadow-2xl lg:col-span-6">
            <div className="flex items-center justify-between border-b border-zinc-800/90 bg-[#0c0c0e] px-3 py-2">
              <div className="flex items-center gap-1">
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
                        ? "bg-orange-500/20 text-orange-300 border border-orange-500/30"
                        : "text-zinc-500 hover:text-zinc-200"
                    }`}
                  >
                    {tab.label}
                  </button>
                ))}
              </div>
              <button
                type="button"
                aria-label={copied ? "Code copied" : "Copy code"}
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
            <p className="px-4 pt-3 text-xs text-zinc-400">Production API v1 example. Replace the placeholders; no request is sent here.</p>
            <pre tabIndex={0} className="overflow-x-auto p-4 font-mono text-[12px] leading-relaxed text-zinc-300">
              <code>{CODE_SNIPPETS[activeTab]}</code>
            </pre>
          </div>
        </section>

        {/* Interactive Delivery Lifecycle */}
        <section
          aria-label="Illustrative delivery flow"
          id="lifecycle"
          className="scroll-mt-28 space-y-6 border-t border-zinc-800/80 py-16"
        >
          <div id="how-it-works" className="scroll-mt-28 max-w-2xl space-y-2">
            <span className="font-mono text-[11px] uppercase tracking-wider text-orange-400">
              Delivery Lifecycle
            </span>
            <h2 className="text-2xl font-semibold tracking-tight text-zinc-100">
              From accepted event to recovered delivery.
            </h2>
            <p className="text-sm text-zinc-400">
              Click any stage to inspect how Hookstride persists accepted events,
              handles receiver failures, and gives you full replay control.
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
                      ? "border-indigo-500/60 bg-[#141418] shadow-lg"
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

          <div className="rounded-xl border border-zinc-800/90 bg-[#111113] p-5 flex flex-col sm:flex-row sm:items-center justify-between gap-4">
            <div className="space-y-1.5 max-w-2xl">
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

        {/* Three Focused Pillars (Replaces repetitive 01-06 blocks) */}
        <section id="features" className="scroll-mt-28 grid grid-cols-1 gap-4 border-t border-zinc-800/80 py-16 md:grid-cols-3">
          {[
            {
              icon: ShieldCheck,
              title: "Inbound Gateway & Verification",
              desc: "Verify raw payloads from Stripe, Paystack, GitHub, and custom HMAC senders before routing matching events to one or more services.",
            },
            {
              icon: RotateCcw,
              title: "Built-In Resilience & Replay",
              desc: "Automatic retries for eligible failures, retained failed deliveries and manual replay.",
            },
            {
              icon: Terminal,
              title: "Developer-First Tooling",
              desc: "Project API keys, signing secret rotation, CLI JSON output, and local webhook forwarding.",
            },
          ].map((pillar) => {
            const Icon = pillar.icon;
            return (
              <div
                key={pillar.title}
                className="space-y-3 rounded-xl border border-zinc-800/90 bg-[#111113] p-5"
              >
                <div className="flex h-9 w-9 items-center justify-center rounded-lg border border-indigo-500/25 bg-orange-500/10 text-orange-400">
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

        <section id="use-cases" className="scroll-mt-28 space-y-5 border-t border-zinc-800/80 py-16">
          <h2 id="native-sources-heading" className="text-2xl font-semibold text-zinc-100">Explore webhook integrations</h2>
          <p className="text-sm text-zinc-400">Browse setup and verification guidance for supported webhook providers. Check Connections in your project for Shopify availability.</p>
          <p className="text-sm text-zinc-400">Build event-driven payment notifications, commerce updates, and developer-tool automations.</p>
          <div className="flex flex-wrap gap-4"><Link className="font-mono text-orange-400 underline" href="/integrations">Browse integrations →</Link><Link className="font-mono text-orange-400 underline" href="/use-cases">Explore webhook use cases →</Link></div>
          <p><Link className="text-xs text-orange-400 underline" href="/integrations#payload-formats">See the destination payload format</Link></p>
        </section>
        <section id="compare" className="space-y-4 border-t border-zinc-800/80 py-16">
          <h2 className="text-2xl font-semibold text-zinc-100">Compare webhook platforms.</h2>
          <div className="flex flex-wrap gap-3 text-sm text-orange-400">{["Svix","Hookdeck"].map((name)=><Link key={name} className="underline" href={"/compare/"+name.toLowerCase()}>{name}</Link>)}</div>
          <p id="build-vs-buy" className="text-sm text-zinc-400"><Link className="underline" href="/compare/build-vs-buy">Compare build vs. buy</Link></p>
        </section>
        {/* Compact Pricing Preview */}
        <section id="pricing" className="scroll-mt-36 space-y-6 border-t border-zinc-800/80 py-16">
          <div className="flex flex-wrap items-end justify-between gap-4">
            <div className="space-y-1">
              <span className="font-mono text-[11px] uppercase tracking-wider text-orange-400">
                Prepaid Pricing
              </span>
              <h2 className="text-2xl font-semibold tracking-tight text-zinc-100">
                No postpaid overage surprises.
              </h2>
            </div>
            <Link
              href="/pricing"
              className="inline-flex items-center gap-1 font-mono text-xs text-orange-400 hover:text-orange-300"
            >
              Open full pricing &amp; calculator
              <ArrowRight className="h-3.5 w-3.5" />
            </Link>
          </div>

          <DisplayCurrencyProvider usdList={offer.usdList}><CurrencyControls usdList={offer.usdList} compact /><div id="plan-comparison" role="region" aria-label="Plan benefits and limits" className="grid grid-cols-1 gap-4 md:grid-cols-3">
            {[
              {
                name: "Free",
                price: 0,
                sub: offer.freeAllowance.toLocaleString("en-US") + " events / month",
                note: "1 project • 3 destinations • 7-day history",
              },
              {
                name: "Flex",
                price: offer.flexPriceMinor / 100,
                sub: "per " + offer.flexCredits.toLocaleString("en-US") + " prepaid credits",
                note: "Unused active credits carry forward • 3 projects • 30-day history",
                highlight: true,
              },
              {
                name: "Team",
                price: offer.teamPriceMinor / 100,
                sub: offer.teamAllowance.toLocaleString("en-US") + " events / 30 days",
                note: "10 projects • 25 destinations • 90-day history",
              },
            ].map((tier) => (
              <div
                key={tier.name}
                className={`rounded-xl border p-5 space-y-2 ${
                  tier.highlight
                    ? "border-orange-500/50 bg-[#141418]"
                    : "border-zinc-800/90 bg-[#111113]"
                }`}
              >
                <div className="flex items-center justify-between">
                  <h3 className="text-sm font-semibold text-zinc-100">
                    {tier.name}
                  </h3>
                  {tier.highlight && (
                    <span className="rounded bg-orange-500/15 px-2 py-0.5 font-mono text-[10px] text-orange-300">
                      Pay as you go
                    </span>
                  )}
                </div>
                <div className="font-mono text-2xl font-bold text-zinc-50">
                  <DisplayPrice amount={tier.price} usdList={offer.usdList} />
                </div>
                <p className="font-mono text-xs text-emerald-400">{tier.sub}</p>
                <p className="pt-1 text-xs text-zinc-500">{tier.note}</p>
              </div>
            ))}
          </div><p className="mt-3 text-xs text-zinc-500">{pricingBasisNote(offer)}</p><CurrencySettlementNote className="text-xs text-zinc-500" /></DisplayCurrencyProvider>
        </section>
      </main>
    </PublicShell>
  );
}
