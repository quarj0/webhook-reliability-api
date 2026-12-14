export const issueActions = ["ignore", "snooze_1h", "snooze_24h", "unmute"] as const;
export type IssueAction = (typeof issueActions)[number];

export type AlertIssue = {
  notification_id: string;
  event_id: string;
  destination_id: string;
  http_status: number;
  state: "active" | "ignored" | "snoozed";
  snoozed_until: string | null;
};

const uuid = /^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$/i;
const isoInstant = /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?(?:Z|[+-]\d{2}:\d{2})$/;
const isObject = (value: unknown): value is Record<string, unknown> =>
  typeof value === "object" && value !== null && !Array.isArray(value);

export function alertIssueId(value: unknown): string | null {
  return typeof value === "string" && uuid.test(value) ? value.toLowerCase() : null;
}

export function parseAlertIssue(value: unknown, requestedId: string): AlertIssue | null {
  if (!isObject(value)) return null;
  const id = alertIssueId(requestedId);
  const event = alertIssueId(value.event_id);
  const destination = alertIssueId(value.destination_id);
  const { http_status: status, state, snoozed_until: until } = value;
  if (!id || alertIssueId(value.notification_id) !== id || !event || !destination ||
      typeof status !== "number" || !Number.isInteger(status) || status < 300 || status > 599 ||
      (state !== "active" && state !== "ignored" && state !== "snoozed")) return null;
  if (state === "snoozed") {
    if (!parseSnoozedUntil(until)) return null;
  } else if (until !== null) return null;
  return {
    notification_id: id,
    event_id: event,
    destination_id: destination,
    http_status: status,
    state,
    snoozed_until: typeof until === "string" ? until : null,
  };
}

export function parseIssueAction(value: unknown): IssueAction | null {
  if (!isObject(value) || Object.keys(value).length !== 1 || !Object.hasOwn(value, "action")) return null;
  return issueActions.find(action => action === value.action) ?? null;
}

export function issueActionConfirmed(issue: AlertIssue, action: IssueAction): boolean {
  return issue.state === (action === "ignore" ? "ignored" : action === "unmute" ? "active" : "snoozed");
}

function parseSnoozedUntil(value: unknown): value is string {
  return typeof value === "string" && isoInstant.test(value) && Number.isFinite(Date.parse(value));
}

export type MutedAlertIssue = Pick<AlertIssue, "destination_id" | "http_status" | "snoozed_until"> & {
  id: number;
  destination_name: string;
  state: "ignored" | "snoozed";
};
export type MutedAlertIssuePage = { results: MutedAlertIssue[]; next_before: number | null };

export function alertMuteId(value: unknown): number | null {
  const id = typeof value === "string" && /^[1-9][0-9]{0,15}$/.test(value) ? Number(value) : value;
  return typeof id === "number" && Number.isSafeInteger(id) && id > 0 ? id : null;
}

export function parseMutedAlertPage(value: unknown, before: number | null = null): MutedAlertIssuePage | null {
  if (!isObject(value) || !Array.isArray(value.results) || value.results.length > 50) return null;
  const results: MutedAlertIssue[] = [];
  let previous = before;
  for (const row of value.results) {
    if (!isObject(row) || typeof row.id !== "number") return null;
    const id = alertMuteId(row.id);
    const destination = alertIssueId(row.destination_id);
    const { destination_name: name, http_status: status, state, snoozed_until: until } = row;
    if (!id || (previous !== null && id >= previous) || !destination ||
        typeof name !== "string" || !name.trim() || name.length > 256 ||
        typeof status !== "number" || !Number.isInteger(status) || status < 300 || status > 599 ||
        (state !== "ignored" && state !== "snoozed") ||
        (state === "snoozed" ? !parseSnoozedUntil(until) : until !== null)) return null;
    results.push({
      id, destination_id: destination, destination_name: name, http_status: status, state,
      snoozed_until: typeof until === "string" ? until : null,
    });
    previous = id;
  }
  const next = value.next_before;
  if (next !== null && (typeof next !== "number" || results.length === 0 || next !== previous)) return null;
  return { results, next_before: next as number | null };
}
