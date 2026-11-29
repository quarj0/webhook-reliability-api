"use client";

import { useRef, useState } from "react";
import { boundedBackendRead } from "@/lib/bounded-backend-read";
import { alertLimitConfirmed, includedAlertLimit, parseWorkspaceNotificationBudget } from "@/lib/alert-allowance";
import toast from "react-hot-toast";

export type FailureAlertState = {
  enabled: boolean;
  recipient_email: string;
  recipient_policy: string;
  max_alerts_per_hour: number;
  alerts_per_hour?: number;
  suppressed_last_24h: number;
  pending_last_24h: number;
  workspace_notification_budget?: unknown;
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
  const [limitUnknown, setLimitUnknown] = useState(false);
  const [budgetUnknown, setBudgetUnknown] = useState(false);
  const pending = useRef(false);
  const currentLimit = includedAlertLimit(state.alerts_per_hour, state.max_alerts_per_hour);
  const [draftLimit, setDraftLimit] = useState(currentLimit ?? 1);
  const root = "/api/projects/" + projectId + "/alerts";
  const budget = parseWorkspaceNotificationBudget(state.workspace_notification_budget);

  async function refreshBudget() {
    const response = await boundedBackendRead<{ workspace_notification_budget: unknown }>(
      signal => fetch(root, { signal, cache: "no-store" }), result => result.json(), 5000,
    );
    if (!response?.ok || !response.data || !Object.hasOwn(response.data, "workspace_notification_budget")) {
      setBudgetUnknown(true);
      return;
    }
    const raw = response.data.workspace_notification_budget;
    if (raw !== null && !parseWorkspaceNotificationBudget(raw)) { setBudgetUnknown(true); return; }
    setState(previous => ({ ...previous, workspace_notification_budget: raw }));
    setBudgetUnknown(false);
  }

  async function update(enabled: boolean) {
    if (pending.current) return;
    pending.current = true;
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
      setDraftLimit(includedAlertLimit(result.alerts_per_hour, result.max_alerts_per_hour) ?? 1);
      setLimitUnknown(false);
      setBudgetUnknown(false);
      toast.success(
        enabled ? "Failure alerts enabled." : "Failure alerts paused.",
      );
    } catch (error) {
      toast.error((error as Error).message);
    } finally {
      pending.current = false;
      setBusy(false);
    }
  }

  async function sendTest() {
    if (pending.current) return;
    pending.current = true;
    setBusy(true);
    try {
      const response = await fetch(root + "/test", { method: "POST" });
      const result = (await response.json()) as { detail?: string };
      if (!response.ok)
        throw new Error(result.detail || "Could not send a test.");
      toast.success("Test notification queued for your account email.");
      if (budget) await refreshBudget();
    } catch (error) {
      toast.error((error as Error).message);
    } finally {
      pending.current = false;
      setBusy(false);
    }
  }

  async function saveLimit() {
    if (pending.current || limitUnknown || currentLimit === null ||
        includedAlertLimit(draftLimit, state.max_alerts_per_hour) === null) return;
    pending.current = true;
    setBusy(true);
    try {
      const response = await fetch(root, {
        method: "PATCH", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ alerts_per_hour: draftLimit }),
        signal: AbortSignal.timeout(5000),
      });
      if (!response.ok) throw new Error("unconfirmed");
      const result: unknown = await response.json();
      if (!alertLimitConfirmed(result, draftLimit)) throw new Error("unconfirmed");
      setState(previous => ({ ...previous, alerts_per_hour: draftLimit }));
      if (budget) await refreshBudget();
      toast.success("Hourly notification limit saved.");
    } catch {
      setLimitUnknown(true);
      toast.error("Could not confirm the limit. Refresh before changing it again.");
    } finally {
      pending.current = false;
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
        Recipient: <strong style={{ overflowWrap: "anywhere" }}>{state.recipient_email}</strong>.{" "}
        {currentLimit === null ? "Maximum " + state.max_alerts_per_hour : "Current limit: " + currentLimit + " (maximum " + state.max_alerts_per_hour + ")"} included notifications per project per UTC hour. No webhook
        payloads, signing secrets or receiver responses are emailed.
      </p>
      {currentLimit !== null && (
        <div className="my-3">
          <label className="block text-sm" htmlFor="included-alert-limit">Hourly notification limit</label>
          <div className="mt-2 flex flex-wrap items-center gap-2">
            <select id="included-alert-limit" className="field w-auto max-w-full"
              value={draftLimit} disabled={busy || limitUnknown}
              onChange={event => setDraftLimit(Number(event.target.value))}>
              {[1, 2, 3, 4, 5].map(value => (
                <option key={value} value={value}>{value} per hour</option>
              ))}
            </select>
            <button type="button" className="workspace-button workspace-button-alt"
              disabled={busy || limitUnknown || draftLimit === currentLimit}
              onClick={() => void saveLimit()}>Save limit</button>
          </div>
          <p className="muted text-sm mt-2">
            Shared across terminal failure, recovery and test emails. New notifications
            reserve a slot in the current UTC hour; changing the limit does not reset
            used slots. A test uses one available slot and can be queued at most once per UTC hour. Previously queued notifications and retries may arrive later.
          </p>
          {limitUnknown && <p role="status" className="muted">Limit unconfirmed. Refresh to check the saved setting.</p>}
        </div>
      )}
      {budget && <section aria-label="Workspace notification budget" className="delivery-setup-widget my-3">
        <h3>Shared workspace notification budget</h3>
        <p className="muted text-sm">Applies to included notification reservations across all projects, independent of event credits.</p>
        <div className="workspace-form-grid my-3">
          <div><strong>Current UTC hour</strong><p>{budget.hour_reserved.toLocaleString()}{budget.hour_limit === null ? " reserved" : " / " + budget.hour_limit.toLocaleString() + " reserved"}</p>
            <small>{budget.hour_limit !== null && Math.max(0, budget.hour_limit - budget.hour_reserved).toLocaleString() + " remaining"}</small></div>
          <div><strong>Current UTC month</strong><p>{budget.month_reserved.toLocaleString()}{budget.month_limit === null ? " reserved" : " / " + budget.month_limit.toLocaleString() + " reserved"}</p>
            <small>{budget.month_limit !== null && Math.max(0, budget.month_limit - budget.month_reserved).toLocaleString() + " remaining"}</small></div>
        </div>
        <p className="muted text-sm" role="status">{budgetUnknown ? "Could not refresh; showing the last known reservations." : "Last loaded reservation snapshot. Actual admission is checked by the backend."}</p>
        <button type="button" className="workspace-button workspace-button-alt" disabled={busy} onClick={async () => {
          if (pending.current) return;
          pending.current = true; setBusy(true);
          try { await refreshBudget(); } finally { pending.current = false; setBusy(false); }
        }}>Refresh budget</button>
      </section>}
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
