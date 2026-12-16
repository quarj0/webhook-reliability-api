"use client";

import { alertPanelClass } from "@/components/dashboard-alert-panels";
import { useEffect, useRef, useState } from "react";
import { boundedBackendRead } from "@/lib/bounded-backend-read";
import { parseNotificationActivity, parseRecentAlerts, statuses, type NotificationActivity, type RecentAlert } from "@/lib/notification-activity";

const labels = { pending: "Queued", sending: "Sending", sent: "Sent", suppressed: "Suppressed", exhausted: "Not delivered" };
const summaryStatuses = ["sent", "pending", "exhausted", "suppressed"] as const;
const recentLabels: Record<RecentAlert["type"], string> = {
  delivery_failed: "Delivery failed", delivery_recovered: "Delivery recovered",
  circuit_opened: "Destination unavailable", circuit_closed: "Destination recovered",
};
const channelLabels: Record<NonNullable<RecentAlert["channel"]>, string> = {
  email: "Email", webhook: "Webhook", slack: "Slack", discord: "Discord", teams: "Microsoft Teams", pagerduty: "PagerDuty",
};
type Props = { projectId: string; initial: NotificationActivity | null };

export function NotificationActivityCard(props: Props) {
  return <ProjectNotificationActivity key={props.projectId} {...props} />;
}

function ProjectNotificationActivity({ projectId, initial }: Props) {
  const [data, setData] = useState(initial);
  const [busy, setBusy] = useState(false);
  const [stale, setStale] = useState(false);
  const pending = useRef(false);
  const recentGeneration = useRef(0);
  const [recent, setRecent] = useState<RecentAlert[] | null>(null);
  const [recentUnavailable, setRecentUnavailable] = useState(false);
  const [expanded, setExpanded] = useState(false);
  const root = "/api/projects/" + projectId + "/alerts/activity";

  useEffect(() => {
    let active = true;
    const generation = ++recentGeneration.current;
    void readRecent(root).then(result => {
      if (!active || recentGeneration.current !== generation) return;
      setRecent(result.rows);
      setRecentUnavailable(result.unavailable);
    });
    return () => { active = false; };
  }, [root]);
  async function refresh() {
    if (pending.current) return;
    pending.current = true; setBusy(true);
    try {
      const generation = ++recentGeneration.current;
      const [result, latest] = await Promise.all([
        boundedBackendRead(signal => fetch(root, { signal, cache: "no-store" }), r => r.json(), 6000),
        readRecent(root),
      ]);
      if (recentGeneration.current === generation) {
        if (latest.rows || !latest.unavailable) setRecent(latest.rows);
        setRecentUnavailable(latest.unavailable);
      }
      const value = parseNotificationActivity(result?.data);
      if (!result?.ok || !value) { setStale(true); return; }
      setData(value); setStale(false);
    } finally { pending.current = false; setBusy(false); }
  }
  return <section className={alertPanelClass + " p-4 hs-notification-activity delivery-alerts-activity"} aria-labelledby="notification-activity-heading">
    <div className="delivery-alerts-summary-head">
      <div><h2 id="notification-activity-heading">{recent ? "Recent activity" : "Notification activity"}</h2>
        {!recent && <p className="muted">The last 24 hourly reporting windows (UTC).</p>}
      </div>
      {recent && recent.length > 3 ? <button type="button" className="workspace-button workspace-button-alt"
        aria-expanded={expanded} aria-controls="delivery-alerts-recent-rows"
        onClick={() => setExpanded(value => !value)}>{expanded ? "Show less" : "View all"}</button> :
        <button type="button" className="workspace-button workspace-button-alt" disabled={busy} onClick={() => void refresh()}>{busy ? "Refreshing…" : "Refresh"}</button>}
    </div>
    {recent && (recent.length > 0 ? <ul id="delivery-alerts-recent-rows" className="delivery-alerts-recent-list">
      {recent.slice(0, expanded ? 20 : 3).map(row => {
        const timestamp = row.sent_at ?? row.created_at;
        const utc = new Date(timestamp).toISOString();
        return <li key={row.id} className="delivery-alerts-recent-row">
          <strong>{recentLabels[row.type]}</strong>
          <span className="muted">{row.channel ? channelLabels[row.channel] : "No channel"}</span>
          <span className="delivery-alerts-recent-status" data-status={row.status}>{labels[row.status]}</span>
          <time className="muted" dateTime={timestamp} title={utc.replace("T", " ").slice(0, 16) + " UTC"}>
            {utc.slice(11, 16)} UTC
          </time>
        </li>;
      })}
    </ul> : <p className="muted">No recent notifications.</p>)}
    {!data && recent && recent.length > 3 && <button type="button" className="workspace-button workspace-button-alt"
      disabled={busy} onClick={() => void refresh()}>{busy ? "Refreshing…" : "Refresh activity"}</button>}
    {recentUnavailable && <p className="muted" role="status">Recent delivery details could not be refreshed.</p>}
    {data && recent ? <section className="hs-alert-section">
      <h3>24-hour activity totals</h3>
      {renderTotals()}
      {recent.length > 3 && <button type="button" className="workspace-button workspace-button-alt" disabled={busy}
        onClick={() => void refresh()}>{busy ? "Refreshing…" : "Refresh activity"}</button>}
    </section> : data ? renderTotals() : !recent && <p role="status" className="workspace-muted">Activity is unavailable.</p>}
    {stale && <p role="status" className="workspace-muted">Refresh failed. {data ? "Showing the previous totals." : "Try again later."}</p>}
  </section>;

  function renderTotals() {
    if (!data) return null;
    return <>
      <p className="workspace-muted">{new Date(data.start).toISOString().slice(0,16).replace("T"," ")} – {new Date(data.end).toISOString().slice(0,16).replace("T"," ")} UTC</p>
      <dl className="delivery-alerts-metrics">
        {summaryStatuses.map(status => (
          <div key={status}>
            <dt>{labels[status]}</dt>
            <dd>{data.totals[status].toLocaleString()}</dd>
          </div>
        ))}
      </dl>
      <section className="hs-alert-section"><h3>Breakdown by alert type</h3><div className="hs-notification-table"><table className="workspace-table"><thead><tr><th scope="col">Type</th>{statuses.map(s => <th scope="col" key={s}>{labels[s]}</th>)}</tr></thead>
        <tbody>{(["failure","recovery"] as const).map(kind => <tr key={kind}><th scope="row">{kind === "failure" ? "Failure" : "Recovery"}</th>{statuses.map(s => <td key={s}>{data.by_kind[kind][s].toLocaleString()}</td>)}</tr>)}</tbody></table></div></section>
      <section className="hs-alert-section"><h3>Hourly breakdown</h3><div className="hs-notification-table"><table className="workspace-table"><thead><tr><th scope="col">Hour</th>{statuses.map(s => <th scope="col" key={s}>{labels[s]}</th>)}</tr></thead><tbody>{data.hours.map(h => <tr key={h.start}><th scope="row">{new Date(h.start).toISOString().slice(5,16).replace("T"," ")}</th>{statuses.map(s => <td key={s}>{h.counts[s].toLocaleString()}</td>)}</tr>)}</tbody></table></div></section>
    </>;
  }
}

async function readRecent(root: string): Promise<{ rows: RecentAlert[] | null; unavailable: boolean }> {
  const result = await boundedBackendRead(
    signal => fetch(root + "/recent", { signal, cache: "no-store" }), r => r.json(), 5000,
  );
  const rows = result?.ok ? parseRecentAlerts(result.data) : null;
  return { rows, unavailable: rows === null && result?.status !== 404 };
}
