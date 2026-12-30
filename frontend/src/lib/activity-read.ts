import type { DeliveryEvent, DeliveryEventDetail, PageResult } from "@/lib/types";
import { boundedBackendRead } from "@/lib/bounded-backend-read";

const uuid = /^[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$/i;
export const ATTEMPT_BATCH_SIZE = 20;
export function isDeliveryID(value: unknown): value is string {
  return typeof value === "string" && uuid.test(value);
}
const object = (v: unknown): v is Record<string, unknown> =>
  v !== null && typeof v === "object" && !Array.isArray(v);
const count = (v: unknown): v is number => typeof v === "number" && Number.isSafeInteger(v) && v >= 0;
export const eventStates = ["pending", "delivering", "delivered", "failed", "held_for_credits", "expired_for_credits"] as const;
export function creditHoldStatus(status: unknown) {
  if (status === "held_for_credits") return "Held for credits";
  if (status === "expired_for_credits") return "Expired awaiting credits";
  return null;
}
export function validCreditHold(v: Record<string, unknown>) {
  if (v.credit_hold_expires_at !== undefined &&
      (typeof v.credit_hold_expires_at !== "string" || !Number.isFinite(Date.parse(v.credit_hold_expires_at)))) return false;
  return creditHoldStatus(v.status) === null ||
    (typeof v.credit_hold_expires_at === "string" && v.attempt_count === 0 &&
      v.delivered_at === null && v.next_attempt_at == null && v.polling == null);
}
export function pollingProgress(v:Record<string,unknown>) {
  if (v.transport === undefined || v.transport === "http") return v.polling === undefined || v.polling === null;
  if (v.transport === "polling" && creditHoldStatus(v.status)) return v.polling == null && validCreditHold(v);
  if (v.transport !== "polling" || !object(v.polling) || v.status !== "pending" ||
      v.attempt_count !== 0 || v.delivered_at !== null) return false;
  const p=v.polling;
  if (typeof p.position !== "string" || !/^[1-9][0-9]{0,18}$/.test(p.position) ||
      (p.position.length===19&&p.position>"9223372036854775807") || !count(p.consumer_groups) ||
      !count(p.polled_groups) || !count(p.acknowledged_groups) ||
      p.acknowledged_groups>p.polled_groups || p.polled_groups>p.consumer_groups) return false;
  const state=p.consumer_groups===0?"no_consumers":p.acknowledged_groups===p.consumer_groups?"acknowledged":
    p.polled_groups>0?"polled":"queued";
  return p.state===state && Object.keys(p).every(k=>["position","consumer_groups","polled_groups","acknowledged_groups","state"].includes(k));
}

export function pollingStatus(event: Pick<DeliveryEvent,"status"|"transport"|"polling">) {
  if (event.transport!=="polling") return null;
  return event.polling ? {queued:"Polling · Queued",polled:"Polling · Polled",acknowledged:"Polling · Acknowledged",no_consumers:"Polling · No consumers"}[event.polling.state] : "Polling · Unavailable";
}

function eventRow(v: unknown): v is DeliveryEvent {
  return object(v) && isDeliveryID(v.id) && typeof v.event_type === "string" &&
    typeof v.destination_name === "string" && typeof v.created_at === "string" &&
    Number.isFinite(Date.parse(v.created_at)) &&
    (v.delivered_at === null || (typeof v.delivered_at === "string" && Number.isFinite(Date.parse(v.delivered_at)))) &&
    typeof v.status === "string" && eventStates.some(state => state === v.status) && count(v.attempt_count) && validCreditHold(v) && pollingProgress(v);
}
// Credit hold responses are receipts, not a received payload or delivery trace.
// This shared parser also protects the signed project history routes, whose
// response is serialized directly; never pass through an unknown held field.
function creditReceipt(v: DeliveryEvent): DeliveryEvent {
  return {
    id: v.id,
    event_type: v.event_type,
    destination_name: v.destination_name,
    status: v.status,
    created_at: v.created_at,
    credit_hold_expires_at: v.credit_hold_expires_at,
    endpoint: isDeliveryID(v.endpoint) ? v.endpoint : "",
    ...(v.origin === "api" || v.origin === "incoming" || v.origin === "replay" ? { origin: v.origin } : {}),
    transport: v.transport === "http" || v.transport === "polling" ? v.transport : null,
    replayed_from: null,
    api_key_name: "",
    api_key_identifier: "",
    client_user_agent: "",
    delivered_at: null,
    next_attempt_at: null,
    last_error: "",
    attempt_count: 0,
  } as DeliveryEvent;
}

export function parseEventPage(v: unknown): PageResult<DeliveryEvent> | null {
  if (!object(v) || !count(v.count) || !Array.isArray(v.results) || v.results.length > 100 ||
      v.results.length > v.count || !v.results.every(eventRow) ||
      new Set(v.results.map(row => row.id)).size !== v.results.length ||
      !(v.next === null || typeof v.next === "string") ||
      !(v.previous === null || typeof v.previous === "string")) return null;
  return { count: v.count, next: v.next, previous: v.previous, results:
    v.results.map(row => creditHoldStatus(row.status) ? creditReceipt(row) : row) };
}
export function parseEventDetail(v: unknown, id: string): DeliveryEventDetail | null {
  if (!eventRow(v) || v.id !== id) return null;
  const d = v as unknown as Record<string, unknown>;
  if (!Array.isArray(d.attempts) || ((v.transport==="polling" || creditHoldStatus(v.status)) && d.attempts.length>0) || !d.attempts.every(a => object(a) &&
      count(a.attempt_number) && a.attempt_number > 0 && typeof a.created_at === "string" &&
      Number.isFinite(Date.parse(a.created_at)))) return null;
  if (creditHoldStatus(v.status)) {
    return { ...creditReceipt(v), payload: null, endpoint_url: "", inbound: null, attempts: [] };
  }
  return v as DeliveryEventDetail;
}
export async function readActivity<T>(url: string, parse: (v: unknown) => T | null,
  outer: AbortSignal, timeout = 8000): Promise<T | null> {
  if (outer.aborted) return null;
  const result = await boundedBackendRead(signal =>
    fetch(url, { cache: "no-store", signal: AbortSignal.any([signal, outer]) }),
    async response => parse(await response.json()), timeout);
  return outer.aborted ? null : result?.data ?? null;
}
export function attemptBatch<T>(rows: T[], index: number): T[] {
  const start = Math.max(0, index) * ATTEMPT_BATCH_SIZE;
  return rows.slice(start, start + ATTEMPT_BATCH_SIZE);
}

/** Only statuses known to reject before replay persistence are safe to retry. */
export function replayRejection(status: number, data: unknown): string | null {
  if (![400, 401, 402, 403, 404, 409, 429].includes(status)) return null;
  if (object(data) && typeof data.detail === "string" && data.detail.trim()) {
    return data.detail.slice(0, 300);
  }
  return "Replay rejected. Check permissions, event status, or available quota before trying again.";
}
