import { publicAccountId } from './account-profile';

const uuid = /^[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$/i;
const roles = new Set(['owner', 'admin', 'developer', 'contributor', 'viewer']);
const plans = new Set(['free', 'flex', 'team', 'custom']);
const record = (value: unknown): value is Record<string, unknown> =>
  !!value && typeof value === 'object' && !Array.isArray(value);

export type AnalyticsProject = {
  id: string;
  accountId: string;
  name: string;
  workspace: string;
  role: string;
  plan: string | null;
  retention?: number;
  included: boolean | null;
};

export type AnalyticsInventory = { actor: string; projects: AnalyticsProject[] };

// Only use the fresh authenticated inventory. No persisted preview projects,
// browser-local billing state, or numeric legacy account IDs can select live data.
export function parseAnalyticsInventory(value: unknown): AnalyticsInventory | null {
  if (!record(value) || !Array.isArray(value.projects) || !Array.isArray(value.memberships)) return null;
  const actor = publicAccountId(value.user);
  if (!actor) return null;
  const memberships = new Map<string, string>();
  for (const row of value.memberships) {
    if (!record(row) || typeof row.account_id !== 'string' || !uuid.test(row.account_id) ||
      memberships.has(row.account_id) || typeof row.account_name !== 'string') return null;
    memberships.set(row.account_id, row.account_name);
  }
  const projects: AnalyticsProject[] = [];
  const seen = new Set<string>();
  for (const row of value.projects) {
    if (!record(row) || typeof row.id !== 'string' || !uuid.test(row.id) || seen.has(row.id) ||
      typeof row.account_id !== 'string' || !memberships.has(row.account_id) ||
      row.environment !== 'production' || row.is_active !== true ||
      typeof row.name !== 'string' || typeof row.role !== 'string') return null;
    seen.add(row.id);
    if (!roles.has(row.role)) continue;
    const catalog = row.workspace_plan_features;
    const plan = record(catalog) && catalog.version === 1 && typeof catalog.plan === 'string' && plans.has(catalog.plan) ? catalog.plan : null;
    const entitlement = record(catalog) && record(catalog.included) ? catalog.included.advanced_analytics : null;
    const included = plan && typeof entitlement === 'boolean' ? entitlement : null;
    projects.push({id: row.id, accountId: row.account_id, name: row.name,
      workspace: memberships.get(row.account_id)!, role: row.role, plan, included,
      retention: record(catalog) && typeof catalog.retention_days === "number" ? catalog.retention_days : undefined});
  }
  return { actor, projects };
}
