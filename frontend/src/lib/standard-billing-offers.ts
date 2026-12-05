// Standard public catalog; authenticated checkout always quotes its active API catalog.
export const standardBillingOffers = {
  free: { eventUnits: 50_000 },
  team: { amount: 199, eventUnits: 250_000 },
  flex: { amount: 30, eventCredits: 25_000 },
} as const;

export const PLAN_COMPARISON_ID = "plan-comparison";
export const PLAN_COMPARISON_HREF = "/#" + PLAN_COMPARISON_ID;
