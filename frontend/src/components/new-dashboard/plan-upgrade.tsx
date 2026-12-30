"use client";

import { createContext, useContext, useId, type ReactNode } from "react";
import { ArrowUpRight, LockKeyhole } from "lucide-react";

const gates = {
  automatic_replay: {
    plans: ["flex", "team", "custom"],
    title: "Automatic outage replay",
    description:
      "Automatically recover eligible failed deliveries without additional credit charges (up to 3 on Flex, 10 on Team/Custom).",
  },
  bulk_replay: {
    plans: ["flex", "team", "custom"],
    title: "Bulk replay",
    description:
      "Replay multiple failed deliveries together. Manual replay remains available on Free.",
  },
  scheduled_replay: {
    plans: ["team", "custom"],
    title: "Scheduled recovery sweeps",
    description:
      "Team and Custom include scheduled recovery and a higher automatic replay cap.",
  },
  advanced_recovery: {
    plans: ["team", "custom"],
    title: "Advanced delivery recovery",
    description:
      "Inspect queue depth, oldest pending deliveries and dispatch coordination.",
  },
  advanced_analytics: {
    plans: ["team", "custom"],
    title: "Extended delivery analytics",
    description: "Explore longer delivery throughput and outcome history.",
  },
  advanced_routing: {
    plans: ["flex", "team", "custom"],
    title: "Advanced routing conditions",
    description:
      "Route events using payload conditions in addition to basic event matching.",
  },
  payload_transformations: {
    plans: ["flex", "team", "custom"],
    title: "Payload transformations",
    description:
      "Map payload fields and shape the delivery contract before forwarding.",
  },
  mtls: {
    plans: ["flex", "team", "custom"],
    title: "Inbound & outbound mTLS",
    description:
      "Authenticate inbound webhook sources and outbound destinations with mutual TLS.",
  },
  white_label_portal: {
    plans: ["flex", "team", "custom"],
    title: "White-label customer portal",
    description:
      "Customize portal name, logo, and accent color. Optional custom domain add-on on Flex ($5/yr).",
  },
  custom_portal_domain: {
    plans: ["team", "custom"],
    title: "Included custom portal domain",
    description:
      "Team includes one custom portal domain; Flex offers it as a $5/year add-on.",
  },
  saml_sso: {
    plans: ["team", "custom"],
    title: "SAML SSO",
    description:
      "SAML single sign-on with verified organization-domain discovery.",
  },
  slack_alerts: {
    plans: ["flex", "team", "custom"],
    title: "Slack, Discord & Teams notifications",
    description:
      "Send delivery failure and recovery notifications to Slack, Discord or Microsoft Teams.",
  },
  custom_webhook_alerts: {
    plans: ["team", "custom"],
    title: "Custom webhook & PagerDuty notifications",
    description:
      "Send delivery incident notifications to your own HTTPS endpoint or PagerDuty.",
  },
  team_invitations: {
    plans: ["flex", "team", "custom"],
    title: "Workspace collaboration",
    description: "Invite team members with workspace-scoped roles.",
  },
  priority_support: {
    plans: ["team", "custom"],
    title: "Priority support",
    description:
      "Team and Custom include priority support.",
  },
  project_capacity: {
    plans: ["flex", "team", "custom"],
    title: "Additional projects",
    description:
      "Your current project allowance is full. A higher plan offers additional project slots.",
  },
  team_project_capacity: {
    plans: ["team", "custom"],
    title: "Additional projects",
    description:
      "Your current project allowance is full. Team or Custom offers additional project slots.",
  },
  destination_capacity: {
    plans: ["flex", "team", "custom"],
    title: "Additional destinations",
    description:
      "Your current Testing destination allowance is full. A higher plan offers additional slots.",
  },
  team_destination_capacity: {
    plans: ["team", "custom"],
    title: "Additional destinations",
    description:
      "Your current Testing destination allowance is full. Team or Custom offers additional slots.",
  },
} as const;

export type PlanFeature = keyof typeof gates;
type Plan = "free" | "flex" | "team" | "custom";
type Context = {
  live: boolean;
  testing?: boolean;
  plan: Plan | null;
  role?: string;
  included?: Partial<Record<PlanFeature, boolean>>;
  onBilling?: () => void;
};

const PlanContext = createContext<Context>({ live: true, plan: null });
const validPlan = (value: unknown): value is Plan =>
  value === "free" ||
  value === "flex" ||
  value === "team" ||
  value === "custom";

function formatRequiredTier(plans: readonly string[]) {
  if (plans[0] === "custom") return "Custom";
  if (plans[0] === "team") return "Team";
  return "Flex+";
}

function catalog(
  value: unknown,
): { plan: Plan; included: Partial<Record<PlanFeature, boolean>> } | null {
  if (
    !value ||
    typeof value !== "object" ||
    !("version" in value) ||
    value.version !== 1 ||
    !("plan" in value) ||
    !validPlan(value.plan) ||
    !("included" in value) ||
    !value.included ||
    typeof value.included !== "object" ||
    Array.isArray(value.included)
  ) {
    return null;
  }
  const included: Partial<Record<PlanFeature, boolean>> = {};
  for (const key of Object.keys(gates) as PlanFeature[]) {
    const entry = (value.included as Record<string, unknown>)[key];
    if (typeof entry === "boolean") included[key] = entry;
  }
  // Older inventories only reported the base tier for these features.
  included.automatic_replay ??= value.plan !== "free";
  included.scheduled_replay ??= value.plan === "team" || value.plan === "custom";
  included.team_invitations ??= value.plan !== "free";
  included.mtls ??= value.plan !== "free";
  included.white_label_portal ??= value.plan !== "free";
  included.saml_sso ??= value.plan === "team" || value.plan === "custom";
  included.priority_support ??= value.plan === "team" || value.plan === "custom";
  return { plan: value.plan, included };
}

