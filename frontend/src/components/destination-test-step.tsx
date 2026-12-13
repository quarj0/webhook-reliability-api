"use client";

import Link from "next/link";
import { useEffect, useRef, useState, type FormEvent } from "react";
import { Check, FlaskConical, X } from "lucide-react";

import { readTestResponse } from "@/lib/destination-test-response";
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
  | { state: "go"; error?: string; submitting?: boolean }
  | DeliveryResult
  | { state: "error"; message: string; canRetry: boolean };

export function DestinationTestStep({
  projectId,
  destination,
  onDone,
}: {
  projectId: string;
  destination: Destination;
  onDone: () => void;
}) {
  const [outcome, setOutcome] = useState<Outcome>({ state: "ready" });
  const inFlight = useRef(false);
  const goRequestId = useRef<string | null>(null);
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
        const response = await fetch(
          `/api/projects/${projectId}/events/${pendingId}`,
          {
            signal: controller.signal,
            cache: "no-store",
          },
        );
        if (response.ok) {
          const result = (await response.json()) as { status?: string } | null;
          if (
            !controller.signal.aborted &&
            (result?.status === "delivered" || result?.status === "failed")
          ) {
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
      const preview = await readTestResponse(signal => fetch("/api/support/project-actions/preview", {
        signal,
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(action),
      }), 8000);
      const draft = preview?.data as { code?: string; approval_id?: string; detail?: string } | null;
      if (!preview || !draft) throw new Error("Could not prepare a test delivery.");
      if (draft.code === "GO_DELIVERY_REQUIRED") {
        setOutcome({ state: "go" });
        return;
      }
      if (!preview.ok || typeof draft.approval_id !== "string") {
        throw new Error(
          typeof draft.detail === "string"
            ? draft.detail
            : "Could not prepare a test delivery.",
        );
      }
      confirming = true;
      const confirmation = await readTestResponse(signal => fetch("/api/support/project-actions/confirm", {
        signal,
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ ...action, approval_id: draft.approval_id }),
      }), 8000);
      if (!confirmation) throw new Error("Test confirmation unavailable.");
      const data = confirmation.data as { code?: string; detail?: string; result?: { id?: string } };
      if (data.code === "GO_DELIVERY_REQUIRED") setOutcome({ state: "go" });
      else if (confirmation.ok && typeof data.result?.id === "string") {
        setOutcome({ state: "accepted", id: data.result.id });
      } else if (confirmation.status < 500) {
        setOutcome({
          state: "error",
          message:
            typeof data.detail === "string"
              ? data.detail
              : "The test could not be accepted.",
          canRetry: true,
        });
      } else throw new Error("Test confirmation unavailable.");
    } catch (reason) {
      setOutcome({
        state: "error",
        message: confirming
          ? "The test result is unknown. Check Delivery logs before sending again."
          : reason instanceof Error
            ? reason.message
            : "Could not prepare the test.",
        canRetry: !confirming,
      });
    } finally {
      inFlight.current = false;
    }
  }

  async function sendGoTest(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (inFlight.current) return;
    const form = event.currentTarget;
    const input = form.elements.namedItem("delivery_key") as HTMLInputElement;
    const key = input.value.trim();
    goRequestId.current ??= crypto.randomUUID();
    inFlight.current = true;
    setOutcome({ state: "go", submitting: true });
    try {
      const response = await readTestResponse(signal => fetch(
        `/api/projects/${projectId}/destinations/${destination.id}/go-test`,
        {
          method: "POST",
          signal,
          headers: {
            "Content-Type": "application/json",
            "X-Hookstride-Delivery-Key": key,
          },
          body: JSON.stringify({ request_id: goRequestId.current }),
        },
      ), 10000);
      if (!response) throw new Error("Test confirmation unavailable.");
      const result = response.data as {
        id?: string;
        detail?: string;
      };
      if (response.status === 202 && typeof result.id === "string") {
        form.reset();
        setOutcome({ state: "accepted", id: result.id });
      } else
        setOutcome({
          state: "go",
          error: result.detail || "Go did not confirm the test.",
        });
    } catch {
      setOutcome({
        state: "go",
        error: "Could not confirm the Go test. Retry this test.",
      });
    } finally {
      inFlight.current = false;
    }
  }

  return (
    <section
      className="workspace-card destination-test-step"
      aria-label="Test destination"
    >
      <div className="workspace-card-head">
        <div>
          <p className="incoming-section-label">STEP 05 · TEST RECEIVER</p>
          <h2>
            <FlaskConical size={18} aria-hidden /> Test {destination.name}
          </h2>
          <p>
            Verify that your receiver accepts a signed request. A test uses one
            event from your allowance.
          </p>
        </div>
        <button
          type="button"
          className="workspace-button workspace-button-alt"
          onClick={onDone}
          disabled={
            outcome.state === "sending" ||
            (outcome.state === "go" && outcome.submitting)
          }
        >
          Done
        </button>
      </div>
      {"id" in outcome ? (
        <p role="status">
          {outcome.state === "delivered" && <Check size={16} aria-hidden />}
          {outcome.state === "failed" && <X size={16} aria-hidden />}
          {resultMessage[outcome.state]}{" "}
          <Link href={activity + "/" + outcome.id}>
            View the delivery result
          </Link>
        </p>
      ) : outcome.state === "go" ? (
        <>
          <form
            className="workspace-form-grid"
            onSubmit={(event) => void sendGoTest(event)}
          >
            <label className="workspace-field">
              <span>Project delivery API key</span>
              <input
                type="password"
                name="delivery_key"
                autoComplete="off"
                placeholder="whrk_…"
                required
                maxLength={65}
                disabled={outcome.submitting}
              />
            </label>
            {outcome.error && (
              <p className="error workspace-full" role="alert">
                {outcome.error}
              </p>
            )}
            <div className="workspace-actions workspace-full">
              <button
                type="submit"
                className="workspace-button"
                disabled={outcome.submitting}
              >
                {outcome.submitting ? "Sending…" : "Send Go signed test"}
              </button>
              <Link href={activity}>Open delivery logs</Link>
            </div>
          </form>
        </>
      ) : (
        <>
          {outcome.state === "error" && <p role="alert">{outcome.message}</p>}
          {outcome.state !== "error" || outcome.canRetry ? (
            <button
              type="button"
              className="workspace-button"
              disabled={outcome.state === "sending"}
              onClick={() => void sendTest()}
            >
              {outcome.state === "sending" ? "Sending…" : "Send signed test"}
            </button>
          ) : (
            <Link href={activity}>Open delivery logs</Link>
          )}
        </>
      )}
    </section>
  );
}
