export const statuses = ["pending", "sending", "sent", "suppressed", "exhausted"] as const;
type Counts = Record<typeof statuses[number], number>;
export const activityChannels = ["email", "slack", "webhook", "unknown"] as const;
type ChannelCounts = Record<typeof activityChannels[number], Counts>;
type NotificationHistoryRow = {
  id: string; kind: "failure" | "recovery"; channel: typeof activityChannels[number];
  status: typeof statuses[number]; attempts: number; created_at: string; sent_at: string | null;
};
type NotificationHistory = {items: NotificationHistoryRow[]; has_more: boolean};
export type NotificationActivity = {start: string; end: string; totals: Counts; by_kind: {failure: Counts; recovery: Counts}; hours: {start: string; counts: Counts}[]; by_channel?: ChannelCounts; recent?: NotificationHistory};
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
  let by_channel: ChannelCounts | undefined;
  if (Object.hasOwn(value, "by_channel")) {
    const input = value.by_channel;
    if (!object(input)) return null;
    const channels = {} as ChannelCounts;
    for (const channel of activityChannels) {
      const row = counts(input[channel]);
      if (!row) return null;
      channels[channel] = row;
    }
    for (const status of statuses) {
      let remaining = totals[status];
      for (const channel of activityChannels) {
        if (channels[channel][status] > remaining) return null;
        remaining -= channels[channel][status];
      }
      if (remaining !== 0) return null;
    }
    by_channel = channels;
  }
  let recent: NotificationHistory | undefined;
  if (Object.hasOwn(value, "recent")) {
    const raw = value.recent;
    if (!object(raw) || typeof raw.has_more !== "boolean" || !Array.isArray(raw.items)
        || raw.items.length > 25 || (raw.has_more && raw.items.length !== 25)) return null;
    const items: NotificationHistoryRow[] = [];
    const seen = new Set<string>();
    let previous = end;
    for (const row of raw.items) {
      if (!object(row) || typeof row.id !== "string"
          || !/^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i.test(row.id)
          || seen.has(row.id) || (row.kind !== "failure" && row.kind !== "recovery")
          || !activityChannels.includes(row.channel as typeof activityChannels[number])
          || !statuses.includes(row.status as typeof statuses[number])
          || typeof row.attempts !== "number" || !Number.isSafeInteger(row.attempts)
          || row.attempts < 0 || row.attempts > 65535
          || typeof row.created_at !== "string") return null;
      const created = Date.parse(row.created_at);
      if (!Number.isFinite(created) || created < start || created >= end || created > previous) return null;
      if (row.sent_at !== null && (typeof row.sent_at !== "string"
          || !Number.isFinite(Date.parse(row.sent_at)) || Date.parse(row.sent_at) < created)) return null;
      previous = created;
      seen.add(row.id);
      items.push({id: row.id, kind: row.kind, channel: row.channel as NotificationHistoryRow["channel"],
        status: row.status as NotificationHistoryRow["status"], attempts: row.attempts,
        created_at: row.created_at, sent_at: row.sent_at as string | null});
    }
    recent = {items, has_more: raw.has_more};
  }
  return {start: value.start, end: value.end, totals, by_kind: {failure, recovery}, hours,
    ...(by_channel ? {by_channel} : {}), ...(recent ? {recent} : {})};
}
