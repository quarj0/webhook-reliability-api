import type { LegacyDeliverySnapshot, OpsOverviewSnapshot, PeriodDays } from "./ops-types";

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


const uuid = (value: unknown): boolean => typeof value === 'string' && value.length===36 &&
  /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i.test(value);
const bounded = (value: unknown): boolean => count(value) && (value as number) <= 100000;

/** The production report is intentionally only the retained authoritative Django slice. */
export function parseLegacyDelivery(value: unknown, days: PeriodDays): LegacyDeliverySnapshot {
  if (!obj(value) || value.days !== days || !dateTime(value.start) || !dateTime(value.as_of) ||
      value.window_basis !== 'accepted_at' ||
      value.coverage !== 'legacy_django_production_excluding_go_handoffs' ||
      !obj(value.go) || value.go.available !== false || value.go.report !== null ||
      !(value.failed_count === null ? value.failed_count_lower_bound === 100001 :
        bounded(value.failed_count) && value.failed_count_lower_bound === null) ||
      !(value.next_page === null || (count(value.next_page) && (value.next_page as number) >= 2 &&
        (value.next_page as number) <= 1000)) ||
      !Array.isArray(value.failed_deliveries) || value.failed_deliveries.length > 30 ||
      (typeof value.failed_count === 'number' && value.failed_deliveries.length > value.failed_count) ||
      !value.failed_deliveries.every(row => obj(row) &&
        ['eventId','workspaceId','projectId','destinationId'].every(key => uuid(row[key])) &&
        count(row.attempts) &&
        (row.httpStatus === null || (count(row.httpStatus) && (row.httpStatus as number) >= 100 &&
          (row.httpStatus as number) <= 599)) &&
        (row.lastAttemptAt === null || dateTime(row.lastAttemptAt)) &&
        typeof row.failure === 'string' && row.failure.length <= 200)) throw new Error('invalid_report');
  if (value.queue === null) {
    if (value.queue_lower_bound !== 100001) throw new Error('invalid_report');
  } else {
    const q = value.queue;
    if (value.queue_lower_bound !== null || !counts(q,['due','scheduled','delivering','expired']) ||
        !['due','scheduled','delivering','expired'].every(key => bounded(q[key])) ||
        (q.due as number)+(q.scheduled as number)+(q.delivering as number)>100000 ||
        (q.expired as number)>(q.delivering as number) ||
        !(q.due === 0 ? q.oldest_due_seconds === null : count(q.oldest_due_seconds))) {
      throw new Error('invalid_report');
    }
  }
  return value as unknown as LegacyDeliverySnapshot;
}

export async function fetchLegacyDelivery(days: PeriodDays, page: number, signal: AbortSignal): Promise<LegacyDeliverySnapshot> {
  const response = await fetch(`/api/delivery?days=${days}&page=${page}`, {
    method:'GET',credentials:'same-origin',cache:'no-store',redirect:'manual',signal,
    headers:{Accept:'application/json'},
  });
  if (response.status===401||response.status===403||response.type==='opaqueredirect'||
      (response.status>=300&&response.status<400)) throw new OperatorReportError(true);
  if (!response.ok) throw new OperatorReportError(false);
  return parseLegacyDelivery(await response.json(),days);
}
