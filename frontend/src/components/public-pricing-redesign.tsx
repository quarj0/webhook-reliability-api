"use client";

import { useMemo, useState } from "react";
import Link from "next/link";
import {
  ArrowRight,
  Calculator,
  Check,
  HelpCircle,
  ShieldCheck,
} from "lucide-react";

import { PublicShell } from "@/components/public-shell";
import { estimatePublicPricing } from "@/lib/public-pricing-estimator";
import { CustomPlanCard, CandidatePricingExplorer } from "@/components/proposed-custom-pricing";

const TIERS = [
  {
    id: "free",
    name: "Free",
    badge: "For developers",
    priceUsd: "$0.00",
    cadence: "/ month",
    allowance: "50,000 events / month",
    carryover: "Resets monthly. No payment required.",
    cta: "Start for free",
    href: "/login?signup=1",
    highlighted: false,
    limits: [
      "1 active project",
      "3 active API keys",
      "3 active destinations",
      "2 active sources & 5 routes",
      "7-day terminal delivery history",
    ],
    features: [
      "HMAC-SHA256 signing, secret rotation & scoped API keys",
      "Idempotent intake, automatic retries & manual DLQ replay",
      "Email alerts for permanent failures (verified owners)",
      "Basic JSON field mapping on supported destinations",
    ],
  },
  {
    id: "flex",
    name: "Flex",
    badge: "Prepaid usage-based",
    priceUsd: "$2.99",
    cadence: "/ 25k bundle",
    allowance: "25,000 prepaid events",
    carryover: "Unused active credits carry forward. No auto-renewal.",
    cta: "Buy credits in workspace",
    href: "/dashboard?mode=production&section=billing",
    highlighted: true,
    limits: [
      "3 active projects",
      "10 active API keys",
      "10 active destinations",
      "5 active sources & 25 routes",
      "30-day terminal delivery history",
    ],
    features: [
      "Everything in Free, plus teammate invites & workspace roles",
      "Advanced routing conditions on supported incoming connections",
      "Payload transformation preview on supported destinations",
      "Slack alerts & optional prepaid notification credits",
    ],
  },
  {
    id: "team",
    name: "Team",
    badge: "For teams",
    priceUsd: "$16.99",
    cadence: "/ 30 days",
    allowance: "250,000 events / 30 days",
    carryover: "Fixed allowance per paid period. Unused events expire.",
    cta: "Get started with Team",
    href: "/dashboard?mode=production&section=billing",
    highlighted: false,
    limits: [
      "10 active projects",
      "25 active API keys",
      "25 active destinations",
      "15 active sources & 100 routes",
      "90-day terminal delivery history",
    ],
    features: [
      "Everything in Flex, with a prepaid 30-day Team allowance",
      "Custom webhook delivery alerts where supported",
      "Optional automatic renewal on eligible cards",
      "Higher registration-key and reference-binding capacity",
    ],
  },
];

const BILLING_FAQS = [
  {
    q: "How are event units counted?",
    a: "Each outbound destination uses one event unit, including when an event fans out to multiple destinations. A manual replay also uses one unit per destination. A distinct accepted incoming notification uses one unit, regardless of how many routes match.",
  },
  {
    q: "Are retries and duplicates billed again?",
    a: "Automatic retries and idempotent duplicate submissions do not use extra event units. Manual replays use one unit per destination.",
  },
  {
    q: "What happens when my allowance runs out?",
    a: "Already accepted events continue delivering and retrying even when credits run out. With the upcoming credit buffer, eligible new events can wait up to 24 hours within buffer limits and automatically resume when credits are replenished. Expired holds are not delivered or charged. If a safe hold is unavailable, senders receive a retryable response. No surprise postpaid overages.",
  },
];

