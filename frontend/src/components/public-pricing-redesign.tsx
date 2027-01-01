"use client";

import { RETENTION_OPTIONS } from "@/lib/billing-catalog";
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
import {
  apiIntakeLabel,
  intakeScope,
  FLEX_PACKS,
  estimateCustomMonthlyUsd,
  estimateTeamMonthlyUsd,
} from "@/lib/billing-catalog";

const TIERS = [
  {
    id: "free",
    name: "Free",
    badge: "For developers",
    priceUsd: "$0",
    cadence: "/ month",
    allowance: "50,000 credits / month",
    carryover: "Resets monthly. No compulsory subscription.",
    cta: "Start for free",
    href: "/login?signup=1",
    highlighted: false,
    limits: [
      apiIntakeLabel("free"),
      "1 active project",
      "3 active destinations",
      "7-day event retention",
    ],
    features: [
      "Inbound & outbound webhooks, signing, retries & manual DLQ replay",
      "Delivery Inspector, searchable logs & email failure alerts",
      "Local forwarding, 1 polling group and limited AI support",
      "Credit exhaustion protection for up to 24 hours",
    ],
  },
  {
    id: "flex",
    name: "Flex",
    badge: "Prepaid packs",
    priceUsd: "$5",
    cadence: " prepaid",
    allowance: "25,000 credits / pack",
    carryover: "Unused active credits carry forward. No auto-renewal.",
    cta: "View workspace billing",
    href: "/dashboard?mode=production&section=billing",
    highlighted: false,
    limits: [
      apiIntakeLabel("flex"),
      "3 active projects",
      "10 active destinations",
      "30-day event retention",
    ],
    features: [
      "Everything in Free, plus white-label portal (name, logo & accent)",
      "Inbound & outbound mTLS + team roles",
      "Bulk replay & Auto-Replay on recovery (up to 3 / event)",
      "Advanced routing, payload transformations and 3 polling groups",
      "Slack, Discord & Teams alerts and standard AI support",
    ],
  },
  {
    id: "team",
    name: "Team",
    badge: "For teams",
    priceUsd: "$35",
    cadence: "/ month",
    allowance: "250,000 credits / 30 days",
    carryover: "No allowance rollover. Optional renewal.",
    cta: "View workspace billing",
    href: "/dashboard?mode=production&section=billing",
    highlighted: true,
    limits: [
      apiIntakeLabel("team"),
      "10 active projects",
      "25 active destinations",
      "90-day event retention",
    ],
    features: [
      "Everything in Flex, plus one customer-owned portal subdomain included",
      "10 polling groups, priority support and audit log exports",
      "SAML SSO with verified organization domains",
      "Advanced analytics & scheduled Auto-Replay (up to 10 / event)",
      "Custom signed webhook & PagerDuty alerts",
    ],
  },
  {
    id: "custom",
    name: "Custom",
    badge: "Enterprise",
    priceUsd: "From $100",
    cadence: "/ month",
    allowance: "1,000,000 credits / month",
    carryover: "No rollover of included period credits.",
    cta: "Request Custom quote",
    href: "/dashboard?mode=production&section=billing",
    highlighted: false,
    limits: [
      apiIntakeLabel("custom"),
      "10–50 projects (contract)",
      "7–90d included; extend to 360d",
      "Priority support",
    ],
    features: [
      "Everything in Team, plus contract-based delivery capacity",
      "Tailored monthly credits & contract ceilings",
      "Configurable destination and resource limits",
    ],
  },
];

const BILLING_FAQS = [
  {
    q: "Which credits carry forward?",
    a: "Only unused active Flex prepaid pack credits carry forward while eligible. Free allowance resets monthly; unused included Team and Custom allowances expire at the end of their billing periods. Separately purchased eligible Flex credits retain their original terms.",
  },
  {
    q: "Where can I read about credit billing?",
    a: "Your workspace billing shows the credits included in your plan or pack.",
    policy: true,
  },
  {
    q: "Are retries and duplicates billed again?",
    a: "Automatic retries, automatic recovery replays, and valid idempotent duplicates use no extra credits. Manual replays follow ordinary admission metering.",
  },
  {
    q: "What happens when credits run out?",
    a: "Funded deliveries continue. Eligible new events can hold up to 24 hours and resume on top-up; expired holds are not delivered or charged. Overflow returns a retryable response.",
  },
];

