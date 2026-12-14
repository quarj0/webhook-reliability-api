import type { DeliveryEvent } from "./types";

export type ProjectIssue = {
  id: string;
  endpoint: string;
  destination: string;
  error: string;
  occurrences: number;
  latestAt: string;
};

const uuid = /^[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$/i;

/** The filter uses calendar dates, so include today plus the six prior UTC dates. */
export function issueWindowStart(now: Date): string {
  return new Date(now.getTime() - 6 * 86_400_000).toISOString().slice(0, 10);
}

/** Group exact failures by destination. Retain the full message in the key. */
export function groupProjectIssues(events: DeliveryEvent[]): ProjectIssue[] | null {
  const groups = new Map<string, ProjectIssue>();
  for (const event of events) {
    if (event.status !== "failed" || typeof event.endpoint !== "string" || !uuid.test(event.endpoint) ||
        typeof event.last_error !== "string" || !Number.isFinite(Date.parse(event.created_at))) return null;
    const error = event.last_error.trim().replace(/\s+/g, " ") || "No error details recorded";
    const key = JSON.stringify([event.endpoint, error]);
    const found = groups.get(key);
    if (found) {
      found.occurrences += 1;
      if (Date.parse(event.created_at) > Date.parse(found.latestAt)) {
        found.latestAt = event.created_at;
        found.id = event.id;
        found.destination = event.destination_name;
      }
    } else {
      groups.set(key, {
        id: event.id,
        endpoint: event.endpoint,
        destination: event.destination_name,
        error,
        occurrences: 1,
        latestAt: event.created_at,
      });
    }
  }
  return [...groups.values()].sort((a, b) =>
    Date.parse(b.latestAt) - Date.parse(a.latestAt) || b.occurrences - a.occurrences,
  );
}
