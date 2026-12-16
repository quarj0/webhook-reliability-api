import type { ReactNode } from "react";
import { recoveryPolicyStatus, type RecoverySettings } from "@/lib/project-recovery";

export function DashboardRecoveryBadge({ state, destinationId, active }: {
  state: RecoverySettings | null | undefined; destinationId: string; active?: boolean;
}) {
  const status = recoveryPolicyStatus(state, destinationId, active);
  return <span className="hs-recovery-badge" data-on={status === "Auto-Replay ON"}>{status}</span>;
}

export function DashboardRecoverySummary({ state, action }: { state: RecoverySettings | null; action?: ReactNode }) {
  const total = state?.destinations.length ?? 0;
  const active = state?.included && state.available ? state.destinations.filter(item => item.active && item.effective).length : 0;
  return <section className="hs-recovery-policy-bar" aria-label="Automatic replay summary">
    <div>
      <h2>Dead Letter Queue &amp; Outage Recovery</h2>
      {state?.included && state.available
        ? <p><span className="hs-recovery-badge" data-on={active > 0}>Auto-Replay Active on {active}/{total} Destinations</span></p>
        : <p><span className="hs-recovery-badge">{state && !state.included ? "Manual Only" : "Auto-Replay Unavailable"}</span></p>}
      <p>Automatic recovery preserves the delivery ID and does not consume another event unit. Manual replay remains available.</p>
    </div>
    {action}
  </section>;
}

export function LiveRecoveryContract({ state }: { state: RecoverySettings }) {
  return <div className="hs-recovery-contract">
    <label>Trigger
      <select value="on-recovery" disabled>
        <option value="on-recovery">When endpoint recovers</option>
        <option value="scheduled" disabled>Scheduled sweeps · Unavailable</option>
      </select>
    </label>
    <label>Replay cap <input value={state.max_replays_per_event} readOnly aria-label="Replay cap per event"/></label>
    <p>Live supports recovery after a successful delivery to the receiver. Scheduled sweeps and custom replay caps aren’t available.</p>
  </div>;
}