export default function HookstridePricingPage() {
  const [monthlyCredits, setMonthlyCredits] = useState(1_250_000);
  const [customRetention, setCustomRetention] = useState(120);
  const [customProjects, setCustomProjects] = useState(15);
  const [customRate, setCustomRate] = useState(100);

  const teamQuote = useMemo(
    () => estimateTeamMonthlyUsd(monthlyCredits),
    [monthlyCredits],
  );

  const customQuote = useMemo(
    () =>
      estimateCustomMonthlyUsd({
        monthlyCredits: Math.max(1_000_000, monthlyCredits),
        projects: customProjects,
        retentionDays: customRetention,
        deliveriesPerSec: customRate,
      }),
    [monthlyCredits, customProjects, customRetention, customRate],
  );

  const flexBundles = Math.ceil(monthlyCredits / 25_000);
  const flexPackQuote = useMemo(() => {
    let remaining = monthlyCredits;
    let total = 0;
    for (const pack of [...FLEX_PACKS].reverse()) {
      const count = Math.floor(remaining / pack.credits);
      total += count * pack.priceUsd;
      remaining -= count * pack.credits;
    }
    if (remaining > 0) total += FLEX_PACKS[0].priceUsd;
    return total;
  }, [monthlyCredits]);

  return (
    <PublicShell>
      <main
        id="main"
        className="mx-auto max-w-6xl space-y-14 px-4 py-14 sm:px-6"
      >
        <section className="max-w-2xl space-y-3">
          <span className="font-mono text-[11px] uppercase tracking-wider text-orange-400">
            Pricing &amp; Allowances
          </span>
          <h1 className="text-3xl font-bold tracking-tight text-zinc-50 sm:text-4xl">
            Predictable webhook pricing with zero surprise overages.
          </h1>
          <p className="text-sm leading-relaxed text-zinc-400">
            50,000 free credits every month, prepaid Flex packs that carry
            forward, graduated Team capacity, or Custom plans from $100/mo.
          </p>
        </section>

        {/* Shared subgrid rows align the price, feature group, capacity and CTA across each responsive row. */}
        <section
          aria-label="Pricing plans"
          className="grid grid-cols-1 gap-x-4 gap-y-3 md:grid-cols-2 xl:grid-cols-4"
        >
          {TIERS.map((tier) => (
            <div
              key={tier.id}
              data-pricing-tier={tier.id}
              className={`row-span-5 grid min-w-0 grid-rows-subgrid gap-y-3 rounded-2xl border p-4 ${
                tier.highlighted
                  ? "border-orange-500/60 bg-[#141418] shadow-xl shadow-orange-950/20"
                  : "border-zinc-800/90 bg-[#111113]"
              }`}
            >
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
                    Popular
                  </span>
                )}
              </div>

              <div>
                <div className="flex flex-wrap items-baseline gap-x-1.5 gap-y-0.5">
                  <span
                    className={`font-mono font-bold text-zinc-50 whitespace-nowrap ${tier.id === "custom" ? "text-xl" : "text-3xl"}`}
                  >
                    {tier.priceUsd}
                  </span>
                  <span className="text-xs text-zinc-500 whitespace-nowrap">
                    {tier.cadence}
                  </span>
                </div>
                <p className="mt-1 font-mono text-xs text-emerald-400">
                  {tier.allowance}
                </p>
                <p className="mt-0.5 text-xs text-zinc-500">{tier.carryover}</p>
              </div>

              <div className="space-y-2.5 border-t border-zinc-800/80 pt-3">
                <ul className="space-y-1.5 text-xs leading-normal text-zinc-300">
                  {tier.features.map((feat) => (
                    <li key={feat} className="flex items-start gap-2">
                      <Check className="mt-0.5 h-3.5 w-3.5 shrink-0 text-orange-400" />
                      <span>{feat}</span>
                    </li>
                  ))}
                </ul>
                {tier.id === "flex" && (
                  <p className="text-xs leading-relaxed text-zinc-400">
                    Optional customer-owned portal subdomain hosting: $5/year.
                  </p>
                )}
              </div>
              <div
                data-included-capacity=""
                className="min-w-0 rounded-xl border border-zinc-800/80 bg-[#09090b] p-3"
              >
                <div className="mb-1.5 font-mono text-[10px] uppercase text-zinc-500">
                  Included capacity
                </div>
                <ul className="space-y-1 font-mono text-[11px] leading-normal text-zinc-400">
                  {tier.limits.map((lim) => (
                    <li
                      key={lim}
                      className="first:font-semibold first:text-orange-400"
                    >
                      {lim}
                    </li>
                  ))}
                </ul>
              </div>
              <Link
                href={tier.href}
                data-pricing-cta=""
                className={`inline-flex w-full items-center justify-center gap-1.5 rounded-lg px-3 py-2.5 text-center text-xs font-medium transition-colors ${
                  tier.highlighted
                    ? "bg-orange-500 text-zinc-950 hover:bg-orange-400"
                    : "border border-zinc-700 bg-zinc-900 text-zinc-100 hover:bg-zinc-800"
                }`}
              >
                {tier.cta}
                <ArrowRight className="h-3.5 w-3.5" />
              </Link>
            </div>
          ))}
        </section>

        <p className="text-xs leading-relaxed text-zinc-400">
          {intakeScope}
          Delivery speed depends on your delivery settings and how quickly
          receivers respond.
        </p>

        <section className="space-y-6 rounded-2xl border border-zinc-800/90 bg-[#111113] p-6">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div className="flex items-center gap-2.5">
              <div className="flex h-9 w-9 items-center justify-center rounded-lg border border-orange-500/30 bg-orange-500/10 text-orange-400">
                <Calculator className="h-4 w-4" />
              </div>
              <div>
                <h2 className="text-base font-semibold text-zinc-100">
                  Monthly Credit &amp; Capacity Estimator
                </h2>
                <p className="text-xs text-zinc-400">
                  Estimate costs using marginal Team bands and Custom
                  configuration rules.
                </p>
              </div>
            </div>
            <span className="rounded-full border border-orange-500/30 bg-orange-500/10 px-3 py-1 font-mono text-xs text-orange-300">
              {monthlyCredits.toLocaleString()} credits / mo
            </span>
          </div>

          <div className="grid grid-cols-1 gap-6 sm:grid-cols-2 lg:grid-cols-4">
            <label className="space-y-2 text-xs">
              <div className="flex justify-between">
                <span className="text-zinc-400">Monthly credits</span>
                <span className="font-mono text-zinc-100">
                  {monthlyCredits.toLocaleString()}
                </span>
              </div>
              <input
                type="range"
                min={250_000}
                max={10_000_000}
                step={250_000}
                value={monthlyCredits}
                onChange={(e) => setMonthlyCredits(Number(e.target.value))}
                className="w-full accent-orange-500"
              />
            </label>

            <label className="space-y-2 text-xs">
              <div className="flex justify-between">
                <span className="text-zinc-400">Custom retention</span>
                <span className="font-mono text-zinc-100">
                  {customRetention} days
                </span>
              </div>
              <input
                type="range"
                min={0}
                max={RETENTION_OPTIONS.length - 1}
                step={1}
                value={RETENTION_OPTIONS.indexOf(customRetention)}
                aria-valuetext={`${customRetention} days`}
                onChange={(e) =>
                  setCustomRetention(RETENTION_OPTIONS[Number(e.target.value)])
                }
                className="w-full accent-orange-500"
              />
            </label>

            <label className="space-y-2 text-xs">
              <div className="flex justify-between">
                <span className="text-zinc-400">Custom projects</span>
                <span className="font-mono text-zinc-100">
                  {customProjects}
                </span>
              </div>
              <input
                type="range"
                min={10}
                max={50}
                step={1}
                value={customProjects}
                onChange={(e) => setCustomProjects(Number(e.target.value))}
                className="w-full accent-orange-500"
              />
            </label>

            <label className="space-y-2 text-xs">
              <div className="flex justify-between">
                <span className="text-zinc-400">Custom delivery rate</span>
                <span className="font-mono text-zinc-100">{customRate}/s</span>
              </div>
              <input
                type="range"
                min={50}
                max={200}
                step={25}
                value={customRate}
                onChange={(e) => setCustomRate(Number(e.target.value))}
                className="w-full accent-orange-500"
              />
            </label>
          </div>

          <div className="grid grid-cols-1 gap-4 border-t border-zinc-800/80 pt-5 sm:grid-cols-3">
            <div
              id="flex-packs"
              className="scroll-mt-24 rounded-xl border border-zinc-800 bg-[#09090b] p-4"
            >
              <div className="font-mono text-[10px] uppercase text-zinc-500">
                Flex pack estimate
              </div>
              <div className="mt-1 font-mono text-xl font-semibold text-orange-300">
                ${flexPackQuote.toFixed(2)} USD
              </div>
              <p className="mt-1 font-mono text-[11px] text-zinc-500">
                {flexBundles.toLocaleString()} × 25k credit equivalents
              </p>
            </div>

            <div
              id="team-calculator"
              className="scroll-mt-24 rounded-xl border border-zinc-800 bg-[#09090b] p-4"
            >
              <div className="font-mono text-[10px] uppercase text-zinc-500">
                Team 30-day estimate
              </div>
              <div className="mt-1 font-mono text-xl font-semibold text-emerald-300">
                {teamQuote.requiresSales
                  ? "Contact sales"
                  : `$${teamQuote.totalUsd.toFixed(2)} USD`}
              </div>
              <p className="mt-1 font-mono text-[11px] text-zinc-500">
                250k included + marginal bands
              </p>
            </div>

            <div
              id="custom-configurator"
              className="scroll-mt-24 rounded-xl border border-zinc-800 bg-[#09090b] p-4"
            >
              <div className="font-mono text-[10px] uppercase text-zinc-500">
                Custom monthly estimate
              </div>
              <div className="mt-1 font-mono text-xl font-semibold text-zinc-100">
                {customQuote.requiresSales
                  ? "Contact sales"
                  : `$${customQuote.totalUsd.toFixed(2)} USD`}
              </div>
              <p className="mt-1 font-mono text-[11px] text-zinc-500">
                {customProjects} projects · {customRetention}d · {customRate}/s
              </p>
            </div>
          </div>
          <VolumePlanning />
        </section>

        <section className="space-y-4">
          <div className="flex items-center gap-2 text-sm font-semibold text-zinc-100">
            <ShieldCheck className="h-4 w-4 text-orange-400" />
            <span>How credit billing works</span>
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
                <p className="text-xs leading-relaxed text-zinc-400">
                  {item.a}
                  {item.policy && (
                    <>
                      {" "}
                      <Link
                        href="/billing-policy"
                        className="text-orange-400 hover:text-orange-300"
                      >
                        Read the billing policy.
                      </Link>
                    </>
                  )}
                </p>
              </div>
            ))}
          </div>
        </section>
      </main>
    </PublicShell>
  );
}

