"use client";

import { Check, CreditCard } from "lucide-react";
import type { ReactNode } from "react";
import { DisplayPrice } from "@/components/display-currency";
import { formatMoney } from "@/lib/display-currency";
import type { BillingResponse } from "@/lib/console-entities";
import { validUnits } from "@/lib/dashboard-allowance";
import type { UsdOffer } from "@/lib/usd-checkout";
import { CustomPlanCard, CandidatePricingExplorer } from "@/components/proposed-custom-pricing";

const labels = { free: "Free", flex: "Flex", team: "Team" } as const;
const planHighlights = {
  free: ["signed_delivery", "automatic_retries", "delivery_logs", "manual_replay"],
  flex: ["automatic_replay", "advanced_routing", "payload_transformations", "bulk_replay"],
  team: ["team_invitations", "automatic_replay", "slack_alerts", "advanced_analytics"],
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
  sandboxOffers?: UsdOffer[];
  sandboxCheckout: ReactNode;
  checkoutBlocked: boolean;
  activeTeam: boolean;
  busy: boolean;
  needsFlexFirst: boolean;
  teamAction: ReactNode;
  onCheckout: (plan: "flex" | "team") => void;
  priceTools: ReactNode;
  providerNotice: ReactNode;
  terms: ReactNode;
};

export function DashboardBillingPlans({
  snapshot, allowance, features, flexMax, flexBundles, onSelectBundles, checkoutMode,
  sandboxOffers, sandboxCheckout, checkoutBlocked, activeTeam, busy, needsFlexFirst, teamAction,
  onCheckout, priceTools, providerNotice, terms,
}: Props) {
  const effectivePlan = allowance?.effective_plan ?? snapshot.subscription.plan_code;
  const freeCount = snapshot.free_monthly_event_quota
    ?? (allowance?.effective_plan === "free" ? allowance.event_quota : null);
  const flex = snapshot.plans.flex;
  const flexUnit = flex?.credits_per_purchase;
  const flexCount = validUnits(flexUnit) && flexUnit > 0 ? flexUnit * flexBundles : null;
  const quickPacks = [...new Set([1, 2, 4, 10].filter(count => count <= flexMax))];
  const buyFlex = checkoutMode === "legacy" && !activeTeam && flex && validUnits(flexCount);
  const flexAction = !buyFlex || checkoutBlocked || busy;
  const flexBuyLabel = effectivePlan === "flex" ? "Top up Flex credits" : "Buy Flex credits";

  return <>
    <section aria-label="Billing plans" className="grid grid-cols-1 sm:grid-cols-2 xl:grid-cols-4 gap-4" data-testid="billing-plan-grid">
      {Object.entries(labels).map(([rawCode, label]) => {
        const code = rawCode as keyof typeof labels;
        const current = effectivePlan === code;
        const isFlex = code === "flex";
        const plan = snapshot.plans[code];
        const listOffer = sandboxOffers?.find(entry => entry.plan_code === code && (!isFlex || entry.flex_bundles === 1));
        const amount = isFlex ? flexCount : code === "team" ? plan?.monthly_event_quota : freeCount;
        const featureEntries = planHighlights[code].filter(key => snapshot.plan_feature_catalog?.[code]?.[key] === true && features[key]);
        const verifiedAmount = isFlex && listOffer ? listOffer.credits_per_purchase : amount;
        return <article className={card + (current ? " border-indigo-500/60" : " border-zinc-800/90")} key={code}>
          <div className="space-y-2">
            <div className="flex items-center justify-between gap-2">
              <h2 className="text-sm font-semibold text-zinc-100">{label}</h2>
              {current && <span className={badge}>Current Plan</span>}
            </div>
            <div className="flex items-baseline flex-wrap gap-1">
              <span className="text-2xl font-bold font-mono text-zinc-100">
                {code === "free" ? <DisplayPrice amount={0} /> : checkoutMode === "sandbox"
                  ? listOffer ? formatMoney("USD", listOffer.list_amount_minor / 100) : "—"
                  : plan ? <DisplayPrice amount={isFlex ? Math.round(plan.amount_major * 100) * flexBundles / 100 : plan.amount_major} settlementCurrency={plan.currency} /> : "—"}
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
            {plan?.description && <p className="text-xs text-zinc-400">{plan.description}</p>}
            {featureEntries.length > 0 && <ul className="space-y-1.5 pt-2 text-xs text-zinc-400" aria-label={label + " plan features"}>
              {featureEntries.map(key => <li key={key} className="flex items-start gap-2">
                <Check className="w-3.5 h-3.5 text-indigo-400 shrink-0 mt-0.5" aria-hidden="true" /><span>{features[key]}</span>
              </li>)}
            </ul>}
            {code === "team" && checkoutMode === "legacy" && !activeTeam && teamAction}
          </div>
          {code === "free" ? <p className={inactive}>{current ? "Active Subscription" : "No payment required"}</p>
            : checkoutMode === "sandbox" ? listOffer && <a className={inactive} href="#dashboard-checkout-quote">Review a checkout quote</a>
            : !plan || activeTeam || (code === "team" && needsFlexFirst) ? <p className={inactive}>
              {current ? "Active Subscription" : activeTeam ? "Not an add-on to Team" : !plan ? "No verified checkout offer" : "Use remaining Flex credits first"}
            </p> : checkoutMode === "legacy" && <button type="button" className={button}
              disabled={checkoutBlocked || busy || (isFlex && flexAction)} onClick={() => onCheckout(code)}>
              {busy ? "Working…" : isFlex ? flexBuyLabel : current ? "Renew Team" : "Upgrade to Team"}
            </button>}
        </article>;
      })}
      <CustomPlanCard surface="dashboard" />
    </section>

    <CandidatePricingExplorer surface="dashboard" />

    <section className="p-5 rounded-xl bg-[#111113] border border-indigo-500/30 space-y-4 text-xs" aria-labelledby="flex-builder-title">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <div className="flex items-center gap-2 flex-wrap">
            <span className={badge + " uppercase"}>Flex Credit Builder</span>
            <h2 id="flex-builder-title" className="text-sm font-semibold text-zinc-100">Purchase Prepaid Credits of Choice</h2>
          </div>
          <p className="text-zinc-400 mt-1">Choose a pack the billing service offers. Unused credits carry forward.</p>
        </div>
        {validUnits(allowance?.flex_credits_remaining) && <div className="px-3 py-2 rounded-lg bg-[#09090b] border border-zinc-800 text-right">
          <span className="text-[10px] font-mono uppercase text-zinc-400 block">Current Flex Balance</span>
          <span className="font-mono text-sm font-semibold text-emerald-400">{allowance.flex_credits_remaining.toLocaleString()} credits</span>
        </div>}
      </div>
      {priceTools}
      {providerNotice}
      {checkoutMode === "sandbox" && <div id="dashboard-checkout-quote">{sandboxCheckout}</div>}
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
    </section>
  </>;
}
