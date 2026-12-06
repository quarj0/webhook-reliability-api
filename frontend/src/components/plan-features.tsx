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

const featureGroups = [
  {
    title: "Sending and delivery",
    items: [
      ["Outbound events", "All plans", "Queue accepted events for delivery to a registered destination."],
      ["Signatures and secret rotation", "All plans", "Sign outbound requests and rotate a destination’s signing secret."],
      ["Idempotent submissions", "All plans", "Reuse a valid idempotency key to avoid duplicate acceptance."],
      ["Automatic retries", "All plans", "Retry eligible delivery failures with backoff."],
      ["Outbound fan-out", "Where enabled", "Send to multiple destinations. Each destination uses a separate event unit."],
    ],
  },
  {
    title: "Monitoring and recovery",
    items: [
      ["Delivery logs and attempts", "All plans", "Inspect delivery status, individual attempts and failures."],
      ["Dead-letter handling (DLQ)", "All plans", "Inspect and manually replay retained failures one at a time. This is not a separate queue."],
      ["Delivery analytics", "Project dashboard", "Review project delivery totals and performance for the available reporting windows."],
      ["Delivery alerts", "Verified workspace owners", "Get email alerts for permanent delivery failures when email delivery is configured."],
    ],
  },
  {
    title: "Incoming connections and payloads",
    items: [
      ["Incoming signature verification", "Where incoming connections are enabled", "Verify supported Stripe, GitHub, Paystack and custom HMAC senders before routing."],
      ["Incoming routing", "Where incoming connections are enabled", "Route by event type, supported JSON field matches or trusted references."],
      ["Reference bindings and registration keys", "Where incoming connections are enabled", "Let an authorized sender register a reference for a destination."],
      ["Payload transformations", "Where supported by the destination", "Use the standard envelope, original JSON or a field map. Check the destination for available options."],
      ["Destination authentication", "Where supported by the destination", "Add a bearer token or API key alongside the outbound signature."],
    ],
  },
  {
    title: "Workspace access",
    items: [
      ["Project-scoped API keys", "All plans", "Use revocable API keys scoped to one project."],
      ["Team invitations", "Flex and Team", "Invite teammates to a paid workspace and assign roles."],
    ],
  },
] as const;

export function PlanComparison() {
  return (
    <PlanComparisonDisclosure>
      <summary>Compare plan features</summary>
      <p>
        Shared features are marked All plans. Some tools depend on your project’s
        setup or runtime; check your workspace before relying on them.
      </p>
      {featureGroups.map(({ title, items }) => (
        <section className="pricing-feature-group" key={title} aria-label={title}>
          <h4>{title}</h4>
          <dl aria-label={title + " features"}>
            {items.map(([feature, scope, description]) => (
              <div className="pricing-feature-row" key={feature}>
                <dt>{feature}</dt>
                <dd>
                  <span className="pricing-feature-scope">{scope}</span>
                  <span>{description}</span>
                </dd>
              </div>
            ))}
          </dl>
        </section>
      ))}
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
