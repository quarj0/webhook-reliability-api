const labels = {
  not_observed: "Not yet observed",
  closed: "Circuit closed",
  degraded: "Degraded",
  open: "Temporarily unavailable",
  half_open_ready: "Recovery check eligible",
  probe_in_progress: "Checking recovery",
} as const;

export type RecoverySnapshot = {
  project: string;
  destination: string;
  active: boolean;
  circuit_state: keyof typeof labels;
  observed_at: string;
  consecutive_failures: number | null;
  circuit_open_until: string | null;
  probe_until: string | null;
  dispatch_blocked_until: string | null;
  dispatch_concurrency: number | null;
  queued_count: number;
  queued_count_capped: boolean;
  earliest_queue_availability_at: string | null;
};

// Treat the control API response as untrusted at the presentation boundary.
export function parseRecoverySnapshot(value: unknown, project: string, destination: string): RecoverySnapshot | null {
  if (!value || typeof value !== "object" || Array.isArray(value)) return null;
  const v = value as Record<string, unknown>;
  if (v.project !== project || v.destination !== destination ||
      typeof v.active !== "boolean" || typeof v.circuit_state !== "string" ||
      !Object.prototype.hasOwnProperty.call(labels, v.circuit_state)) return null;
  const integer = (n: unknown, min: number, max: number) =>
    typeof n === "number" && Number.isInteger(n) && n >= min && n <= max;
  if (!integer(v.queued_count, 0, 10000) || typeof v.queued_count_capped !== "boolean" ||
      (v.queued_count_capped && v.queued_count !== 10000)) return null;
  const validTime = (raw: unknown) => typeof raw === "string" && raw.length <= 64 &&
    /T.*(?:Z|[+-][0-9]{2}:[0-9]{2})$/i.test(raw) && Number.isFinite(Date.parse(raw));
  if (!validTime(v.observed_at)) return null;
  for (const field of ["circuit_open_until", "probe_until", "dispatch_blocked_until", "earliest_queue_availability_at"]) {
    if (v[field] !== null && !validTime(v[field])) return null;
  }
  if ((v.queued_count === 0) !== (v.earliest_queue_availability_at === null)) return null;
  if (v.consecutive_failures !== null && !integer(v.consecutive_failures, 0, 2147483647)) return null;
  if (v.dispatch_concurrency !== null && !integer(v.dispatch_concurrency, 1, 8)) return null;
  return v as RecoverySnapshot;
}

function timeLabel(value: string | null) {
  if (!value) return "—";
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? "—" : date.toISOString().replace("T", " ").slice(0, 19) + " UTC";
}

export function DestinationRecoveryHealth({ snapshot }: { snapshot: RecoverySnapshot | null }) {
  if (!snapshot) {
    return (
      <section className="workspace-card">
        <h2>Recovery health</h2>
        <p role="status" className="workspace-muted">
          Recovery measurements are currently unavailable. Refresh to check again.
        </p>
      </section>
    );
  }
  const state = !snapshot.active ? "Paused" : labels[snapshot.circuit_state] ?? "Unknown";
  return (
    <section className="workspace-card" aria-labelledby="recovery-heading">
      <div className="workspace-card-head">
        <div>
          <h2 id="recovery-heading">Recovery health</h2>
          <p className="workspace-muted">Observed {timeLabel(snapshot.observed_at)}</p>
        </div>
        <span className="workspace-badge">{state}</span>
      </div>
      {!snapshot.active && <p className="workspace-muted">Delivery is paused. Recovery will not override your pause.</p>}
      {snapshot.active && snapshot.circuit_state === "open" && (
        <p className="workspace-muted">Repeated delivery failures have temporarily opened the circuit. Eligible queued work can resume when delivery checks succeed.</p>
      )}
      <dl className="delivery-health-grid">
        <div><dt>Outstanding deliveries</dt><dd>{snapshot.queued_count_capped ? "More than 10,000" : snapshot.queued_count.toLocaleString()}</dd></div>
        <div><dt>Consecutive failures</dt><dd>{snapshot.consecutive_failures ?? "—"}</dd></div>
        <div><dt>Dispatch concurrency</dt><dd>{snapshot.dispatch_concurrency ?? "—"}</dd></div>
        <div><dt>Circuit cooldown</dt><dd className="break-words text-sm">{timeLabel(snapshot.circuit_open_until)}</dd></div>
        <div><dt>Dispatch blocked until</dt><dd className="break-words text-sm">{timeLabel(snapshot.dispatch_blocked_until)}</dd></div>
        <div><dt>Earliest queue availability</dt><dd className="break-words text-sm">{timeLabel(snapshot.earliest_queue_availability_at)}</dd></div>
      </dl>
      <p className="workspace-muted">
        Outstanding work includes leased deliveries. Queue availability is a stored scheduling time, not a promise of the next request. A closed circuit does not prove receiver uptime. A dash means no measurement.
      </p>
    </section>
  );
}
