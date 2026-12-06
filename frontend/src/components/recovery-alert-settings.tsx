"use client";

import { useRef, useState } from "react";
import toast from "react-hot-toast";
import { parseRecoveryAlerts, type RecoveryAlertState } from "@/lib/recovery-alerts";

export function RecoveryAlertSettings({ projectId, initial, locked, onChanging, onChanged }: {
  projectId: string;
  initial: RecoveryAlertState | null;
  locked?: boolean;
  onChanging?: () => void;
  onChanged?: (state: boolean | null) => Promise<void>;
}) {
  const [state, setState] = useState(initial);
  const [busy, setBusy] = useState(false);
  const inFlight = useRef(false);

  async function update(enabled: boolean) {
    if (inFlight.current || !state || locked) return;
    inFlight.current = true;
    setBusy(true);
    onChanging?.();
    let confirmed: boolean | null = null;
    try {
      const response = await fetch("/api/projects/" + projectId + "/recovery-alerts", {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ enabled }),
      });
      const next = response.ok ? parseRecoveryAlerts(await response.json()) : null;
      if (!next || next.enabled !== enabled) throw new Error("unconfirmed");
      setState(next);
      confirmed = next.enabled;
      toast.success(enabled ? "Recovery alerts enabled." : "Recovery alerts paused.");
    } catch {
      // Do not show an obsolete preference after an uncertain mutation.
      setState(null);
      toast.error("Could not confirm the change. Refresh to check your preference.");
    } finally {
      await onChanged?.(confirmed);
      inFlight.current = false;
      setBusy(false);
    }
  }

  return (
    <section className="delivery-alerts-rule" aria-labelledby="recovery-alert-heading">
      <div className="delivery-alerts-summary-head delivery-alerts-rule-head">
        <div>
          <h3 id="recovery-alert-heading">Recovery alerts</h3>
          {state?.enabled && <p className="muted">When a destination goes down or starts delivering again.</p>}
        </div>
        {state ? <button type="button" role="switch" aria-label="Recovery alerts" aria-checked={state.enabled}
            className="delivery-alerts-switch" disabled={busy || locked} onClick={() => void update(!state.enabled)}>
          <span className="delivery-alerts-switch-track" aria-hidden="true" />
         </button> : <span className="pill">Unavailable</span>}
      </div>
      {state?.enabled && <details className="delivery-alerts-details delivery-alerts-recovery-setting">
        <summary>About recovery alerts</summary>
        <p className="muted">Recovery means a delivery succeeded. Other deliveries may still be queued.</p>
        <p className="muted delivery-alerts-wrap">Email recipient: {state.recipient_email}</p>
      </details>}
      {!state && <p role="status" className="muted">Refresh to check your recovery alert preference.</p>}
      {state?.enabled && state.history_gap && <p role="status" className="muted">
        Some earlier observations are unavailable. Check delivery logs for retained history.
      </p>}
    </section>
  );
}

export function RecoveryAlertUnavailable({ unconfirmed }: { unconfirmed: boolean }) {
  return (
    <section className="delivery-alerts-rule" aria-labelledby="recovery-alert-heading">
      <div className="delivery-alerts-summary-head delivery-alerts-rule-head">
        <h3 id="recovery-alert-heading">Recovery alerts</h3>
        <span className="pill">{unconfirmed ? "Unconfirmed" : "Unavailable"}</span>
      </div>
      <p className="muted" role={unconfirmed ? "status" : undefined}>
        {unconfirmed
          ? "Recovery alert settings could not be loaded. Refresh to try again."
          : "This project’s delivery service doesn’t report destination outages and recovery to alerts yet. You can still use failure alerts."}
      </p>
    </section>
  );
}