export function resolvePlanUpgradeContext(
  live: boolean,
  testing: boolean,
  plan: unknown,
  features: unknown,
): Context {
  const authoritative = live ? catalog(features) : null;
  const confirmed = validPlan(plan) ? plan : null;
  const consistent =
    !confirmed || !authoritative || confirmed === authoritative.plan;
  return {
    live,
    testing,
    plan:
      (live || testing) && consistent
        ? (authoritative?.plan ?? confirmed)
        : null,
    included: consistent ? authoritative?.included : undefined,
  };
}

export function PlanUpgradeProvider({
  live,
  testing,
  plan,
  features,
  role,
  onBilling,
  children,
}: {
  live: boolean;
  testing: boolean;
  plan: unknown;
  features: unknown;
  role?: string;
  onBilling?: () => void;
  children: ReactNode;
}) {
  return (
    <PlanContext.Provider
      value={{
        ...resolvePlanUpgradeContext(live, testing, plan, features),
        role,
        onBilling,
      }}
    >
      {children}
    </PlanContext.Provider>
  );
}

export function planUpgradeRequired(
  feature: PlanFeature,
  context: Context,
  includedOverride?: boolean,
) {
  const allowed =
    context.plan !== null &&
    (gates[feature].plans as readonly string[]).includes(context.plan);
  return (
    context.plan !== null &&
    !allowed &&
    (!context.live ||
      (includedOverride ?? context.included?.[feature]) === false)
  );
}

export function usePlanRestriction(
  feature: PlanFeature,
  includedOverride?: boolean,
) {
  return planUpgradeRequired(
    feature,
    useContext(PlanContext),
    includedOverride,
  );
}

export function usePlanRestrictionResolver() {
  const context = useContext(PlanContext);
  return (feature: PlanFeature, includedOverride?: boolean) =>
    planUpgradeRequired(feature, context, includedOverride);
}

export function usePreviewPlanRestriction(feature: PlanFeature) {
  const context = useContext(PlanContext);
  const restricted = usePlanRestriction(feature);
  return context.testing === true && restricted;
}

export function usePlanIsLive() {
  return useContext(PlanContext).live;
}

export function PlanUpgradeNotice({
  feature,
  included,
  className = "",
  onBeforeBilling,
  runtimeNote,
  testingRehearsal,
  showBillingLink = true,
}: {
  feature: PlanFeature;
  included?: boolean;
  className?: string;
  onBeforeBilling?: () => void;
  runtimeNote?: string;
  testingRehearsal?: boolean;
  showBillingLink?: boolean;
}) {
  const restricted = usePlanRestriction(feature, included);
  const context = useContext(PlanContext);
  const labelId = useId(),
    detailId = useId();
  if (!restricted) return null;

  const gate = gates[feature];
  const tier = formatRequiredTier(gate.plans);
  const rehearsal =
    testingRehearsal === true &&
    context.testing === true &&
    (feature === "automatic_replay" || feature === "scheduled_replay");
  const title = rehearsal
    ? feature === "automatic_replay"
      ? "Rehearse automatic recovery"
      : "Rehearse scheduled recovery sweeps"
    : gate.title;
  const description = rehearsal
    ? feature === "automatic_replay"
      ? "Rehearse the recovery policy with synthetic failure and successful-receiver evidence. Manual rehearsal remains available on Free."
      : "Rehearse the scheduled-sweep policy with synthetic failed delivery outcomes."
    : gate.description;

  return (
    <section
      aria-labelledby={labelId}
      aria-describedby={detailId}
      className={
        "w-full min-w-0 rounded-md border border-zinc-800/90 bg-zinc-900/45 px-2.5 py-2 text-left " +
        className
      }
      data-plan-upgrade={feature}
    >
      <div className="flex flex-wrap items-center justify-between gap-x-3 gap-y-1">
        <div className="flex min-w-0 flex-[1_1_180px] items-start gap-2">
          <span aria-hidden="true" className="mt-0.5 shrink-0 text-indigo-300">
            <LockKeyhole className="h-3.5 w-3.5" />
          </span>
          <div className="min-w-0 space-y-0.5">
            <p
              id={labelId}
              className="text-xs font-medium leading-4 text-zinc-200"
            >
              <span>{title}</span>{" "}
              <span className="font-normal text-indigo-300">
                · Requires {tier}
              </span>
            </p>
            <p id={detailId} className="text-[11px] leading-4 text-zinc-400">
              {description}
            </p>
            {runtimeNote && (
              <p className="text-xs leading-relaxed text-zinc-400">
                {runtimeNote}
              </p>
            )}
            {context.live &&
              context.role &&
              !["owner", "admin"].includes(context.role) && (
                <p className="text-xs text-zinc-400">
                  Ask a workspace owner about changing plans.
                </p>
              )}
          </div>
        </div>
        {showBillingLink && (
          <a
            href={
              rehearsal
                ? "/dashboard?mode=production&section=billing"
                : "/dashboard?section=billing"
            }
            onClick={(e) => {
              if (!rehearsal && context.onBilling) {
                e.preventDefault();
                onBeforeBilling?.();
                context.onBilling();
              }
            }}
            className="inline-flex min-h-7 shrink-0 items-center gap-1 rounded px-1 text-xs font-medium text-indigo-300 underline-offset-4 hover:underline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-indigo-400"
          >
            View upgrade options{" "}
            <ArrowUpRight aria-hidden="true" className="h-3.5 w-3.5" />
          </a>
        )}
      </div>
    </section>
  );
}
