"use client";

import { createContext, useContext, useId, type ReactNode } from "react";
import { ArrowUpRight, LockKeyhole } from "lucide-react";

const gates = {
  automatic_replay: { plans: ["flex", "team"], title: "Automatic outage replay", description: "Automatically recover eligible failed deliveries without additional event charges." },
  bulk_replay: { plans: ["flex", "team"], title: "Bulk replay", description: "Replay multiple failed deliveries together. Manual replay remains available on Free." },
  scheduled_replay: { plans: ["team"], title: "Scheduled recovery sweeps", description: "Team includes scheduled recovery and a higher automatic replay cap." },
  advanced_recovery: { plans: ["team"], title: "Advanced delivery recovery", description: "Inspect queue depth, oldest pending deliveries and dispatch coordination." },
  advanced_analytics: { plans: ["team"], title: "30-day delivery analytics", description: "Explore longer delivery throughput and outcome history." },
  advanced_routing: { plans: ["flex", "team"], title: "Advanced routing conditions", description: "Route events using payload conditions in addition to basic event matching." },
  payload_transformations: { plans: ["flex", "team"], title: "Payload transformations", description: "Map payload fields and shape the delivery contract before forwarding." },
  slack_alerts: { plans: ["flex", "team"], title: "Slack, Discord & Teams notifications", description: "Send delivery failure and recovery notifications to Slack, Discord or Microsoft Teams." },
  custom_webhook_alerts: { plans: ["team"], title: "Custom webhook & PagerDuty notifications", description: "Send delivery incident notifications to your own HTTPS endpoint or PagerDuty." },
  team_invitations: { plans: ["flex", "team"], title: "Workspace collaboration", description: "Invite team members with workspace-scoped roles." },
  project_capacity: { plans: ["flex", "team"], title: "Additional projects", description: "Your current project allowance is full. A higher plan offers additional project slots." },
  team_project_capacity: { plans: ["team"], title: "Additional projects", description: "Your current project allowance is full. Team offers additional project slots." },
  destination_capacity: { plans: ["flex", "team"], title: "Additional destinations", description: "Your current Testing destination allowance is full. A higher plan offers additional slots." },
  team_destination_capacity: { plans: ["team"], title: "Additional destinations", description: "Your current Testing destination allowance is full. Team offers additional slots." },
} as const;

export type PlanFeature = keyof typeof gates;
type Plan = "free" | "flex" | "team";
type Context = {
  live: boolean; testing?: boolean; plan: Plan | null; role?: string; included?: Partial<Record<PlanFeature, boolean>>; onBilling?: () => void;
};
const PlanContext = createContext<Context>({ live: true, plan: null });
const validPlan = (value: unknown): value is Plan => value === "free" || value === "flex" || value === "team";
function catalog(value: unknown): { plan: Plan; included: Partial<Record<PlanFeature, boolean>> } | null {
  if (!value || typeof value !== "object" || !("version" in value) || value.version !== 1 ||
      !("plan" in value) || !validPlan(value.plan) || !("included" in value) ||
      !value.included || typeof value.included !== "object" || Array.isArray(value.included)) return null;
  const included: Partial<Record<PlanFeature, boolean>> = {};
  for (const key of Object.keys(gates) as PlanFeature[]) {
    const entry = (value.included as Record<string, unknown>)[key];
    if (typeof entry === "boolean") included[key] = entry;
  }
  // These approved features are plan-derived by their own backend policies,
  // not present in the generic workspace feature catalog.
  included.automatic_replay = value.plan !== "free";
  included.scheduled_replay = value.plan === "team";
  included.team_invitations = value.plan !== "free";
  return { plan: value.plan, included };
}

export function resolvePlanUpgradeContext(live: boolean, testing: boolean, plan: unknown, features: unknown): Context {
  const authoritative = live ? catalog(features) : null;
  // Never infer a paid restriction from a missing/contradictory backend catalog.
  // The existing persisted Testing plan is a local preview and stays isolated.
  const confirmed = validPlan(plan) ? plan : null;
  const consistent = !confirmed || !authoritative || confirmed === authoritative.plan;
  return {
    live, testing, plan: (live || testing) && consistent ? authoritative?.plan ?? confirmed : null,
    included: consistent ? authoritative?.included : undefined,
  };
}

export function PlanUpgradeProvider({ live, testing, plan, features, role, onBilling, children }: {
  live: boolean; testing: boolean; plan: unknown; features: unknown; role?: string; onBilling?: () => void; children: ReactNode;
}) {
  return <PlanContext.Provider value={{...resolvePlanUpgradeContext(live, testing, plan, features), role, onBilling}}>
    {children}
  </PlanContext.Provider>;
}

