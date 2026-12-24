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
function eventRow(v: unknown): v is DeliveryEvent {
  return object(v) && isDeliveryID(v.id) && typeof v.event_type === "string" &&
    typeof v.destination_name === "string" && typeof v.created_at === "string" &&
    Number.isFinite(Date.parse(v.created_at)) &&
    (v.delivered_at === null || (typeof v.delivered_at === "string" && Number.isFinite(Date.parse(v.delivered_at)))) &&
    typeof v.status === "string" &&
    ["pending", "delivering", "delivered", "failed", "held_for_credits", "expired_for_credits"].includes(v.status) &&
    count(v.attempt_count) &&
    (v.credit_hold_expires_at === undefined ||
      (typeof v.credit_hold_expires_at === "string" && Number.isFinite(Date.parse(v.credit_hold_expires_at)))) &&
    (!(v.status === "held_for_credits" || v.status === "expired_for_credits") ||
      (typeof v.credit_hold_expires_at === "string" && v.attempt_count === 0 && v.delivered_at === null));
}
export function parseEventPage(v: unknown): PageResult<DeliveryEvent> | null {
  if (!object(v) || !count(v.count) || !Array.isArray(v.results) || v.results.length > 100 ||
      v.results.length > v.count || !v.results.every(eventRow) ||
      new Set(v.results.map(row => row.id)).size !== v.results.length ||
      !(v.next === null || typeof v.next === "string") ||
      !(v.previous === null || typeof v.previous === "string")) return null;
  return { count: v.count, next: v.next, previous: v.previous, results: v.results };
}
export function parseEventDetail(v: unknown, id: string): DeliveryEventDetail | null {
  if (!eventRow(v) || v.id !== id) return null;
  const d = v as unknown as Record<string, unknown>;
  if (!Array.isArray(d.attempts) ||
      ((v.status === "held_for_credits" || v.status === "expired_for_credits") && d.attempts.length !== 0) ||
      !d.attempts.every(a => object(a) &&
      count(a.attempt_number) && a.attempt_number > 0 && typeof a.created_at === "string" &&
      Number.isFinite(Date.parse(a.created_at)))) return null;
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
