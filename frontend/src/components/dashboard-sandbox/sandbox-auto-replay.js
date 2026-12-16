const PAID_PLANS = new Set(["flex", "team"]);
const MODES = new Set(["on-recovery", "scheduled"]);
const ATTEMPT_CAPS = new Set([3, 5, 10]);
const MINUTE_MS = 60_000;
const HOUR_MS = 60 * MINUTE_MS;

function inProject(resource, projectId) {
  // Legacy mock fixtures are untagged but live in one project's resource
  // collection. Tagged records must match that collection's project.
  return resource && (resource.projectId === undefined || resource.projectId === projectId);
}

function httpStatus(value) {
  return Number.isInteger(value) && value >= 100 && value <= 599;
}

function simulatedSuccess(status) {
  return status >= 200 && status < 300;
}

function parseTime(value) {
  return typeof value === "number" ? value : typeof value === "string" ? Date.parse(value) : NaN;
}

/**
 * Advance a single project's isolated simulated receiver results. This is a
 * synchronous state reducer, not a timer, delivery mechanism, or usage meter.
 * Callers supply only the selected project's persisted sandbox collections.
 */
export function simulateSandboxAutoReplay({
  events, destinations, projectId, planId, trigger, outcomes, now,
}) {
  if (!Array.isArray(events) || !Array.isArray(destinations) ||
      typeof projectId !== "string" || !projectId || !PAID_PLANS.has(planId) ||
      !MODES.has(trigger) || !Number.isFinite(now) || now < 0 || now > 8.64e15 ||
      !outcomes || typeof outcomes !== "object") return { events, attempts: 0 };

  const byId = new Map(destinations.filter(destination =>
    inProject(destination, projectId) && typeof destination.id === "string" &&
    ["Active", "Degraded"].includes(destination.status)
  ).map(destination => [destination.id, destination]));
  const recordedAt = new Date(now).toISOString();
  let attempts = 0;
  const updated = events.map(event => {
    if (!inProject(event, projectId) || event.status !== "Failed / DLQ" ||
        !httpStatus(event.httpCode) || event.httpCode < 500 || !Array.isArray(event.attempts)) return event;

    const endpoint = byId.get(event.destinationId);
    const policy = endpoint?.autoReplay;
    if (policy?.enabled !== true || policy.mode !== trigger || !ATTEMPT_CAPS.has(policy.maxAttempts) ||
        !Number.isInteger(policy.windowHours) || policy.windowHours < 1 || policy.windowHours > 24 ||
        !Object.hasOwn(outcomes, event.destinationId)) return event;

    const result = outcomes[event.destinationId];
    if (!httpStatus(result) || (trigger === "on-recovery" && !simulatedSuccess(result))) return event;

    const failedAt = parseTime(event.terminalAt ?? event.timestamp);
    if (!Number.isFinite(failedAt) || failedAt > now || now - failedAt >= policy.windowHours * HOUR_MS) return event;
    const earlier = event.attempts.filter(attempt => attempt?.kind === "auto-replay");
    const lastTime = earlier.length ? parseTime(earlier.at(-1).recordedAt) : failedAt;
    if (earlier.length >= policy.maxAttempts || !Number.isFinite(lastTime) || lastTime < failedAt || lastTime > now) return event;
    if (trigger === "scheduled" && now - lastTime < Math.min(HOUR_MS, MINUTE_MS * 2 ** earlier.length)) return event;

    const received = simulatedSuccess(result);
    attempts += 1;
    return {
      ...event,
      status: received ? "Delivered" : "Failed / DLQ",
      httpCode: result,
      latencyMs: 0,
      relativeTime: "just now",
      // Preserve identity and the original window even after failed sweeps.
      terminalAt: new Date(failedAt).toISOString(),
      attempts: [...event.attempts, {
        attempt: event.attempts.length + 1,
        timestamp: recordedAt.slice(11, 19),
        recordedAt,
        kind: "auto-replay",
        status: result,
        durationMs: 0,
        note: received
          ? "Automatic replay simulated. No request was sent."
          : "Receiver failure simulated. No request was sent.",
      }],
    };
  });

  return { events: attempts ? updated : events, attempts };
}