export function planUpgradeRequired(feature: PlanFeature, context: Context, includedOverride?: boolean) {
  const allowed = context.plan !== null && (gates[feature].plans as readonly string[]).includes(context.plan);
  // Explicit policy/capability receipts override the catalog only for their
  // exact feature. A known paid plan with unavailable runtime is not an upsell.
  return context.plan !== null && !allowed && (!context.live ||
    (includedOverride ?? context.included?.[feature]) === false);
}

export function usePlanRestriction(feature: PlanFeature, includedOverride?: boolean) {
  return planUpgradeRequired(feature, useContext(PlanContext), includedOverride);
}

// Resolve individual capability receipts in mapped resource lists without
// calling hooks inside the loop.
export function usePlanRestrictionResolver() {
  const context = useContext(PlanContext);
  return (feature: PlanFeature, includedOverride?: boolean) => planUpgradeRequired(feature, context, includedOverride);
}

export function usePreviewPlanRestriction(feature: PlanFeature) {
  const context = useContext(PlanContext);
  const restricted = usePlanRestriction(feature);
  return context.testing === true && restricted;
}

export function usePlanIsLive() { return useContext(PlanContext).live; }

export function PlanUpgradeNotice({ feature, included, className = "", onBeforeBilling, runtimeNote, testingRehearsal, showBillingLink = true }: {
  feature: PlanFeature; included?: boolean; className?: string; onBeforeBilling?: () => void; runtimeNote?: string; testingRehearsal?: boolean; showBillingLink?: boolean;
}) {
  const restricted = usePlanRestriction(feature, included);
  const context = useContext(PlanContext);
  const labelId = useId(), detailId = useId();
  if (!restricted) return null;
  const gate = gates[feature];
  const tier = gate.plans.length === 1 ? "Team" : "Flex or Team";
  // The caller must supply the actual Testing recovery policy, not a preview
  // plan. This copy and destination never imply a background scheduler.
  const rehearsal = testingRehearsal === true && context.testing === true &&
    (feature === "automatic_replay" || feature === "scheduled_replay");
  const title = rehearsal ? feature === "automatic_replay" ? "Rehearse automatic recovery" : "Rehearse scheduled recovery sweeps" : gate.title;
  const description = rehearsal ? feature === "automatic_replay"
    ? "Rehearse the recovery policy with synthetic failure and successful-receiver evidence. Manual rehearsal remains available on Free."
    : "Rehearse the scheduled-sweep policy with synthetic failed delivery outcomes."
    : gate.description;
  return (
    <section aria-labelledby={labelId} aria-describedby={detailId}
      className={"w-full min-w-0 rounded-md border border-zinc-800/90 bg-zinc-900/45 px-2.5 py-2 text-left " + className}
      data-plan-upgrade={feature}>
      <div className="flex flex-wrap items-center justify-between gap-x-3 gap-y-1">
        <div className="flex min-w-0 flex-[1_1_180px] items-start gap-2">
          <span aria-hidden="true" className="mt-0.5 shrink-0 text-indigo-300"><LockKeyhole className="h-3.5 w-3.5"/></span>
          <div className="min-w-0 space-y-0.5">
            <p id={labelId} className="text-xs font-medium leading-4 text-zinc-200"><span>{title}</span> <span className="font-normal text-indigo-300">· Requires {tier}</span></p>
            <p id={detailId} className="text-[11px] leading-4 text-zinc-400">{description}</p>
            {runtimeNote && <p className="text-xs leading-relaxed text-zinc-400">{runtimeNote}</p>}
            {context.live && context.role && !["owner", "admin"].includes(context.role) && <p className="text-xs text-zinc-400">Ask a workspace owner about changing plans.</p>}
          </div>
        </div>
        {showBillingLink && <a href={rehearsal ? "/dashboard?mode=production&section=billing" : "/dashboard?section=billing"} onClick={e => {
          if (!rehearsal && context.onBilling) { e.preventDefault(); onBeforeBilling?.(); context.onBilling(); }
        }} className="inline-flex min-h-7 shrink-0 items-center gap-1 rounded px-1 text-xs font-medium text-indigo-300 underline-offset-4 hover:underline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-indigo-400">
          View upgrade options <ArrowUpRight aria-hidden="true" className="h-3.5 w-3.5"/>
        </a>}
      </div>
    </section>
  );
}
