"use client";

import { useState } from "react";
import Link from "next/link";
import { Calculator, Check, HelpCircle } from "lucide-react";
import { PublicShell } from "@/components/public-shell";
import {
  candidatePricingCatalog as catalog, estimateCandidate, type CandidatePlan, type CandidateInput,
} from "@/lib/continuity-pricing-proposal";

const int = new Intl.NumberFormat("en-US");
const usd = new Intl.NumberFormat("en-US", { style: "currency", currency: "USD" });
const money = (cents: number) => usd.format(cents / 100);
const planNames: Record<CandidatePlan, string> = { free: "Free", flex: "Flex", team: "Team", custom: "Custom" };

const commonFeatures = [
  "Signed delivery, idempotent intake and safe retries",
  "Failure history, dead-letter queue and manual replay",
  "Reliable isolation and baseline protection for every plan",
];

export default function ContinuityPricingProposal() {
  const [plan, setPlan] = useState<CandidatePlan>("custom");
  const [outbound, setOutbound] = useState("3000000");
  const [incoming, setIncoming] = useState("0");
  const [destinations, setDestinations] = useState("1");
  const [outboundBytes, setOutboundBytes] = useState("65536");
  const [inboundBytes, setInboundBytes] = useState("65536");
  const [flexQuantity, setFlexQuantity] = useState("25000");
  const [projects, setProjects] = useState("15");
  const [retention, setRetention] = useState(String(catalog.plans.custom.retentionDays));
  const [throughput, setThroughput] = useState("100");

  const numericValue = (value: string) => /^\d+$/.test(value) ? Number(value) : NaN;
  const input: CandidateInput = {
    plan,
    outboundEvents: numericValue(outbound),
    inboundNotifications: numericValue(incoming),
    fanoutDestinations: numericValue(destinations),
    outboundPayloadBytes: numericValue(outboundBytes),
    inboundPayloadBytes: numericValue(inboundBytes),
    flexQuantity: numericValue(flexQuantity),
    projects: plan === "custom" ? numericValue(projects) : catalog.plans[plan].projects,
    retentionDays: plan === "custom" ? numericValue(retention) : catalog.plans[plan].retentionDays,
    throughputPerSecond: plan === "custom" ? numericValue(throughput) : null,
  };
  const estimate = estimateCandidate(input);

  const numberField = (id: string, label: string, value: string, change: (next: string) => void, min: number, max: number, step: number) => (
    <label htmlFor={id} className="block min-w-0 space-y-2 text-sm">
      <span className="block text-zinc-300">{label}</span>
      <input id={id} type="number" inputMode="numeric" min={min} max={max} step={step} value={value}
        onChange={e => change(e.target.value)}
        className="w-full rounded-lg border border-zinc-700 bg-[#09090b] px-3 py-2 font-mono text-sm text-zinc-100 focus-visible:outline focus-visible:outline-2 focus-visible:outline-orange-400" />
    </label>
  );

  return (
    <PublicShell>
      <main id="main" className="mx-auto max-w-6xl space-y-12 px-4 py-10 sm:px-6">
        <section className="space-y-3">
          <span className="inline-block rounded-full border border-orange-500/40 bg-orange-500/10 px-3 py-1 font-mono text-xs text-orange-300">Proposal · review only</span>
          <h1 className="text-3xl font-bold tracking-tight text-zinc-50 sm:text-4xl">Predictable pricing for reliable webhook delivery.</h1>
          <p className="max-w-3xl text-sm leading-relaxed text-zinc-400">Explore proposed Free, prepaid Flex, Team and Custom options. Prices and capacity are illustrative only; this draft cannot create a purchase, subscription, renewal, quote or payment.</p>
          <div className="rounded-xl border border-orange-500/40 bg-orange-500/10 p-4 text-sm text-zinc-100" role="note">
            <strong>Not currently available for purchase.</strong> The catalog is being reviewed for cost and capacity, payment authorization, settlement, tax and legal terms. Existing purchases retain the terms already agreed. See the <Link className="font-semibold text-orange-300 underline" href="/pricing">current pricing page</Link> for the active offer.
          </div>
          <p className="text-xs text-zinc-400">Catalog: {catalog.catalogVersion} · USD illustrations before applicable tax or currency conversion; no postpaid overages or surprise charges proposed.</p>
        </section>

        <section aria-label="Proposed plan comparison" className="grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-4">
          {(Object.keys(planNames) as CandidatePlan[]).map(key => {
            const offer = catalog.plans[key];
            return (
              <article key={key} className="flex flex-col gap-4 rounded-2xl border border-zinc-800 bg-[#111113] p-5">
                <div>
                  <h2 className="text-xl font-semibold text-zinc-100">{planNames[key]}</h2>
                  <p className="mt-2 font-mono text-3xl font-bold text-zinc-50">{key === "flex" ? "From " : ""}{money(offer.baseCents)}</p>
                  <p className="text-xs text-zinc-400">{key === "flex" ? "Prepaid credits" : "Per monthly period"}</p>
                </div>
                <ul className="space-y-2 border-t border-zinc-800 pt-4 text-sm text-zinc-300">
                  <li>{int.format(offer.includedEvents)} {key === "flex" ? "credits in starting package" : "included credit units"}</li>
                  <li>{key === "custom" ? `${catalog.options.minimumRetentionDays}–${offer.retentionDays} days included retention` : `${offer.retentionDays}-day retention`}</li>
                  <li>{offer.projects} {offer.projects === 1 ? "project" : "projects"}</li>
                  {offer.whiteLabel && <li>White-label portal (proposed)</li>}
                  {offer.autoReplay && <li>Automatic replay (proposed)</li>}
                  {key === "team" && <li>Graduated prepaid usage up to {int.format(catalog.teamBands.at(-1)?.upper ?? 0)} credit units</li>}
                  {key === "custom" && <li>Conditional extra projects, retention and throughput</li>}
                  {offer.enterpriseSecurity && <li>Enterprise SAML SSO and mTLS (proposed)</li>}
                </ul>
                <button type="button" aria-pressed={plan === key} onClick={() => setPlan(key)}
                  className={"mt-auto rounded-lg border px-3 py-2 text-sm font-semibold " + (plan === key ? "border-orange-500 bg-orange-500 text-white" : "border-zinc-700 bg-zinc-900 text-zinc-100")}>
                  Estimate {planNames[key]}
                </button>
              </article>
            );
          })}
        </section>

        <section aria-label="Proposed usage and add-on rates" className="grid gap-4 lg:grid-cols-3">
          <article className="rounded-xl border border-zinc-800 bg-[#111113] p-5">
            <h2 className="text-lg font-semibold text-zinc-100">Flex packages</h2>
            <dl className="mt-3 space-y-2 text-sm text-zinc-300">
              {catalog.flexPackages.map(pkg => <div className="flex justify-between gap-2" key={pkg.units}><dt>{int.format(pkg.units)} credits</dt><dd className="font-mono text-zinc-100">{money(pkg.cents)}</dd></div>)}
            </dl>
          </article>
          {(["team", "custom"] as const).map(key => (
            <article className="rounded-xl border border-zinc-800 bg-[#111113] p-5" key={key}>
              <h2 className="text-lg font-semibold text-zinc-100">{planNames[key]} marginal usage</h2>
              <p className="mt-2 text-xs text-zinc-400">Above the included allowance, apply each rate only to the credits in that band.</p>
              <dl className="mt-3 space-y-2 text-sm text-zinc-300">
                {(key === "team" ? catalog.teamBands : catalog.customBands).map((band, index, bands) => (
                  <div className="flex flex-wrap justify-between gap-2" key={band.upper}>
                    <dt>{int.format(index === 0 ? catalog.plans[key].includedEvents + 1 : bands[index - 1].upper + 1)}–{int.format(band.upper)} credits</dt>
                    <dd className="font-mono text-zinc-100">{money(band.rateCents)} / {int.format(catalog.rateUnit)}</dd>
                  </div>
                ))}
              </dl>
              {key === "custom" && <p className="mt-3 text-xs text-zinc-400">Proposed add-ons: {money(catalog.options.projectAddOnCents)} per extra project per monthly period; {money(catalog.options.retentionAddOnCents)} per {int.format(catalog.rateUnit)} credits per additional {catalog.options.retentionStepDays} days; {money(catalog.options.throughputAddOnCents)} per additional {catalog.options.throughputStep} events/s above {catalog.plans.custom.baselineThroughput}/s. Conditional on cost and capacity validation.</p>}
            </article>
          ))}
        </section>

        <section aria-labelledby="calculator-heading" className="rounded-2xl border border-zinc-800 bg-[#111113] p-5 sm:p-6">
          <div className="flex items-center gap-3">
            <Calculator className="h-5 w-5 shrink-0 text-orange-400" aria-hidden="true" />
            <div>
              <h2 id="calculator-heading" className="text-xl font-semibold text-zinc-100">Proposed monthly usage estimator</h2>
              <p className="text-xs text-zinc-400">For the proposed meter, each started 64 KiB of uncompressed payload counts as one credit (1–4 credits per event). Outbound fan-out counts per destination; incoming notifications count once regardless of routes. Automatic retries and duplicate idempotent submissions add no credits. Include manual replays in outbound events.</p>
            </div>
          </div>
          <div className="mt-6 grid gap-6 lg:grid-cols-2">
            <div className="space-y-5">
              <fieldset className="grid grid-cols-2 gap-2">
                <legend className="mb-2 text-sm text-zinc-300">Proposed plan</legend>
                {(Object.keys(planNames) as CandidatePlan[]).map(key =>
                  <label key={key} className="flex items-center gap-2 rounded-lg border border-zinc-700 p-2.5 text-sm text-zinc-100">
                    <input type="radio" name="proposal-plan" value={key} checked={plan === key} onChange={() => setPlan(key)} />{planNames[key]}
                  </label>)}
              </fieldset>
              {numberField("outbound-events", "Outbound events per period (including manual replays)", outbound, setOutbound, 0, catalog.maximumUnits, 1)}
              {numberField("incoming-notifications", "Accepted inbound notifications per period", incoming, setIncoming, 0, catalog.maximumUnits, 1)}
              {numberField("fanout", "Destinations per outbound event", destinations, setDestinations, 1, catalog.maximumUnits, 1)}
              {numberField("outbound-payload-bytes", "Uncompressed bytes per outbound event", outboundBytes, setOutboundBytes, 0, catalog.creditPolicy.max_payload_bytes, 1)}
              {numberField("inbound-payload-bytes", "Uncompressed bytes per inbound notification", inboundBytes, setInboundBytes, 0, catalog.creditPolicy.max_payload_bytes, 1)}
              <p className="text-xs text-zinc-400">Use representative payload sizes, not compressed storage sizes. Payloads above 256 KiB are outside the proposed policy. A 50,000-credit allowance equals 50,000 events of up to 64 KiB, or fewer larger events. Lossless at-rest compression does not reduce counted credits.</p>
              {plan === "flex" && (
                <label htmlFor="flex-package" className="block space-y-2 text-sm text-zinc-300">
                  <span>Prepaid Flex package</span>
                  <select id="flex-package" value={flexQuantity} onChange={e => setFlexQuantity(e.target.value)}
                    className="w-full rounded-lg border border-zinc-700 bg-[#09090b] p-3 text-zinc-100">
                    {catalog.flexPackages.map(pkg => <option key={pkg.units} value={pkg.units}>{int.format(pkg.units)} credits · {money(pkg.cents)}</option>)}
                  </select>
                  <span className="block text-xs text-zinc-400">Only listed candidate packages are estimated; no automatic replenishment or charge.</span>
                </label>
              )}
              {plan === "custom" && (
                <fieldset className="space-y-4 rounded-xl border border-zinc-700 p-4">
                  <legend className="px-2 text-sm text-zinc-300">Proposed Custom capacity</legend>
                  {numberField("projects", "Projects", projects, setProjects, catalog.plans.custom.projects, catalog.options.maximumProjects, 1)}
                  {numberField("retention-days", "Retention days", retention, setRetention, catalog.options.minimumRetentionDays, catalog.options.maximumRetentionDays, 1)}
                  <p className="text-xs text-zinc-400">Choose any whole day from {catalog.options.minimumRetentionDays} to {catalog.plans.custom.retentionDays} at the included price. Above {catalog.plans.custom.retentionDays}, use {catalog.options.retentionStepDays}-day increments up to {catalog.options.maximumRetentionDays}.</p>
                  {numberField("throughput", "Shared throughput target (events/second)", throughput, setThroughput, catalog.plans.custom.baselineThroughput, catalog.options.maximumThroughputPerSecond, catalog.options.throughputStep)}
                  <p className="text-xs text-zinc-400">Capacity estimates are not reserved throughput guarantees. Add-ons depend on measured operational cost, tested capacity and separate approval.</p>
                </fieldset>
              )}
            </div>
            <div className="rounded-xl border border-zinc-700 bg-[#09090b] p-5 text-sm" aria-live="polite" aria-atomic="true">
              <h3 className="text-base font-semibold text-zinc-100">Illustrative cost breakdown</h3>
              <p className="mt-2 text-xs text-zinc-400">This is not a payable checkout quote.</p>
              {estimate.ok ? (
                <>
                  <p className="my-5 font-mono text-4xl font-bold text-zinc-50" data-testid="proposal-total">{money(estimate.totalCents)}</p>
                  <dl className="space-y-3 text-zinc-300">
                    <div className="flex justify-between gap-3"><dt>Estimated credit units</dt><dd className="font-mono text-zinc-100">{int.format(estimate.units)}</dd></div>
                    {estimate.lines.map(line => <div className="flex justify-between gap-3" key={line.label}><dt>{line.label}</dt><dd className="whitespace-nowrap font-mono text-zinc-100">{money(line.cents)}</dd></div>)}
                  </dl>
                </>
              ) : <p role="alert" className="mt-5 text-sm font-medium text-orange-300">{estimate.reason}</p>}
              <p className="mt-5 border-t border-zinc-800 pt-4 text-xs text-zinc-400">No purchase button. No payment intent. No provider request. The billing service must publish and validate an approved catalog before checkout can use it.</p>
            </div>
          </div>
        </section>

        <section aria-label="Proposed billing safeguards" className="grid gap-4 md:grid-cols-2">
          <article className="rounded-xl border border-zinc-800 bg-[#111113] p-5">
            <h2 className="text-lg font-semibold text-zinc-100">Reliability at every plan</h2>
            <ul className="mt-3 space-y-3 text-sm text-zinc-300">
              {commonFeatures.map(feature => <li key={feature} className="flex items-start gap-2"><Check size={16} className="mt-1 shrink-0 text-orange-400" aria-hidden="true" />{feature}</li>)}
            </ul>
            <p className="mt-4 text-xs text-zinc-400">Feature availability depends on the reviewed implementation and entitled plan; these descriptions are not claims that upgrades are live.</p>
          </article>
          <article className="rounded-xl border border-zinc-800 bg-[#111113] p-5">
            <h2 className="flex items-center gap-2 text-lg font-semibold text-zinc-100"><HelpCircle size={18} aria-hidden="true" />Billing continuity</h2>
            <p className="mt-3 text-sm leading-relaxed text-zinc-300">The proposed credit buffer limits interruptions during temporary credit exhaustion, but it is capped and subject to a bounded recovery period and storage safeguards. It is not unlimited free delivery or automatic overage billing. Replenishment, expiry, recovery and notification limits require the approved service policy.</p>
            <p className="mt-3 text-xs text-zinc-400">Existing prepaid terms remain valid. Usage beyond an approved allowance or spending cap requires explicit consent or new prepaid credits. Existing purchases preserve their original metering policy; this proposed payload-credit model applies only to newly approved commercial terms.</p>
          </article>
        </section>
      </main>
    </PublicShell>
  );
}
