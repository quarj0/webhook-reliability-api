import type { Plan } from "@/lib/console-entities";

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
  const quota = plan ? plan.monthly_event_quota : code === "team" ? 250000 : 50000;
  const creditCount = plan?.credits_per_purchase ?? 25000;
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
