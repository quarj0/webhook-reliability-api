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
import { boundedBackendRead } from "@/lib/bounded-backend-read";
import { RecoveryAlertSettings } from "@/components/recovery-alert-settings";
import { djangoFetch } from "@/lib/backend";
import { loadRecoveryAlerts } from "@/lib/recovery-alerts";
import { sessionToken } from "@/lib/session";
import type { Project } from "@/lib/types";

export const metadata = { title: "Delivery alerts" };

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
  const [recovery, activity, channel] = await Promise.all([
    loadRecoveryAlerts(signal => djangoFetch(root + "recovery-alerts/", {signal}, token)),
    boundedBackendRead(signal => djangoFetch(root + "alerts/activity/", {signal}, token), r => r.json(), 4000),
    boundedBackendRead(signal => djangoFetch(root + "alerts/channel/", {signal}, token), r => r.json(), 4000),
  ]);
  return (
    <div className="workspace-main delivery-alerts-page">
      <header className="workspace-heading">
        <div>
          <Link
            href={"/dashboard/projects/" + projectId}
            className="workspace-back"
          >
            ← Overview
          </Link>
          <p className="kicker">PROJECT SETTINGS</p>
          <h1>Delivery alerts</h1>
          <p>
            Choose when to get notified and where alerts go.
          </p>
        </div>
      </header>
      <div className="workspace-panels">
        <FailureAlertSettings
          projectId={projectId}
          initial={alerts}
          recoverySettings={recovery.kind !== "unsupported" && (
            <RecoveryAlertSettings projectId={projectId} initial={recovery.kind === "ready" ? recovery.state : null} />
          )}
          channelSettings={channel?.status !== 404 && (
            <NotificationChannelSettings projectId={projectId} initial={parseChannelState(channel?.data)} />
          )}
        />
        {activity?.status !== 404 && <NotificationActivityCard projectId={projectId} initial={parseNotificationActivity(activity?.data)} />}
      </div>
    </div>
  );
}