function VolumePlanning() {
  const [millions, setMillions] = useState(100);
  const average = millions * 1_000_000 / (30 * 86400);
  return (
    <section aria-label="High-volume planning" className="space-y-4 border-t border-zinc-800 pt-5">
      <div>
        <h3 className="font-semibold text-zinc-100">Above 10 million credits per month</h3>
        <p className="mt-1 text-sm text-zinc-400">
          We quote these workloads individually based on delivery peaks, payload size and retention.
        </p>
      </div>
      <div role="group" aria-label="Monthly volume examples" className="flex flex-wrap gap-2">
        {[25, 50, 100, 1000].map(value => (
          <button key={value} type="button" aria-pressed={millions === value}
            onClick={() => setMillions(value)}
            className="cursor-pointer rounded-lg border border-zinc-700 px-3 py-2 font-mono text-xs text-zinc-300 aria-pressed:border-orange-500 aria-pressed:bg-orange-500/10 aria-pressed:text-orange-300">
            {value === 1000 ? "1B" : value + "M"} credits
          </button>
        ))}
      </div>
      <div aria-live="polite" className="grid gap-3 text-sm text-zinc-400 sm:grid-cols-2">
        <p>30-day average <strong className="ml-1 text-zinc-100">{average.toFixed(2)} deliveries/s</strong></p>
        <p>Example 10× peak <strong className="ml-1 text-zinc-100">{Math.ceil(average * 10).toLocaleString("en-US")} deliveries/s</strong></p>
      </div>
      <p className="text-xs text-zinc-400">
        Assumes one credit per delivery and no retries. These figures illustrate demand.
        We review capacity before committing to a delivery rate.
      </p>
      <Link className="inline-flex text-sm font-medium text-orange-300 hover:underline"
        href="/dashboard?mode=production&section=billing">
        Request a volume review in Billing →
      </Link>
    </section>
  );
}
