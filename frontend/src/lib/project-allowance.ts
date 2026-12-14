export type ProjectAllowance = {
  plan: "free" | "team" | "flex";
  active_projects: number;
  active_project_limit: number | null;
  remaining_project_slots: number | null;
};

export function parseProjectAllowance(value: unknown): ProjectAllowance | null {
  if (!value || typeof value !== "object" || Array.isArray(value)) return null;
  const v = value as Record<string, unknown>;
  const active = v.active_projects;
  const limit = v.active_project_limit;
  const remaining = v.remaining_project_slots;
  if (v.plan !== "free" && v.plan !== "team" && v.plan !== "flex") return null;
  if (typeof active !== "number" || !Number.isSafeInteger(active) || active < 0) return null;
  if (v.plan === "free" && limit !== 1) return null;
  if (limit === null) {
    if (remaining !== null) return null;
  } else if (typeof limit !== "number" || !Number.isSafeInteger(limit) || limit < 1 ||
    remaining !== Math.max(0, limit - active)) return null;
  return { plan: v.plan, active_projects: active, active_project_limit: limit,
    remaining_project_slots: remaining as number | null };
}

export function projectAllowanceText(allowance: ProjectAllowance): string {
  const active = allowance.active_projects;
  const limit = allowance.active_project_limit;
  if (limit === null) return active + " active " + (active === 1 ? "project" : "projects");
  if (active > limit) return active + " of " + limit + " active projects · Above current limit";
  return active + " of " + limit + " active projects · " + allowance.remaining_project_slots + " slots remaining";
}

/** Use the same effective selection for display and submission after a refresh. */
export function selectedWorkspace<T extends { account_id: string }>(workspaces: readonly T[], preferred: string): T | undefined {
  return workspaces.find(workspace => workspace.account_id === preferred) ?? workspaces[0];
}
