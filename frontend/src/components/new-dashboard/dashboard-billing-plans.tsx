"use client";

import { Check, CreditCard } from "lucide-react";
import type { ReactNode } from "react";
import { apiIntakeLabel, intakeScope } from "@/lib/billing-catalog";
import { LIST_ESTIMATE } from "@/lib/public-pricing-estimator";
import { DisplayPrice } from "@/components/display-currency";
import { parseUsdCatalog } from "@/lib/public-billing-catalog";
import { formatMoney } from "@/lib/display-currency";
import type { BillingResponse } from "@/lib/console-entities";
import { allowanceRemaining, flexBalance, validUnits } from "@/lib/dashboard-allowance";
import type { useSandboxCheckout } from "../usd-sandbox-checkout";

const labels = { free: "Free", flex: "Flex", team: "Team" } as const;
const planHighlights = {
  free: ["signed_delivery", "automatic_retries", "manual_replay", "email_alerts", "local_forwarding"],
  flex: ["customer_portal", "automatic_replay", "advanced_routing", "payload_transformations", "bulk_replay", "mtls", "slack_alerts", "portal_domain_addon"],
  team: ["customer_portal", "custom_portal_domain", "custom_webhook_alerts", "advanced_recovery", "advanced_analytics", "scheduled_replay", "audit_export", "saml_sso", "priority_support"],
} as const;
const card = "min-w-0 p-5 rounded-xl bg-[#111113] border flex flex-col justify-between space-y-4";
const button = "w-full py-2 rounded-lg text-xs font-medium bg-indigo-600 hover:bg-indigo-500 text-white cursor-pointer disabled:opacity-50 disabled:cursor-not-allowed";
const inactive = "w-full py-2 rounded-lg text-xs font-medium bg-zinc-900 text-zinc-400 border border-zinc-800 text-center";
const badge = "px-2 py-0.5 rounded bg-indigo-500/15 text-indigo-300 text-[10px] font-mono";
const field = "w-full bg-[#09090b] border border-zinc-800 rounded-lg px-3 py-2 font-mono text-zinc-100 focus:border-indigo-500/60";

type Props = {
  snapshot: BillingResponse;
  allowance?: BillingResponse["workspace_allowance"];
  features: Record<string, string>;
  flexMax: number;
  flexBundles: number;
  onSelectBundles: (bundles: number) => void;
  checkoutMode: "legacy" | "checking" | "sandbox" | "unavailable";
  sandbox?: ReturnType<typeof useSandboxCheckout>;
  checkoutBlocked: boolean;
  activeTeam: boolean;
  busy: boolean;
  needsFlexFirst: boolean;
  teamAction: ReactNode;
  freeAction?: ReactNode;
  onCheckout: (plan: "flex" | "team") => void;
  priceTools: ReactNode;
  providerNotice: ReactNode;
  terms: ReactNode;
};

