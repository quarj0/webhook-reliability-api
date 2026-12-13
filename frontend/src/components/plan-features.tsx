type PlanCode = "free" | "flex" | "team";

// Keep production offers and capability wording independent of the dev catalog.
const freeFeatures = [
  "Secure, signed outbound webhooks, signing secret rotation and project-scoped API keys",
  "Idempotent submissions to prevent duplicate events and automatic retries for eligible failures",
  "Multi-destination delivery (fan-out) where enabled",
  "Detailed delivery logs, attempt history and delivery analytics",
  "Dead-letter handling (DLQ): inspect and manually replay retained failures one at a time. This is not a separate queue.",
  "Email alerts for permanent failures for verified workspace owners when email delivery is configured",
  "Incoming signature verification and event or reference routing where incoming connections are enabled",
  "Destination authentication and payload transformations where supported by the destination",
] as const;

const planContent = {
  free: {
    allowance: "1,000 event units / calendar month",
    terms: "Monthly allowance resets. No payment required.",
    features: ["One active project", ...freeFeatures, "7 days of completed and failed delivery history"],
  },
  flex: {
    allowance: "10,000 prepaid event credits",
    terms: "Unused active credits carry forward. No automatic payment renewal.",
    inherits: "Everything in Free, plus",
    features: ["Additional projects", "Team collaboration with role-based workspace permissions", "30 days of completed and failed delivery history"],
  },
  team: {
    allowance: "100,000 event units / 30-day period",
    terms: "Unused units expire at period end.",
    inherits: "Includes Flex features, with a prepaid Team allowance",
    features: ["90 days of completed and failed delivery history", "Optional automatic renewal (eligible cards)"],
  },
} as const;

export function PlanFeatures({ code, showTeamRenewal = true, allowance }: {
  code: PlanCode;
  showTeamRenewal?: boolean;
  allowance?: string | null;
}) {
  const plan = planContent[code];
  return (
    <>
      {allowance !== null && <p className="pricing-plan-allowance"><strong>{allowance ?? plan.allowance}</strong></p>}
      <p className="pricing-plan-terms">{plan.terms}</p>
      {"inherits" in plan ? <p className="pricing-plan-inherits"><strong>{plan.inherits}</strong></p> : null}
      <ul className="plan-feature-list" aria-label="Included features">
        {plan.features.filter(feature => showTeamRenewal || feature !== "Optional automatic renewal (eligible cards)").map((feature) => (
          <li key={feature}>
            <span className="plan-feature-mark" aria-hidden="true">✓</span>
            <span>{feature}</span>
          </li>
        ))}
      </ul>
    </>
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
