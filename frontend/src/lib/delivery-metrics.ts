export type DeliveryQueue = {
  blocked_credentials?: number;
  pending: number;
  due_pending: number;
  scheduled_pending: number;
  delivering: number;
  active_leases: number;
  expired_leases: number;
  oldest_pending_age_seconds: number | null;
  oldest_due_wait_seconds: number | null;
  oldest_expired_lease_age_seconds: number | null;
};
export type DeliveryTrendBucket = {
  start: string;
  total: number;
  delivered: number;
  failed: number;
  pending: number;
};

export type DeliveryTrend = {
  interval: "hour" | "day";
  buckets: DeliveryTrendBucket[];
};

export type DeliveryMetrics = {
  window: { days: number; start: string; end: string };
  events: {
    total: number;
    delivered: number;
    failed: number;
    pending: number;
    recovered_after_retry: number;
    terminal_success_rate: number | null;
  };
  attempts: {
    total: number;
    succeeded: number;
    mean_duration_ms: number | null;
    mean_internal_pre_dispatch_ms?: number | null;
    mean_receiver_response_ms?: number | null;
    mean_due_wait_ms?: number | null;
    with_receiver_response?: number;
    with_due_wait?: number;
  };
  queue?: DeliveryQueue;
  trend?: DeliveryTrend;
};
export function waitLabel(seconds: number | null) {
  if (seconds === null || !Number.isFinite(seconds)) return "—";
  if (seconds < 60) return Math.floor(seconds) + "s";
  if (seconds < 3600) return Math.floor(seconds / 60) + "m";
  if (seconds < 86400) return Math.floor(seconds / 3600) + "h";
  return Math.floor(seconds / 86400) + "d";
}

export async function readDeliveryMetrics(
  response: Response | null,
): Promise<DeliveryMetrics | null> {
  if (!response?.ok) return null;
  try {
    const data = await response.json();
    const count = (value: unknown) =>
      typeof value === "number" && Number.isFinite(value) && value >= 0;
    if (
      ![1, 7, 30].includes(data?.window?.days) ||
      !Number.isFinite(Date.parse(data.window.end)) ||
      ![
        data.events?.total,
        data.events?.delivered,
        data.events?.failed,
        data.events?.pending,
        data.events?.recovered_after_retry,
        data.attempts?.total,
        data.attempts?.succeeded,
      ].every(count) ||
      !(
        data.events.terminal_success_rate === null ||
        count(data.events.terminal_success_rate)
      ) ||
      !(
        data.attempts.mean_duration_ms === null ||
        count(data.attempts.mean_duration_ms)
      )
    )
      return null;
    if (
      ![data.attempts.mean_internal_pre_dispatch_ms, data.attempts.mean_receiver_response_ms, data.attempts.mean_due_wait_ms]
        .every(value => value === undefined || value === null || count(value)) ||
      ![data.attempts.with_receiver_response, data.attempts.with_due_wait].every(value => value === undefined || (Number.isInteger(value) && count(value) && value <= data.attempts.total))
    ) return null;
    if (
      data.queue &&
      ![
        data.queue.pending,
        data.queue.due_pending,
        data.queue.scheduled_pending,
        data.queue.delivering,
        data.queue.active_leases,
        data.queue.expired_leases,
      ].every(count)
    )
      return null;
    if (
      data.queue?.blocked_credentials !== undefined &&
      !count(data.queue.blocked_credentials)
    )
      return null;
    if (
      data.queue &&
      ![
        data.queue.oldest_pending_age_seconds,
        data.queue.oldest_due_wait_seconds,
        data.queue.oldest_expired_lease_age_seconds,
      ].every((value) => value === null || count(value))
    )
      return null;
    const { trend, ...summary } = data;
    const validated = readDeliveryTrend(trend, summary);
    return (validated ? { ...summary, trend: validated } : summary) as DeliveryMetrics;
  } catch {
    return null;
  }
}

const trendFields = ["total", "delivered", "failed", "pending"] as const;

function readDeliveryTrend(input: unknown, summary: DeliveryMetrics): DeliveryTrend | undefined {
  if (!input || typeof input !== "object") return;
  const record = input as Record<string, unknown>;
  const interval = summary.window.days === 1 ? "hour" : "day";
  const step = interval === "hour" ? 3_600_000 : 86_400_000;
  if (record.interval !== interval || !Array.isArray(record.buckets)) return;

  const floor = (ms: number) => Math.floor(ms / step) * step;
  const first = floor(Date.parse(summary.window.start));
  const last = floor(Date.parse(summary.window.end));
  const length = (last - first) / step + 1;
  if (!Number.isSafeInteger(length) || length < 1 || length > 31 ||
      record.buckets.length !== length) return;

  const buckets: DeliveryTrendBucket[] = [];
  for (const item of record.buckets) {
    if (!item || typeof item !== "object") return;
    const expected = first + buckets.length * step;
    if (typeof item.start !== "string" || Date.parse(item.start) !== expected ||
        !trendFields.every((key) => typeof item[key] === "number" &&
          Number.isSafeInteger(item[key]) && item[key] >= 0)) return;
    buckets.push({
      start: new Date(expected).toISOString(),
      total: item.total,
      delivered: item.delivered,
      failed: item.failed,
      pending: item.pending,
    });
  }
  if (!trendFields.every((key) =>
    buckets.reduce((total, bucket) => total + bucket[key], 0) === summary.events[key]
  )) return;
  return { interval, buckets };
}

export function deliveryTimingStages(metrics: DeliveryMetrics) {
  const { attempts } = metrics;
  const mean = (value: unknown) =>
    typeof value === "number" && Number.isFinite(value) && value >= 0
      ? value
      : null;
  const count = (value: unknown) =>
    typeof value === "number" && Number.isSafeInteger(value) &&
    value >= 0 && value <= attempts.total ? value : null;
  const definitions = [
    {
      name: "Ready queue wait",
      detail: "Time from when an attempt became due until a worker claimed it.",
      value: attempts.mean_due_wait_ms,
      samples: attempts.with_due_wait,
    },
    {
      name: "Internal pre-dispatch",
      detail: "Worker-side preparation before sending the HTTP request.",
      value: attempts.mean_internal_pre_dispatch_ms,
      samples: undefined,
    },
    {
      name: "Receiver response",
      detail: "HTTP request through response headers; includes network time.",
      value: attempts.mean_receiver_response_ms,
      samples: attempts.with_receiver_response,
    },
  ];
  return definitions.map(({ name, detail, value, samples }) => {
    const n = count(samples);
    return {
      name,
      detail,
      // A malformed or zero sample count cannot support a measured mean.
      // Pre-dispatch has no separate sample count in the current Go contract.
      mean: attempts.total === 0 || (samples !== undefined && (n === null || n === 0))
        ? null : mean(value),
      samples: n,
    };
  });
}
