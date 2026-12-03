"use client";
import { useRef, useState } from "react";
import { boundedBackendRead } from "@/lib/bounded-backend-read";
import { activityChannels, parseNotificationActivity, statuses, type NotificationActivity } from "@/lib/notification-activity";

const labels = {pending: "Queued", sending: "Sending", sent: "Sent", suppressed: "Suppressed", exhausted: "Exhausted"};
const channelLabels = {email: "Email", slack: "Slack", webhook: "Custom webhook", unknown: "Unknown"};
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
  return <section className="workspace-card" aria-labelledby="notification-activity-heading">
    <div className="workspace-card-head"><div><h2 id="notification-activity-heading">Notification activity</h2>
      <p>Outbox outcomes for the current UTC hour and previous 23 hours. This is an in-app summary, not a separate sent alert.</p></div>
      <button className="workspace-button workspace-button-alt" disabled={busy} onClick={() => void refresh()}>{busy ? "Refreshing…" : "Refresh"}</button>
    </div>
    {data ? <>
      <p className="workspace-muted">{new Date(data.start).toISOString().slice(0,16).replace("T"," ")} – {new Date(data.end).toISOString().slice(0,16).replace("T"," ")} UTC</p>
      <div className="workspace-form-grid">{statuses.map(status => <div key={status}><strong>{labels[status]}</strong><p>{data.totals[status].toLocaleString()}</p></div>)}</div>
      <div className="overflow-x-auto"><table className="w-full text-sm"><thead><tr><th scope="col">Type</th>{statuses.map(s => <th scope="col" key={s}>{labels[s]}</th>)}</tr></thead>
        <tbody>{(["failure","recovery"] as const).map(kind => <tr key={kind}><th scope="row">{kind === "failure" ? "Failure" : "Recovery"}</th>{statuses.map(s => <td key={s}>{data.by_kind[kind][s].toLocaleString()}</td>)}</tr>)}</tbody></table></div>
      {data.by_channel && <div className="overflow-x-auto">
        <table className="w-full text-sm">
          <caption className="text-left">By reserved notification channel</caption>
          <thead><tr><th scope="col">Channel</th>{statuses.map(s => <th scope="col" key={s}>{labels[s]}</th>)}</tr></thead>
          <tbody>{activityChannels.filter(channel => channel !== "unknown" || statuses.some(s => data.by_channel![channel][s] > 0)).map(channel =>
            <tr key={channel}><th scope="row">{channelLabels[channel]}</th>{statuses.map(s => <td key={s}>{data.by_channel![channel][s].toLocaleString()}</td>)}</tr>
          )}</tbody>
        </table>
      </div>}
      {data.recent && <details><summary>Recent notifications</summary>
        <p className="workspace-muted">Latest 25 recorded failure or recovery notifications in this window. No payloads or credentials are shown.</p>
        {data.recent.items.length ? <div className="overflow-x-auto"><table className="w-full text-sm">
          <thead><tr><th scope="col">Created (UTC)</th><th scope="col">Type</th><th scope="col">Channel</th><th scope="col">Status</th><th scope="col">Attempts</th><th scope="col">Sent (UTC)</th></tr></thead>
          <tbody>{data.recent.items.map(row => <tr key={row.id}>
            <td>{new Date(row.created_at).toISOString().slice(0,19).replace("T"," ")}</td>
            <td>{row.kind === "failure" ? "Failure" : "Recovery"}</td>
            <td>{channelLabels[row.channel]}</td><td>{labels[row.status]}</td>
            <td>{row.attempts.toLocaleString()}</td>
            <td>{row.sent_at ? new Date(row.sent_at).toISOString().slice(0,19).replace("T"," ") : "—"}</td>
          </tr>)}</tbody></table></div> : <p>No recorded notifications in this window.</p>}
        {data.recent.has_more && <p className="workspace-muted">Older records are not included in this recent list.</p>}
      </details>}
      <details><summary>Hourly breakdown (UTC)</summary><div className="overflow-x-auto"><table className="w-full text-sm"><thead><tr><th scope="col">Hour</th>{statuses.map(s => <th scope="col" key={s}>{labels[s]}</th>)}</tr></thead><tbody>{data.hours.map(h => <tr key={h.start}><th scope="row">{new Date(h.start).toISOString().slice(5,16).replace("T"," ")}</th>{statuses.map(s => <td key={s}>{h.counts[s].toLocaleString()}</td>)}</tr>)}</tbody></table></div></details>
    </> : <p role="status" className="workspace-muted">Activity is unavailable.</p>}
    {stale && <p role="status" className="workspace-muted">Refresh failed. {data ? "Showing the previous snapshot." : "Try again later."}</p>}
  </section>;
}
