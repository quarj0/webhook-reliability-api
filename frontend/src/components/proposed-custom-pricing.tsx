"use client";

import { useId, useState } from "react";
import { ArrowRight, Calculator, Check } from "lucide-react";
import {
  candidatePricingCatalog as catalog, estimateCandidate,
  type CandidatePlan, type CandidateInput,
} from "@/lib/continuity-pricing-proposal";

type Surface = "public" | "dashboard";
const count = (value: number) => value.toLocaleString("en-US");
const money = (cents: number) => new Intl.NumberFormat("en-US", { style: "currency", currency: "USD" }).format(cents / 100);
const names: Record<CandidatePlan, string> = { free: "Free", flex: "Flex", team: "Team", custom: "Custom" };
const offer = catalog.plans.custom;
const integer = (value: string) => /^\d+$/.test(value) ? Number(value) : NaN;
const badge = (surface: Surface) => surface === "dashboard"
  ? "border-zinc-700 bg-indigo-500/10 text-indigo-300"
  : "border-zinc-700 bg-orange-500/10 text-orange-300";
const accent = (surface: Surface) => surface === "dashboard" ? "text-indigo-400" : "text-orange-400";
const field = "w-full min-w-0 rounded-lg border border-zinc-700 bg-[#09090b] px-3 py-2 font-mono text-xs text-zinc-100 focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-indigo-400";

/**
 * Candidate display only. This card intentionally is not a persisted plan,
 * billing response or checkout selection, and must not grant entitlements.
 */
export function CustomPlanCard({ surface, compact = false, href = "#custom-planning" }: {
  surface: Surface; compact?: boolean; href?: string;
}) {
  const Heading = compact ? "h3" : "h2";
  const layout = compact ? "rounded-xl p-5" : surface === "dashboard" ? "rounded-xl p-5" : "rounded-2xl p-6";
  return (
    <article aria-label="Custom plan proposal" data-testid="custom-plan-proposal"
      className={"min-w-0 flex flex-col justify-between gap-4 border border-zinc-800/90 bg-[#111113] " + layout}>
      <div className={compact ? "space-y-2" : "space-y-4"}>
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div>
            {!compact && surface === "public" && <span className="font-mono text-[10px] uppercase text-zinc-500">Configurable capacity</span>}
            <Heading className={compact || surface === "dashboard" ? "text-sm font-semibold text-zinc-100" : "text-lg font-semibold text-zinc-100"}>Custom</Heading>
          </div>
          <span className={"rounded border px-2 py-0.5 font-mono text-[10px] " + badge(surface)}>Proposal</span>
        </div>
        <div>
          <div className="flex flex-wrap items-baseline gap-1.5">
            <span className="text-xs text-zinc-400">From</span>
            <span className={"font-mono font-bold text-zinc-50 " + (surface === "public" && !compact ? "text-3xl" : "text-2xl")}>{money(offer.baseCents)}</span>
            <span className="text-xs text-zinc-500">/ month</span>
          </div>
          <p className="mt-1 font-mono text-xs text-emerald-400">{count(offer.includedEvents)} included credits</p>
          <p className="mt-1 text-xs text-zinc-400">{offer.projects} projects · {catalog.options.minimumRetentionDays}–{offer.retentionDays} days included retention</p>
        </div>
        {!compact && <ul className="space-y-1.5 border-t border-zinc-800/80 pt-3 text-xs text-zinc-300">
          {[
            "Graduated usage rates and optional capacity",
            ...(offer.whiteLabel ? ["White-label portal (proposed)"] : []),
            ...(offer.enterpriseSecurity ? ["SAML SSO and mTLS (proposed)"] : []),
          ].map(feature => <li key={feature} className="flex items-start gap-2">
            <Check aria-hidden="true" className={"mt-0.5 h-3.5 w-3.5 shrink-0 " + accent(surface)}/>
            <span>{feature}</span>
          </li>)}
        </ul>}
      </div>
      <div className="space-y-2">
        <p className="text-[11px] text-zinc-400">Not available for purchase.</p>
        <a href={href} className={"inline-flex w-full items-center justify-center gap-1.5 rounded-lg border border-zinc-700 bg-zinc-900 px-3 py-2 text-xs font-medium text-zinc-100 hover:bg-zinc-800 focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 " + (surface === "dashboard" ? "focus-visible:outline-indigo-400" : "focus-visible:outline-orange-400")}>
          Estimate Custom <ArrowRight aria-hidden="true" className="h-3.5 w-3.5 shrink-0"/>
        </a>
      </div>
    </article>
  );
}

