// Review-only estimate derived from the Python-authored candidate catalog fixture.
// Never use this module for checkout, billing authorization or entitlement enforcement.
import fixture from "../data/continuity-pricing-v2.json" with { type: "json" };

export type CandidatePlan = "free" | "flex" | "team" | "custom";
const raw = fixture.catalog;
const planKeys: CandidatePlan[] = ["free", "flex", "team", "custom"];
const planView = (key: CandidatePlan) => ({
  baseCents: raw.plans[key].base_cents,
  includedEvents: raw.plans[key].included_units,
  projects: raw.plans[key].workspace_projects,
  retentionDays: raw.plans[key].retention_days,
  whiteLabel: raw.plans[key].white_label_portal,
  enterpriseSecurity: raw.plans[key].enterprise_security,
  autoReplay: raw.plans[key].auto_replay,
  baselineThroughput: key === "custom" ? raw.custom.included_delivery_capacity_per_second : 0,
});
const bandsView = (bands: typeof raw.team_bands) => bands.map(band => ({ upper: band.upper_units, rateCents: band.rate_cents }));

export const candidatePricingCatalog = {
  catalogVersion: raw.catalog_version,
  currency: raw.currency,
  paymentAvailable: raw.payment_available,
  rateUnit: raw.rate_unit,
  maximumUnits: raw.max_monthly_units,
  creditPolicy: raw.credit_unit_policy,
  plans: Object.fromEntries(planKeys.map(key => [key, planView(key)])) as Record<CandidatePlan, ReturnType<typeof planView>>,
  flexPackages: raw.flex_packages.map(pkg => ({ units: pkg.event_units, cents: pkg.amount_cents })),
  teamBands: bandsView(raw.team_bands),
  customBands: bandsView(raw.custom_bands),
  options: {
    projectAddOnCents: raw.custom.project_addon_cents,
    retentionAddOnCents: raw.custom.retention_addon_cents_per_rate_unit,
    retentionStepDays: raw.custom.retention_step_days,
    throughputAddOnCents: raw.custom.throughput_addon_cents_per_step,
    throughputStep: raw.custom.throughput_step,
    maximumProjects: raw.custom.max_workspace_projects,
    minimumRetentionDays: raw.custom.min_retention_days,
    maximumRetentionDays: raw.custom.max_retention_days,
    maximumThroughputPerSecond: raw.custom.max_delivery_capacity_per_second,
  },
};

export type CandidatePlanningRequest = {
  plan: CandidatePlan;
  event_units: number;
  workspace_projects?: number | null;
  retention_days?: number | null;
  delivery_capacity_per_second?: number | null;
};

const nonnegative = (value: number) => Number.isSafeInteger(value) && value >= 0;
const wholeInRange = (value: number, min: number, max: number, step = 1) =>
  Number.isSafeInteger(value) && value >= min && value <= max && (value - min) % step === 0;
const deny = (message: string): never => { throw new Error(message); };
const denom = BigInt(raw.rate_unit);
const exactCents = (cents: number) => BigInt(cents) * denom;
const rounded = (numerator: bigint) => Number((BigInt(2) * numerator + denom) / (BigInt(2) * denom));

export function payloadCreditUnits(uncompressedBytes: number): number {
  const policy = raw.credit_unit_policy;
  if (!wholeInRange(uncompressedBytes, 0, policy.max_payload_bytes)) {
    return deny("Payload size must be a whole number from 0 to " + policy.max_payload_bytes.toLocaleString("en-US") + " uncompressed bytes.");
  }
  return Math.max(policy.min_units, Math.ceil(uncompressedBytes / policy.unit_bytes));
}

