"use client";

import { useState } from "react";
import toast from "react-hot-toast";

export type FailureAlertState = {
  enabled: boolean;
  recipient_email: string;
  recipient_policy: string;
  max_alerts_per_hour: number;
  suppressed_last_24h: number;
  pending_last_24h: number;
};

export function FailureAlertSettings({
  projectId,
  initial,
}: {
  projectId: string;
  initial: FailureAlertState;
}) {
  const [state, setState] = useState(initial);
  const [busy, setBusy] = useState(false);
  const root = "/api/projects/" + projectId + "/alerts";

  async function update(enabled: boolean) {
    setBusy(true);
    try {
      const response = await fetch(root, {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ enabled }),
      });
      const result = (await response.json()) as FailureAlertState & {
        detail?: string;
      };
      if (!response.ok)
        throw new Error(result.detail || "Could not update alerts.");
      setState(result);
      toast.success(
        enabled ? "Failure alerts enabled." : "Failure alerts paused.",
      );
    } catch (error) {
      toast.error((error as Error).message);
    } finally {
      setBusy(false);
    }
  }

  async function sendTest() {
    setBusy(true);
    try {
      const response = await fetch(root + "/test", { method: "POST" });
      const result = (await response.json()) as { detail?: string };
      if (!response.ok)
        throw new Error(result.detail || "Could not send a test.");
      toast.success("Test notification queued for your account email.");
    } catch (error) {
      toast.error((error as Error).message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <section
      className="integration-card"
      aria-labelledby="failure-alert-heading"
    >
      <div className="integration-head">
        <div>
          <span className="kicker">DELIVERY MONITORING</span>
          <h2 id="failure-alert-heading">Failure alerts</h2>
        </div>
        <span className="pill">{state.enabled ? "Enabled" : "Off"}</span>
      </div>
      <p>
        Email your verified workspace-owner address when an event permanently
        fails after retries. Temporary retry failures do not send alerts.
      </p>
      <p className="muted">
        Recipient: <strong>{state.recipient_email}</strong>. Maximum{" "}
        {state.max_alerts_per_hour} alerts per project per hour. No webhook
        payloads, signing secrets or receiver responses are emailed.
      </p>
      <p className="muted">
        Last 24 hours: {state.pending_last_24h} queued,{" "}
        {state.suppressed_last_24h} suppressed by preferences or limits. Inspect
        the delivery logs for all delivery outcomes.
      </p>
      <div
        className="workspace-actions"
        style={{ display: "flex", flexWrap: "wrap", gap: "10px" }}
      >
        <button
          type="button"
          className="workspace-button"
          disabled={busy}
          onClick={() => void update(!state.enabled)}
        >
          {state.enabled ? "Pause alerts" : "Enable alerts"}
        </button>
        {state.enabled && (
          <button
            type="button"
            className="workspace-button workspace-button-alt"
            disabled={busy}
            onClick={() => void sendTest()}
          >
            Send a test email
          </button>
        )}
      </div>
    </section>
  );
}
