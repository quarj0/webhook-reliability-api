export type PublicUsdOffers = {
  schema_version: 1;
  list_currency: "USD";
  settlement_currency: "GHS";
  flex: { first_bundle_minor: number; additional_bundle_minor: number };
  team: { amount_minor: number; period_days: 30 };
};

function object(value: unknown): Record<string, unknown> | null {
  return value && typeof value === "object" && !Array.isArray(value)
    ? value as Record<string, unknown> : null;
}

function minorAmount(value: unknown): value is number {
  return typeof value === "number" && Number.isSafeInteger(value) && value > 0 &&
    value <= 2_147_483_647;
}

export function parsePublicUsdOffers(value: unknown): PublicUsdOffers | null {
  const catalog = object(value);
  const flex = object(catalog?.flex);
  const team = object(catalog?.team);
  if (catalog?.schema_version !== 1 || catalog.list_currency !== "USD" ||
      catalog.settlement_currency !== "GHS" ||
      !minorAmount(flex?.first_bundle_minor) || !minorAmount(flex?.additional_bundle_minor) ||
      !minorAmount(team?.amount_minor) || team.period_days !== 30) return null;

  return {
    schema_version: 1,
    list_currency: "USD",
    settlement_currency: "GHS",
    flex: { first_bundle_minor: flex.first_bundle_minor, additional_bundle_minor: flex.additional_bundle_minor },
    team: { amount_minor: team.amount_minor, period_days: 30 },
  };
}