/** Browser-side illustrative mirror checked against exact Python-generated quote vectors. */
export function planningQuote(request: CandidatePlanningRequest) {
  const { plan, event_units } = request;
  if (!planKeys.includes(plan) || !wholeInRange(event_units, 0, raw.max_monthly_units)) {
    return deny("Credit units are outside the proposed self-service calculator range.");
  }
  const offer = raw.plans[plan];
  let capacity = Math.max(offer.included_units, event_units);
  let projects = offer.workspace_projects;
  let retention = offer.retention_days;
  let throughput: number | null = null;
  if (plan !== "custom" && [request.workspace_projects, request.retention_days, request.delivery_capacity_per_second].some(value => value != null)) {
    return deny("Capacity add-ons are available only in the proposed Custom calculator.");
  }

  const lines: { code: string; amount_cents: number }[] = [];
  let cumulative = BigInt(0);
  const add = (code: string, exact: bigint) => {
    const before = rounded(cumulative);
    cumulative += exact;
    lines.push({ code, amount_cents: rounded(cumulative) - before });
  };

  if (plan === "free") {
    if (event_units > offer.included_units) return deny("Projected credits exceed Free's included allowance.");
    add("base", exactCents(offer.base_cents));
  } else if (plan === "flex") {
    const pkg = raw.flex_packages.find(item => item.event_units === event_units);
    if (!pkg) return deny("Select an exact proposed Flex credit package.");
    capacity = pkg.event_units;
    add("prepaid_credits", exactCents(pkg.amount_cents));
  } else {
    add("base", exactCents(offer.base_cents));
    let lower = offer.included_units;
    let marginal = BigInt(0);
    const bands = plan === "team" ? raw.team_bands : raw.custom_bands;
    for (const band of bands) {
      const units = Math.max(0, Math.min(event_units, band.upper_units) - lower);
      marginal += BigInt(units) * BigInt(band.rate_cents);
      lower = band.upper_units;
    }
    if (event_units > lower) return deny("Credit units exceed the final published candidate band.");
    add("additional_event_units", marginal);
    if (plan === "custom") {
      const o = raw.custom;
      projects = request.workspace_projects ?? offer.workspace_projects;
      retention = request.retention_days ?? offer.retention_days;
      throughput = request.delivery_capacity_per_second ?? o.included_delivery_capacity_per_second;
      if (!wholeInRange(projects, offer.workspace_projects, o.max_workspace_projects)) return deny("Select whole Custom projects within the proposed calculator bounds.");
      if (!wholeInRange(retention, o.min_retention_days, offer.retention_days) && !wholeInRange(retention, offer.retention_days, o.max_retention_days, o.retention_step_days)) return deny("Select Custom retention as whole days from " + o.min_retention_days + " through " + offer.retention_days + "; above that use exact " + o.retention_step_days + "-day steps through " + o.max_retention_days + ".");
      if (!wholeInRange(throughput, o.included_delivery_capacity_per_second, o.max_delivery_capacity_per_second, o.throughput_step)) return deny("Select Custom throughput in exact " + o.throughput_step + " events/second steps.");
      add("additional_projects", exactCents((projects - offer.workspace_projects) * o.project_addon_cents));
      add("additional_retention", BigInt(capacity) * BigInt(Math.max(0, retention - offer.retention_days) / o.retention_step_days) * BigInt(o.retention_addon_cents_per_rate_unit));
      add("additional_delivery_capacity", exactCents((throughput - o.included_delivery_capacity_per_second) / o.throughput_step * o.throughput_addon_cents_per_step));
    }
  }

  return {
    catalog_version: raw.catalog_version,
    plan,
    currency: raw.currency,
    billing_period: offer.billing_period,
    event_units,
    capacity_units: capacity,
    workspace_projects: projects,
    retention_days: retention,
    delivery_capacity_per_second: throughput,
    line_items: lines,
    amount_cents: rounded(cumulative),
    credit_unit_policy_id: raw.credit_unit_policy.policy_id,
    payment_available: false,
    commercial_review_required: true,
  };
}

export type CandidateInput = {
  plan: CandidatePlan;
  outboundEvents: number;
  inboundNotifications: number;
  fanoutDestinations: number;
  outboundPayloadBytes: number;
  inboundPayloadBytes: number;
  flexQuantity: number;
  projects: number;
  retentionDays: number;
  throughputPerSecond: number | null;
};

const lineLabels: Record<string, string> = {
  base: "Base plan",
  prepaid_credits: "Selected prepaid package",
  additional_event_units: "Graduated extra credit units",
  additional_projects: "Additional projects",
  additional_retention: "Additional retention",
  additional_delivery_capacity: "Additional throughput capacity",
};
export function estimateCandidate(input: CandidateInput): { ok: true; totalCents: number; units: number; lines: { label: string; cents: number }[] } | { ok: false; reason: string } {
  try {
    if (![input.outboundEvents, input.inboundNotifications].every(nonnegative) || !wholeInRange(input.fanoutDestinations, 1, raw.max_monthly_units)) {
      return deny("Enter whole nonnegative event counts and at least one outbound destination.");
    }
    const outboundWeight = payloadCreditUnits(input.outboundPayloadBytes);
    const inboundWeight = payloadCreditUnits(input.inboundPayloadBytes);
    const exactUnits = BigInt(input.outboundEvents) * BigInt(input.fanoutDestinations) * BigInt(outboundWeight) + BigInt(input.inboundNotifications) * BigInt(inboundWeight);
    if (exactUnits > BigInt(raw.max_monthly_units)) return deny("Projected credit units exceed the proposed calculator limit. Capacity above this range requires review.");
    const units = Number(exactUnits);
    if (input.plan === "flex" && units > input.flexQuantity) {
      return deny("Projected credits exceed the selected Flex package. Choose a larger listed package or a different plan; no automatic charges.");
    }
    const quote = planningQuote({
      plan: input.plan,
      event_units: input.plan === "flex" ? input.flexQuantity : units,
      ...(input.plan === "custom" ? { workspace_projects: input.projects, retention_days: input.retentionDays, delivery_capacity_per_second: input.throughputPerSecond } : {}),
    });
    return { ok: true, totalCents: quote.amount_cents, units, lines: quote.line_items.map(line => ({ label: lineLabels[line.code], cents: line.amount_cents })) };
  } catch (error) {
    return { ok: false, reason: error instanceof Error ? error.message : "Unable to estimate this proposed configuration." };
  }
}
