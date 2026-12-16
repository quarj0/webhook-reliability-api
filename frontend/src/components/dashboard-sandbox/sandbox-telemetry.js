const hour = 60 * 60 * 1000;
const day = 24 * hour;

export const sandboxEventId = (value) => value.replace(/^evt_01/, "evt_test_");

export function sandboxOutcomeSeries(events, period, now) {
  const duration = period === "30d" ? 30 * day : period === "7d" ? 7 * day : day;
  const bins = period === "7d" ? 7 : 6;
  const cutoff = now - duration;
  const width = duration / bins;
  const label = new Intl.DateTimeFormat("en-GB", period === "24h"
    ? { timeZone: "UTC", hour: "2-digit", minute: "2-digit" }
    : { timeZone: "UTC", day: "numeric", month: "short" });
  const series = Array.from({ length: bins }, (_, index) => ({
    label: label.format(new Date(cutoff + index * width)),
    delivered: 0, pending: 0, failed: 0,
  }));
  for (const event of events) {
    const time = Date.parse(event.timestamp);
    if (!Number.isFinite(time) || time < cutoff || time > now) continue;
    const index = Math.min(bins - 1, Math.floor((time - cutoff) / width));
    const status = event.status === "Delivered" ? "delivered" : event.status === "Failed / DLQ" ? "failed" : "pending";
    series[index][status] += 1;
  }
  return series;
}

export function sandboxHeadlineMetrics(events, now) {
  const recent = events.filter(event => {
    const timestamp = Date.parse(event.timestamp);
    return timestamp >= now - day && timestamp <= now;
  });
  const delivered = recent.filter(event => event.status === "Delivered").length;
  const failed = recent.filter(event => event.status === "Failed / DLQ").length;
  const finalized = delivered + failed;
  const latencies = recent.filter(event => event.status === "Delivered")
    .map(event => event.latencyMs).filter(value => Number.isFinite(value) && value >= 0).sort((a, b) => a - b);
  return {
    accepted: recent.length,
    success: finalized > 0 ? (delivered / finalized * 100).toFixed(2) + "%" : "—",
    p95: latencies.length ? latencies[Math.ceil(latencies.length * 0.95) - 1] + "ms" : "—",
    pendingOrFailed: recent.length - delivered,
  };
}
