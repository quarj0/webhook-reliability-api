import type { OpsOverviewSnapshot, PeriodDays } from "./ops-types";

type RecordValue = Record<string, unknown>;
const obj = (value: unknown): value is RecordValue => typeof value === 'object' && value !== null && !Array.isArray(value);
const count = (value: unknown): boolean => typeof value === 'number' && Number.isSafeInteger(value) && value >= 0;
const counts = (value: unknown, names: string[]): value is RecordValue => obj(value) && names.every(name => count(value[name]));
const dateTime = (value: unknown): boolean => typeof value === 'string' && Number.isFinite(Date.parse(value));

/** Validate the existing production operator aggregate contract. No defaults or fixture fallback. */
export function parseOverview(value: unknown, days: PeriodDays): OpsOverviewSnapshot {
  if (!obj(value) || value.days !== days || !dateTime(value.start) || !dateTime(value.as_of) ||
      !count(value.retention_days) || !count(value.test_workspaces_excluded) ||
      !counts(value.growth, ['signups','new_workspaces','active_workspaces','activated_workspaces']) ||
      !counts(value.billing, ['charges_minor','refunds_minor','refunds_for_review','team_expiring','flex_remaining']) ||
      !counts(value.support, ['open','urgent']) ||
      !counts(value.delivery, ['accepted','delivered','failed','recovered','waiting'])) throw new Error('invalid_report');
  const delivery = value.delivery;
  const rate = delivery.success_rate;
  if (!(rate === null || (typeof rate === 'number' && Number.isFinite(rate) && rate >= 0 && rate <= 100)) ||
      !counts(delivery.queue, ['due','scheduled','delivering','expired']) ||
      !(delivery.queue.oldest_due_seconds === null || count(delivery.queue.oldest_due_seconds)) ||
      !Array.isArray(delivery.daily) || delivery.daily.length !== days ||
      !delivery.daily.every(row => counts(row, ['accepted','delivered','failed','recovered']) &&
        typeof row.date === 'string' && /^\d{4}-\d{2}-\d{2}$/.test(row.date) && dateTime(`${row.date}T00:00:00Z`))) throw new Error('invalid_report');
  if (!obj(value.operations) || !obj(value.operations.service) || !obj(value.operations.backup)) throw new Error('invalid_report');
  const {service,backup} = value.operations;
  if (!['operational','degraded','unavailable'].includes(String(service.state)) || !obj(service.checks) ||
      !['database','cache','delivery_pipeline'].every(key => service.checks && (typeof (service.checks as RecordValue)[key] === 'boolean' || (service.checks as RecordValue)[key] == null)) ||
      !['verified','overdue','unknown','unavailable'].includes(String(backup.state)) ||
      !(backup.verified_at === null || dateTime(backup.verified_at))) throw new Error('invalid_report');
  if (['verified','overdue'].includes(String(backup.state)) && backup.verified_at === null) throw new Error('invalid_report');
  return value as unknown as OpsOverviewSnapshot;
}

export class OperatorReportError extends Error {
  readonly accessDenied: boolean;
  constructor(accessDenied: boolean) { super(accessDenied ? 'Access not verified. Sign in again through Cloudflare Access.' : 'Production report unavailable. Retry or open the live staff console.'); this.accessDenied = accessDenied; }
}

export async function fetchOverview(days: PeriodDays, signal: AbortSignal): Promise<OpsOverviewSnapshot> {
  const response = await fetch(`/api/overview?days=${days}`, {
    credentials:'same-origin', cache:'no-store', redirect:'manual', signal, headers:{Accept:'application/json'},
  });
  if (response.status === 401 || response.status === 403 || response.type === 'opaqueredirect' || (response.status >= 300 && response.status < 400)) throw new OperatorReportError(true);
  if (!response.ok) throw new OperatorReportError(false);
  return parseOverview(await response.json(), days);
}
