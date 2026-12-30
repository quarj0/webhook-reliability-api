// The additive control/v2 advanced analytics contract. Only validated, scoped
// production metrics are relayed to the browser, never arbitrary upstream data.
import { throughputWindows } from './delivery-throughput';

export const analyticsWindows = throughputWindows;
export const analyticsContractHeader = 'X-Hookstride-Analytics-Contract';
export const analyticsHistogramContract = 'histogram-v1';
export type AnalyticsWindow = keyof typeof analyticsWindows;
export function isAnalyticsWindow(value: unknown): value is AnalyticsWindow {
  return typeof value === 'string' && Object.hasOwn(analyticsWindows, value);
}

export const failureKinds = {
  http_3xx: 'HTTP redirects (3xx)', http_4xx: 'HTTP client errors (4xx)', http_5xx: 'HTTP server errors (5xx)',
  destination_concurrency: 'Destination concurrency', circuit_open: 'Circuit open', network_policy: 'Network policy',
  proxy_unavailable: 'Proxy unavailable', proxy_tunnel_unconfirmed: 'Proxy tunnel unconfirmed',
  destination_config_unavailable: 'Destination configuration unavailable', invalid_payload_contract: 'Invalid payload contract',
  transport_or_unknown: 'Transport or unknown',
} as const;
export type FailureKind = keyof typeof failureKinds;
export const latencyHistogramBoundaries = [0,10,25,50,100,250,500,1000,5000,30000,null] as const;
export type LatencyBin = {lower_ms:number;upper_ms:number|null;count:number};
export type Latency = { samples: number; p50: number | null; p95: number | null; p99: number | null; histogram?:LatencyBin[] };
export type Metrics = {
  events: { accepted: number; delivered: number; failed: number; pending: number; recovered_after_retry: number };
  attempts: { total: number; retried: number; with_http_status: number };
  latency: { end_to_end_ms: Latency; dispatch_ms: Latency; receiver_ms: Latency };
  http_status: { status: number; count: number }[];
  failures: { kind: FailureKind; count: number }[];
};
export type AnalyticsPeriod = Metrics & { start: string; end: string };
export type AnalyticsResource = Metrics & { id: string };
export type AnalyticsSnapshot = {
  project: string; environment: 'production'; window: AnalyticsWindow; captured_at: string;
  current: AnalyticsPeriod; previous: AnalyticsPeriod | null;
  destinations: AnalyticsResource[]; sources: AnalyticsResource[];
  retry_trend: { start: string; attempts: number; retries: number }[];
  coverage: {
    retention_days: number; current_complete_by_retention: boolean; previous_complete_by_retention: boolean;
    requested_start: string; source_unattributed_events: number; destination_groups: number; source_groups: number; resource_limit: 100;
  };
};

type Row = Record<string, unknown>;
const record = (value: unknown): value is Row => !!value && typeof value === 'object' && !Array.isArray(value);
const exact = (value: unknown, keys: readonly string[]): value is Row => record(value) &&
  Object.keys(value).length === keys.length && keys.every(key => Object.hasOwn(value, key));
const count = (value: unknown): value is number => typeof value === 'number' && Number.isSafeInteger(value) && value >= 0;
const measurement = (value: unknown): value is number => typeof value === 'number' && Number.isFinite(value) && value >= 0;
const uuid = /^[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$/;
const metricKeys = ['events', 'attempts', 'latency', 'http_status', 'failures'] as const;
const timePattern = /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,9})?(?:Z|[+-]\d{2}:\d{2})$/;

function timestamp(value: unknown): value is string {
  if (typeof value !== 'string' || !timePattern.test(value)) return false;
  const year = Number(value.slice(0, 4)), month = Number(value.slice(5, 7)), day = Number(value.slice(8, 10));
  const leap = year % 4 === 0 && (year % 100 !== 0 || year % 400 === 0);
  return year > 0 && month >= 1 && month <= 12 && day >= 1 &&
    day <= [31, leap ? 29 : 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31][month - 1] &&
    Number(value.slice(11, 13)) < 24 && Number(value.slice(14, 16)) < 60 &&
    Number(value.slice(17, 19)) < 60 && Number.isFinite(Date.parse(value));
}

