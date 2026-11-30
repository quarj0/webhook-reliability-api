export function includedAlertLimit(value: unknown, max: unknown): number | null {
  return typeof value === "number" && Number.isInteger(value) && value >= 1 &&
    max === 5 && value <= max ? value : null;
}

export function alertLimitConfirmed(value: unknown, requested: number): boolean {
  if (!value || typeof value !== "object" || Array.isArray(value)) return false;
  const state = value as Record<string, unknown>;
  return includedAlertLimit(state.alerts_per_hour, state.max_alerts_per_hour) === requested;
}
