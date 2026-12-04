"use client";

import Link from "next/link";
import { useEffect, useRef, useState } from "react";
import { DeliveryAttemptTimeline, JsonPanel } from "@/components/delivery-attempt-timeline";
import { deliveryTimeLabel } from "@/lib/delivery-time";
import type { DeliveryEventDetail } from "@/lib/types";

export function DeliveryInspector({ projectId, eventId, onClose }: {
  projectId: string;
  eventId: string;
  onClose: () => void;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  const [result, setResult] = useState<DeliveryEventDetail | "unavailable" | null>(null);
  const detailPath = "/projects/" + projectId + "/events/" + eventId;
  function dismiss() {
    dialog.current?.close();
    onClose();
  }

  useEffect(() => {
    const element = dialog.current;
    if (!element) return;
    element.showModal();
    return () => element.close();
  }, []);

  useEffect(() => {
    const controller = new AbortController();
    fetch("/api" + detailPath, { signal: controller.signal, cache: "no-store" })
      .then(async (response) => {
        if (!response.ok) throw new Error("Could not load delivery details.");
        return await response.json() as DeliveryEventDetail;
      })
      .then((detail) => { if (!controller.signal.aborted) setResult(detail); })
      .catch(() => { if (!controller.signal.aborted) setResult("unavailable"); });
    return () => controller.abort();
  }, [detailPath]);

  return (
    <dialog ref={dialog} className="delivery-inspector" aria-labelledby="delivery-inspector-heading"
      onCancel={(event) => { event.preventDefault(); dismiss(); }}>
      <header className="delivery-inspector-header">
        <div>
          <h2 id="delivery-inspector-heading">{result && result !== "unavailable"
            ? result.event_type : "Delivery inspector"}</h2>
          <Link className="workspace-back" href={"/dashboard" + detailPath}>Open full details</Link>
        </div>
        <button type="button" className="workspace-button workspace-button-alt" onClick={dismiss}>Close</button>
      </header>
      <div className="delivery-inspector-content">
        {result === null && <p role="status">Loading delivery details…</p>}
        {result === "unavailable" && <p role="alert">Could not load delivery details.</p>}
        {result && result !== "unavailable" && (
          <>
            <dl className="event-facts activity-facts">
              <div><dt>Event ID</dt><dd>{result.id}</dd></div>
              <div><dt>Status</dt><dd className={"activity-status status-" + result.status}>{result.status}</dd></div>
              <div><dt>Destination</dt><dd>{result.destination_name}</dd></div>
              <div><dt>Origin</dt><dd>{result.origin}</dd></div>
              <div><dt>Accepted</dt><dd>{new Date(result.created_at).toLocaleString("en-GB", { timeZone: "UTC" })} UTC</dd></div>
              <div><dt>Time to delivery</dt><dd>{deliveryTimeLabel(result.created_at, result.delivered_at)}</dd></div>
              {result.next_attempt_at && (
                <div><dt>Next retry</dt><dd>{new Date(result.next_attempt_at).toLocaleString("en-GB", { timeZone: "UTC" })} UTC</dd></div>
              )}
            </dl>
            {result.last_error && <p className="activity-error">{result.last_error}</p>}
            <JsonPanel label="Event payload (redacted)" value={result.payload}/>
            <DeliveryAttemptTimeline attempts={result.attempts} endpointUrl={result.endpoint_url}/>
          </>
        )}
      </div>
    </dialog>
  );
}
