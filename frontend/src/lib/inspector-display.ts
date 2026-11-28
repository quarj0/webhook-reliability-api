import type { DeliveryAttempt } from "@/lib/types";

const utcTime = new Intl.DateTimeFormat("en-GB", {
  timeZone: "UTC",
  dateStyle: "medium",
  timeStyle: "medium",
});

export function inspectorTime(value: string) {
  return utcTime.format(new Date(value));
}

export function attemptDuration(attempt?: DeliveryAttempt) {
  const duration = attempt?.receiver_response_ms ?? attempt?.duration_ms;
  return duration == null ? "—" : duration + " ms";
}

export function attemptTimingLabel(attempt?: DeliveryAttempt) {
  return attempt?.receiver_response_ms != null ? "Receiver response" : "Attempt duration";
}