function parseLatency(value: unknown, max: number): Latency | null {
  if (!record(value) || !exact(value, ['samples','p50','p95','p99',...(Object.hasOwn(value,'histogram')?['histogram']:[])]) ||
      !count(value.samples) || value.samples > max) return null;
  const { samples, p50, p95, p99 } = value;
  let histogram:LatencyBin[]|undefined;
  // Additive contract: absent means an older percentile-only receipt.
  // Present but malformed bins invalidate the receipt, never an estimate.
  if(Object.hasOwn(value,'histogram')){
    if(!Array.isArray(value.histogram)||value.histogram.length!==latencyHistogramBoundaries.length-1)return null;
    histogram=[];
    for(const [index,bin] of value.histogram.entries()){
      if(!exact(bin,['lower_ms','upper_ms','count'])||bin.lower_ms!==latencyHistogramBoundaries[index]||
        bin.upper_ms!==latencyHistogramBoundaries[index+1]||!count(bin.count)||bin.count>samples)return null;
      histogram.push({lower_ms:bin.lower_ms as number,upper_ms:bin.upper_ms as number|null,count:bin.count});
    }
    if(histogram.reduce((sum,bin)=>sum+bin.count,0)!==samples)return null;
  }
  const bins=histogram?{histogram}:{};
  if (samples === 0) return p50 === null && p95 === null && p99 === null ? { samples, p50, p95, p99,...bins } : null;
  if(!measurement(p50)||!measurement(p95)||!measurement(p99)||p50>p95||p95>p99)return null;
  if(histogram){
    // Nearest-rank percentiles are exact samples, not interpolated values.
    for(const [percent,value] of [[50,p50],[95,p95],[99,p99]]){
      const rank=Math.ceil(samples*percent/100);
      let seen=0;const bin=histogram.find(item=>(seen+=item.count)>=rank);
      if(!bin||value<bin.lower_ms||(bin.upper_ms!==null&&value>=bin.upper_ms))return null;
    }
  }
  return {samples,p50,p95,p99,...bins};
}

function parseMetrics(value: Row): Metrics | null {
  const e = value.events, a = value.attempts, l = value.latency;
  if (!exact(e, ['accepted', 'delivered', 'failed', 'pending', 'recovered_after_retry']) ||
      !count(e.accepted) || !count(e.delivered) || !count(e.failed) || !count(e.pending) || !count(e.recovered_after_retry) ||
      e.accepted !== e.delivered + e.failed + e.pending || e.recovered_after_retry > e.delivered ||
      !exact(a, ['total', 'retried', 'with_http_status']) || !count(a.total) || !count(a.retried) || !count(a.with_http_status) ||
      a.retried > a.total || a.with_http_status > a.total || !exact(l, ['end_to_end_ms', 'dispatch_ms', 'receiver_ms'])) return null;
  const end_to_end_ms = parseLatency(l.end_to_end_ms, e.delivered), dispatch_ms = parseLatency(l.dispatch_ms, a.total), receiver_ms = parseLatency(l.receiver_ms, a.total);
  if (!end_to_end_ms || !dispatch_ms || !receiver_ms || !Array.isArray(value.http_status) || value.http_status.length > 500 ||
      !Array.isArray(value.failures) || value.failures.length > Object.keys(failureKinds).length) return null;
  const http_status: Metrics['http_status'] = [], failures: Metrics['failures'] = [];
  const statuses = new Set<number>(), kinds = new Set<string>();
  for (const row of value.http_status) {
    if (!exact(row, ['status', 'count']) || !count(row.status) || row.status < 100 || row.status > 599 ||
        statuses.has(row.status) || !count(row.count)) return null;
    statuses.add(row.status); http_status.push({ status: row.status, count: row.count });
  }
  for (const row of value.failures) {
    if (!exact(row, ['kind', 'count']) || typeof row.kind !== 'string' || !Object.hasOwn(failureKinds, row.kind) ||
        kinds.has(row.kind) || !count(row.count)) return null;
    kinds.add(row.kind); failures.push({ kind: row.kind as FailureKind, count: row.count });
  }
  if (http_status.reduce((n, row) => n + row.count, 0) !== a.with_http_status ||
      failures.reduce((n, row) => n + row.count, 0) > a.total) return null;
  return { events: { accepted: e.accepted, delivered: e.delivered, failed: e.failed, pending: e.pending, recovered_after_retry: e.recovered_after_retry },
    attempts: { total: a.total, retried: a.retried, with_http_status: a.with_http_status },
    latency: { end_to_end_ms, dispatch_ms, receiver_ms }, http_status, failures };
}

function parsePeriod(value: unknown): AnalyticsPeriod | null {
  if (!exact(value, ['start', 'end', ...metricKeys]) || !timestamp(value.start) || !timestamp(value.end) || Date.parse(value.start) >= Date.parse(value.end)) return null;
  const metrics = parseMetrics(value);
  return metrics ? { ...metrics, start: value.start, end: value.end } : null;
}

function parseResources(value: unknown, groups: number, total: number): AnalyticsResource[] | null {
  if (!Array.isArray(value) || value.length !== Math.min(groups, 100)) return null;
  const rows: AnalyticsResource[] = [], ids = new Set<string>();
  for (const item of value) {
    if (!exact(item, ['id', ...metricKeys]) || typeof item.id !== 'string' || !uuid.test(item.id) || ids.has(item.id)) return null;
    const metrics = parseMetrics(item);
    if (!metrics) return null;
    ids.add(item.id); rows.push({ id: item.id, ...metrics });
  }
  const accepted = rows.reduce((n, row) => n + row.events.accepted, 0);
  return accepted <= total && (groups > 100 || accepted === total) ? rows : null;
}

