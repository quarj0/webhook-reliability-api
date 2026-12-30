"use client";

import Link from "next/link";
import { RecoveryAlertSettings, RecoveryAlertUnavailable } from "@/components/recovery-alert-settings";
import type { RecoveryAlertState } from "@/lib/recovery-alerts";
import { alertSettingsAccess, legacyFailureEmailAccess, legacyFailureEmailSnapshot, parseAlertEntitlements, type RuleState } from "@/lib/alert-rule-policy";
import { parseNotificationCredits } from "@/lib/notification-credits";
import { useRef, useState, type ReactNode } from "react";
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
  notification_credits?: unknown;
  paid_alerts_enabled?: boolean;
  alert_entitlements?: unknown;
};

export function FailureAlertSettings({
  projectId,
  initial,
  recoveryKind = "unsupported",
  initialRecovery = null,
  channelSettings,
}: {
  projectId: string;
  initial: FailureAlertState;
  recoveryKind?: "ready" | "unsupported" | "unavailable";
  initialRecovery?: RecoveryAlertState | null;
  channelSettings?: ReactNode;
}) {
  const [state, setState] = useState(initial);
  const [failure, setFailure] = useState<RuleState>(initial.enabled === true ? "on" : initial.enabled === false ? "off" : "unconfirmed");
  const [recovery, setRecovery] = useState<RuleState>(initialRecovery
    ? initialRecovery.enabled ? "on" : "off"
    : recoveryKind === "unsupported" ? "unsupported" : "unconfirmed");
  const [rulePending, setRulePending] = useState(false);
  const policy = parseAlertEntitlements(state.alert_entitlements);
  // Only an initially absent capability permits the legacy email-only contract.
  // Invalid explicit entitlements or a lost modern snapshot remain fail-closed.
  const legacy = legacyFailureEmailAccess(initial, state);
  const settings = alertSettingsAccess(policy, failure, recovery);
  const editable = !rulePending && settings === "enabled";
  const emailEditable = editable || (legacy && !rulePending && failure === "on");
  const paid = policy?.tier === "paid";
  const free = policy?.tier === "free";
  const [write, setWrite] = useState<null | "rule" | "test" | "paid" | "limit">(null);
  const [refreshing, setRefreshing] = useState(false);
  const [limitUnknown, setLimitUnknown] = useState(false);
  const [budgetUnknown, setBudgetUnknown] = useState(false);
  const pending = useRef(false);
  const refreshLock = useRef(false);
  const currentLimit = includedAlertLimit(state.alerts_per_hour, state.max_alerts_per_hour);
  const [draftLimit, setDraftLimit] = useState(currentLimit ?? 1);
  const root = "/api/projects/" + projectId + "/alerts";
  const budget = parseWorkspaceNotificationBudget(state.workspace_notification_budget);
  const credits = parseNotificationCredits(state.notification_credits);
  const [paidUnknown, setPaidUnknown] = useState(false);

  async function refreshBudget() {
    const response = await boundedBackendRead<{ workspace_notification_budget: unknown; notification_credits?: unknown; paid_alerts_enabled?: boolean }>(
      signal => fetch(root, { signal, cache: "no-store" }), result => result.json(), 5000,
    );
    if (!response?.ok || !response.data || !Object.hasOwn(response.data, "workspace_notification_budget")) {
      setBudgetUnknown(true);
      return;
    }
    const raw = response.data.workspace_notification_budget;
    if (raw !== null && !parseWorkspaceNotificationBudget(raw)) { setBudgetUnknown(true); return; }
    const freshCredits = parseNotificationCredits(response.data.notification_credits);
    const paid = response.data.paid_alerts_enabled;
    if (credits && (!freshCredits || typeof paid !== "boolean")) { setBudgetUnknown(true); return; }
    setState(previous => ({ ...previous, workspace_notification_budget: raw, ...(freshCredits && typeof paid === "boolean" ? { notification_credits: freshCredits, paid_alerts_enabled: paid } : {}) }));
    if (freshCredits) setPaidUnknown(false);
    setBudgetUnknown(false);
  }

  async function syncRules(nextRecovery?: boolean | null) {
    if (nextRecovery !== undefined) setRecovery(nextRecovery === null ? "unconfirmed" : nextRecovery ? "on" : "off");
    setRulePending(true);
    try {
      const result = await boundedBackendRead<Partial<FailureAlertState>>(
        signal => fetch(root, { signal, cache: "no-store" }), response => response.json(), 5000,
      );
      const snapshot = result?.data;
      const entitlement = parseAlertEntitlements(snapshot?.alert_entitlements);
      const cap = includedAlertLimit(snapshot?.alerts_per_hour, snapshot?.max_alerts_per_hour);
      if (!result?.ok || !entitlement || cap === null || typeof snapshot?.enabled !== "boolean" ||
          snapshot.max_alerts_per_hour !== entitlement.max_alerts_per_hour) {
        setState(previous => ({ ...previous, alert_entitlements: undefined }));
        return;
      }
      const enabled = snapshot.enabled;
      setState(previous => ({ ...previous, enabled,
        alert_entitlements: entitlement, alerts_per_hour: cap, max_alerts_per_hour: entitlement.max_alerts_per_hour }));
      setFailure(enabled ? "on" : "off");
      setDraftLimit(cap);
      setLimitUnknown(false);
    } finally {
      setRulePending(false);
    }
  }

  async function update(enabled: boolean) {
    if (pending.current || rulePending || (!policy && !legacy) || failure === "unconfirmed") return;
    pending.current = true;
    setRulePending(true);
    setWrite("rule");
    try {
      const response = await fetch(root, {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ enabled }),
      });
      const result = (await response.json()) as FailureAlertState & {
        detail?: string;
      };
      if (!response.ok || result.enabled !== enabled || (!parseAlertEntitlements(result.alert_entitlements) && !(legacy && legacyFailureEmailSnapshot(result))))
        throw new Error(result.detail || "Could not confirm the alert rule.");
      setState(result);
      setFailure(enabled ? "on" : "off");
      setDraftLimit(includedAlertLimit(result.alerts_per_hour, result.max_alerts_per_hour) ?? 1);
      setLimitUnknown(false);
      setBudgetUnknown(false);
      toast.success(
        enabled ? "Failure alerts enabled." : "Failure alerts paused.",
      );
    } catch (error) {
      setFailure("unconfirmed");
      toast.error((error as Error).message);
    } finally {
      pending.current = false;
      setRulePending(false);
      setWrite(null);
    }
  }

  async function sendTest() {
    if (pending.current || !emailEditable || failure !== "on") return;
    pending.current = true;
    setWrite("test");
    try {
      const response = await fetch(root + "/test", { method: "POST" });
      const result = (await response.json()) as { detail?: string };
      if (!response.ok)
        throw new Error(result.detail || "Could not send a test.");
      toast.success("Test notification queued for your account email.");
      if (budget || credits) await refreshBudget();
    } catch (error) {
      toast.error((error as Error).message);
    } finally {
      pending.current = false;
      setWrite(null);
    }
  }

  async function setPaid(enabled: boolean) {
    if (pending.current || !editable || !paid || paidUnknown || !credits) return;
    if (enabled && !window.confirm("Use prepaid notification credits when the included allowance is exhausted? Each newly queued extra notification reserves one credit. No automatic purchases.")) return;
    pending.current = true; setWrite("paid");
    try {
      const response = await boundedBackendRead<{ paid_alerts_enabled?: unknown; notification_credits?: unknown }>(
        signal => fetch(root, { method: "PATCH", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ paid_alerts_enabled: enabled }), signal }),
        r => r.json(), 6000,
      );
      const snapshot = parseNotificationCredits(response?.data?.notification_credits);
      if (!response?.ok || response.data?.paid_alerts_enabled !== enabled || !snapshot) throw new Error("unconfirmed");
      setState(previous => ({ ...previous, paid_alerts_enabled: enabled, notification_credits: snapshot }));
      toast.success(enabled ? "Paid overflow enabled." : "Paid overflow paused.");
    } catch { setPaidUnknown(true); toast.error("Preference unconfirmed. Refresh before changing it again."); }
    finally { pending.current = false; setWrite(null); }
  }

  async function saveLimit() {
    if (pending.current || !editable || !paid || limitUnknown || currentLimit === null ||
        includedAlertLimit(draftLimit, state.max_alerts_per_hour) === null) return;
    pending.current = true;
    setWrite("limit");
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
      if (budget || credits) await refreshBudget();
      toast.success("Hourly notification limit saved.");
    } catch {
      setLimitUnknown(true);
      toast.error("Could not confirm the limit. Refresh before changing it again.");
    } finally {
      pending.current = false;
      setWrite(null);
    }
  }

  return (
    <>
      <section className="integration-card delivery-alerts-rules" aria-labelledby="alert-rules-heading">
        <div className="delivery-alerts-summary-head">
          <div>
            <h2 id="alert-rules-heading">Alert rules</h2>
          </div>
        </div>
        <section className="delivery-alerts-rule" aria-labelledby="failure-alert-heading">
          <div className="delivery-alerts-summary-head delivery-alerts-rule-head">
            <div>
              <h3 id="failure-alert-heading">Failure alerts</h3>
              {failure === "on" && <p className="muted">After all delivery retries fail.</p>}
            </div>
            {failure === "unconfirmed" ? <span className="pill">Unconfirmed</span> :
              <button type="button" role="switch" aria-label="Failure alerts" aria-checked={failure === "on"}
                className="delivery-alerts-switch" disabled={write !== null || rulePending || (!policy && !legacy)}
                onClick={() => void update(failure !== "on")}>
                <span className="delivery-alerts-switch-track" aria-hidden="true" />
              </button>}
          </div>
          {failure === "on" && <div className="delivery-alerts-rule-setting">
            <span className="muted">Test your failure alert by email.</span>
            <button type="button" className="workspace-button workspace-button-alt"
              disabled={write !== null || !emailEditable} onClick={() => void sendTest()}>Send test email</button>
          </div>}
        </section>
        {paid && policy?.recovery && (policy.recovery_available && recoveryKind === "ready" ?
          <RecoveryAlertSettings projectId={projectId} initial={initialRecovery} locked={rulePending || write !== null}
            onChanging={() => setRulePending(true)} onChanged={syncRules} /> :
          <RecoveryAlertUnavailable unconfirmed={policy.recovery_available && recoveryKind === "unavailable"} />)}
        {rulePending ? <p className="muted" role="status">Checking alert settings…</p> :
          settings === "off" ? <p className="muted">Turn on an alert rule to change the limit or channels.</p> :
          settings === "unconfirmed" && (!legacy || failure === "unconfirmed") && <div className="delivery-alerts-rule-setting">
            <p className="muted" role="status">Alert settings could not be confirmed.</p>
            <button type="button" className="workspace-button workspace-button-alt"
              onClick={() => window.location.reload()}>Refresh alert settings</button>
          </div>}
      {paid && policy && currentLimit !== null && (
        <fieldset className="delivery-alerts-limit-options" disabled={!editable || write !== null || limitUnknown}>
          <legend className="delivery-alerts-rule-cap-legend">Included alerts per hour</legend>
          <p id="included-alert-limit-help" className="muted text-sm">Shared cap · resets hourly in UTC</p>
          <div className="delivery-alerts-limit-choices">
            {Array.from({ length: policy.max_alerts_per_hour }, (_, index) => index + 1).map(value => (
              <label key={value} className="delivery-alerts-limit-choice">
                <input
                  type="radio"
                  className="delivery-alerts-radio"
                  name={"included-alert-limit-" + projectId}
                  value={value}
                  checked={draftLimit === value}
                  aria-label={value + " per hour"}
                  aria-describedby="included-alert-limit-help"
                  onChange={() => setDraftLimit(value)}
                />
                {value}
              </label>
            ))}
          </div>
          {draftLimit !== currentLimit && !limitUnknown && <button type="button" className="workspace-button workspace-button-alt"
            disabled={write !== null} onClick={() => void saveLimit()}>Save limit</button>}
          {limitUnknown && <p role="status" className="muted">Limit unconfirmed. Refresh to check the saved setting.</p>}
        </fieldset>
      )}
        {free && <p className="delivery-alerts-rule-setting">Included alerts: 1 per UTC hour.</p>}
        {free && editable && <div className="delivery-alerts-rule-setting">
          <span className="muted">Compare paid plans for recovery alerts, more channels, and a higher hourly limit.</span>
          <Link className="workspace-back" href="/dashboard?mode=production&section=billing">See plans</Link>
        </div>}
      </section>
      {free ? <section className="integration-card delivery-alerts-channels" aria-labelledby="free-channel-heading">
        <div className="delivery-alerts-summary-head">
          <div><h2 id="free-channel-heading">Channels</h2><p className="muted">Email · verified workspace owner</p></div>
          <span className="pill">{editable ? "Failure alerts only" : "Read-only"}</span>
        </div>
      </section> : channelSettings && <fieldset className="delivery-alerts-channel-access" aria-label="Notification channel settings" disabled={!editable}
        data-channel-settings={rulePending ? "checking" : editable ? "editable" : "read-only"}>
        {channelSettings}
      </fieldset>}
      <details className="integration-card delivery-alerts-more">
        <summary>Usage and more settings</summary>
        <dl className="delivery-alerts-metrics" aria-label="Project notifications in the last 24 hours">
          <div><dt>Queued · 24h</dt><dd>{state.pending_last_24h.toLocaleString()}</dd></div>
          <div><dt>Suppressed · 24h</dt><dd>{state.suppressed_last_24h.toLocaleString()}</dd></div>
        </dl>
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
        <button type="button" className="workspace-button workspace-button-alt" disabled={refreshing || !editable} onClick={async () => {
          if (refreshLock.current || !editable) return;
          refreshLock.current = true; setRefreshing(true);
          try { await refreshBudget(); } finally { refreshLock.current = false; setRefreshing(false); }
        }}>Refresh budget</button>
      </section>}
      {editable && paid && credits && (credits.paid_admission_available || credits.balance > 0 || state.paid_alerts_enabled === true) && (
        <section className="delivery-setup-widget my-3" aria-label="Paid notification credits">
          <h3>Paid notification overflow</h3>
          <p><strong>{credits.balance.toLocaleString()}</strong> workspace credits remaining</p>
          <p className="muted text-sm">Only newly queued extra notifications reserve paid credits, after included limits. No automatic purchases. Reserved credits are not restored on delivery retries or suppression.</p>
          {credits.paid_admission_available && <p className="muted text-sm">Extra reservations per UTC hour: up to {credits.project_hour_limit} per project and {credits.workspace_hour_limit} across the workspace.</p>}
          <div className="workspace-actions">
            <button className="workspace-button workspace-button-alt" disabled={write !== null || paidUnknown || (!credits.paid_admission_available && !state.paid_alerts_enabled)} onClick={() => void setPaid(!state.paid_alerts_enabled)}>
              {state.paid_alerts_enabled ? "Pause paid overflow" : "Enable paid overflow"}
            </button>
            <button className="workspace-button workspace-button-alt" disabled={refreshing} onClick={async () => {
              if (refreshLock.current) return; refreshLock.current = true; setRefreshing(true);
              try { await refreshBudget(); } finally { refreshLock.current = false; setRefreshing(false); }
            }}>Refresh credits</button>
            <Link className="workspace-back" href="/dashboard?mode=production&section=billing">Buy notification credits</Link>
          </div>
          <p role="status" className="muted">{paidUnknown || budgetUnknown ? "Snapshot or preference unconfirmed. Refresh to reconcile." : state.paid_alerts_enabled ? "Paid overflow opted in." : "Paid overflow off."}</p>
        </section>
      )}
      </details>
    </>
  );
}
