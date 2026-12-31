// Public display only. An authenticated project checkout still supplies its own quote.
export const DEV_PRICING_HOST = "hookstride-dev.quarjoba.workers.dev";
// Mirrors apps/billing/usd_pricing.py for public dev display only.
// An authenticated sandbox quote is always authoritative at checkout.
export const DEV_USD_LIST_CENTS = { flex: 299, team: 1699 } as const;

export type PublicBillingCatalog = {
  schema_version: 1;
  currency: "GHS";
  free: { monthly_event_quota: number };
  team: { amount_minor: number; monthly_event_quota: number; period_days: 30 };
  flex: { amount_minor: number; credits_per_purchase: number };
};

function record(value: unknown): Record<string, unknown> | null {
  return typeof value === "object" && value !== null && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : null;
}

function positive(value: unknown): value is number {
  return typeof value === "number" && Number.isSafeInteger(value) && value > 0;
}

// Only the first-party relay adds display_basis; the backend parser never
// serializes it from the upstream response.
export function requestsDevUsdList(input: unknown): boolean {
  return record(input)?.display_basis === "dev-usd-sandbox";
}

export function parsePublicBillingCatalog(input: unknown): PublicBillingCatalog | null {
  const value = record(input);
  const free = record(value?.free);
  const team = record(value?.team);
  const flex = record(value?.flex);
  if (
    value?.schema_version !== 1 || value.currency !== "GHS" ||
    !positive(free?.monthly_event_quota) ||
    !positive(team?.amount_minor) || !positive(team?.monthly_event_quota) || team.period_days !== 30 ||
    !positive(flex?.amount_minor) || !positive(flex?.credits_per_purchase)
  ) {
    return null;
  }
  return {
    schema_version: 1,
    currency: "GHS",
    free: { monthly_event_quota: free.monthly_event_quota },
    team: { amount_minor: team.amount_minor, monthly_event_quota: team.monthly_event_quota, period_days: 30 },
    flex: { amount_minor: flex.amount_minor, credits_per_purchase: flex.credits_per_purchase },
  };
}

// Project only public list prices. Settlement details stay on the owner's quote.
export function parseUsdCatalog(input: unknown) {
  const value = record(input);
  const free = record(value?.free);
  const team = record(value?.team);
  if (value?.schema_version !== 2 || value.currency !== "USD" || value.settlement_currency !== "GHS" ||
      !positive(free?.monthly_event_quota) || !positive(team?.amount_minor) ||
      !positive(team?.monthly_event_quota) || team.period_days !== 30 ||
      !Array.isArray(value.flex_packs) || value.flex_packs.length !== 4) return null;
  const packs: { amount_minor: number; credits_per_purchase: number }[] = [];
  for (const item of value.flex_packs) {
    const pack = record(item);
    if (!positive(pack?.amount_minor) || !positive(pack?.credits_per_purchase) ||
        pack.credits_per_purchase !== [25000, 100000, 250000, 1000000][packs.length]) return null;
    packs.push({ amount_minor: pack.amount_minor, credits_per_purchase: pack.credits_per_purchase });
  }
  return {
    schema_version: 2, currency: "USD", settlement_currency: "GHS",
    free: { monthly_event_quota: free.monthly_event_quota },
    team: { amount_minor: team.amount_minor, monthly_event_quota: team.monthly_event_quota, period_days: 30 },
    flex_packs: packs,
  };
}
