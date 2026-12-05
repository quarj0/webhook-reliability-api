import type { Plan } from "@/lib/console-entities";
import { standardBillingOffers as offers } from "@/lib/standard-billing-offers";
import { PlanComparisonDisclosure } from "./plan-comparison-disclosure";

type Feature = { text: string; included: boolean };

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
  ["Billing model", "Monthly allowance", "Prepaid event credits", "Prepaid 30-day access"],
  ["Active projects", "One project", "Additional projects", "Additional projects"],
  ["Team invitations", "Not included", "Included", "Included"],
  ["Terminal delivery history", "7 days", "30 days", "90 days"],
  ["Unused allowance", "Resets monthly", "Eligible credits carry forward", "Expires at the end of the allowance window"],
  ["Automatic renewal", "Not needed", "No", "Optional with an eligible card"],
] as const;

export function PlanComparison() {
  return (
    <PlanComparisonDisclosure>
      <summary>Compare plan limits and features</summary>
      <p>
        Check your workspace’s Billing page for your active allowance, project limits
        and available features. Existing purchases keep their terms.
      </p>
      <div className="pricing-comparison-scroll" role="region" aria-label="Plan comparison table" tabIndex={0}>
        <table aria-label="Plan terms and benefits">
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
