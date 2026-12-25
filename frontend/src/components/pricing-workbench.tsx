"use client";

import { useMemo, useState } from "react";
import Link from "next/link";
import {
  CAPABILITY_FLAGS,
  FLEX_PACKS,
  PAYLOAD_CREDIT_BANDS,
  estimateCustomMonthlyUsd,
  estimateTeamMonthlyUsd,
} from "@/lib/billing-catalog";

const PLANS = [
  {
    id: "free",
    name: "Free",
    price: "$0",
    cadence: "/mo",
    tagline:
      "Core reliability and Testing isolation for side projects and staging.",
    allowance: "50,000 credits / mo",
    meta: "1 project · 7-day retention · Hookstride-branded portal",
    cta: "Start free",
    href: "/login?signup=1",
    featured: false,
  },
  {
    id: "flex",
    name: "Flex",
    price: "$5",
    cadence: " prepaid",
    tagline:
      "Prepaid credit packs, mTLS, white-label portal, and optional custom domain add-on.",
    allowance: "25,000 credits / pack",
    meta: "3 projects · 30-day retention · White-label portal",
    cta: "View Flex packs",
    href: "#flex-packs",
    featured: false,
  },
  {
    id: "team",
    name: "Team",
    price: "$35",
    cadence: "/mo",
    tagline:
      "Graduated capacity, SAML SSO, 1 custom portal domain, and scheduled Auto-Replay.",
    allowance: "250,000 credits / mo",
    meta: "10 projects · 90-day retention · Custom domain included",
    cta: "Estimate Team",
    href: "#team-calculator",
    featured: true,
  },
  {
    id: "custom",
    name: "Custom",
    price: "From $100",
    cadence: "/mo",
    tagline:
      "Priority support, configurable shared delivery capacity up to 200/s, and custom limits.",
    allowance: "1,000,000 credits / mo",
    meta: "10+ projects · 7–360 days · Customized billing & limits",
    cta: "Configure Custom",
    href: "#custom-configurator",
    featured: false,
  },
] as const;

const MATRIX_GROUPS = [
  {
    title: "Included across all plans (Free, Flex, Team, Custom)",
    rows: [
      [
        "Inbound & outbound webhooks, fan-out & native verified integrations",
        "All",
      ],
      [
        "HMAC-SHA256 signing, secret rotation, scoped API keys & destination auth",
        "All",
      ],
      ["Durable acceptance, idempotency, retries & Retry-After handling", "All"],
      [
        "Delivery Inspector, searchable logs, attempt history & payload evidence",
        "All",
      ],
      ["Dead-letter handling & manual replay", "All"],
      ["Basic routing, trusted-reference routing & JSON field mapping", "All"],
      ["Production & Testing environments, Test Webhook Studio", "All"],
      [
        "Bounded credit buffering (up to 24h) & protection of funded delivery",
        "All",
      ],
      [
        "Google sign-in, MFA, login sessions, standard reliability & support",
        "All",
      ],
      ["Hookstride-branded portal & scoped polling streams", "All"],
      ["CLI, API v2 & language SDKs (after release verification)", "All"],
    ],
  },
  {
    title: "Flex & above",
    rows: [
      ["Inbound & outbound mTLS", "Flex+"],
      [
        "White-label customer portal (custom name, logo & accent color)",
        "Flex+",
      ],
      ["Custom portal domain add-on ($5/year) & notification credit packs", "Flex+"],
      ["Workspace team invitations & roles", "Flex+"],
      ["Advanced conditional routing & payload transformation previews", "Flex+"],
      ["Bulk replay & Auto-Replay on recovery (up to 3 / event)", "Flex+"],
      ["Slack, Discord & Microsoft Teams alerts", "Flex+"],
    ],
  },
  {
    title: "Team & above",
    rows: [
      ["One custom portal domain included", "Team+"],
      ["SAML SSO with verified organization-domain discovery", "Team+"],
      ["Advanced delivery analytics & recovery", "Team+"],
      ["Scheduled & recovery Auto-Replay (up to 10 / event)", "Team+"],
      ["Custom signed webhook & PagerDuty alerts", "Team+"],
      ["Optional renewal on eligible payment methods", "Team+"],
    ],
  },
  {
    title: "Custom",
    rows: [
      ["Priority support", "Custom"],
      ["Configurable shared delivery capacity, up to 200/s", "Custom"],
      [
        "Configurable credits, projects (up to 50), retention (up to 360d) & limits",
        "Custom",
      ],
    ],
  },
] as const;

