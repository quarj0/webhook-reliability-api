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
