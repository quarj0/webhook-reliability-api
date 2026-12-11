import Link from "next/link";
import { notFound, redirect } from "next/navigation";

import {
  FailureAlertSettings,
  type FailureAlertState,
} from "@/components/failure-alert-settings";
import { NotificationChannelSettings } from "@/components/notification-channel-settings";
import { parseChannelState } from "@/lib/notification-channel";
import { NotificationActivityCard } from "@/components/notification-activity";
import { parseNotificationActivity } from "@/lib/notification-activity";
import { AlertIssueActions } from "@/components/alert-issue-actions";
import { MutedAlertIssues } from "@/components/muted-alert-issues";
import { alertIssueId, parseAlertIssue, parseMutedAlertPage } from "@/lib/alert-issue";
import { boundedBackendRead } from "@/lib/bounded-backend-read";
import { djangoFetch } from "@/lib/backend";
import { loadRecoveryAlerts } from "@/lib/recovery-alerts";
import { sessionToken } from "@/lib/session";
import type { Project } from "@/lib/types";

export const metadata = { title: "Delivery alerts" };

export default async function AlertsPage({
  params,
  searchParams,
}: {
  params: Promise<{ projectId: string }>;
  searchParams: Promise<{ issue?: string | string[]; tab?: string }>;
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
    alertsResponse.json() as Promise<FailureAlertState>,
  ]);
  if (project.role !== "owner") {
    return (
      <p role="alert" className="error">
        Only workspace owners can manage failure alerts.
      </p>
    );
  }
  // The optional recovery feature must not break existing failure alerts.
  // A 404 is the backend eligibility decision, not an implied disabled state.
  const {issue: issueParam, tab} = await searchParams;
  const active = tab === "activity" ? "activity" : tab === "muted" ? "muted" : "settings";
  const base = "/dashboard/projects/" + projectId + "/alerts";
  const issueId = alertIssueId(issueParam);
  const [recovery, activity, channel, issue, mutes] = await Promise.all([
    loadRecoveryAlerts(signal => djangoFetch(root + "recovery-alerts/", {signal}, token)),
    boundedBackendRead(signal => djangoFetch(root + "alerts/activity/", {signal}, token), r => r.json(), 4000),
    boundedBackendRead(signal => djangoFetch(root + "alerts/channel/", {signal}, token), r => r.json(), 4000),
    issueId ? boundedBackendRead(signal => djangoFetch(root + "alerts/issues/" + issueId + "/", { signal }, token), r => r.json(), 4000) : null,
    boundedBackendRead(signal => djangoFetch(root + "alerts/issues/mutes/", { signal }, token), r => r.json(), 4000),
  ]);
  const issueSnapshot = parseAlertIssue(issue?.data, issueId ?? "");
  const mutePage = parseMutedAlertPage(mutes?.data);
  return (
    <div className="workspace-main delivery-alerts-page">
      <header className="workspace-heading">
        <div>
          <p className="kicker">INSPECTOR</p>
          <h1>Alerts</h1>
          <p>
            Get notified when webhook delivery fails or recovers.
          </p>
        </div>
      </header>
      <nav className="workspace-actions hs-alert-tabs" aria-label="Alert sections">
        {[["settings","Settings"],["activity","Activity"],["muted","Muted issues"]].map(([id,label]) => <Link key={id} href={base+"?tab="+id} aria-current={active===id?"page":undefined} className="workspace-button workspace-button-alt">{label}</Link>)}
      </nav>
      {issueParam !== undefined && <div className="workspace-panels mb-4">
        {issueId ? <AlertIssueActions key={issueId} projectId={projectId} notificationId={issueId} initial={issueSnapshot} /> :
          <p role="status" className="muted">This alert link is invalid.</p>}
      </div>}
      <div className="workspace-panels">
        {active === "settings" && <FailureAlertSettings
          projectId={projectId}
          initial={alerts}
          recoveryKind={recovery.kind}
          initialRecovery={recovery.kind === "ready" ? recovery.state : null}
          channelSettings={channel?.status !== 404 && (
            <NotificationChannelSettings projectId={projectId} initial={parseChannelState(channel?.data)} />
          )}
        />}
        {active === "muted" && !mutePage && <p role="status">Muted issues are not available.</p>}
        {active === "muted" && mutePage && <MutedAlertIssues projectId={projectId} initial={mutePage} />}
        {active === "activity" && activity?.status === 404 && <p role="status">Notification history is not available.</p>}
        {active === "activity" && activity?.status !== 404 && <NotificationActivityCard projectId={projectId} initial={parseNotificationActivity(activity?.data)} />}
      </div>
    </div>
  );
}
