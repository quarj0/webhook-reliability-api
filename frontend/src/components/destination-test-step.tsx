"use client";

import Link from "next/link";
import { useEffect, useRef, useState } from "react";
import { Check, FlaskConical, X } from "lucide-react";

import type { Destination } from "@/lib/types";

type DeliveryResult = {
  state: "accepted" | "delivered" | "failed" | "unconfirmed";
  id: string;
};

const resultMessage: Record<DeliveryResult["state"], string> = {
  accepted: "Test accepted for delivery. Waiting for the receiver.",
  delivered: "Receiver accepted the signed test.",
  failed: "The signed test failed.",
  unconfirmed: "Test delivery is still unconfirmed.",
};

type Outcome =
  | { state: "ready" }
  | { state: "sending" }
  | { state: "go" }
  | DeliveryResult
  | { state: "error"; message: string; canRetry: boolean };

export function DestinationTestStep({ projectId, destination, onDone }: {
  projectId: string;
  destination: Destination;
  onDone: () => void;
}) {
  const [outcome, setOutcome] = useState<Outcome>({ state: "ready" });
  const inFlight = useRef(false);
  const activity = `/dashboard/projects/${projectId}/events`;
  const pendingId = outcome.state === "accepted" ? outcome.id : null;

  useEffect(() => {
    if (!pendingId) return;
    const controller = new AbortController();
    let nextCheck: number | undefined;
    const deadline = window.setTimeout(() => {
      controller.abort();
      window.clearTimeout(nextCheck);
      setOutcome({ state: "unconfirmed", id: pendingId });
    }, 20_000);

    const checkResult = async () => {
      try {
        const response = await fetch(`/api/projects/${projectId}/events/${pendingId}`, {
          signal: controller.signal,
          cache: "no-store",
        });
        if (response.ok) {
          const result = await response.json() as { status?: string } | null;
          if (!controller.signal.aborted && (result?.status === "delivered" || result?.status === "failed")) {
            window.clearTimeout(deadline);
            setOutcome({ state: result.status, id: pendingId });
            return;
          }
        }
      } catch {
        // A failed status read does not establish a failed delivery.
      }
      if (!controller.signal.aborted) {
        nextCheck = window.setTimeout(() => void checkResult(), 2_000);
      }
    };

    void checkResult();
    return () => {
      controller.abort();
      window.clearTimeout(deadline);
      window.clearTimeout(nextCheck);
    };
  }, [projectId, pendingId]);

  async function sendTest() {
    if (inFlight.current) return;
    inFlight.current = true;
    setOutcome({ state: "sending" });
    const action = {
      project_id: projectId,
      action: "event.test",
      payload: { destination_id: destination.id },
    };
    let confirming = false;
    try {
      const preview = await fetch("/api/support/project-actions/preview", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(action),
      });
      const draft = await preview.json();
      if (draft.code === "GO_DELIVERY_REQUIRED") {
        setOutcome({ state: "go" });
        return;
      }
      if (!preview.ok || typeof draft.approval_id !== "string") {
        throw new Error(typeof draft.detail === "string" ? draft.detail : "Could not prepare a test delivery.");
      }
      confirming = true;
      const confirmation = await fetch("/api/support/project-actions/confirm", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ ...action, approval_id: draft.approval_id }),
      });
      const data = await confirmation.json();
      if (data.code === "GO_DELIVERY_REQUIRED") setOutcome({ state: "go" });
      else if (confirmation.ok && typeof data.result?.id === "string") {
        setOutcome({ state: "accepted", id: data.result.id });
      } else if (confirmation.status < 500) {
        setOutcome({
          state: "error",
          message: typeof data.detail === "string" ? data.detail : "The test could not be accepted.",
          canRetry: true,
        });
      } else throw new Error("Test confirmation unavailable.");
    } catch (reason) {
      setOutcome({
        state: "error",
        message: confirming ? "The test result is unknown. Check Delivery logs before sending again."
          : reason instanceof Error ? reason.message : "Could not prepare the test.",
        canRetry: !confirming,
      });
    } finally {
      inFlight.current = false;
    }
  }

  return (
    <section className="workspace-card destination-test-step" aria-label="Test destination">
      <div className="workspace-card-head">
        <div>
          <h2><FlaskConical size={18} aria-hidden/> Test {destination.name}</h2>
          <p>Verify that your receiver accepts a signed request. A test uses one event unit.</p>
        </div>
        <button type="button" className="workspace-button workspace-button-alt" onClick={onDone}
          disabled={outcome.state === "sending"}>Done</button>
      </div>
      {"id" in outcome ? (
        <p role="status">
          {outcome.state === "delivered" && <Check size={16} aria-hidden/>}
          {outcome.state === "failed" && <X size={16} aria-hidden/>}
          {resultMessage[outcome.state]}{" "}
          <Link href={activity + "/" + outcome.id}>View the delivery result</Link>
        </p>
      ) : outcome.state === "go" ? (
        <>
          <p>This project uses Go delivery. Send this test from the staging host with a project API key.</p>
          <pre className="event-json"><code>{`curl --fail-with-body -X POST "$HOOKSTRIDE_GO_API_ORIGIN/api/v1/events/" \
  -H "Authorization: Bearer $HOOKSTRIDE_API_KEY" \
  -H "Content-Type: application/json" \
  -d '{"endpoint":"${destination.id}","event_type":"webhook.test","payload":{"source":"destination_setup"}}'`}</code></pre>
          <Link href={activity}>Open delivery logs</Link>
        </>
      ) : (
        <>
          {outcome.state === "error" && <p role="alert">{outcome.message}</p>}
          {outcome.state !== "error" || outcome.canRetry
            ? <button type="button" className="workspace-button" disabled={outcome.state === "sending"}
                onClick={() => void sendTest()}>{outcome.state === "sending" ? "Sending…" : "Send signed test"}</button>
            : <Link href={activity}>Open delivery logs</Link>}
        </>
      )}
    </section>
  );
}
