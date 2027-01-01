const states = {
  not_observed: "Not observed",
  closed: "Closed",
  degraded: "Degraded",
  open: "Open",
  half_open_ready: "Ready to probe",
  probe_in_progress: "Probe in progress",
};

export function destinationHealth(raw: unknown, project: string, destination: string) {
  if (!raw || typeof raw !== "object") return null;
  const data = raw as Record<string, unknown>;
  const { circuit_state, active, queued_count, queued_count_capped,
    consecutive_failures, dispatch_concurrency } = data;
  if (data.project !== project || data.destination !== destination ||
      typeof active !== "boolean" || typeof circuit_state !== "string" ||
      !Object.hasOwn(states, circuit_state) ||
      !integer(queued_count, 0, 10000) || typeof queued_count_capped !== "boolean" ||
      (queued_count_capped && queued_count !== 10000) ||
      (consecutive_failures !== null && !integer(consecutive_failures, 0, 2147483647)) ||
      (dispatch_concurrency !== null && !integer(dispatch_concurrency, 1, 8))) return null;

  const times: Record<string, string> = {};
  for (const [field, label] of Object.entries({
    observed_at: "Observed",
    circuit_open_until: "Circuit open until",
    probe_until: "Probe until",
    dispatch_blocked_until: "Dispatch blocked until",
    earliest_queue_availability_at: "Earliest queue availability",
  })) {
    const value = data[field];
    if (value === null && field !== "observed_at") continue;
    if (typeof value !== "string" || value.length > 64 ||
        !/^\d{4}-\d\d-\d\dT.*(?:Z|[+-]\d\d:\d\d)$/.test(value) ||
        !Number.isFinite(Date.parse(value))) return null;
    times[label] = new Date(value).toISOString();
  }
  if ((queued_count === 0) !== (data.earliest_queue_availability_at === null)) return null;
  return {
    status: active ? "Active" : "Paused",
    circuit: states[circuit_state as keyof typeof states],
    queued: String(queued_count) + (queued_count_capped ? "+" : ""),
    failures: consecutive_failures,
    concurrency: dispatch_concurrency,
    cooldownSeconds: times["Dispatch blocked until"]
      ? Math.max(0, Math.ceil((Date.parse(times["Dispatch blocked until"]) - Date.parse(times.Observed)) / 1000))
      : 0,
    times,
  };
}

function integer(value: unknown, min: number, max: number): value is number {
  return typeof value === "number" && Number.isInteger(value) && value >= min && value <= max;
}
