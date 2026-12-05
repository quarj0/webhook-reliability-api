import type { Plan } from "@/lib/console-entities";
import { standardBillingOffers as offers } from "@/lib/standard-billing-offers";
import { PlanComparisonDisclosure } from "./plan-comparison-disclosure";

type Feature = { text: string; included: boolean };
const projectCaps = { free: 1, flex: 3, team: 10 } as const;

const sharedBenefits = [
  "Signed outbound webhooks",
  "Automatic retries for eligible delivery failures",
  "Delivery attempts and manual replay",
  "Project-scoped API keys and idempotent event submission",
  "A shared workspace allowance for eligible usage",
] as const;

export function SharedPlanBenefits() {
  return (
    <div className="pricing-shared-benefits" aria-labelledby="pricing-shared-heading">
      <h3 id="pricing-shared-heading">Included with every plan</h3>
      <ul aria-label="Shared plan benefits">
        {sharedBenefits.map((benefit) => <li key={benefit}>{benefit}</li>)}
      </ul>
    </div>
  );
}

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
    { text: paid ? `Up to ${projectCaps[code]} active projects` : "One active project", included: true },
    { text: paid ? "Team invitations" : "No team invitations", included: paid },
    {
      text: `${code === "team" ? 90 : credits ? 30 : 7} days of terminal delivery history`,
      included: true,
    },
    {
      text: credits ? "Unused active credits carry forward" : code === "team" ? "Unused units expire at period end" : "Monthly allowance resets",
      included: true,
    },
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
  ["Active projects", String(projectCaps.free), String(projectCaps.flex), String(projectCaps.team)],
  ["Active API keys per project", "3", "10", "25"],
  ["Active destinations per project", "3", "10", "25"],
  ["Active incoming connections per project", "2", "5", "15"],
  ["Active incoming routes per project", "5", "25", "100"],
  ["Stored reference bindings per project", "100", "1,000", "10,000"],
  ["Active registration keys per project", "1", "3", "10"],
  ["Advanced routing", "Not included", "Included", "Included"],
  ["Payload transformations", "Not included", "Included", "Included"],
  ["Slack alerts", "Not included", "Included", "Included"],
  ["Prepaid notification credits", "Not included", "Included", "Included"],
  ["Custom webhook alerts", "Not included", "Not included", "Included"],
  ["Advanced recovery", "Not included", "Not included", "Included"],
  ["30-day analytics", "Not included", "Not included", "Included"],
] as const;

export function PlanComparison() {
  return (
    <PlanComparisonDisclosure>
      <summary>Compare plan limits and features</summary>
      <p>
        This compares standard limits and plan eligibility, not live availability.
        Actual limits may be lower. Check your workspace’s Billing page for the
        capabilities available to your project today.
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
