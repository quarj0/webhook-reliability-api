import type { Plan } from "@/lib/console-entities";

const capabilities = [
  "Signed outbound webhooks and signing secret rotation",
  "Project-scoped API keys and idempotent event submission",
  "Automatic retries for eligible delivery failures",
  "Delivery attempts, analytics and manual replay",
  "Email alerts for permanent failures (verified owners; email must be configured)",
  "Stripe, GitHub, Paystack and custom HMAC verification where incoming connections are enabled",
  "Event-type and supported field routing where incoming connections are enabled",
  "Original payloads and field mapping where supported by the destination",
  "Reference bindings and registration keys where incoming connections are enabled",
  "Bearer token or API key authentication where supported by the destination",
  "Outbound fan-out where enabled",
] as const;

export function PlanFeatures({
  code,
  plan,
  eventQuantity,
  periodDays = 30,
}: {
  code: "free" | "team" | "flex";
  plan?: Plan;
  eventQuantity?: number;
  periodDays?: number;
}) {
  const flex = code === "flex";
  const paid = code !== "free";
  const quantity = plan
    ? flex ? plan.credits_per_purchase : plan.monthly_event_quota
    : eventQuantity;
  const allowance = quantity === undefined
    ? undefined
    : quantity === null
      ? "No event cap"
      : flex
        ? `${quantity.toLocaleString("en-US")} prepaid event credits`
        : `${quantity.toLocaleString("en-US")} event units / ${code === "team" ? periodDays + "-day period" : "calendar month"}`;
  const benefits = paid
    ? [
        "Additional projects and team invitations",
        code === "team" ? "Unused units expire at period end" : "Unused active credits carry forward",
        code === "team" ? "Optional automatic renewal (eligible cards)" : "No automatic payment renewal",
      ]
    : ["One active project", "Monthly allowance resets", "No payment required", ...capabilities];
  return (
    <>
      {allowance && <p className="pricing-plan-allowance">{allowance}</p>}
      {paid && <p className="pricing-plan-inherits">Core delivery features from Free, plus:</p>}
      <ul className="plan-feature-list" aria-label="Included features">
        {benefits.map((item) => (
          <li key={item}><span className="plan-feature-mark" aria-hidden="true">✓</span><span>{item}</span></li>
        ))}
      </ul>
      <dl className="pricing-plan-limits" aria-label="Retention">
        <div><dt>Terminal delivery history</dt><dd>{code === "team" ? 90 : flex ? 30 : 7} days</dd></div>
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
