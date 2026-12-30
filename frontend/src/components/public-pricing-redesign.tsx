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

import { PublicShell } from "@/components/public-redesign-shell";
import { CurrencyControls, CurrencySettlementNote, DisplayCurrencyProvider, DisplayPrice } from "@/components/public-pricing-currency";
import { estimatePublicPricing } from "@/lib/public-pricing-estimator";

import { usePublicPricingOffer, pricingBasisNote } from "@/components/use-public-pricing-offer";

const TIERS = [
  {
    id: "free",
    name: "Free",
    badge: "For developers",
    priceCents: 0,
    cadence: "/ month",
    allowance: "Monthly event allowance",
    carryover: "Resets monthly. No payment required.",
    cta: "Start for free",
    href: "/login?signup=1",
    highlighted: false,
    limits: [
      "1 active project",
      "3 active API keys",
      "3 active destinations",
      
      "7-day terminal delivery history",
    ],
    features: [
      "HMAC-SHA256 signing, secret rotation & project API keys; scoped access where available",
      "Idempotent intake, automatic retries & manual DLQ replay where supported",
      "Incoming signature verification and event routing where supported",
      "Delivery logs and retained attempt history",
      "Destination authentication and fan-out where supported",
      "Email alerts for permanent failures (verified owners, where configured)",
      "Basic JSON field mapping where supported",
    ],
  },
  {
    id: "flex",
    name: "Flex",
    badge: "Prepaid usage-based",
    priceCents: null,
    cadence: "/ bundle",
    allowance: "Prepaid events",
    carryover: "Unused active credits carry forward. No auto-renewal.",
    cta: "Buy credits in workspace",
    href: "/dashboard",
    highlighted: true,
    limits: [
      "3 active projects",
      "10 active API keys",
      "10 active destinations",
      
      "30-day terminal delivery history",
    ],
    features: [
      "Everything in Free, plus teammate invites & workspace roles where available",
      "Advanced routing conditions on supported incoming connections",
      "Payload transformation preview on supported destinations",
      "Slack alerts & optional prepaid notification credits where supported",
    ],
  },
  {
    id: "team",
    name: "Team",
    badge: "For teams",
    priceCents: null,
    cadence: "/ 30 days",
    allowance: "30-day event allowance",
    carryover: "Fixed allowance per paid period. Unused events expire.",
    cta: "Get started with Team",
    href: "/dashboard",
    highlighted: false,
    limits: [
      "10 active projects",
      "25 active API keys",
      "25 active destinations",
      
      "90-day terminal delivery history",
    ],
    features: [
      "Everything in Flex, with a prepaid 30-day Team allowance",
      "Custom webhook delivery alerts where supported",
      "Optional renewal where supported",
      "Higher registration-key and reference-binding capacity where supported",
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
    a: "New intake pauses when the workspace allowance is exhausted unless eligible prepaid Flex credits remain. Hookstride does not bill surprise postpaid overages.",
  },
];

export default function HookstridePricingPage() {
  const [baseEvents, setBaseEvents] = useState(180_000);
  const [fanOutTargets, setFanOutTargets] = useState(2);
  const [incoming, setIncoming] = useState(false);
  const offer = usePublicPricingOffer();
  const estimate = useMemo(() => offer ? estimatePublicPricing(baseEvents, fanOutTargets, incoming, offer) : null, [baseEvents, fanOutTargets, incoming, offer]);
  const tiers = TIERS.map(tier => ({
    ...tier,
    priceCents: tier.id === "team" ? offer?.teamPriceMinor ?? null : tier.id === "flex" ? offer?.flexPriceMinor ?? null : 0,
    allowance: !offer ? tier.allowance : tier.id === "team" ? offer.teamAllowance.toLocaleString("en-US") + " events / 30 days" : tier.id === "flex" ? offer.flexCredits.toLocaleString("en-US") + " prepaid events" : offer.freeAllowance.toLocaleString("en-US") + " events / month",
    cadence: tier.id === "flex" ? "/ bundle" : tier.cadence,
  }));

  return (
    <PublicShell><DisplayCurrencyProvider usdList={false}>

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
            Start with a monthly Free allowance, buy prepaid Flex credits, or choose a 30-day Team allowance.
          </p>
        </section>

        <div className="space-y-2 text-xs text-zinc-400">
          <CurrencyControls usdList={false} />
          <CurrencySettlementNote />
          <p>{pricingBasisNote(offer)} Existing purchases keep their terms. Resource limits are standard workspace/project policy; feature availability depends on the plan and supported runtime.</p>
          <p>See our <Link className="underline" href="/billing-policy">billing policy</Link> for terms.</p>
        </div>
        {/* 3-Tier Matrix */}
        <section id="plan-comparison" aria-label="Plan benefits and limits" className="grid scroll-mt-36 grid-cols-1 gap-5 lg:grid-cols-3">
          {tiers.map((tier) => (
            <article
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
                  <div className="pricing-price flex flex-wrap items-baseline gap-1.5">
                    <span className="font-mono text-3xl font-bold text-zinc-50">
                      {tier.priceCents === null ? "See current pricing" : <DisplayPrice amount={tier.priceCents / 100} usdList={false} />}
                    </span>
                    <small className="text-xs text-zinc-500">{tier.cadence}</small>
                  </div>
                  <p className="mt-1 font-mono text-xs text-emerald-400">
                    {tier.allowance}
                  </p>
                  <p className="mt-0.5 text-xs text-zinc-500">{tier.carryover}</p>
                </div>

                <ul aria-label="Included features" className="space-y-2 border-t border-zinc-800/80 pt-4 text-xs text-zinc-300">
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
            </article>
          ))}
        </section>

        {/* Interactive Event & Fan-Out Calculator */}
        {estimate && offer ? <section className="rounded-2xl border border-zinc-800/90 bg-[#111113] p-6 space-y-6">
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
                  Estimate prepaid usage in one 30-day period. Outbound fan-out is metered per destination; incoming notifications are counted once.
                </p>
                <p className="mt-1 text-xs text-zinc-500">
                  Automatic retries and idempotent duplicates do not add event units. Include manual replays in the outbound base count.
                </p>
              </div>
            </div>
            <span className="rounded-full border border-emerald-500/30 bg-emerald-500/10 px-3 py-1 font-mono text-xs text-emerald-300">
              Suggested fit: {estimate.recommended}
            </span>
          </div>

          <fieldset className="flex flex-wrap gap-4 text-xs text-zinc-300">
            <legend className="mb-2 text-zinc-400">Usage type</legend>
            <label className="flex items-center gap-2"><input type="radio" name="usage-type" checked={!incoming} onChange={() => setIncoming(false)} /> Outbound events</label>
            <label className="flex items-center gap-2"><input type="radio" name="usage-type" checked={incoming} onChange={() => setIncoming(true)} /> Accepted incoming notifications</label>
          </fieldset>
          <div className="grid grid-cols-1 gap-6 md:grid-cols-2">
            <label className="space-y-2 text-xs">
              <div className="flex justify-between">
                <span className="text-zinc-400">{incoming ? "Accepted notifications / 30 days" : "Base events / 30 days"}</span>
                <span className="font-mono text-zinc-100">
                  {baseEvents.toLocaleString()}
                </span>
              </div>
              <input
                type="range"
                aria-label="Base events per 30 days"
                min={0}
                max={1_000_000}
                step={10_000}
                value={baseEvents}
                onChange={(e) => setBaseEvents(Number(e.target.value))}
                className="w-full accent-indigo-500"
              />
            </label>

            <label className="space-y-2 text-xs">
              <div className="flex justify-between">
                <span className="text-zinc-400">{incoming ? "Matching destinations / notification" : "Fan-out destinations / event"}</span>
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
                Billable event units
              </div>
              <div className="mt-1 font-mono text-xl font-semibold text-zinc-100">
                {estimate.billableEvents.toLocaleString("en-US")}
              </div>
              <p className="mt-1 text-[11px] text-zinc-500">
                {incoming ? "One unit per distinct accepted notification" : "Per outbound destination, including manual replays"}
              </p>
            </div>

            <div className="rounded-xl border border-zinc-800 bg-[#09090b] p-4">
              <div className="font-mono text-[10px] uppercase text-zinc-500">
                Flex prepaid credits
              </div>
              <div className="mt-1 font-mono text-xl font-semibold text-orange-300">
                <DisplayPrice amount={estimate.flexCents / 100} usdList={false} />
              </div>
              <p className="mt-1 font-mono text-[11px] text-zinc-500">
                {estimate.flexBundles} × {offer.flexCredits.toLocaleString("en-US")} event credits
              </p>
            </div>

            <div className="rounded-xl border border-zinc-800 bg-[#09090b] p-4">
              <div className="font-mono text-[10px] uppercase text-zinc-500">
                Team 30-day estimate
              </div>
              <div className="mt-1 font-mono text-xl font-semibold text-emerald-300">
                <DisplayPrice amount={estimate.teamPlusFlexCents / 100} usdList={false} />
              </div>
              <p className="mt-1 font-mono text-[11px] text-zinc-500">
                {estimate.teamExtraBundles ? `1 Team period + ${estimate.teamExtraBundles} eligible Flex bundle(s)` : `1 Team period · ${offer.teamAllowance.toLocaleString("en-US")} units`}
              </p>
            </div>
          </div>
          <p className="text-xs text-zinc-400" role="status">
            {estimate.teamExtraBundles ? "Team alone does not cover this usage. This alternative includes one period plus Flex credits only when an eligible active Flex subscription is available in the workspace; otherwise choose Flex or contact support. Team periods are sequential, not multiplied for one month." : "One Team period covers at most " + offer.teamAllowance.toLocaleString("en-US") + " event units. Flex is a standalone prepaid-credit estimate, not an automatic addition to the Free allowance; one bundle is the minimum purchase."}
          </p>
          <p className="text-xs text-zinc-500">Free allowance is up to {offer.freeAllowance.toLocaleString("en-US")} event units and 3 active destinations; actual project limits and checkout terms apply. All figures exclude taxes or exchange-rate differences that may apply at checkout.</p>
        </section>

        : <section className="rounded-xl border border-zinc-800 bg-[#111113] p-5" aria-label="Pricing estimator unavailable"><h2 className="font-semibold text-zinc-100">Event estimator</h2><p className="mt-2 text-sm text-zinc-400">Current catalog required to calculate a reliable estimate. Refresh this page or check your workspace billing.</p></section>}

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
    </DisplayCurrencyProvider></PublicShell>
  );
}
