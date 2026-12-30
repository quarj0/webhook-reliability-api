import type { Usage } from "@/lib/types";

export type WorkspaceAllowance = NonNullable<Usage["allowance"]>;

const count = (value: unknown): value is number =>
  typeof value === "number" && Number.isSafeInteger(value) && value >= 0;
const nullableCount = (value: unknown): value is number | null => value === null || count(value);
const time = (value: unknown): value is string => typeof value === "string" &&
  /(?:Z|[+-]\d{2}:\d{2})$/.test(value) && Number.isFinite(Date.parse(value));

export function parseWorkspaceAllowance(value: unknown): WorkspaceAllowance | undefined {
  if (!value || typeof value !== "object" || Array.isArray(value)) return undefined;
  const v = value as Record<string, unknown>;
  if ((v.allowance_type !== "monthly" && v.allowance_type !== "credits") ||
      typeof v.effective_plan !== "string" || !/^[a-z][a-z0-9_-]{0,31}$/.test(v.effective_plan) ||
      !nullableCount(v.event_quota) || !nullableCount(v.events_remaining) ||
      !nullableCount(v.flex_credits_remaining)) return undefined;
  if (v.allowance_window !== undefined &&
      !["prepaid_period", "calendar_month", "credits"].includes(String(v.allowance_window))) return undefined;
  if (v.workspace_monthly_events !== undefined && !count(v.workspace_monthly_events)) return undefined;
  if (v.team_periods !== undefined && (!Array.isArray(v.team_periods) || !v.team_periods.every(p =>
    p && typeof p === "object" && time(p.start) && time(p.end) &&
    Date.parse(p.start) < Date.parse(p.end) && nullableCount(p.limit) &&
    count(p.used) && nullableCount(p.remaining)))) return undefined;
  if (v.allowance_window === "prepaid_period" && !Array.isArray(v.team_periods)) return undefined;
  const result: WorkspaceAllowance = {
    allowance_type: v.allowance_type, effective_plan: v.effective_plan,
    event_quota: v.event_quota, events_remaining: v.events_remaining,
    flex_credits_remaining: v.flex_credits_remaining,
  };
  if (v.allowance_window !== undefined) result.allowance_window = v.allowance_window as WorkspaceAllowance["allowance_window"];
  if (count(v.workspace_monthly_events)) result.workspace_monthly_events = v.workspace_monthly_events;
  if (Array.isArray(v.team_periods)) result.team_periods = v.team_periods.map(p => ({
    start: p.start, end: p.end, limit: p.limit, used: p.used, remaining: p.remaining,
  }));
  const accounting = ["workspace_events_accepted", "workspace_go_events_reconciled", "workspace_go_events_reserved"] as const;
  // Older deployments omit all three fields. Partial or inconsistent new
  // accounting is unavailable rather than treated as a zero balance.
  if (accounting.some(key => Object.prototype.hasOwnProperty.call(v, key))) {
    const accepted = v.workspace_events_accepted, reconciled = v.workspace_go_events_reconciled,
      reserved = v.workspace_go_events_reserved;
    if (!count(accepted) || !count(reconciled) || !count(reserved) || reconciled > accepted) return undefined;
    result.workspace_events_accepted = accepted;
    result.workspace_go_events_reconciled = reconciled;
    result.workspace_go_events_reserved = reserved;
  }
  if (Object.prototype.hasOwnProperty.call(v, "workspace_go_usage_observed_at")) {
    if (v.workspace_go_usage_observed_at !== null && !time(v.workspace_go_usage_observed_at)) return undefined;
    result.workspace_go_usage_observed_at = v.workspace_go_usage_observed_at as string | null;
  }
  if (Object.prototype.hasOwnProperty.call(v, "workspace_allowance_observation_version")) {
    if (v.workspace_allowance_observation_version !== 1 ||
        !(v.workspace_allowance_live === null || typeof v.workspace_allowance_live === "boolean") ||
        !(v.workspace_allowance_observation_basis === null ||
          (typeof v.workspace_allowance_observation_basis === "string" && /^[0-9a-f]{64}$/.test(v.workspace_allowance_observation_basis))) ||
        !nullableCount(v.workspace_flex_credits_remaining) ||
        (v.workspace_allowance_calendar_used !== undefined && !count(v.workspace_allowance_calendar_used))) return undefined;
    result.workspace_allowance_observation_version = 1;
    result.workspace_allowance_live = v.workspace_allowance_live;
    result.workspace_allowance_observation_basis = v.workspace_allowance_observation_basis;
    result.workspace_flex_credits_remaining = v.workspace_flex_credits_remaining;
    if (count(v.workspace_allowance_calendar_used)) result.workspace_allowance_calendar_used = v.workspace_allowance_calendar_used;
  }
  return result;
}

export async function loadBillingAllowance(
  billing: object,
  legacy: (signal: AbortSignal) => Promise<Response>,
  timeoutMs = 2500,
): Promise<WorkspaceAllowance | undefined> {
  // Do not mix two snapshots or hide invalid current accounting with legacy data.
  if (Object.prototype.hasOwnProperty.call(billing, "workspace_allowance"))
    return parseWorkspaceAllowance((billing as { workspace_allowance?: unknown }).workspace_allowance);
  const controller = new AbortController();
  let timer: ReturnType<typeof setTimeout> | undefined;
  try {
    const deadline = new Promise<undefined>(resolve => {
      timer = setTimeout(() => { resolve(undefined); controller.abort(); }, timeoutMs);
    });
    const read = Promise.resolve().then(() => legacy(controller.signal))
      .then(async response => response.ok ? parseWorkspaceAllowance((await response.json())?.allowance) : undefined)
      .catch(() => undefined);
    return await Promise.race([deadline, read]);
  } finally {
    if (timer !== undefined) clearTimeout(timer);
  }
}

/** Calendar-month allowances use UTC regardless of the viewer's time zone. */
export function nextUtcMonth(now: number): number {
  const date = new Date(now);
  return Date.UTC(date.getUTCFullYear(), date.getUTCMonth() + 1, 1);
}

export function formatAllowanceCountdown(deadline: number, now: number): string {
  const remaining = deadline - now;
  if (!Number.isFinite(remaining) || remaining <= 0) return "due now";
  const minutes = Math.floor(remaining / 60_000);
  if (minutes < 1) return "in less than a minute";
  const days = Math.floor(minutes / 1440);
  const hours = Math.floor((minutes % 1440) / 60);
  const mins = minutes % 60;
  const parts = [
    days ? days + (days === 1 ? " day" : " days") : "",
    hours ? hours + (hours === 1 ? " hr" : " hrs") : "",
    !days && mins ? mins + (mins === 1 ? " min" : " mins") : "",
  ].filter(Boolean);
  return "in " + parts.join(" ");
}
