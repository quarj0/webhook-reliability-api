export const statuses = ["pending", "sending", "sent", "suppressed", "exhausted"] as const;
type Counts = Record<typeof statuses[number], number>;
export type NotificationActivity = {start: string; end: string; totals: Counts; by_kind: {failure: Counts; recovery: Counts}; hours: {start: string; counts: Counts}[]};
const object = (v: unknown): v is Record<string, unknown> => !!v && typeof v === "object" && !Array.isArray(v);
function counts(value: unknown): Counts | null {
  if (!object(value)) return null;
  const out = {} as Counts;
  for (const key of statuses) {
    const n = value[key];
    if (typeof n !== "number" || !Number.isSafeInteger(n) || n < 0) return null;
    out[key] = n;
  }
  return out;
}
export function parseNotificationActivity(value: unknown): NotificationActivity | null {
  if (!object(value) || typeof value.start !== "string" || typeof value.end !== "string" || !object(value.by_kind) || !Array.isArray(value.hours) || value.hours.length !== 24) return null;
  const start = Date.parse(value.start), end = Date.parse(value.end);
  if (!Number.isFinite(start) || start % 3600000 !== 0 || end - start !== 86400000) return null;
  const totals = counts(value.totals), failure = counts(value.by_kind.failure), recovery = counts(value.by_kind.recovery);
  if (!totals || !failure || !recovery) return null;
  const hours: NotificationActivity["hours"] = [];
  for (const [i, hour] of value.hours.entries()) {
    if (!object(hour) || typeof hour.start !== "string" || Date.parse(hour.start) !== start + i * 3600000) return null;
    const row = counts(hour.counts);
    if (!row) return null;
    hours.push({start: hour.start, counts: row});
  }
  for (const key of statuses) if (failure[key] + recovery[key] !== totals[key] || hours.reduce((sum, hour) => sum + hour.counts[key], 0) !== totals[key]) return null;
  return {start: value.start, end: value.end, totals, by_kind: {failure, recovery}, hours};
}

const recentTypes = ["delivery_failed", "delivery_recovered", "circuit_opened", "circuit_closed"] as const;
const recentChannels = ["email", "webhook", "slack", "discord", "teams", "pagerduty"] as const;
export type RecentAlert = {
  id: string;
  type: typeof recentTypes[number];
  channel: typeof recentChannels[number] | null;
  status: typeof statuses[number];
  created_at: string;
  sent_at: string | null;
};
const alertId = /^[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$/i;
const instant = /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?(?:Z|[+-]\d{2}:\d{2})$/;
const isInstant = (value: unknown): value is string =>
  typeof value === "string" && instant.test(value) && Number.isFinite(Date.parse(value));

export function parseRecentAlerts(value: unknown): RecentAlert[] | null {
  if (!object(value) || !Array.isArray(value.rows) || value.rows.length > 20) return null;
  const found = new Set<string>();
  const rows: RecentAlert[] = [];
  let latest = Number.POSITIVE_INFINITY;
  for (const row of value.rows) {
    if (!object(row) || typeof row.id !== "string" || !alertId.test(row.id) ||
        !isInstant(row.created_at) || (row.sent_at !== null && !isInstant(row.sent_at))) return null;
    const id = row.id.toLowerCase();
    const created = Date.parse(row.created_at);
    const type = recentTypes.find(item => item === row.type);
    const channel = row.channel === null ? null : recentChannels.find(item => item === row.channel);
    const status = statuses.find(item => item === row.status);
    if (found.has(id) || created > latest || !type || channel === undefined || !status) return null;
    found.add(id);
    latest = created;
    rows.push({ id, type, channel, status, created_at: row.created_at, sent_at: row.sent_at });
  }
  return rows;
}
