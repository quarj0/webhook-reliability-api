import type { Plan } from "@/lib/console-entities";
import { standardBillingOffers as offers } from "@/lib/standard-billing-offers";
import { PlanComparisonDisclosure } from "./plan-comparison-disclosure";

type Feature = { text: string; included: boolean | null };

export function PlanFeatures({
  code,
  plan,
}: {
  code: "free" | "team" | "flex";
  plan?: Plan;
}) {
  const paid = code !== "free";
  const credits = code === "flex";
  const quota = plan ? plan.monthly_event_quota : code === "team" ? offers.team.eventUnits : offers.free.eventUnits;
  const creditCount = plan?.credits_per_purchase ?? offers.flex.eventCredits;
  const features: Feature[] = [
    {
      text: credits
        ? `${creditCount.toLocaleString("en-US")} prepaid event credits`
        : quota === null
          ? "No event cap"
          : `${quota.toLocaleString("en-US")} event units / ${code === "team" ? "30-day period" : "calendar month"}`,
      included: true,
    },
    { text: paid ? "Additional projects" : "One active project", included: true },
    { text: paid ? "Team invitations" : "No team invitations", included: paid },
    {
      text: `${code === "team" ? 90 : credits ? 30 : 7} days of terminal delivery history`,
      included: true,
    },
    {
      text: credits ? "Unused active credits carry forward" : code === "team" ? "Unused units expire at period end" : "Monthly allowance resets",
      included: true,
    },
    { text: "Shared workspace allowance", included: true },
    { text: code === "team" ? "Optional automatic renewal (eligible cards)" : paid ? "No automatic payment renewal" : "No payment required", included: true },
  ];

  return (
    <ul className="plan-feature-list" aria-label="Included features">
      {features.map(({ text, included }) => (
        <li key={text} className={included === false ? "plan-feature-excluded" : undefined}>
          <span className="plan-feature-mark" aria-hidden="true">
            {included === false ? "−" : "✓"}
          </span>
          <span>{text}</span>
        </li>
      ))}
    </ul>
  );
}

const comparison = [
  ["Active projects", "1", "3", "10"],
  ["Active API keys per project", "3", "10", "25"],
  ["Active destinations per project", "3", "10", "25"],
  ["Active incoming connections per project", "2", "5", "15"],
  ["Active incoming routes per project", "5", "25", "100"],
  ["Stored reference bindings per project", "100", "1,000", "10,000"],
  ["Active registration keys per project", "1", "3", "10"],
  ["Advanced routing and payload transformations", "Not included", "Included", "Included"],
  ["Slack alerts and prepaid notification credits", "Not included", "Included", "Included"],
  ["Custom webhook alerts, advanced recovery and 30-day analytics", "Not included", "Not included", "Included"],
] as const;

export function PlanComparison() {
  return (
    <PlanComparisonDisclosure>
      <summary>Compare plan limits and features</summary>
      <p>
        These are the standard plan limits and feature inclusions, not a guarantee of
        availability today. Actual limits may be lower. Advanced features depend on
        your project and rollout status; check Billing for availability.
      </p>
      <div className="pricing-comparison-scroll" role="region" aria-label="Plan comparison table" tabIndex={0}>
        <table aria-label="Standard plan limits and feature inclusions">
          <thead>
            <tr><th scope="col">Benefit</th><th scope="col">Free</th><th scope="col">Flex</th><th scope="col">Team</th></tr>
          </thead>
          <tbody>
            {comparison.map(([label, free, flex, team]) => (
              <tr key={label}><th scope="row">{label}</th><td>{free}</td><td>{flex}</td><td>{team}</td></tr>
            ))}
          </tbody>
        </table>
      </div>
    </PlanComparisonDisclosure>
  );
}

export function UsageMeteringNote() {
  return (
    <>
      New outbound events and manual replays consume one unit each; outbound
      fan-out consumes one per destination. The incoming gateway counts each
      distinct accepted notification once, regardless of matching destinations.
      Automatic retries and idempotent duplicates consume no additional units.
      New intake stops when the applicable allowance is exhausted unless
      eligible Flex credits remain.
    </>
  );
}
