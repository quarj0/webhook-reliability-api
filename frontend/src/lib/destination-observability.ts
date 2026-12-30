// The BFF accepts only observations scoped to the authorized project and
// destination IDs from its current inventory page. Missing rows remain unknown.
const states = ["not_observed", "closed", "degraded", "open", "half_open_ready", "probe_in_progress"] as const;
type CircuitState = typeof states[number];
export type DestinationObservation = {
  destination: string;
  total: number;
  delivered: number;
  failed: number;
  terminal_success_rate: number | null;
  mean_receiver_response_ms: number | null;
  queued_count: number | null;
  queued_count_capped: boolean;
  oldest_queued_age_seconds: number | null;
  circuit_state: CircuitState | null;
  dispatch_concurrency: number | null;
  observed_at: string;
  recovery_available: boolean;
};

type Row = Record<string, unknown>;
const record = (v: unknown): v is Row => !!v && typeof v === "object" && !Array.isArray(v);
const number = (v: unknown): v is number =>
  typeof v === "number" && Number.isFinite(v) && v >= 0 && v < 2 ** 53;
const integer = (v: unknown): v is number => number(v) && Number.isSafeInteger(v);
const nullableNumber = (v: unknown): v is number | null => v === null || number(v);

export function validateDestinationObservations(
  value: unknown, projectId: string, destinationIds: readonly string[],
): Map<string, DestinationObservation> | null {
  const allowed = new Set(destinationIds);
  if (allowed.size !== destinationIds.length || allowed.size < 1 || allowed.size > 50 ||
    !record(value) || value.project !== projectId ||
    typeof value.observed_at !== "string" ||
    !/(?:Z|[+-]\d{2}:\d{2})$/.test(value.observed_at) ||
    !Number.isFinite(Date.parse(value.observed_at)) ||
    typeof value.recovery_available !== "boolean" ||
    !Array.isArray(value.results) || value.results.length > allowed.size) return null;
  const observedAt = value.observed_at;
  const recovery = value.recovery_available;
  const result = new Map<string, DestinationObservation>();
  for (const row of value.results) {
    if (!record(row) || typeof row.destination !== "string" ||
      !allowed.has(row.destination) || result.has(row.destination) ||
      !integer(row.total) || !integer(row.delivered) || !integer(row.failed) ||
      row.delivered > row.total || row.failed > row.total - row.delivered ||
      !nullableNumber(row.terminal_success_rate) || !nullableNumber(row.mean_receiver_response_ms) ||
      !(row.queued_count === null || integer(row.queued_count)) ||
      typeof row.queued_count_capped !== "boolean" ||
      !nullableNumber(row.oldest_queued_age_seconds) ||
      !(row.circuit_state === null || states.some(state => state === row.circuit_state)) ||
      !(row.dispatch_concurrency === null || integer(row.dispatch_concurrency))) return null;
    const terminal = row.delivered + row.failed;
    const rate = row.terminal_success_rate;
    if (terminal === 0 ? rate !== null :
      rate === null || rate > 100 || Math.abs(rate - row.delivered / terminal * 100) > 0.0050001) return null;
    const count = row.queued_count, capped = row.queued_count_capped, oldest = row.oldest_queued_age_seconds;
    const circuit = row.circuit_state as CircuitState | null;
    const concurrency = row.dispatch_concurrency;
    if (recovery) {
      if (count === null || count > 10000 || (capped && count !== 10000) ||
        ((count === 0 || capped) ? oldest !== null : oldest === null) ||
        (concurrency !== null && (concurrency < 1 || concurrency > 8))) return null;
    } else if (count !== null || capped || oldest !== null || circuit !== null || concurrency !== null) {
      return null;
    }
    result.set(row.destination, {
      destination: row.destination, total: row.total, delivered: row.delivered, failed: row.failed,
      terminal_success_rate: rate, mean_receiver_response_ms: row.mean_receiver_response_ms,
      queued_count: count, queued_count_capped: capped, oldest_queued_age_seconds: oldest,
      circuit_state: circuit, dispatch_concurrency: concurrency, observed_at: observedAt,
      recovery_available: recovery,
    });
  }
  return result;
}

const circuitLabels: Record<CircuitState, string> = {
  not_observed: "—", closed: "Closed", degraded: "Degraded", open: "Open",
  half_open_ready: "Half-Open", probe_in_progress: "Probe in Progress",
};

function age(seconds: number | null): string {
  if (seconds === null) return "—";
  if (seconds < 60) return `${Math.round(seconds)}s`;
  if (seconds < 3600) return `${Math.floor(seconds / 60)}m ${Math.floor(seconds % 60)}s`;
  if (seconds < 86400) return `${Math.floor(seconds / 3600)}h ${Math.floor(seconds % 3600 / 60)}m`;
  return `${Math.floor(seconds / 86400)}d ${Math.floor(seconds % 86400 / 3600)}h`;
}

export function destinationObservationDisplay(
  observation: DestinationObservation | null | undefined, destinationId: string,
) {
  const o = observation?.destination === destinationId ? observation : null;
  return {
    successRate: o?.terminal_success_rate ?? "—",
    avgLatency: o?.mean_receiver_response_ms == null ? "—" : Math.round(o.mean_receiver_response_ms * 100) / 100,
    rateLimit: "—",
    concurrency: o?.dispatch_concurrency == null ? "—" : `${o.dispatch_concurrency} permits`,
    circuitState: o?.circuit_state ? circuitLabels[o.circuit_state] ?? "—" : "—",
    queueDepth: o?.queued_count == null ? "—" : o.queued_count_capped ? "10,000+" : o.queued_count,
    oldestPending: age(o?.oldest_queued_age_seconds ?? null),
    events24h: o?.total ?? "—",
    observationAt: o?.observed_at ?? null,
  };
}

export const formatSuccessLatency = (rate: number | string, latency: number | string): string =>
  `${typeof rate === "number" ? rate + "%" : rate} • ${typeof latency === "number" ? latency + "ms" : latency}`;

export const formatQueueDepth = (count: number | string): string =>
  count === "—" ? count : `${count.toLocaleString()} queued`;
