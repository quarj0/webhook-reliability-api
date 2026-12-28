"use client";

import { Check } from "lucide-react";
import type { ReactNode } from "react";
import { DisplayPrice } from "@/components/display-currency";
import { formatMoney } from "@/lib/display-currency";
import type { BillingResponse } from "@/lib/console-entities";
import { validUnits } from "@/lib/dashboard-allowance";
import type { UsdOffer } from "@/lib/usd-checkout";
import { PLAN_TIERS } from "./dashboard-preview-data";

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
  onSandboxQuote?: (plan: "flex" | "team") => void;
  priceTools: ReactNode;
  providerNotice: ReactNode;
  terms: ReactNode;
};

export function DashboardBillingPlans({
  snapshot, allowance, features, flexBundles, checkoutMode,
  sandboxOffers, sandboxCheckout, checkoutBlocked, activeTeam, busy, needsFlexFirst, teamAction,
  onCheckout, onSandboxQuote, priceTools, providerNotice, terms,
}: Props) {
  const effectivePlan = allowance?.effective_plan ?? snapshot.subscription.plan_code;
  const freeCount = snapshot.free_monthly_event_quota
    ?? (allowance?.effective_plan === "free" ? allowance.event_quota : null);
  const flex = snapshot.plans.flex;
  const flexUnit = flex?.credits_per_purchase;
  const flexCount = validUnits(flexUnit) && flexUnit > 0 ? flexUnit * flexBundles : null;
  const buyFlex = checkoutMode === "legacy" && !activeTeam && flex && validUnits(flexCount);
  const flexAction = !buyFlex || checkoutBlocked || busy;
  const flexBuyLabel = effectivePlan === "flex" ? "Top up Flex credits" : "Buy Flex credits";

  return <>
    <section aria-label="Billing plans" className="grid grid-cols-1 md:grid-cols-3 gap-4" data-testid="billing-plan-grid">
      {Object.entries(labels).map(([rawCode, label]) => {
        const code = rawCode as keyof typeof labels;
        const current = effectivePlan === code;
        const isFlex = code === "flex";
        const plan = snapshot.plans[code];
        const listOffer = sandboxOffers?.find(entry => entry.plan_code === code && (!isFlex || entry.flex_bundles === 1));
        const amount = isFlex ? flexCount : code === "team" ? plan?.monthly_event_quota : freeCount;
        const featureEntries = planHighlights[code].filter(key => snapshot.plan_feature_catalog?.[code]?.[key] === true && features[key]);
        const featureLines = featureEntries.length
          ? featureEntries.map(key => features[key])
          : PLAN_TIERS.find(plan => plan.id === code)?.features ?? [];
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
            {featureLines.length > 0 && <ul className="space-y-1.5 pt-2 text-xs text-zinc-400" aria-label={label + " plan features"}>
              {featureLines.map(line => <li key={line} className="flex items-start gap-2">
                <Check className="w-3.5 h-3.5 text-indigo-400 shrink-0 mt-0.5" aria-hidden="true" /><span>{line}</span>
              </li>)}
            </ul>}
            {code === "team" && checkoutMode === "legacy" && !activeTeam && teamAction}
          </div>
          {code === "free" ? <p className={inactive}>{current ? "Active Subscription" : "No payment required"}</p>
            : checkoutMode === "sandbox" ? listOffer ? <button type="button" className={button}
              disabled={checkoutBlocked || busy} onClick={() => onSandboxQuote?.(code)}>
              {isFlex ? "Get Flex quote" : current ? "Renew Team" : "Get Team quote"}
            </button> : <p className={inactive}>No verified checkout offer</p>
            : !plan || activeTeam || (code === "team" && needsFlexFirst) ? <p className={inactive}>
              {current ? "Active Subscription" : activeTeam ? "Not an add-on to Team" : !plan ? "No verified checkout offer" : "Use remaining Flex credits first"}
            </p> : checkoutMode === "legacy" && <button type="button" className={button}
              disabled={checkoutBlocked || busy || (isFlex && flexAction)} onClick={() => onCheckout(code)}>
              {busy ? "Working…" : isFlex ? flexBuyLabel : current ? "Renew Team" : "Upgrade to Team"}
            </button>}
        </article>;
      })}
    </section>

    <div className="space-y-3 text-xs">
      {priceTools}
      {providerNotice}
      {checkoutMode === "sandbox" && <div id="dashboard-checkout-quote">{sandboxCheckout}</div>}
      {terms}
    </div>
  </>;
}