const RESOURCE_LIMITS = [
  ["Projects", "1", "3", "10", "10–50 (Contract)"],
  ["API keys", "3", "10", "25", "Contract-defined"],
  ["Destinations", "3", "10", "25", "Contract-defined"],
  ["Inbound sources", "2", "5", "15", "Contract-defined"],
  ["Routes", "5", "25", "100", "Contract-defined"],
  ["Reference bindings", "100", "1,000", "10,000", "Contract-defined"],
  ["Registration keys", "1", "3", "10", "Contract-defined"],
  ["Polling groups / dest", "1", "3", "10", "Contract-defined"],
] as const;

function money(value: number) {
  return `$${value.toFixed(2)}`;
}

export function PricingWorkbench() {
  const [teamCredits, setTeamCredits] = useState(1_000_000);
  const [customCredits, setCustomCredits] = useState(3_000_000);
  const [customProjects, setCustomProjects] = useState(15);
  const [customRetention, setCustomRetention] = useState(120);
  const [customRate, setCustomRate] = useState(100);

  const teamQuote = useMemo(
    () => estimateTeamMonthlyUsd(teamCredits),
    [teamCredits],
  );

  const customQuote = useMemo(
    () =>
      estimateCustomMonthlyUsd({
        monthlyCredits: customCredits,
        projects: customProjects,
        retentionDays: customRetention,
        deliveriesPerSec: customRate,
      }),
    [customCredits, customProjects, customRetention, customRate],
  );

  return (
    <div className="space-y-16">
      {CAPABILITY_FLAGS.checkoutUsesAuthorizedCatalogOnly && (
        <div className="rounded-xl border border-orange-500/30 bg-orange-500/10 px-4 py-3 text-xs text-orange-200">
          Previewing{" "}
          <code className="font-mono">{CAPABILITY_FLAGS.catalogVersion}</code>{" "}
          pricing (advisory estimates). Live checkout remains on the currently
          authorized catalog until the new billing backend is commissioned.
        </div>
      )}

      {/* 4 Plan Cards */}
      <section className="grid grid-cols-1 gap-4 md:grid-cols-2 lg:grid-cols-4">
        {PLANS.map((plan) => (
          <article
            key={plan.id}
            className={`flex flex-col justify-between rounded-2xl border p-6 ${
              plan.featured
                ? "border-orange-500/60 bg-[#111114]"
                : "border-zinc-800 bg-[#111114]"
            }`}
          >
            <div>
              <div className="flex items-center justify-between gap-2">
                <h2 className="text-lg font-semibold text-zinc-50">
                  {plan.name}
                </h2>
                {plan.featured && (
                  <span className="rounded-full bg-orange-500/15 px-2 py-0.5 font-mono text-[10px] uppercase text-orange-300">
                    Popular
                  </span>
                )}
              </div>
              <div className="mt-4 flex items-baseline gap-1">
                <span className="text-3xl font-bold tracking-tight text-zinc-50">
                  {plan.price}
                </span>
                <span className="text-xs text-zinc-400">{plan.cadence}</span>
              </div>
              <p className="mt-3 text-xs leading-relaxed text-zinc-400">
                {plan.tagline}
              </p>
              <div className="mt-4 rounded-xl border border-zinc-800 bg-[#09090b] p-3">
                <div className="font-mono text-xs font-semibold text-orange-300">
                  {plan.allowance}
                </div>
                <div className="mt-1 text-[11px] text-zinc-400">{plan.meta}</div>
              </div>
            </div>
            <Link
              href={plan.href}
              className={`mt-5 inline-flex w-full items-center justify-center rounded-lg px-4 py-2.5 text-sm font-semibold transition-colors ${
                plan.featured
                  ? "bg-orange-500 text-zinc-950 hover:bg-orange-400"
                  : "border border-zinc-700 bg-[#09090b] text-zinc-100 hover:border-orange-500/50"
              }`}
            >
              {plan.cta}
            </Link>
          </article>
        ))}
      </section>

      {/* Flex Packs + Credit Metering */}
      <section id="flex-packs" className="grid grid-cols-1 gap-6 lg:grid-cols-2">
        <div className="rounded-2xl border border-zinc-800 bg-[#111114] p-6">
          <div className="font-mono text-[10px] uppercase tracking-wider text-orange-400">
            Flex prepaid packages
          </div>
          <h2 className="mt-1 text-xl font-semibold text-zinc-50">
            Unused active credits carry forward
          </h2>
          <p className="mt-1 text-xs text-zinc-400">
            No compulsory monthly subscription. Free resets monthly; Team is a
            30-day paid period.
          </p>
          <div className="mt-4 overflow-x-auto rounded-xl border border-zinc-800">
            <table className="w-full text-left text-xs sm:text-sm">
              <thead className="border-b border-zinc-800 bg-[#09090b] font-mono text-[11px] uppercase text-zinc-400">
                <tr>
                  <th className="px-4 py-2.5">Credits</th>
                  <th className="px-4 py-2.5">Price</th>
                  <th className="px-4 py-2.5">Per 100k</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-zinc-800/70 bg-[#09090b]/50 text-zinc-200">
                {FLEX_PACKS.map((pack) => (
                  <tr key={pack.credits}>
                    <td className="px-4 py-2.5 font-mono">
                      {pack.credits.toLocaleString()}
                    </td>
                    <td className="px-4 py-2.5 font-mono text-orange-300">
                      {money(pack.priceUsd)}
                    </td>
                    <td className="px-4 py-2.5 font-mono text-zinc-400">
                      {money((pack.priceUsd / pack.credits) * 100_000)}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>

        <div className="rounded-2xl border border-zinc-800 bg-[#111114] p-6">
          <div className="font-mono text-[10px] uppercase tracking-wider text-orange-400">
            Credit metering
          </div>
          <h2 className="mt-1 text-xl font-semibold text-zinc-50">
            Sized by uncompressed payload (max 256 KiB)
          </h2>
          <p className="mt-1 text-xs text-zinc-400">
            Lossless compression lowers storage usage, but billing uses
            uncompressed payload size. Automatic retries, automatic recovery
            replays, and idempotent duplicates do not consume extra credits.
          </p>
          <div className="mt-4 overflow-x-auto rounded-xl border border-zinc-800">
            <table className="w-full text-left text-xs sm:text-sm">
              <thead className="border-b border-zinc-800 bg-[#09090b] font-mono text-[11px] uppercase text-zinc-400">
                <tr>
                  <th className="px-4 py-2.5">Uncompressed payload</th>
                  <th className="px-4 py-2.5">Credits</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-zinc-800/70 bg-[#09090b]/50 text-zinc-200">
                {PAYLOAD_CREDIT_BANDS.map((band) => (
                  <tr key={band.range}>
                    <td className="px-4 py-2.5 font-mono">{band.range}</td>
                    <td className="px-4 py-2.5 font-mono text-orange-300">
                      {band.credits}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      </section>

      {/* Team Graduated Calculator */}
      <section
        id="team-calculator"
        className="rounded-2xl border border-zinc-800 bg-[#111114] p-6"
      >
        <div className="flex flex-wrap items-start justify-between gap-4">
          <div>
            <div className="font-mono text-[10px] uppercase tracking-wider text-orange-400">
              Team graduated capacity
            </div>
            <h2 className="mt-1 text-xl font-semibold text-zinc-50">
              Marginal bands — never retroactive
            </h2>
            <p className="mt-1 text-xs text-zinc-400">
              250k included in $35 · up to 5M: $3/100k · 5M–10M: $2/100k · above
              10M: contact sales.
            </p>
          </div>
          <div className="rounded-xl border border-orange-500/40 bg-orange-500/10 px-4 py-3 text-right">
            <div className="font-mono text-[10px] uppercase text-orange-300">
              Advisory estimate
            </div>
            <div className="text-2xl font-bold text-zinc-50">
              {teamQuote.requiresSales
                ? "Contact sales"
                : `${money(teamQuote.totalUsd)}/mo`}
            </div>
          </div>
        </div>

        <div className="mt-5 space-y-2">
          <div className="flex justify-between font-mono text-xs text-zinc-300">
            <span>Monthly credits</span>
            <span className="text-orange-300">
              {teamCredits.toLocaleString()}
            </span>
          </div>
          <input
            type="range"
            min={250_000}
            max={10_000_000}
            step={250_000}
            value={teamCredits}
            onChange={(e) => setTeamCredits(Number(e.target.value))}
            className="w-full accent-orange-500"
          />
        </div>
      </section>

      {/* Custom Configurator */}
      <section
        id="custom-configurator"
        className="rounded-2xl border border-zinc-800 bg-[#111114] p-6"
      >
        <div className="font-mono text-[10px] uppercase tracking-wider text-orange-400">
          Custom configurator
        </div>
        <h2 className="mt-1 text-xl font-semibold text-zinc-50">
          Itemized monthly estimate
        </h2>
        <p className="mt-1 text-xs text-zinc-400">
          From $100/mo. Customized billing and resource limits. 90-day
          retention default (7–60 days does not lower the $100 base); shared
          delivery capacity configurable up to 200/s.
        </p>

        <div className="mt-6 grid grid-cols-1 gap-6 lg:grid-cols-12">
          <div className="space-y-5 lg:col-span-7">
            <label className="block space-y-2">
              <div className="flex justify-between font-mono text-xs text-zinc-300">
                <span>Monthly credits</span>
                <span className="text-orange-300">
                  {customCredits.toLocaleString()}
                </span>
              </div>
              <input
                type="range"
                min={1_000_000}
                max={10_000_000}
                step={500_000}
                value={customCredits}
                onChange={(e) => setCustomCredits(Number(e.target.value))}
                className="w-full accent-orange-500"
              />
            </label>

            <label className="block space-y-2">
              <div className="flex justify-between font-mono text-xs text-zinc-300">
                <span>Projects (10 included, $2/mo each extra)</span>
                <span className="text-orange-300">{customProjects}</span>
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

            <label className="block space-y-2">
              <div className="flex justify-between font-mono text-xs text-zinc-300">
                <span>Retention (days)</span>
                <span className="text-orange-300">{customRetention} days</span>
              </div>
              <input
                type="range"
                min={90}
                max={360}
                step={30}
                value={customRetention}
                onChange={(e) => setCustomRetention(Number(e.target.value))}
                className="w-full accent-orange-500"
              />
            </label>

            <label className="block space-y-2">
              <div className="flex justify-between font-mono text-xs text-zinc-300">
                <span>
                  Shared delivery capacity (50/s included, +$20 per 25/s)
                </span>
                <span className="text-orange-300">{customRate}/s</span>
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

          <div className="flex flex-col justify-between rounded-xl border border-zinc-800 bg-[#09090b] p-5 lg:col-span-5">
            <div className="space-y-2.5 font-mono text-xs">
              <div className="flex justify-between text-zinc-300">
                <span>Base (1M credits, 10 projects, 90d, 50/s)</span>
                <span>{money(customQuote.baseUsd)}</span>
              </div>
              <div className="flex justify-between text-zinc-400">
                <span>Additional credits</span>
                <span>{money(customQuote.creditsUsd)}</span>
              </div>
              <div className="flex justify-between text-zinc-400">
                <span>Extra projects</span>
                <span>{money(customQuote.projectsUsd)}</span>
              </div>
              <div className="flex justify-between text-zinc-400">
                <span>Extended retention</span>
                <span>{money(customQuote.retentionUsd)}</span>
              </div>
              <div className="flex justify-between text-zinc-400">
                <span>Extra delivery capacity</span>
                <span>{money(customQuote.throughputUsd)}</span>
              </div>
              <div className="flex justify-between border-t border-zinc-800 pt-3 text-base font-semibold text-zinc-50">
                <span>Estimated total</span>
                <span className="text-orange-400">
                  {customQuote.requiresSales
                    ? "Contact sales"
                    : `${money(customQuote.totalUsd)}/mo`}
                </span>
              </div>
            </div>

            <Link
              href="/support?topic=billing#send-message"
              className="mt-5 inline-flex w-full items-center justify-center rounded-lg bg-orange-500 px-4 py-2.5 text-sm font-semibold text-zinc-950 hover:bg-orange-400"
            >
              Request Custom quote →
            </Link>
          </div>
        </div>
      </section>

      {/* Feature Matrix */}
      <section className="space-y-4">
        <div className="font-mono text-[10px] uppercase tracking-wider text-orange-400">
          Cumulative feature matrix
        </div>
        <h2 className="text-2xl font-semibold text-zinc-50">
          Release-target capabilities by tier
        </h2>
        <div className="overflow-x-auto rounded-2xl border border-zinc-800">
          <table className="w-full text-left text-xs sm:text-sm">
            <thead className="border-b border-zinc-800 bg-[#111114] font-mono text-[11px] uppercase text-zinc-400">
              <tr>
                <th className="px-4 py-3">Capability</th>
                <th className="px-4 py-3 text-right">Tier</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-zinc-800/70 bg-[#09090b] text-zinc-300">
              {MATRIX_GROUPS.flatMap((group) => [
                <tr key={group.title} className="bg-[#111114]/70">
                  <td
                    colSpan={2}
                    className="px-4 py-2 font-mono text-[10px] uppercase tracking-wider text-orange-300"
                  >
                    {group.title}
                  </td>
                </tr>,
                ...group.rows.map(([label, tier]) => (
                  <tr key={label}>
                    <td className="px-4 py-2.5">{label}</td>
                    <td className="px-4 py-2.5 text-right font-mono text-xs text-zinc-200">
                      {tier}
                    </td>
                  </tr>
                )),
              ])}
            </tbody>
          </table>
        </div>
      </section>

      {/* Resource Limits */}
      <section className="space-y-4">
        <div className="font-mono text-[10px] uppercase tracking-wider text-orange-400">
          Standard resource limits
        </div>
        <div className="overflow-x-auto rounded-2xl border border-zinc-800">
          <table className="w-full text-left text-xs sm:text-sm">
            <thead className="border-b border-zinc-800 bg-[#111114] font-mono text-[11px] uppercase text-zinc-400">
              <tr>
                <th className="px-4 py-3">Resource</th>
                <th className="px-4 py-3">Free</th>
                <th className="px-4 py-3">Flex</th>
                <th className="px-4 py-3">Team</th>
                <th className="px-4 py-3">Custom</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-zinc-800/70 bg-[#09090b] font-mono text-xs text-zinc-300">
              {RESOURCE_LIMITS.map(([resource, free, flex, team, custom]) => (
                <tr key={resource}>
                  <td className="px-4 py-2.5 font-sans text-sm text-zinc-200">
                    {resource}
                  </td>
                  <td className="px-4 py-2.5">{free}</td>
                  <td className="px-4 py-2.5">{flex}</td>
                  <td className="px-4 py-2.5">{team}</td>
                  <td className="px-4 py-2.5 text-orange-300">{custom}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>
    </div>
  );
}