export function CandidatePricingExplorer({ surface }: { surface: Surface }) {
  const labelId = useId();
  const [plan, setPlan] = useState<CandidatePlan>("custom");
  const [outbound, setOutbound] = useState(String(offer.includedEvents));
  const [incoming, setIncoming] = useState("0");
  const [destinations, setDestinations] = useState("1");
  const [outboundBytes, setOutboundBytes] = useState(String(catalog.creditPolicy.unit_bytes));
  const [inboundBytes, setInboundBytes] = useState(String(catalog.creditPolicy.unit_bytes));
  const [flexQuantity, setFlexQuantity] = useState(String(catalog.plans.flex.includedEvents));
  const [projects, setProjects] = useState(String(offer.projects));
  const [retention, setRetention] = useState(String(offer.retentionDays));
  const [throughput, setThroughput] = useState(String(offer.baselineThroughput));
  const current = catalog.plans[plan];
  const input: CandidateInput = {
    plan, outboundEvents: integer(outbound), inboundNotifications: integer(incoming),
    fanoutDestinations: integer(destinations),
    outboundPayloadBytes: integer(outboundBytes), inboundPayloadBytes: integer(inboundBytes),
    flexQuantity: integer(flexQuantity),
    projects: plan === "custom" ? integer(projects) : current.projects,
    retentionDays: plan === "custom" ? integer(retention) : current.retentionDays,
    throughputPerSecond: plan === "custom" ? integer(throughput) : null,
  };
  const estimate = estimateCandidate(input);

  const numberField = (label: string, value: string, change: (next: string) => void, min: number, max: number, step = 1) =>
    <label className="block min-w-0 space-y-1.5 text-xs">
      <span className="block text-zinc-300">{label}</span>
      <input type="number" inputMode="numeric" className={field} value={value} min={min} max={max} step={step}
        onChange={e => change(e.target.value)}/>
    </label>;

  const resetExample = () => {
    setPlan("custom"); setOutbound("3000000"); setIncoming("0"); setDestinations("1");
    setOutboundBytes(String(catalog.creditPolicy.unit_bytes)); setInboundBytes(String(catalog.creditPolicy.unit_bytes));
    setProjects("15"); setRetention("120"); setThroughput("100");
  };
  const bands = plan === "team" ? catalog.teamBands : catalog.customBands;
  return (
    <section id="custom-planning" aria-labelledby={labelId} data-testid="candidate-pricing-explorer"
      className="scroll-mt-24 min-w-0 space-y-5 rounded-xl border border-zinc-800/90 bg-[#111113] p-4 sm:p-5">
      <header className="flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0 space-y-1">
          <div className="flex flex-wrap items-center gap-2">
            <Calculator aria-hidden="true" className={"h-4 w-4 shrink-0 " + accent(surface)}/>
            <h2 id={labelId} className="text-sm font-semibold text-zinc-100">Proposed plans &amp; capacity estimator</h2>
            <span className={"rounded border px-2 py-0.5 font-mono text-[10px] " + badge(surface)}>Non-payable proposal</span>
          </div>
          <p className="text-xs leading-relaxed text-zinc-400">Illustrative USD prices before tax or currency conversion. Existing prices, purchases and allowances retain their current terms. These new options require review and capacity validation before release.</p>
        </div>
        <button type="button" onClick={resetExample} className="rounded-md border border-zinc-700 px-3 py-2 text-xs text-zinc-200 hover:bg-zinc-800 focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-indigo-400">Load Custom example</button>
      </header>

      <div role="group" aria-label="Proposed plan" className="grid grid-cols-2 gap-2 xl:grid-cols-4">
        {(Object.keys(names) as CandidatePlan[]).map(key => {
          const candidate = catalog.plans[key];
          return <button key={key} type="button" aria-label={`Estimate ${names[key]}, ${money(candidate.baseCents)}, ${count(candidate.includedEvents)} included credits`} aria-pressed={plan === key}
            onClick={() => setPlan(key)} className={"min-w-0 rounded-lg border p-3 text-left focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-indigo-400 " +
              (plan === key ? (surface === "dashboard" ? "border-indigo-500/60 bg-indigo-500/10" : "border-orange-500/60 bg-orange-500/10") : "border-zinc-800 bg-[#09090b] hover:bg-zinc-900")}>
            <span className="block text-xs font-semibold text-zinc-100">{names[key]}</span>
            <span className="mt-1 block break-words font-mono text-xs text-zinc-100">{key === "flex" || key === "custom" ? "From " : ""}{money(candidate.baseCents)}</span>
            <span className="mt-1 block text-[11px] text-zinc-400">{count(candidate.includedEvents)} credits</span>
            <span className="mt-0.5 block text-[11px] text-zinc-400">{candidate.projects} {candidate.projects === 1 ? "project" : "projects"} · {key === "custom" ? `${catalog.options.minimumRetentionDays}–${candidate.retentionDays}d history` : `${candidate.retentionDays}d history`}</span>
          </button>;
        })}
      </div>

      <div className="grid min-w-0 gap-4 lg:grid-cols-2">
        <div className="min-w-0 space-y-4">
          <div className="grid min-w-0 gap-3 sm:grid-cols-2">
            {numberField("Outbound events per period (including manual replays)", outbound, setOutbound, 0, catalog.maximumUnits)}
            {numberField("Accepted inbound notifications per period", incoming, setIncoming, 0, catalog.maximumUnits)}
            {numberField("Destinations per outbound event", destinations, setDestinations, 1, catalog.maximumUnits)}
            {numberField("Uncompressed bytes per outbound event", outboundBytes, setOutboundBytes, 0, catalog.creditPolicy.max_payload_bytes)}
            {numberField("Uncompressed bytes per inbound notification", inboundBytes, setInboundBytes, 0, catalog.creditPolicy.max_payload_bytes)}
          </div>
          <p className="text-[11px] leading-relaxed text-zinc-400">Proposed meter: each started 64 KiB of uncompressed payload uses one credit, up to 256 KiB (4 credits). Outbound fan-out counts each destination; accepted inbound counts once. Automatic retries and idempotent duplicates add no credits. The current meter and purchased terms stay unchanged.</p>
          {plan === "flex" && (
            <label className="block min-w-0 space-y-1.5 text-xs text-zinc-300">
              <span>Prepaid Flex package</span>
              <select className={field} value={flexQuantity} onChange={e => setFlexQuantity(e.target.value)}>
                {catalog.flexPackages.map(pkg => <option key={pkg.units} value={pkg.units}>{count(pkg.units)} credits · {money(pkg.cents)}</option>)}
              </select>
              <span className="block text-[11px] text-zinc-400">Existing carry-forward terms are unchanged. No automatic purchase or charge.</span>
            </label>
          )}
          {plan === "custom" && (
            <fieldset className="min-w-0 space-y-3 rounded-lg border border-zinc-800 p-3">
              <legend className="px-1 text-xs font-medium text-zinc-300">Custom capacity</legend>
              <div className="grid min-w-0 gap-3 sm:grid-cols-2">
                {numberField("Projects", projects, setProjects, offer.projects, catalog.options.maximumProjects)}
                {numberField("Retention days", retention, setRetention, catalog.options.minimumRetentionDays, catalog.options.maximumRetentionDays)}
                {numberField("Shared throughput target (deliveries/second)", throughput, setThroughput, offer.baselineThroughput, catalog.options.maximumThroughputPerSecond, catalog.options.throughputStep)}
              </div>
              <p className="text-[11px] leading-relaxed text-zinc-400">Choose any whole day from {catalog.options.minimumRetentionDays} to {offer.retentionDays} at the included price. Above {offer.retentionDays}, choose {catalog.options.retentionStepDays}-day increments up to {catalog.options.maximumRetentionDays}.</p>
              <p className="text-[11px] leading-relaxed text-zinc-400">Shared capacity target, not reserved throughput or an SLA. Proposed add-ons: {money(catalog.options.projectAddOnCents)}/extra project; {money(catalog.options.retentionAddOnCents)} per {count(catalog.rateUnit)} credits per extra {catalog.options.retentionStepDays} days; {money(catalog.options.throughputAddOnCents)} per extra {catalog.options.throughputStep} deliveries/s above {offer.baselineThroughput}/s.</p>
            </fieldset>
          )}
        </div>
        <div className="min-w-0 space-y-3">
          <div className="min-w-0 space-y-3 rounded-xl border border-zinc-800 bg-[#09090b] p-4" aria-live="polite" aria-atomic="true">
            <h3 className="text-sm font-semibold text-zinc-100">Illustrative cost breakdown</h3>
            <p className="text-[11px] text-zinc-400">This estimate cannot create a payable quote or modify your plan.</p>
            {estimate.ok ? <>
              <p data-testid="candidate-total" className="break-words font-mono text-2xl font-bold text-zinc-100">{money(estimate.totalCents)}</p>
              <dl className="space-y-2 text-xs text-zinc-300">
                <div className="flex flex-wrap justify-between gap-x-3"><dt>Estimated credit units</dt><dd className="font-mono text-zinc-100">{count(estimate.units)}</dd></div>
                {estimate.lines.map(line => <div key={line.label} className="flex flex-wrap justify-between gap-x-3"><dt>{line.label}</dt><dd className="font-mono text-zinc-100">{money(line.cents)}</dd></div>)}
              </dl>
            </> : <p role="alert" className="text-xs font-medium text-orange-300">{estimate.reason}</p>}
            <p className="border-t border-zinc-800 pt-3 text-[11px] leading-relaxed text-zinc-400">Above {count(catalog.maximumUnits)} projected credits requires manual commercial review. No additional amount is estimated outside approved bounds.</p>
          </div>
          {(plan === "team" || plan === "custom") && <div className="min-w-0 rounded-lg border border-zinc-800 p-3 text-xs text-zinc-300">
            <h3 className="font-medium text-zinc-100">{names[plan]} graduated usage</h3>
            <p className="mt-1 text-[11px] text-zinc-400">Rates apply to additional credits within each band above the included allowance.</p>
            <dl className="mt-2 space-y-1.5">
              {bands.map((band, index) => <div key={band.upper} className="flex flex-wrap justify-between gap-1">
                <dt>{count(index ? bands[index - 1].upper + 1 : current.includedEvents + 1)}–{count(band.upper)}</dt>
                <dd className="font-mono">{money(band.rateCents)} / {count(catalog.rateUnit)}</dd>
              </div>)}
            </dl>
          </div>}
          <p className="text-[11px] leading-relaxed text-zinc-400">
            White-label portal is proposed for all paid plans. Custom includes proposed enterprise SAML SSO and mTLS. The new meter, add-ons and features do not grant entitlement or change existing plan restrictions.
          </p>
        </div>
      </div>
    </section>
  );
}