export default function HookstridePricingPage() {
  const [baseEvents, setBaseEvents] = useState(180_000);
  const [fanOutTargets, setFanOutTargets] = useState(2);
  const estimate = useMemo(
    () => estimatePublicPricing(baseEvents, fanOutTargets),
    [baseEvents, fanOutTargets],
  );

  return (
    <PublicShell>

      <main id="main" className="mx-auto max-w-6xl space-y-14 px-4 py-14 sm:px-6">
        {/* Header */}
        <section className="max-w-2xl space-y-3">
          <span className="font-mono text-[11px] uppercase tracking-wider text-orange-400">
            Pricing &amp; Allowances
          </span>
          <h1 className="text-3xl font-bold tracking-tight text-zinc-50 sm:text-4xl">
            Predictable webhook pricing with zero surprise overages.
          </h1>
          <p className="text-sm leading-relaxed text-zinc-400">
            Published estimates: 50,000 free events every month, non-expiring Flex
            credits or a 30-day Team allowance. Your workspace confirms current prices and allowances. A proposed Custom option is available for planning below, not purchase.
          </p>
        </section>

        {/* Current plans plus non-payable Custom proposal */}
        <section aria-label="Pricing plans" className="grid grid-cols-1 gap-5 sm:grid-cols-2 xl:grid-cols-4">
          {TIERS.map((tier) => (
            <div
              key={tier.id}
              className={`flex flex-col justify-between rounded-2xl border p-6 ${
                tier.highlighted
                  ? "border-indigo-500/60 bg-[#141418] shadow-xl shadow-indigo-950/30"
                  : "border-zinc-800/90 bg-[#111113]"
              }`}
            >
              <div className="space-y-5">
                <div className="flex items-center justify-between gap-2">
                  <div>
                    <span className="font-mono text-[10px] uppercase text-zinc-500">
                      {tier.badge}
                    </span>
                    <h2 className="text-lg font-semibold text-zinc-100">
                      {tier.name}
                    </h2>
                  </div>
                  {tier.highlighted && (
                    <span className="rounded-full border border-orange-500/30 bg-orange-500/15 px-2.5 py-0.5 font-mono text-[10px] text-orange-300">
                      Most flexible
                    </span>
                  )}
                </div>

                <div>
                  <div className="flex items-baseline gap-1.5">
                    <span className="font-mono text-3xl font-bold text-zinc-50">
                      {tier.priceUsd}
                    </span>
                    <span className="text-xs text-zinc-500">{tier.cadence}</span>
                  </div>
                  <p className="mt-1 font-mono text-xs text-emerald-400">
                    {tier.allowance}
                  </p>
                  <p className="mt-0.5 text-xs text-zinc-500">{tier.carryover}</p>
                </div>

                <ul className="space-y-2 border-t border-zinc-800/80 pt-4 text-xs text-zinc-300">
                  {tier.features.map((feat) => (
                    <li key={feat} className="flex items-start gap-2">
                      <Check className="mt-0.5 h-3.5 w-3.5 shrink-0 text-orange-400" />
                      <span>{feat}</span>
                    </li>
                  ))}
                </ul>

                <div className="rounded-xl border border-zinc-800/80 bg-[#09090b] p-3.5">
                  <div className="mb-2 font-mono text-[10px] uppercase text-zinc-500">
                    Included capacity
                  </div>
                  <ul className="space-y-1 font-mono text-[11px] text-zinc-400">
                    {tier.limits.map((lim) => (
                      <li key={lim}>{lim}</li>
                    ))}
                  </ul>
                </div>
              </div>

              <Link
                href={tier.href}
                className={`mt-6 inline-flex w-full items-center justify-center gap-1.5 rounded-lg px-4 py-2.5 text-xs font-medium transition-colors ${
                  tier.highlighted
                    ? "bg-orange-500 text-white hover:bg-orange-400"
                    : "border border-zinc-700 bg-zinc-900 text-zinc-100 hover:bg-zinc-800"
                }`}
              >
                {tier.cta}
                <ArrowRight className="h-3.5 w-3.5" />
              </Link>
            </div>
          ))}
          <CustomPlanCard surface="public" />
        </section>

        {/* Interactive Event & Fan-Out Calculator */}
        <section className="rounded-2xl border border-zinc-800/90 bg-[#111113] p-6 space-y-6">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div className="flex items-center gap-2.5">
              <div className="flex h-9 w-9 items-center justify-center rounded-lg border border-orange-500/30 bg-orange-500/10 text-orange-400">
                <Calculator className="h-4 w-4" />
              </div>
              <div>
                <h2 className="text-base font-semibold text-zinc-100">
                  Monthly Event &amp; Fan-Out Estimator
                </h2>
                <p className="text-xs text-zinc-400">
                  Estimate usage at published USD list rates for Flex bundles or a Team
                  period, based on billable events and destination fan-out.
                </p>
                <p className="mt-1 text-xs text-zinc-500">
                  Automatic retries and idempotent duplicate submissions do not
                  use extra event units.
                </p>
              </div>
            </div>
            <span className="rounded-full border border-emerald-500/30 bg-emerald-500/10 px-3 py-1 font-mono text-xs text-emerald-300">
              Suggested fit: {estimate.recommended}
            </span>
          </div>

          <div className="grid grid-cols-1 gap-6 md:grid-cols-2">
            <label className="space-y-2 text-xs">
              <div className="flex justify-between">
                <span className="text-zinc-400">Base events / month</span>
                <span className="font-mono text-zinc-100">
                  {baseEvents.toLocaleString()}
                </span>
              </div>
              <input
                type="range"
                aria-label="Base events per month"
                min={10_000}
                max={1_000_000}
                step={10_000}
                value={baseEvents}
                onChange={(e) => setBaseEvents(Number(e.target.value))}
                className="w-full accent-indigo-500"
              />
            </label>

            <label className="space-y-2 text-xs">
              <div className="flex justify-between">
                <span className="text-zinc-400">Fan-out destinations / event</span>
                <span className="font-mono text-zinc-100">{fanOutTargets}x</span>
              </div>
              <input
                type="range"
                aria-label="Fan-out destinations"
                min={1}
                max={8}
                step={1}
                value={fanOutTargets}
                onChange={(e) => setFanOutTargets(Number(e.target.value))}
                className="w-full accent-indigo-500"
              />
            </label>

          </div>

          <div className="grid grid-cols-1 gap-4 border-t border-zinc-800/80 pt-5 sm:grid-cols-3">
            <div className="rounded-xl border border-zinc-800 bg-[#09090b] p-4">
              <div className="font-mono text-[10px] uppercase text-zinc-500">
                Billable deliveries
              </div>
              <div className="mt-1 font-mono text-xl font-semibold text-zinc-100">
                {estimate.billableEvents.toLocaleString()}
              </div>
              <p className="mt-1 text-[11px] text-zinc-500">
                Retries &amp; idempotent duplicates excluded
              </p>
            </div>

            <div className="rounded-xl border border-zinc-800 bg-[#09090b] p-4">
              <div className="font-mono text-[10px] uppercase text-zinc-500">
                Flex bundle equivalent
              </div>
              <div className="mt-1 font-mono text-xl font-semibold text-orange-300">
                ${(estimate.flexCents / 100).toFixed(2)} USD
              </div>
              <p className="mt-1 font-mono text-[11px] text-zinc-500">
                {estimate.flexBundles} × 25k event credits
              </p>
            </div>

            <div className="rounded-xl border border-zinc-800 bg-[#09090b] p-4">
              <div className="font-mono text-[10px] uppercase text-zinc-500">
                Team 30-day equivalent
              </div>
              <div className="mt-1 font-mono text-xl font-semibold text-emerald-300">
                ${(estimate.teamPlusFlexCents / 100).toFixed(2)} USD
              </div>
              <p className="mt-1 font-mono text-[11px] text-zinc-500">
                {estimate.teamExtraBundles ? `1 period + ${estimate.teamExtraBundles} Flex bundles (if eligible)` : "1 × 30-day period"}
              </p>
            </div>
          </div>
        </section>

        <CandidatePricingExplorer surface="public" />

        {/* Billing Rules FAQ */}
        <section className="space-y-4">
          <div className="flex items-center gap-2 text-sm font-semibold text-zinc-100">
            <ShieldCheck className="h-4 w-4 text-orange-400" />
            <span>How event billing works</span>
          </div>
          <div className="grid grid-cols-1 gap-4 md:grid-cols-3">
            {BILLING_FAQS.map((item) => (
              <div
                key={item.q}
                className="space-y-2 rounded-xl border border-zinc-800/90 bg-[#111113] p-5"
              >
                <div className="flex items-start gap-2 text-xs font-semibold text-zinc-100">
                  <HelpCircle className="mt-0.5 h-3.5 w-3.5 shrink-0 text-zinc-400" />
                  <span>{item.q}</span>
                </div>
                <p className="text-xs leading-relaxed text-zinc-400">{item.a}</p>
              </div>
            ))}
          </div>
        </section>
      </main>
    </PublicShell>
  );
}
