import Link from "next/link";
import { Activity, ArrowUpRight } from "lucide-react";
import { notFound, redirect } from "next/navigation";
import { Suspense } from "react";

import {
  readDeliveryMetrics,
  type DeliveryMetrics,
} from "@/lib/delivery-metrics";
import { parseActiveApiKeyLimit } from "@/lib/api-key-capacity";
import { FirstWebhook } from "@/components/first-webhook";
import { KeyManager } from "@/components/key-manager";
import { DeliveryOverview } from "@/components/delivery-overview";
import { DashboardUnavailable } from "@/components/dashboard-unavailable";
import { DeleteProject } from "@/components/delete-project";
import { ProjectIdentifier } from "@/components/project-identifier";
import { boundedBackendRead } from "@/lib/bounded-backend-read";
import { readProjectOverview } from "@/lib/project-overview-read";
import { isTransientDashboardStatus } from "@/lib/dashboard-read-retry";
import { djangoFetch } from "@/lib/backend";
import { sessionToken } from "@/lib/session";
import type {
  ApiKey,
  DeliveryEvent,
  PageResult,
  Project,
  Usage,
} from "@/lib/types";

export const metadata = { title: "Overview" };

export default async function ProjectPage({
  params,
}: {
  params: Promise<{ projectId: string }>;
}) {
  const { projectId } = await params;
  if (!/^[a-f0-9-]{36}$/i.test(projectId)) notFound();
  const token = await sessionToken();
  if (!token) redirect("/login");
  const root = "/control/v1/projects/" + projectId + "/";
  const response = readProjectOverview<Project>(
    signal => djangoFetch(root, { signal }, token), result => result.json(),
  );
  const optional = async <T,>(
    path: string,
    parse: (result: Response) => Promise<T>,
  ): Promise<T | null> => {
    const result = await boundedBackendRead(
      signal => djangoFetch(root + path, { signal }, token), parse,
    );
    return result?.data ?? null;
  };
  const usage = optional<Usage>("usage/", (result) => result.json());
  const keys = optional("api-keys/", async result => {
    const rows: unknown = await result.json();
    if (!Array.isArray(rows)) return null;
    return {
      rows: rows as ApiKey[],
      limit: parseActiveApiKeyLimit(result.headers.get("X-Hookstride-Active-Api-Key-Limit")),
      observedAt: Date.now(),
    };
  });
  const events = optional<PageResult<DeliveryEvent>>(
    "events/?page_size=6",
    (result) => result.json(),
  );
  const metrics = optional("delivery-metrics/?days=1", readDeliveryMetrics);
  const projectResponse = await response;
  if (projectResponse?.status === 404) notFound();
  if (projectResponse?.status === 401) redirect("/login");
  if (projectResponse?.status === 403)
    return <p role="alert" className="error">You don’t have access to this project.</p>;
  if (!projectResponse?.ok || !projectResponse.data) {
    return <DashboardUnavailable scope="project"
      transient={!projectResponse || isTransientDashboardStatus(projectResponse.status)} />;
  }
  const project = projectResponse.data;
  const canDelete =
    project.role === "owner" &&
    projectResponse.headers
      .get("allow")
      ?.split(",")
      .some((method) => method.trim() === "DELETE");
  const canManageKeys = ["owner", "admin", "developer"].includes(
    project.role ?? "",
  );

  return (
    <div className="project-overview">
      <header className="hs-project-header">
        <div>
          <div className="hs-project-title">
            <h1>{project.name}</h1>
            <span className="hs-project-state" data-active={project.is_active}>
              <i aria-hidden="true" />
              {project.is_active ? "Active" : "Inactive"}
            </span>
          </div>
          <p>
            {project.account_name} · {project.slug} ·{" "}
            {(project.role || "member").replace(/^./, (letter) =>
              letter.toUpperCase(),
            )}
          </p>
          <ProjectIdentifier id={project.id} name={project.name} />
        </div>
        <div className="hs-project-actions">
          <Link className="hs-console-action" href={"/dashboard/projects/" + projectId + "/destinations"}>
            <ArrowUpRight size={16} aria-hidden="true" /> Destinations
          </Link>
          <Link className="hs-console-action hs-console-action-primary" href={"/dashboard/projects/" + projectId + "/events"}>
            <Activity size={16} aria-hidden="true" /> Delivery logs
          </Link>
        </div>
      </header>
      {project.is_active && canManageKeys && (
        <Suspense fallback={null}>
          <FirstWebhookIfEmpty projectId={projectId} events={events} />
        </Suspense>
      )}
      <Suspense
        fallback={
          <p className="workspace-muted" role="status">
            Loading delivery overview…
          </p>
        }
      >
        <ProjectDeliverySummary
          project={project}
          usage={usage}
          events={events}
          metrics={metrics}
        />
      </Suspense>
      <Suspense
        fallback={
          <p className="workspace-muted" role="status">
            Loading API keys…
          </p>
        }
      >
        <ProjectKeys
          projectId={projectId}
          keys={keys}
          canManage={canManageKeys}
        />
      </Suspense>
      {canDelete ? <DeleteProject id={project.id} name={project.name} /> : null}
    </div>
  );
}

async function FirstWebhookIfEmpty({ projectId, events }: {
  projectId: string;
  events: Promise<PageResult<DeliveryEvent> | null>;
}) {
  const activity = await events;
  return activity?.count === 0 && Array.isArray(activity.results) && activity.results.length === 0
    ? <FirstWebhook projectId={projectId} />
    : null;
}

async function ProjectDeliverySummary({
  project,
  usage,
  events,
  metrics,
}: {
  project: Project;
  usage: Promise<Usage | null>;
  events: Promise<PageResult<DeliveryEvent> | null>;
  metrics: Promise<DeliveryMetrics | null>;
}) {
  const [snapshot, activityPage, deliveryMetrics] = await Promise.all([
    usage,
    events,
    metrics,
  ]);
  if (!snapshot?.current)
    return (
      <p role="alert" className="error">
        Delivery usage is unavailable.
      </p>
    );
  const activity = Array.isArray(activityPage?.results)
    ? activityPage.results.slice(0, 6)
    : [];
  const projectId = project.id;
  return (
    <DeliveryOverview
      key={projectId}
      projectId={projectId}
      initialUsage={snapshot}
      initialEvents={activity}
      initialRefreshFailed={!activityPage}
      initialMetrics={deliveryMetrics}
      monthlyEventQuota={project.monthly_event_quota}
      planCode={project.subscription?.plan_code}
    />
  );
}

async function ProjectKeys({
  projectId,
  keys,
  canManage,
}: {
  projectId: string;
  keys: Promise<{ rows: ApiKey[]; limit: number | null; observedAt: number } | null>;
  canManage: boolean;
}) {
  const result = await keys;
  return result ? (
    <KeyManager
      projectId={projectId}
      initialKeys={result.rows}
      activeLimit={result.limit}
      observedAt={result.observedAt}
      canManage={canManage}
    />
  ) : (
    <p className="error" role="alert">
      API keys could not be loaded.
    </p>
  );
}
