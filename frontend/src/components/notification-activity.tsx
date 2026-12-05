"use client";
import { useRef, useState } from "react";
import { boundedBackendRead } from "@/lib/bounded-backend-read";
import { parseNotificationActivity, statuses, type NotificationActivity } from "@/lib/notification-activity";

const labels = { pending: "Queued", sending: "Sending", sent: "Sent", suppressed: "Suppressed", exhausted: "Not delivered" };
const summaryStatuses = ["sent", "pending", "exhausted", "suppressed"] as const;
export function NotificationActivityCard({projectId, initial}: {projectId: string; initial: NotificationActivity | null}) {
  const [data, setData] = useState(initial);
  const [busy, setBusy] = useState(false);
  const [stale, setStale] = useState(false);
  const pending = useRef(false);
  async function refresh() {
    if (pending.current) return;
    pending.current = true; setBusy(true);
    try {
      const result = await boundedBackendRead(signal => fetch("/api/projects/" + projectId + "/alerts/activity", {signal, cache:"no-store"}), r => r.json(), 6000);
      const value = parseNotificationActivity(result?.data);
      if (!result?.ok || !value) { setStale(true); return; }
      setData(value); setStale(false);
    } finally { pending.current = false; setBusy(false); }
  }
  return <section className="integration-card hs-notification-activity delivery-alerts-activity" aria-labelledby="notification-activity-heading">
    <div className="delivery-alerts-summary-head"><div><h2 id="notification-activity-heading">Notification activity</h2>
      <p className="muted">The last 24 hourly reporting windows (UTC).</p></div>
      <button className="workspace-button workspace-button-alt" disabled={busy} onClick={() => void refresh()}>{busy ? "Refreshing…" : "Refresh"}</button>
    </div>
    {data ? <>
      <p className="workspace-muted">{new Date(data.start).toISOString().slice(0,16).replace("T"," ")} – {new Date(data.end).toISOString().slice(0,16).replace("T"," ")} UTC</p>
      <dl className="delivery-alerts-metrics">
        {summaryStatuses.map(status => (
          <div key={status}>
            <dt>{labels[status]}</dt>
            <dd>{data.totals[status].toLocaleString()}</dd>
          </div>
        ))}
      </dl>
      <details className="delivery-alerts-details"><summary>Breakdown by alert type</summary><div className="hs-notification-table"><table className="workspace-table"><thead><tr><th scope="col">Type</th>{statuses.map(s => <th scope="col" key={s}>{labels[s]}</th>)}</tr></thead>
        <tbody>{(["failure","recovery"] as const).map(kind => <tr key={kind}><th scope="row">{kind === "failure" ? "Failure" : "Recovery"}</th>{statuses.map(s => <td key={s}>{data.by_kind[kind][s].toLocaleString()}</td>)}</tr>)}</tbody></table></div></details>
      <details className="delivery-alerts-details"><summary>Hourly breakdown</summary><div className="hs-notification-table"><table className="workspace-table"><thead><tr><th scope="col">Hour</th>{statuses.map(s => <th scope="col" key={s}>{labels[s]}</th>)}</tr></thead><tbody>{data.hours.map(h => <tr key={h.start}><th scope="row">{new Date(h.start).toISOString().slice(5,16).replace("T"," ")}</th>{statuses.map(s => <td key={s}>{h.counts[s].toLocaleString()}</td>)}</tr>)}</tbody></table></div></details>
    </> : <p role="status" className="workspace-muted">Activity is unavailable.</p>}
    {stale && <p role="status" className="workspace-muted">Refresh failed. {data ? "Showing the previous snapshot." : "Try again later."}</p>}
  </section>;
}
