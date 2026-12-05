const STAGING_FRONTEND_HOST = "hookstride-dev.quarjoba.workers.dev";
const STAGING_BACKEND = "https://api-dev.hookstride.com";

function object(value: unknown): Record<string, unknown> | null {
  return value && typeof value === "object" && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : null;
}

function positiveInteger(value: unknown): value is number {
  return typeof value === "number" && Number.isSafeInteger(value) && value > 0;
}

export function visibleStagingBillingPreview(
  value: unknown,
  host: string | null,
  backend: string | undefined,
) {
  if (
    host?.toLowerCase() !== STAGING_FRONTEND_HOST ||
    (backend !== STAGING_BACKEND && backend !== STAGING_BACKEND + "/")
  ) {
    return null;
  }
  const preview = object(value);
  const offers = object(preview?.offers);
  const team = object(offers?.team);
  const flex = object(offers?.flex);
  if (
    preview?.mode !== "preview_only" ||
    !positiveInteger(preview.default_event_quota) ||
    team?.currency !== "GHS" ||
    team.billing_kind !== "period" ||
    !positiveInteger(team.amount_minor) ||
    !positiveInteger(team.monthly_event_quota) ||
    flex?.currency !== "GHS" ||
    flex.billing_kind !== "credits" ||
    !positiveInteger(flex.amount_minor) ||
    !positiveInteger(flex.credits_per_purchase)
  ) {
    return null;
  }
  return {
    freeUnits: preview.default_event_quota,
    teamMinor: team.amount_minor,
    teamUnits: team.monthly_event_quota,
    flexMinor: flex.amount_minor,
    flexCredits: flex.credits_per_purchase,
  };
}
