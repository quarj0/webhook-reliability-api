import Link from "next/link";
import { notFound, redirect } from "next/navigation";

import {
  FailureAlertSettings,
  type FailureAlertState,
} from "@/components/failure-alert-settings";
import { djangoFetch } from "@/lib/backend";
import { sessionToken } from "@/lib/session";
import type { Project } from "@/lib/types";

type AlertOutcome = "pending" | "sending" | "sent" | "suppressed" | "exhausted";
const outcomeLabels = {
  pending: "Queued",
  sending: "Sending",
  sent: "Sent",
  suppressed: "Suppressed",
  exhausted: "Not delivered",
} satisfies Record<AlertOutcome, string>;
type EmailActivity = {
  window_start: string;
  window_end: string;
  counts: Record<AlertOutcome, number>;
  recent: { created_at: string; status: AlertOutcome }[];
};
const utcTime = new Intl.DateTimeFormat("en-GB", {
  timeZone: "UTC", dateStyle: "medium", timeStyle: "short",
});

function EmailNotificationActivity({ activity }: { activity: EmailActivity }) {
  return (
    <section className="integration-card" aria-labelledby="notification-activity-heading">
      <h2 id="notification-activity-heading">Notification activity</h2>
      <p className="workspace-muted">
        Failure alert emails recorded in the last 24 hours (UTC).
        Test emails and webhook delivery outcomes are not counted.
      </p>
      <p className="workspace-muted">
        {utcTime.format(new Date(activity.window_start))} to {utcTime.format(new Date(activity.window_end))} UTC
      </p>
      <dl>
        {(Object.keys(outcomeLabels) as AlertOutcome[]).map((status) => (
          <div key={status}><dt>{outcomeLabels[status]}</dt><dd>{activity.counts[status]}</dd></div>
        ))}
      </dl>
      <h3>Recent email alerts</h3>
      {activity.recent.length ? (
        <ul>
          {activity.recent.map((row, index) => (
            <li key={row.created_at + ":" + index}>
              <time dateTime={row.created_at}>{utcTime.format(new Date(row.created_at))} UTC</time>
              {" · "}{outcomeLabels[row.status]}
            </li>
          ))}
        </ul>
      ) : <p className="workspace-muted">No failure alert emails were recorded in this window.</p>}
    </section>
  );
}

export const metadata = { title: "Failure alerts" };

export default async function AlertsPage({
  params,
}: {
  params: Promise<{ projectId: string }>;
}) {
  const { projectId } = await params;
  if (!/^[a-f0-9-]{36}$/i.test(projectId)) notFound();
  const token = await sessionToken();
  if (!token) redirect("/login");
  const root = "/control/v1/projects/" + projectId + "/";
  const [projectResponse, alertsResponse] = await Promise.all([
    djangoFetch(root, {}, token),
    djangoFetch(root + "alerts/", {}, token),
  ]);
  if (projectResponse.status === 401 || alertsResponse.status === 401)
    redirect("/login");
  if (projectResponse.status === 404 || alertsResponse.status === 404)
    notFound();
  if (alertsResponse.status === 403) {
    return (
      <p role="alert" className="error">
        Only workspace owners can manage failure alerts.
      </p>
    );
  }
  if (!projectResponse.ok || !alertsResponse.ok) {
    return (
      <p role="alert" className="error">
        Failure alerts are unavailable.
      </p>
    );
  }
  const [project, alerts] = await Promise.all([
    projectResponse.json() as Promise<Project>,
    alertsResponse.json() as Promise<FailureAlertState & { notification_activity?: EmailActivity }>,
  ]);
  if (project.role !== "owner") {
    return (
      <p role="alert" className="error">
        Only workspace owners can manage failure alerts.
      </p>
    );
  }
  return (
    <div className="workspace-main">
      <header className="workspace-heading">
        <div>
          <Link
            href={"/dashboard/projects/" + projectId}
            className="workspace-back"
          >
            ← Overview
          </Link>
          <p className="kicker">PROJECT NOTIFICATIONS</p>
          <h1>Delivery alerts</h1>
          <p>
            Review delivery failures without repeatedly checking your dashboard.
          </p>
        </div>
      </header>
      <FailureAlertSettings projectId={projectId} initial={alerts} />
      {alerts.notification_activity && <EmailNotificationActivity activity={alerts.notification_activity} />}
    </div>
  );
}
