// Read-only liveness of the scheduler, independent of HTTP health of this Worker.
export function schedulerFreshness(report, now = Date.now()) {
  const stamp = Date.parse(report.last_observation_at);
  return Number.isFinite(stamp) && now - stamp >= 0 && now - stamp <= 900_000;
}
