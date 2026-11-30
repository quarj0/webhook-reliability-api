"use client";

import { useRef, useState } from "react";
import toast from "react-hot-toast";
import { parseRecoveryAlerts, type RecoveryAlertState } from "@/lib/recovery-alerts";

export function RecoveryAlertSettings({ projectId, initial }: {
  projectId: string;
  initial: RecoveryAlertState | null;
}) {
  const [state, setState] = useState(initial);
  const [busy, setBusy] = useState(false);
  const inFlight = useRef(false);

  async function update(enabled: boolean) {
    if (inFlight.current || !state) return;
    inFlight.current = true;
    setBusy(true);
    try {
      const response = await fetch("/api/projects/" + projectId + "/recovery-alerts", {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ enabled }),
      });
      const next = response.ok ? parseRecoveryAlerts(await response.json()) : null;
      if (!next || next.enabled !== enabled) throw new Error("unconfirmed");
      setState(next);
      toast.success(enabled ? "Recovery alerts enabled." : "Recovery alerts paused.");
    } catch {
      // Do not show an obsolete preference after an uncertain mutation.
      setState(null);
      toast.error("Could not confirm the change. Refresh to check your preference.");
    } finally {
      inFlight.current = false;
      setBusy(false);
    }
  }

  return (
    <section className="integration-card" aria-labelledby="recovery-alert-heading">
      <div className="integration-head">
        <div>
          <h2 id="recovery-alert-heading">Recovery alerts</h2>
          <p className="muted">Know when a destination becomes temporarily unavailable and when a delivery succeeds again.</p>
        </div>
        <span className="pill">{state ? (state.enabled ? "Enabled" : "Off") : "Unavailable"}</span>
      </div>
      <p>
        These optional notifications are separate from permanent failure alerts. They do
        not include webhook contents, and a recovery notice does not mean the entire
        backlog has been delivered. Both alert types share the project notification limit.
      </p>
      {state ? (
        <>
          <p className="muted" style={{ overflowWrap: "anywhere" }}>
            Email recipient: <strong>{state.recipient_email}</strong> (verified workspace owner).
          </p>
          {state.history_gap && (
            <p role="status" className="muted">
              Some earlier recovery observations are no longer available. Review delivery logs for retained history.
            </p>
          )}
          <div className="workspace-actions" style={{ display: "flex", flexWrap: "wrap", gap: "10px" }}>
            <button type="button" className="workspace-button" disabled={busy}
              onClick={() => void update(!state.enabled)}>
              {busy ? "Saving…" : state.enabled ? "Pause recovery alerts" : "Enable recovery alerts"}
            </button>
          </div>
        </>
      ) : (
        <p role="status" className="muted">
          Recovery alert preferences could not be confirmed. Refresh the page before making changes.
        </p>
      )}
    </section>
  );
}
