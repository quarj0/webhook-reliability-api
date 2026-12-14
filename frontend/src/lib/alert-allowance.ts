export function includedAlertLimit(value: unknown, max: unknown): number | null {
  return typeof value === "number" && Number.isInteger(value) && value >= 1 &&
    (max === 1 || max === 5) && value <= max ? value : null;
}

export function alertLimitConfirmed(value: unknown, requested: number): boolean {
  if (!value || typeof value !== "object" || Array.isArray(value)) return false;
  const state = value as Record<string, unknown>;
  return includedAlertLimit(state.alerts_per_hour, state.max_alerts_per_hour) === requested;
}

export type WorkspaceNotificationBudget = {
  hour_limit: number | null;
  hour_reserved: number;
  month_limit: number | null;
  month_reserved: number;
  hour_start: string;
  month_start: string;
};

export function parseWorkspaceNotificationBudget(value: unknown): WorkspaceNotificationBudget | null {
  if (!value || typeof value !== "object" || Array.isArray(value)) return null;
  const v = value as Record<string, unknown>;
  const count = (n: unknown): n is number => typeof n === "number" && Number.isSafeInteger(n) && n >= 0;
  const limit = (n: unknown): n is number | null => n === null || count(n);
  if (!limit(v.hour_limit) || !limit(v.month_limit) || !count(v.hour_reserved) || !count(v.month_reserved) ||
      (v.hour_limit === null && v.month_limit === null) || v.month_reserved < v.hour_reserved ||
      typeof v.hour_start !== "string" || typeof v.month_start !== "string" ||
      !Number.isFinite(Date.parse(v.hour_start)) || !Number.isFinite(Date.parse(v.month_start)) ||
      Date.parse(v.month_start) > Date.parse(v.hour_start)) return null;
  return { hour_limit: v.hour_limit, hour_reserved: v.hour_reserved, month_limit: v.month_limit,
    month_reserved: v.month_reserved, hour_start: v.hour_start, month_start: v.month_start };
}
