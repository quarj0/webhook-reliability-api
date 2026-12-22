export type SidebarAllowance = {
  allowance_window?: unknown;
  workspace_monthly_events?: unknown;
  events_used?: unknown;
  event_quota?: unknown;
  flex_credits_remaining?: unknown;
  team_periods?: unknown;
};

export function validUnits(value: unknown): value is number {
  return typeof value === "number" && Number.isSafeInteger(value) && value >= 0;
}

export function allowanceUsed(value: SidebarAllowance | null | undefined): number | null {
  if (!value) return null;
  if (value.allowance_window === "calendar_month")
    return validUnits(value.workspace_monthly_events) ? value.workspace_monthly_events : null;
  // Monthly counters are not prepaid-period usage. Only use periods that
  // account for the entire displayed allowance.
  if (value.allowance_window === "prepaid_period" && Array.isArray(value.team_periods) && value.team_periods.length) {
    let cap = 0, used = 0;
    for (const period of value.team_periods) {
      if (!validUnits(period?.limit) || !validUnits(period?.used)) return null;
      cap += period.limit;
      used += period.used;
    }
    return validUnits(used) && validUnits(cap) && cap === value.event_quota ? used : null;
  }
  // Older signed usage readers may supply an explicit used counter.
  return value.allowance_window === undefined && validUnits(value.events_used) ? value.events_used : null;
}
