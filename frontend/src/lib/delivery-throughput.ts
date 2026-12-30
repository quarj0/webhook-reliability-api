// Independent chart contract; the existing delivery-metrics KPI contract is unchanged.
type DayWindow = `${number}d`;
export type ThroughputWindow = "1h" | "24h" | DayWindow;
export const throughputWindows: Record<ThroughputWindow, {seconds:number; buckets:number}> = {
  "1h": { seconds: 600, buckets: 6 },
  "24h": { seconds: 14400, buckets: 6 },
  "7d": { seconds: 86400, buckets: 7 },
};
for (let days = 8; days <= 360; days++) {
  throughputWindows[`${days}d`] = { seconds: days * 14400, buckets: 6 };
}

export function historyRanges(plan: string | null, retention?: number): ThroughputWindow[] {
  const maximum = plan === "team" ? 90 : plan === "flex" ? 30 : plan === "custom" ? 360 : 7;
  const days = retention && Number.isInteger(retention) && retention >= 7 && retention <= maximum
    ? retention : plan === "custom" ? 7 : maximum;
  const ranges: ThroughputWindow[] = ["1h", "24h"];
  for (const d of new Set([7, 30, 90, days])) {
    if (d <= days) ranges.push(`${d}d`);
  }
  return ranges;
}

const fields = ["delivered", "retried", "failed"] as const;
type Bucket = { start: string; delivered: number; retried: number; failed: number };
type Snapshot = { project: string; window: ThroughputWindow; start: string; end: string; buckets: Bucket[] };
const isRecord = (value: unknown): value is Record<string, unknown> =>
  !!value && typeof value === "object" && !Array.isArray(value);

export function isThroughputWindow(value: unknown): value is ThroughputWindow {
  return typeof value === "string" && Object.hasOwn(throughputWindows, value);
}

export function validateThroughput(value: unknown, project: string, window: ThroughputWindow): Snapshot | null {
  if (!isRecord(value) || value.project !== project || value.window !== window ||
      typeof value.start !== "string" || typeof value.end !== "string" || !Array.isArray(value.buckets)) return null;
  const config = throughputWindows[window];
  const start = Date.parse(value.start);
  const step = config.seconds * 1000;
  if (!Number.isFinite(start) || Date.parse(value.end) !== start + step * config.buckets ||
      value.buckets.length !== config.buckets) return null;
  const buckets: Bucket[] = [];
  for (const item of value.buckets) {
    if (!isRecord(item) || typeof item.start !== "string" ||
        Date.parse(item.start) !== start + buckets.length * step ||
        !fields.every(key => typeof item[key] === "number" && Number.isSafeInteger(item[key]) && Number(item[key]) >= 0)) return null;
    buckets.push({ start: item.start, delivered: Number(item.delivered), retried: Number(item.retried), failed: Number(item.failed) });
  }
  return { project, window, start: value.start, end: value.end, buckets };
}

export function throughputSeries(snapshot: Snapshot) {
  const { window, buckets } = snapshot;
  const { seconds } = throughputWindows[window];
  return buckets.map((bucket, index) => {
    const remaining = (buckets.length - index - 1) * seconds;
    const label = !remaining ? "Now" : window === "1h"
      ? `-${remaining / 60}m` : window === "24h" ? `-${remaining / 3600}h` : `-${Number((remaining / 86400).toFixed(1))}d`;
    return { label, delivered: bucket.delivered, retried: bucket.retried, failed: bucket.failed };
  });
}
