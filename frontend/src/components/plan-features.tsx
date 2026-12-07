type PlanCode = "free" | "flex" | "team";

const planContent = {
  free: {
    features: [
      "Signed webhook delivery, secret rotation and scoped API keys",
      "Idempotent event submission, automatic retries and configurable fan-out",
      "Delivery logs and individual attempts",
      "Dead-letter handling (DLQ): inspect and manually replay retained failures",
      "Delivery totals and performance in the project dashboard",
      "Email alerts for permanent failures (verified workspace owners) (Early access)",
      "Incoming signature verification, event routing and reference routing where available (Early access)",
      "Destination authentication and JSON field mapping on supported destinations",
    ],
    retention: 7,
    limits: [1, 3, 3, 2, 5, 100, 1],
    terms: "Monthly allowance resets. No payment required.",
  },
  flex: {
    inherits: "Everything in Free, plus",
    features: [
      "Invite teammates and assign workspace roles",
      "Advanced routing conditions on supported incoming connections (Early access)",
      "Payload transformation preview on supported destinations (Early access)",
      "Slack delivery alerts and optional prepaid notification credits, where supported (Early access)",
    ],
    retention: 30,
    limits: [3, 10, 10, 5, 25, 1_000, 3],
    terms: "Unused active credits carry forward. No automatic renewal.",
  },
  team: {
    inherits: "Includes Flex features, with a prepaid Team allowance",
    features: [
      "Custom webhook delivery alerts, where supported (Early access)",
      "Optional automatic renewal (eligible cards)",
    ],
    retention: 90,
    limits: [10, 25, 25, 15, 100, 10_000, 10],
    terms: "A fixed event allowance per paid period. Unused units expire at period end.",
  },
} as const;

// Standard commercial policy ceilings, not live usage or a checkout quote.
const limitNames = [
  "active project",
  "active API key",
  "active destination",
  "active source",
  "active route",
  "reference binding",
  "registration key",
] as const;

export function PlanFeatures({
  code,
  eventQuantity,
  periodDays,
}: {
  code: PlanCode;
  eventQuantity?: number;
  periodDays?: number;
}) {
  const plan = planContent[code];
  const primary = eventQuantity === undefined || (code === "team" && periodDays === undefined) ? undefined
    : code === "flex" ? `${eventQuantity.toLocaleString("en-US")} prepaid event credits`
    : `${eventQuantity.toLocaleString("en-US")} event units / ${code === "team" ? `${periodDays}-day period` : "calendar month"}`;

  return (
    <>
      {primary ? <p className="pricing-plan-allowance"><strong>{primary}</strong></p> : null}
      <p className="pricing-plan-terms">{plan.terms}</p>
      {"inherits" in plan ? <p className="pricing-plan-inherits"><strong>{plan.inherits}</strong></p> : null}
      <ul className="plan-feature-list" aria-label="Included features">
        {plan.features.map((feature) => (
          <li key={feature}>
            <span className="plan-feature-mark" aria-hidden="true">✓</span>
            <span>{feature}</span>
          </li>
        ))}
        <li>
          <span className="plan-feature-mark" aria-hidden="true">✓</span>
          <span>{plan.retention} days of terminal delivery history</span>
        </li>
      </ul>
      <dl className="pricing-plan-limits" aria-label="Standard resource limits">
        {limitNames.map((name, index) => (
          <div key={name}>
            <dt>{name}{plan.limits[index] === 1 ? "" : "s"}</dt>
            <dd>{plan.limits[index].toLocaleString("en-US")}</dd>
          </div>
        ))}
      </dl>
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
