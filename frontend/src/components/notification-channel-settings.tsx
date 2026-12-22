"use client";

import { NotificationChannelLoader } from "@/components/multi-notification-channel-settings";
import type { ChannelKind, ChannelState } from "@/lib/notification-channel";

const labels = { email: "Email", slack: "Slack", webhook: "Webhook" };
const order: ChannelKind[] = ["email", "webhook", "slack"];
export function NotificationChannelSettings({ projectId, initial }: { projectId: string; initial: ChannelState | null }) {
  return <NotificationChannelLoader key={projectId} projectId={projectId}
    legacy={<LegacyNotificationChannelSummary initial={initial} />} />;
}

function LegacyNotificationChannelSummary({ initial }: { initial: ChannelState | null }) {
  return <section className="integration-card delivery-alerts-channels" aria-labelledby="channel-heading">
    <div className="delivery-alerts-summary-head">
      <div>
        <h2 id="channel-heading">Channels</h2>
        <p className="muted">Independent switches are not available for this project right now. Existing settings are read-only.</p>
      </div>
    </div>
    {initial ? <ul className="delivery-alerts-channel-list">
      {order.filter(kind => initial.available.includes(kind) || initial.selected === kind).map(kind => {
        const active = initial.selected === kind && initial.active;
        return <li key={kind} className="delivery-alerts-channel">
          <h3>{labels[kind]}</h3>
          <span className="delivery-alerts-status" data-active={active}>
            {active ? "Active" : initial.available.includes(kind) ? "Off" : "Unavailable"}
          </span>
        </li>;
      })}
    </ul> : <p role="status" className="muted">Could not load existing notification channels.</p>}
  </section>;
}
