import type { DeliveryEvent } from "@/lib/types";

type DeliveryState = DeliveryEvent["status"];

export type DeliveryGuidance = {
  title: string;
  detail: string;
};

// Diagnostic advice uses only typed delivery state and HTTP code.
// Never interpolate receiver response bodies, URLs, credentials, or payloads.
export function guidanceForDelivery(
  state: DeliveryState,
  httpStatus: number | null,
  nextAttemptScheduled: boolean,
): DeliveryGuidance {
  if (state === "held_for_credits")
    return {
      title: "Held for credits",
      detail: "The event was accepted and is waiting for available credits before delivery. No attempt has been made.",
    };
  if (state === "expired_for_credits")
    return {
      title: "Expired while awaiting credits",
      detail: "This event expired without delivery or charge. Its payload is no longer retained.",
    };
  if (state === "delivered")
    return {
      title: "Delivered",
      detail:
        "The receiver returned a successful response. Confirm its own processing completed.",
    };
  if (state === "pending" && httpStatus == null)
    return {
      title: "Queued",
      detail: "The event is waiting for its first delivery attempt.",
    };
  if (state === "delivering")
    return {
      title: "Delivery in progress",
      detail: "An attempt is underway. Refresh activity to inspect the result.",
    };

  let title = "Check the destination";
  let detail =
    "Review the receiving application's availability, DNS, TLS and network settings.";
  if (httpStatus === 401 || httpStatus === 403) {
    title = "Receiver rejected authentication";
    detail =
      "Check the receiver's Hookstride signature, timestamp validation, and configured authentication credentials. Never send secrets to Support.";
  } else if (httpStatus === 404) {
    title = "Receiver path not found";
    detail =
      "Confirm the exact HTTPS destination URL and webhook route in the receiving application.";
  } else if (httpStatus === 429) {
    title = "Receiver is rate limiting";
    detail =
      "Review the receiver's request limits and whether it can accept delivery retries.";
  } else if (httpStatus === 408 || httpStatus === 504) {
    title = "Receiver timed out";
    detail =
      "Check the receiver's responsiveness and any upstream gateway or application timeouts.";
  } else if (httpStatus === 409) {
    title = "Receiver reported a conflict";
    detail =
      "Check idempotent processing and the receiver's response for duplicate events.";
  } else if (httpStatus != null && httpStatus >= 500 && httpStatus <= 599) {
    title = "Receiver returned a server error";
    detail =
      "Inspect the receiving application's logs and dependencies before replaying.";
  } else if (httpStatus != null && httpStatus >= 300 && httpStatus <= 399) {
    title = "Receiver returned a redirect";
    detail =
      "Set the destination to the final HTTPS URL. Hookstride does not follow outbound redirects.";
  } else if (httpStatus != null && httpStatus >= 400 && httpStatus <= 499) {
    title = "Receiver rejected the event";
    detail =
      "Check the expected payload schema, content type and the receiving endpoint's validation.";
  }
  return {
    title,
    detail: nextAttemptScheduled
      ? detail +
        " A further attempt is scheduled; inspect the timeline after it runs."
      : detail +
        " Before manual replay, make sure the receiver handles duplicate event IDs safely.",
  };
}
