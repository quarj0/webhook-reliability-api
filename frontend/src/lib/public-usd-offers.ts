export type PublicUsdOffers = {
  schema_version: 1;
  list_currency: "USD";
  settlement_currency: "GHS";
  free: { monthly_event_quota: number };
  flex: { first_bundle_minor: number; additional_bundle_minor: number; credits_per_bundle: number };
  team: { amount_minor: number; period_days: 30; event_quota: number };
};

function object(value: unknown): Record<string, unknown> | null {
  return value && typeof value === "object" && !Array.isArray(value)
    ? value as Record<string, unknown> : null;
}

function positiveInt(value: unknown): value is number {
  return typeof value === "number" && Number.isSafeInteger(value) && value > 0 &&
    value <= 2_147_483_647;
}

export function parsePublicUsdOffers(value: unknown): PublicUsdOffers | null {
  const catalog = object(value);
  const free = object(catalog?.free);
  const flex = object(catalog?.flex);
  const team = object(catalog?.team);
  if (catalog?.schema_version !== 1 || catalog.list_currency !== "USD" ||
      catalog.settlement_currency !== "GHS" ||
      !positiveInt(free?.monthly_event_quota) ||
      !positiveInt(flex?.first_bundle_minor) || !positiveInt(flex?.additional_bundle_minor) ||
      !positiveInt(flex?.credits_per_bundle) || !positiveInt(team?.event_quota) ||
      !positiveInt(team?.amount_minor) || team.period_days !== 30) return null;

  return {
    schema_version: 1,
    list_currency: "USD",
    settlement_currency: "GHS",
    free: { monthly_event_quota: free.monthly_event_quota },
    flex: { first_bundle_minor: flex.first_bundle_minor, additional_bundle_minor: flex.additional_bundle_minor,
      credits_per_bundle: flex.credits_per_bundle },
    team: { amount_minor: team.amount_minor, period_days: 30, event_quota: team.event_quota },
  };
}