export function DashboardBillingPlans({
  snapshot, allowance, features, flexMax, flexBundles, onSelectBundles, checkoutMode,
  sandbox, checkoutBlocked, activeTeam, busy, needsFlexFirst, teamAction, freeAction,
  onCheckout, priceTools, providerNotice, terms,
}: Props) {
  const effectivePlan = snapshot.commercial_plan ?? allowance?.effective_plan ?? snapshot.subscription.plan_code;
  const managed = effectivePlan === "custom";
  const catalog = parseUsdCatalog(snapshot.usd_list_catalog);
  const remaining = allowanceRemaining(allowance);
  const freeCount = validUnits(snapshot.free_monthly_event_quota) && snapshot.free_monthly_event_quota > 0
    ? snapshot.free_monthly_event_quota : null;
  const flex = snapshot.plans.flex;
  const team = snapshot.plans.team;
  // A legacy settlement quote must never be converted into a USD purchase.
  // Show public list prices separately from the exact offer the API can sell.
  const compareLegacy = !managed && !catalog && !sandbox && checkoutMode === "legacy" &&
    freeCount === 1000 && flex?.currency === "GHS" && flex.amount_major === 30 &&
    flex.credits_per_purchase === 10000 && team?.currency === "GHS" &&
    team.amount_major === 99 && team.monthly_event_quota === 100000;
  const flexUnit = flex?.credits_per_purchase;
  const flexCount = validUnits(flexUnit) && flexUnit > 0 ? flexUnit * flexBundles : null;
  const quickPacks = [...new Set([1, 2, 4, 10].filter(count => count <= flexMax))];
  const buyFlex = checkoutMode === "legacy" && !activeTeam && flex && validUnits(flexCount);
  const flexAction = !buyFlex || checkoutBlocked || busy;
  const flexBuyLabel = effectivePlan === "flex" ? "Top up Flex credits" : "Buy Flex credits";

  return <>
    {compareLegacy && <p role="status" className="text-xs text-amber-200">
      These are public USD list prices. Your workspace still uses the earlier allowances and GHS checkout terms shown below.
    </p>}
    <section aria-label="Billing plans" className="grid grid-cols-1 md:grid-cols-3 gap-4" data-testid="billing-plan-grid">
      {Object.entries(labels).map(([rawCode, label]) => {
        const code = rawCode as keyof typeof labels;
        const current = effectivePlan === code;
        const isFlex = code === "flex";
        const plan = snapshot.plans[code];
        const listOffer = isFlex ? sandbox?.selected : code === "team" ? sandbox?.team : undefined;
        const amount = isFlex ? flexCount : code === "team" ? plan?.monthly_event_quota : freeCount;
        const featureEntries = planHighlights[code]
          .filter(key => snapshot.plan_feature_catalog?.[code]?.[key] === true && features[key])
          .map(key => features[key]);
        const limits = snapshot.plan_limits?.[code];
        const history = limits?.retention_days ?? {free:7, flex:30, team:90}[code];
        const groups = limits?.polling_groups ?? {free:1, flex:3, team:10}[code];
        if (snapshot.plan_feature_catalog?.[code]?.polling_streams) {
          if (validUnits(groups)) featureEntries.push(groups + " polling consumer group" + (groups === 1 ? "" : "s"));
          if (code !== "team") featureEntries.push(code === "free" ? "Limited AI support" : "Standard AI support");
        }
        if (validUnits(history) && history > 0) featureEntries.push(history + "-day event history");
        featureEntries.push(apiIntakeLabel(code));
        if (code === "free") {
          const limits = (snapshot.resource_limits as Record<string, Record<string, unknown>> | undefined)?.free;
          for (const [key, name] of [["active_projects", "project"], ["active_destinations", "destination"]]) {
            const count = limits?.[key];
            if (validUnits(count)) featureEntries.push(count + " " + name + (count === 1 ? "" : "s"));
          }
          if (!featureEntries.includes(features.manual_replay) && snapshot.plan_feature_catalog?.free?.manual_replay !== false)
            featureEntries.push(features.manual_replay);
        }
        const displayOffer = isFlex ? catalog?.flex_packs[0] : catalog?.team;
        const listCents = code === "free" ? 0 : isFlex ? LIST_ESTIMATE.flexPriceMinor : LIST_ESTIMATE.teamPriceMinor;
        const verifiedAmount = compareLegacy
          ? code === "free" ? LIST_ESTIMATE.freeAllowance : isFlex ? LIST_ESTIMATE.flexCredits : LIST_ESTIMATE.teamAllowance
          : code === "free" ? catalog?.free.monthly_event_quota ?? freeCount
          : sandbox ? isFlex ? listOffer?.credits_per_purchase : listOffer?.monthly_event_quota
          : catalog ? isFlex ? catalog.flex_packs[0].credits_per_purchase : catalog.team.monthly_event_quota
          : checkoutMode === "legacy" ? amount : null;
        return <article className={card + (current ? " border-indigo-500/60" : " border-zinc-800/90")} key={code}>
          <div className="space-y-2">
            <div className="flex items-center justify-between gap-2">
              <h2 className="text-sm font-semibold text-zinc-100">{label}</h2>
              {current && <span className={badge}>Current Plan</span>}
            </div>
            <div className="flex items-baseline flex-wrap gap-1">
              <span className="text-2xl font-bold font-mono text-zinc-100">
                {compareLegacy ? formatMoney("USD", listCents / 100) : code === "free" ? sandbox || catalog ? formatMoney("USD", 0) : <DisplayPrice amount={0} /> : checkoutMode === "sandbox"
                  ? listOffer ? formatMoney("USD", listOffer.list_amount_minor / 100) : "—"
                  : displayOffer ? formatMoney("USD", displayOffer.amount_minor / 100)
                  : checkoutMode === "legacy" && plan ? <DisplayPrice amount={isFlex ? Math.round(plan.amount_major * 100) * flexBundles / 100 : plan.amount_major} settlementCurrency={plan.currency} /> : "—"}
              </span>
              <span className="text-xs text-zinc-400">
                {isFlex ? "prepaid" : code === "free" ? "/ month" : "/ 30 days"}
              </span>
            </div>
            <p className="text-xs font-mono text-emerald-400">
              {validUnits(verifiedAmount)
                ? verifiedAmount.toLocaleString()
                  + (isFlex ? " event credits" : code === "free" ? " events / month" : " events / period")
                : "Allowance not reported"}
            </p>
            {current && allowance?.effective_plan === code && allowance.allowance_type === "monthly" &&
              remaining !== null && <p className="text-xs text-zinc-400">
                <span className="font-mono">{remaining.toLocaleString("en-US")}</span> events remaining
              </p>}
            {compareLegacy && <p className="text-xs text-amber-200">
              {code === "free" ? "Workspace allowance · " + freeCount.toLocaleString() + " events / month"
                : plan && validUnits(amount) && "Checkout · " + formatMoney("GHS", plan.amount_major * (isFlex ? flexBundles : 1)) +
                  " for " + amount.toLocaleString() + (isFlex ? " credits" : " events / 30 days")}
            </p>}
            {!compareLegacy && checkoutMode === "legacy" && !catalog && plan?.description && <p className="text-xs text-zinc-400">{plan.description}</p>}
            {featureEntries.length > 0 && <ul className="space-y-1.5 pt-2 text-xs text-zinc-400" aria-label={label + " plan features"}>
              {featureEntries.map(key => <li key={key} className="flex items-start gap-2">
                <Check className="w-3.5 h-3.5 text-indigo-400 shrink-0 mt-0.5" aria-hidden="true" /><span>{key}</span>
              </li>)}
            </ul>}
            {!managed && code === "team" && checkoutMode === "legacy" && !activeTeam && teamAction}
          </div>
          {code === "free" ? (freeAction ?? <p className={inactive}>{current ? "Active Subscription" : "No payment required"}</p>)
            : managed ? <p className={inactive}>Managed through Custom</p>
            : sandbox ? (activeTeam ? isFlex || snapshot.subscription.plan_code !== "team" : !isFlex && needsFlexFirst) ? <p className={inactive}>
              {current ? "Active Subscription" : activeTeam ? "Not an add-on to Team" : "Use remaining Flex credits first"}
            </p> : <button type="button" className={button} disabled={!listOffer || sandbox.disabled}
              onClick={() => listOffer && sandbox.request(listOffer)}>
              {isFlex ? "Get Flex quote" : current ? "Renew Team" : "Upgrade to Team"}
            </button>
            : !plan || activeTeam || (code === "team" && needsFlexFirst) ? <p className={inactive}>
              {current ? "Active Subscription" : activeTeam ? "Not an add-on to Team" : !plan ? "No verified checkout offer" : "Use remaining Flex credits first"}
            </p> : checkoutMode === "legacy" && <button type="button" className={button}
              disabled={checkoutBlocked || busy || (isFlex && flexAction)} onClick={() => onCheckout(code)}>
              {busy ? "Working…" : isFlex ? flexBuyLabel : current ? "Renew Team" : "Upgrade to Team"}
            </button>}
        </article>;
      })}
      <p className="md:col-span-3 text-xs leading-relaxed text-zinc-400">{intakeScope}</p>
    </section>

    {!managed && <section className="p-5 rounded-xl bg-[#111113] border border-indigo-500/30 space-y-4 text-xs" aria-labelledby="flex-builder-title">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <div className="flex items-center gap-2 flex-wrap">
            <span className={badge + " uppercase"}>Flex Credit Builder</span>
            <h2 id="flex-builder-title" className="text-sm font-semibold text-zinc-100">Purchase Prepaid Credits of Choice</h2>
          </div>
          <p className="text-zinc-400 mt-1">Select a preset pack or enter a supported credit amount. Unused Flex credits carry forward.</p>
        </div>
        {flexBalance(allowance) !== null && <div className="px-3 py-2 rounded-lg bg-[#09090b] border border-zinc-800 text-right">
          <span className="text-[10px] font-mono uppercase text-zinc-400 block">Current Flex Balance</span>
          <span className="font-mono text-sm font-semibold text-emerald-400">{flexBalance(allowance)?.toLocaleString()} credits</span>
        </div>}
      </div>
      {priceTools}
      {providerNotice}
      {sandbox && !activeTeam && <form className="grid grid-cols-1 lg:grid-cols-3 gap-4 items-end"
        onSubmit={event => { event.preventDefault(); if (sandbox.selected) sandbox.request(sandbox.selected); }}>
        <div className="space-y-1.5">
          <span className="text-zinc-400 block">Quick Credit Packs</span>
          <div className="grid grid-cols-2 sm:grid-cols-4 gap-1.5">
            {sandbox.flex.filter(pack => [1, 2, 4, 10, 40].includes(pack.flex_bundles)).map(pack =>
              <button key={pack.flex_bundles} type="button" disabled={sandbox.disabled}
                aria-pressed={sandbox.selected === pack}
                className={"py-2 px-1 rounded-lg font-mono text-[11px] border " + (sandbox.selected === pack
                  ? "bg-indigo-600/20 text-indigo-200 border-indigo-500/50" : "bg-[#09090b] text-zinc-400 border-zinc-800 hover:text-zinc-200")}
                onClick={() => sandbox.select(String(pack.credits_per_purchase))}>
                {pack.credits_per_purchase.toLocaleString()}
              </button>)}
          </div>
        </div>
        <label className="space-y-1.5">
          <span className="block text-zinc-400">Custom Credit Amount (min {sandbox.flex[0].credits_per_purchase.toLocaleString()})</span>
          <input className={field} type="number" aria-label="Custom Credit Amount" required
            min={sandbox.flex[0].credits_per_purchase} max={sandbox.flex.at(-1)?.credits_per_purchase}
            step="any" value={sandbox.credits} disabled={sandbox.disabled} aria-invalid={!sandbox.selected}
            onChange={event => sandbox.select(event.target.value)} />
        </label>
        <button type="submit" className={button + " flex items-center justify-center gap-2 py-2.5 px-4"}
          disabled={!sandbox.selected || sandbox.disabled}>
          <CreditCard className="w-3.5 h-3.5" aria-hidden="true" />
          {sandbox.selected ? "Purchase " + sandbox.selected.credits_per_purchase.toLocaleString() + " Credits • " + sandbox.dollars(sandbox.selected) : "Choose a valid pack"}
        </button>
      </form>}
      {sandbox && !activeTeam && !sandbox.selected && <p role="status" className="text-amber-300">
        Choose a listed pack or enter one of its exact credit amounts.
      </p>}
      {sandbox?.review}
      {buyFlex && <form className="grid grid-cols-1 lg:grid-cols-3 gap-4 items-end" onSubmit={event => {
        event.preventDefault();
        if (!flexAction) onCheckout("flex");
      }}>
        <div className="space-y-1.5">
          <span className="text-zinc-400 block">Quick Credit Packs</span>
          <div className="grid grid-cols-2 sm:grid-cols-4 gap-1.5">
            {quickPacks.map(count => <button key={count} type="button" aria-pressed={count === flexBundles} disabled={busy}
              className={"py-2 px-2 rounded-lg font-mono text-[11px] border " + (count === flexBundles
                ? "bg-indigo-600/20 text-indigo-200 border-indigo-500/50" : "bg-[#09090b] text-zinc-400 border-zinc-800 hover:text-zinc-200")}
              onClick={() => onSelectBundles(count)}>{(count * flex.credits_per_purchase).toLocaleString()}</button>)}
          </div>
        </div>
        <label className="space-y-1.5">
          <span className="text-zinc-400 block">Credits to buy</span>
          <select className={field} value={flexBundles} disabled={busy} onChange={event => onSelectBundles(Number(event.target.value))}>
            {Array.from({ length: flexMax }, (_, index) => index + 1).map(count => (
              <option key={count} value={count}>{(count * flex.credits_per_purchase).toLocaleString()} credits</option>
            ))}
          </select>
        </label>
        <button type="submit" className={button + " min-h-10 px-3 flex flex-wrap items-center justify-center gap-2"} disabled={flexAction}>
          <CreditCard className="w-3.5 h-3.5" aria-hidden="true" />
          Purchase {flexCount?.toLocaleString()} credits · <DisplayPrice amount={Math.round(flex.amount_major * 100) * flexBundles / 100} settlementCurrency={flex.currency} />
        </button>
      </form>}
      {checkoutMode === "legacy" && !buyFlex && <p className="text-zinc-400">
        {activeTeam ? "Flex event credit packs are not available as a Team add-on." : "No verified Flex pack is available for this project."}
      </p>}
      {terms}
    </section>}
  </>;
}