export function parseAdvancedAnalytics(value: unknown, project: string, window: AnalyticsWindow): AnalyticsSnapshot | null {
  if (!isAnalyticsWindow(window) || !uuid.test(project) || !exact(value, ['project', 'environment', 'window', 'captured_at', 'current', 'previous', 'destinations', 'sources', 'retry_trend', 'coverage']) ||
      value.project !== project || value.environment !== 'production' || value.window !== window || !timestamp(value.captured_at)) return null;
  const current = parsePeriod(value.current), previous = value.previous === null ? null : parsePeriod(value.previous);
  const coverage = value.coverage;
  const { seconds, buckets } = analyticsWindows[window];
  const step = seconds * 1_000, duration = step * buckets, captured = Date.parse(value.captured_at);
  if (!current || (value.previous !== null && !previous) || Date.parse(current.end) !== captured ||
      !exact(coverage, ['retention_days', 'current_complete_by_retention', 'previous_complete_by_retention', 'requested_start', 'source_unattributed_events', 'destination_groups', 'source_groups', 'resource_limit']) ||
      !count(coverage.retention_days) || coverage.retention_days < 1 || coverage.retention_days > 366 ||
      !timestamp(coverage.requested_start) || captured - Date.parse(coverage.requested_start) !== duration ||
      typeof coverage.current_complete_by_retention !== 'boolean' || typeof coverage.previous_complete_by_retention !== 'boolean' ||
      coverage.resource_limit !== 100 || !count(coverage.source_unattributed_events) || !count(coverage.destination_groups) || !count(coverage.source_groups) ||
      coverage.source_unattributed_events > current.events.accepted) return null;
  const start = Date.parse(current.start), requested = Date.parse(coverage.requested_start);
  const cutoff = captured - coverage.retention_days * 86400000;
  if (start !== Math.max(requested, cutoff) || start >= captured || coverage.current_complete_by_retention !== (start === requested) ||
      coverage.previous_complete_by_retention !== (previous !== null) || (previous !== null) !== (requested - duration >= cutoff) ||
      (previous && (Date.parse(previous.end) !== requested || Date.parse(previous.start) !== requested - duration))) return null;
  if (current.events.accepted + (previous?.events.accepted ?? 0) > 550000 || current.attempts.total + (previous?.attempts.total ?? 0) > 2000000) return null;
  const destinations = parseResources(value.destinations, coverage.destination_groups, current.events.accepted);
  const sources = parseResources(value.sources, coverage.source_groups, current.events.accepted - coverage.source_unattributed_events);
  if (!destinations || !sources || !Array.isArray(value.retry_trend) || value.retry_trend.length < 1 || value.retry_trend.length > buckets ||
      value.retry_trend.length !== Math.ceil((captured - start) / step)) return null;
  const retry_trend: AnalyticsSnapshot['retry_trend'] = [];
  for (const row of value.retry_trend) {
    if (!exact(row, ['start', 'attempts', 'retries']) || !timestamp(row.start) || Date.parse(row.start) !== start + step * retry_trend.length ||
        !count(row.attempts) || !count(row.retries) || row.retries > row.attempts) return null;
    retry_trend.push({ start: row.start, attempts: row.attempts, retries: row.retries });
  }
  if (retry_trend.reduce((n, row) => n + row.attempts, 0) !== current.attempts.total ||
      retry_trend.reduce((n, row) => n + row.retries, 0) !== current.attempts.retried) return null;
  return { project, environment: 'production', window, captured_at: value.captured_at, current, previous, destinations, sources, retry_trend,
    coverage: { retention_days: coverage.retention_days, current_complete_by_retention: coverage.current_complete_by_retention,
      previous_complete_by_retention: coverage.previous_complete_by_retention, requested_start: coverage.requested_start,
      source_unattributed_events: coverage.source_unattributed_events, destination_groups: coverage.destination_groups, source_groups: coverage.source_groups, resource_limit: 100 } };
}

// A previously loaded dashboard may still have the strict percentile-only
// parser. Project only an already validated receipt; omit additive bins from
// legacy browser responses without changing or re-estimating measurements.
export function legacyAnalyticsProjection(snapshot: AnalyticsSnapshot): AnalyticsSnapshot {
  const stage = ({samples,p50,p95,p99}: Latency): Latency => ({samples,p50,p95,p99});
  const metrics = <T extends Metrics>(m:T): T => ({...m,latency:{
    end_to_end_ms:stage(m.latency.end_to_end_ms),
    dispatch_ms:stage(m.latency.dispatch_ms),
    receiver_ms:stage(m.latency.receiver_ms),
  }});
  return {...snapshot,current:metrics(snapshot.current),previous:snapshot.previous?metrics(snapshot.previous):null,
    destinations:snapshot.destinations.map(metrics),sources:snapshot.sources.map(metrics)};
}
