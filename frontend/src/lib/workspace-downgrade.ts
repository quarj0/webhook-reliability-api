/** Server-owned interim Team nonrenewal receipt. No browser inference of paid authority. */
const states = [
  "available", "nonrenewing", "retain_flex", "flex_reconciliation_required",
  "payment_pending", "contract_managed", "no_period_end", "reconciliation_pending",
  "current_free",
] as const;
type State = typeof states[number];
type Plan = "free" | "flex" | "team" | "custom";

export type WorkspaceDowngrade = {
  schema: "team-downgrade-v1";
  target_plan: "free";
  current_plan: Plan;
  state: State;
  paid_until: string | null;
  possible_go_wait_until: string | null;
};

function instant(value: unknown): value is string {
  if (typeof value !== "string" ||
      !/^\d{4}-\d{2}-\d{2}T(?:[01]\d|2[0-3]):[0-5]\d:[0-5]\d(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})$/.test(value) ||
      !Number.isFinite(Date.parse(value))) return false;
  const day = value.slice(0,10);
  const calendar = new Date(day + "T00:00:00Z");
  return Number.isFinite(calendar.valueOf()) && calendar.toISOString().slice(0,10) === day;
}

export function parseWorkspaceDowngrade(value: unknown): WorkspaceDowngrade | null {
  if (!value || typeof value !== "object" || Array.isArray(value)) return null;
  const v = value as Record<string, unknown>;
  if (v.schema !== "team-downgrade-v1" || v.target_plan !== "free" ||
      typeof v.current_plan !== "string" || !["free", "flex", "team", "custom"].includes(v.current_plan) ||
      typeof v.state !== "string" || !states.includes(v.state as State) ||
      (v.paid_until !== null && !instant(v.paid_until)) ||
      (v.possible_go_wait_until !== null && !instant(v.possible_go_wait_until))) return null;
  if (["available", "nonrenewing"].includes(String(v.state)) &&
      (v.current_plan !== "team" || !instant(v.paid_until))) return null;
  if (v.state === "reconciliation_pending" &&
      (v.current_plan !== "free" || !instant(v.possible_go_wait_until))) return null;
  if (instant(v.paid_until) && instant(v.possible_go_wait_until) &&
      Date.parse(v.possible_go_wait_until) <= Date.parse(v.paid_until)) return null;
  return {
    schema: "team-downgrade-v1", target_plan:"free", current_plan:v.current_plan as Plan,
    state:v.state as State, paid_until:v.paid_until as string | null,
    possible_go_wait_until:v.possible_go_wait_until as string | null,
  };
}
