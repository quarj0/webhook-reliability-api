import type { ReactNode } from "react";
import { recoveryPolicyStatus, type RecoverySettings } from "@/lib/project-recovery";

export function DashboardRecoveryBadge({ state, destinationId, active }: {
  state: RecoverySettings | null | undefined; destinationId: string; active?: boolean;
}) {
  const status = recoveryPolicyStatus(state, destinationId, active);
  return <span className="hs-recovery-badge" data-on={status === "Auto-Replay ON"}>{status}</span>;
}

export function DashboardRecoverySummary({ state, action, count }: { state: RecoverySettings | null; action?: ReactNode; count?: number }) {
  const total = state?.destinations.length ?? 0;
  const active = state?.included && state.available ? state.destinations.filter(item => item.active && item.effective).length : 0;
  return <section className="hs-recovery-policy-bar" aria-label="Automatic replay summary">
    <div>
      <h2>Dead Letter Queue &amp; Outage Recovery{count !== undefined ? ` (${count})` : ""}</h2>
      {state?.included && state.available
        ? <p><span className="hs-recovery-badge" data-on={active > 0}>Auto-Replay Active on {active}/{total} Destinations</span></p>
        : <p><span className="hs-recovery-badge">{state && !state.included ? "Manual Only" : "Auto-Replay Unavailable"}</span></p>}
      <p>Automatic recovery preserves the delivery ID and does not consume another event unit. Manual replay remains available.</p>
    </div>
    {action}
  </section>;
}

export function LiveRecoveryContract({ state }: { state: RecoverySettings | null }) {
  const available = Boolean(state?.included && state.available);
  const current = available ? String(state?.max_replays_per_event) : "";
  return <div className="hs-recovery-contract">
    <label>Auto-Replay trigger
      <select value={available ? "on-recovery" : ""} disabled>
        {!available && <option value="">Unavailable</option>}
        <option value="on-recovery" disabled={!available}>When endpoint recovers</option>
        <option value="scheduled" disabled>Scheduled sweeps · Unavailable</option>
      </select>
    </label>
    <label>Auto-Replay cap
      <select value={current} disabled>
        {!available && <option value="">Unavailable</option>}
        {available && ![3, 5, 10].includes(Number(current)) &&
          <option value={current}>{current} {current === "1" ? "replay" : "replays"} per event</option>}
        {[3, 5, 10].map(cap => <option value={cap} key={cap} disabled={String(cap) !== current}>
          {cap} replays{String(cap) !== current ? " · Unavailable" : " per event"}
        </option>)}
      </select>
    </label>
    <p>{available
      ? "Live replays after a successful delivery to the receiver. Scheduled sweeps and custom caps of 3, 5, or 10 aren’t available."
      : "Automatic replay execution isn’t available for this Live project."}</p>
  </div>;
}

export function LiveRecoveryUnavailable({ state = null }: { state?: RecoverySettings | null }) {
  return <fieldset className="hs-recovery-unavailable space-y-2" disabled>
    <legend>Automatic Outage Replay</legend>
    <span className="hs-recovery-badge">{state && !state.included ? "Unavailable on this plan" : "Unavailable"}</span>
    <label className="hs-recovery-inline">
      <input type="checkbox" role="switch" aria-label="Automatic replay" checked={false} readOnly /> Auto-Replay
    </label>
    <LiveRecoveryContract state={state} />
  </fieldset>;
}
