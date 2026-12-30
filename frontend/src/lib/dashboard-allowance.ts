export type SidebarAllowance = {
  allowance_window?: unknown;
  workspace_monthly_events?: unknown;
  workspace_allowance_calendar_used?: unknown;
  workspace_flex_credits_remaining?: unknown;
  workspace_allowance_observation_version?: unknown;
  workspace_go_usage_observed_at?: unknown;
  workspace_allowance_live?: unknown;
  workspace_go_events_reserved?: unknown;
  events_used?: unknown;
  event_quota?: unknown;
  events_remaining?: unknown;
  flex_credits_remaining?: unknown;
  team_periods?: unknown;
};

export function validUnits(value: unknown): value is number {
  return typeof value === "number" && Number.isSafeInteger(value) && value >= 0;
}

export function allowanceUsed(value: SidebarAllowance | null | undefined): number | null {
  if (!value) return null;
  if (value.allowance_window === "calendar_month") {
    if (value.workspace_allowance_observation_version === 1 && value.workspace_allowance_calendar_used !== undefined)
      return validUnits(value.workspace_allowance_calendar_used) ? value.workspace_allowance_calendar_used : null;
    return validUnits(value.workspace_monthly_events) ? value.workspace_monthly_events : null;
  }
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


export function flexBalance(value: SidebarAllowance | null | undefined): number | null {
  if (!value) return null;
  const balance = value.workspace_allowance_observation_version === 1
    ? value.workspace_flex_credits_remaining : value.flex_credits_remaining;
  return validUnits(balance) ? balance : null;
}


/** Preserve the reserve API contract; dashboard remaining is displayed
 * monthly capacity minus verified use, not source-only spendable credits. */
export function allowanceRemaining(value: SidebarAllowance | null | undefined): number | null {
  if (!value) return null;
  if (value.workspace_allowance_observation_version === 1) {
    const used = allowanceUsed(value);
    return used !== null && validUnits(value.event_quota) ? Math.max(0,value.event_quota-used) : null;
  }
  return validUnits(value.events_remaining) ? value.events_remaining : null;
}
