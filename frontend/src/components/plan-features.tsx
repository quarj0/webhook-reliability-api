import type { PlanId } from "@/lib/billing-catalog";

type PlanCode = PlanId;
type Limit = number | string;

type PlanLimits = readonly [
  projects: Limit,
  apiKeys: Limit,
  destinations: Limit,
  inboundSources: Limit,
  routes: Limit,
  referenceBindings: Limit,
  registrationKeys: Limit,
  pollingGroups: Limit,
];

const planContent: Record<
  PlanCode,
  {
    inherits?: string;
    features: readonly string[];
    addOns?: readonly string[];
    retentionLabel: string;
    limits: PlanLimits;
    terms: string;
  }
> = {
  free: {
    features: [
      "Inbound & outbound webhooks",
      "Native integrations & multi-destination delivery",
      "Webhook signing, scoped API keys & destination authentication",
      "Reliable delivery with automatic retries",
      "Dead-letter queue & manual replay",
      "Delivery Inspector, searchable logs & delivery analytics",
      "Routing, trusted references & JSON field mapping",
      "Production & Testing environments with Test Webhook Studio",
      "Email failure alerts",
      "Credit exhaustion protection for up to 24 hours",
      "Hookstride-branded customer portal & event polling streams",
    ],
    retentionLabel: "7-day event retention",
    limits: [1, 3, 3, "No plan cap", 5, 100, 1, 1],
    terms: "Monthly allowance resets automatically. No subscription required.",
  },
  flex: {
    inherits: "Everything in Free, plus",
    features: [
      "White-label customer portal with custom name, logo & accent color",
      "Advanced routing & payload transformations",
      "Inbound & outbound mutual TLS (mTLS)",
      "Team collaboration & role-based access",
      "Bulk replay & Auto-Replay on recovery (up to 3 per event)",
      "Slack, Discord & Microsoft Teams alerts",
    ],
    addOns: [
      "Custom portal domain — $5/year",
      "Additional prepaid notification credits",
    ],
    retentionLabel: "30-day event retention",
    limits: [3, 10, 10, "No plan cap", 25, "1,000", 3, 3],
    terms: "Prepay credits as needed. Unused active credits carry forward.",
  },
  team: {
    inherits: "Everything in Flex, plus",
    features: [
      "One custom portal domain included",
      "SAML SSO with verified organization domains",
      "Advanced delivery analytics & recovery",
      "Scheduled & recovery Auto-Replay (up to 10 per event)",
      "Signed custom webhook & PagerDuty alerts",
      "Higher project and resource limits",
    ],
    retentionLabel: "90-day event retention",
    limits: [10, 25, 25, "No plan cap", 100, "10,000", 10, 10],
    terms:
      "Fixed allowance per 30-day billing period. Optional renewal on eligible payment methods.",
  },
  custom: {
    inherits: "Everything in Team, plus",
    features: [
      "Configurable monthly credit allowance",
      "Configurable shared delivery capacity (up to 200/s)",
      "Up to 50 projects",
      "Resource limits tailored to your requirements",
      "Priority support",
    ],
    retentionLabel: "7–90 days included; extensions up to 360 days",
    limits: [
      "10–50",
      "Contract",
      "Contract",
      "No plan cap",
      "Contract",
      "Contract",
      "Contract",
      "Contract",
    ],
    terms: "From $100/mo. Customized billing and resource limits.",
  },
};

const limitNames = [
  "Projects",
  "API keys",
  "Destinations",
  "Inbound source connections",
  "Custom routing rules",
  "Reference bindings",
  "Registration keys",
  "Polling groups / dest",
] as const;

export function PlanFeatures({
  code,
  allowanceLabel,
}: {
  code: PlanCode;
  allowanceLabel?: string;
}) {
  const plan = planContent[code];

  return (
    <>
      {allowanceLabel ? (
        <p className="pricing-plan-allowance">
          <strong>{allowanceLabel}</strong>
        </p>
      ) : null}

      <p className="pricing-plan-terms">{plan.terms}</p>

      {plan.inherits ? (
        <p className="pricing-plan-inherits">
          <strong>{plan.inherits}</strong>
        </p>
      ) : null}

      <ul className="plan-feature-list" aria-label="Included features">
        {plan.features.map((feature) => (
          <li key={feature}>
            <span className="plan-feature-mark" aria-hidden="true">
              ✓
            </span>
            <span>{feature}</span>
          </li>
        ))}
        <li>
          <span className="plan-feature-mark" aria-hidden="true">
            ✓
          </span>
          <span>{plan.retentionLabel}</span>
        </li>
      </ul>

      {plan.addOns?.length ? (
        <>
          <p className="pricing-plan-inherits">
            <strong>Optional add-ons</strong>
          </p>
          <ul className="plan-feature-list" aria-label="Optional paid add-ons">
            {plan.addOns.map((addOn) => (
              <li key={addOn}>
                <span aria-hidden="true">+</span>
                <span>{addOn}</span>
              </li>
            ))}
          </ul>
        </>
      ) : null}

      <dl className="pricing-plan-limits" aria-label="Resource limits">
        {limitNames.map((name, index) => (
          <div key={name}>
            <dt>{name}</dt>
            <dd>{String(plan.limits[index])}</dd>
          </div>
        ))}
      </dl>
    </>
  );
}

export function UsageMeteringNote() {
  return (
    <>
      Each accepted payload uses 1 credit per started 64 KiB of uncompressed
      data, with a minimum of 1 credit and a maximum payload size of 256 KiB
      (4 credits). Outbound events are charged per accepted destination;
      inbound webhooks are charged once per distinct accepted notification.
      Automatic retries, automatic recovery replays and valid idempotent
      duplicates use no additional credits. Manual replays use credits.
      Already funded deliveries continue when credits run out. Eligible new
      events may be held for up to 24 hours, subject to buffer limits, and
      resume when credits are replenished before expiry. Expired holds are
      not delivered or charged. If a safe hold is unavailable, new requests
      receive a retryable response. No surprise postpaid overages.
      Testing has separate usage and retention limits.
    </>
  );
}