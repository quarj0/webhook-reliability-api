import Link from "next/link";
import { notFound, redirect } from "next/navigation";

import { readDeliveryMetrics } from "@/lib/delivery-metrics";
import { KeyManager } from "@/components/key-manager";
import { DestinationManager } from "@/components/destination-manager";
import { DeliveryOverview } from "@/components/delivery-overview";
import { DeleteProject } from "@/components/delete-project";
import { ProjectIdentifier } from "@/components/project-identifier";
import { docsApiBaseUrl } from "@/lib/docs-api-base";
import { djangoFetch } from "@/lib/backend";
import { sessionToken } from "@/lib/session";
import type {
  ApiKey,
  DeliveryEvent,
  Destination,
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
  const required = Promise.all([
    djangoFetch(root, {}, token),
    djangoFetch(root + "usage/", {}, token),
    djangoFetch(root + "api-keys/", {}, token),
  ]);
  const optionalGet = (path: string) =>
    djangoFetch(root + path, { signal: AbortSignal.timeout(3000) }, token);
  async function optionalPage<T>(path: string): Promise<PageResult<T> | null> {
    try {
      const response = await optionalGet(path);
      if (!response.ok) return null;
      const data = await response.json() as PageResult<T>;
      return Array.isArray(data?.results) ? data : null;
    } catch {
      return null;
    }
  }
  const supplementary = Promise.all([
    optionalPage<DeliveryEvent>("events/?page=1"),
    optionalPage<Destination>("destinations/"),
    docsApiBaseUrl().catch(() => null),
    optionalGet("delivery-metrics/?days=1").then(readDeliveryMetrics).catch(() => null),
  ]);
  const responses = await required;
  if (responses[0].status === 404) notFound();
  if (responses.some((r) => r.status === 401)) redirect("/login");
  if (responses.some((r) => !r.ok)) {
    return (
      <p role="alert" className="error">
        The project could not be loaded from the backend.
      </p>
    );
  }
  const [project, usage, keys] = await Promise.all([
    responses[0].json() as Promise<Project>,
    responses[1].json() as Promise<Usage>,
    responses[2].json() as Promise<ApiKey[]>,
  ]);
  // The dashboard and control API can be deployed independently.
  const canDelete = project.role === "owner" &&
    responses[0].headers.get("allow")?.split(",").some((method) => method.trim() === "DELETE");
  // Same recent-delivery panel as the Django production dashboard. Failure of
  // optional activity retrieval must not hide usable project credentials.
  const [activityPage, destinationPage, apiOrigin, metrics] = await supplementary;
  const activity = activityPage?.results.slice(0, 6) ?? [];
  const destinations = destinationPage?.results ?? [];
  const canManageDestinations = ["owner", "admin", "developer"].includes(
    project.role ?? "",
  );
  const sampleDestination = destinations.find((item) => item.is_active);
  const integrationCode = sampleDestination && apiOrigin
    ? [
        "curl -X POST '" + apiOrigin + "/api/v1/events/' \\",
        '  -H "Authorization: Bearer $HOOKSTRIDE_API_KEY" \\',
        '  -H "Content-Type: application/json" \\',
        '  -H "Idempotency-Key: task-T-104-updated" \\',
        '  -d \'{"endpoint":"' +
          sampleDestination.id +
          '","event_type":"task.updated","payload":{"task_id":"T-104","status":"done"}}\'',
      ].join("\n")
    : "";
  return (
    <div>
      <section className="console-hero">
        <div>
          <span className="hero-eyebrow">
            YOUR WORKSPACE · {project.account_name}
          </span>
          <h1>
            {project.name}
            <span>.</span>
          </h1>
          <p>
            {project.slug} · {(project.role || "member").replace(/^./, (letter) => letter.toUpperCase())}
          </p>
          <ProjectIdentifier id={project.id} name={project.name} className="mt-2" />
        </div>
        <div className="hero-side">
          <span className="pill">
            <i /> {project.is_active ? "Active project" : "Inactive project"}
          </span>
          <Link className="step-link" href="/dashboard">
            Switch project ↗
          </Link>
        </div>
      </section>
      <nav className="console-project-nav" aria-label="Project sections">
        <Link href={"/dashboard/projects/" + projectId + "/destinations"}>
          Destinations ↗
        </Link>
        <Link href={"/dashboard/projects/" + projectId + "/events"}>
          Delivery logs ↗
        </Link>
        <Link href={"/dashboard/projects/" + projectId + "/incoming"}>
          Incoming webhooks ↗
        </Link>
        {["owner", "admin"].includes(project.role ?? "") && (
          <Link href={"/dashboard/projects/" + projectId + "/team"}>
            Team ↗
          </Link>
        )}
        {project.role === "owner" && (
          <Link href={"/dashboard/projects/" + projectId + "/alerts"}>
            Failure alerts ↗
          </Link>
        )}
        {project.role === "owner" && (
          <Link href={"/dashboard/projects/" + projectId + "/billing"}>
            Billing ↗
          </Link>
        )}
      </nav>
      <DeliveryOverview
        key={projectId}
        projectId={projectId}
        initialUsage={usage}
        initialEvents={activity}
        initialRefreshFailed={!activityPage}
        initialMetrics={metrics}
        monthlyEventQuota={project.monthly_event_quota}
        planCode={project.subscription?.plan_code}
      />
      {activityPage && activity.length === 0 && (
        <p className="muted">
          New project? Start by{" "}
          <Link href={"/dashboard/projects/" + projectId + "/destinations"}>
            adding a receiving endpoint
          </Link>
          . Next,{" "}
          <Link href="/docs#send-events">send an event from your backend</Link>.
          If inbound routing is enabled for your deployment, you can also{" "}
          <Link href={"/dashboard/projects/" + projectId + "/incoming"}>
            connect a webhook provider
          </Link>.
          Your first delivery will appear in the delivery logs.
        </p>
      )}
      <section
        className="dashboard-two-col"
        aria-label="Project integration management"
      >
        <div id="destinations" className="dashboard-destinations">
          {destinationPage ? (
            <DestinationManager
              projectId={projectId}
              initial={destinations}
              canManage={canManageDestinations}
            />
          ) : (
            <p className="error" role="alert">
              Destinations could not be loaded.{" "}
              <Link href={"/dashboard/projects/" + projectId + "/destinations"}>
                Try again →
              </Link>
            </p>
          )}
        </div>
        <KeyManager
          projectId={projectId}
          initialKeys={keys}
          canManage={canManageDestinations}
        />
      </section>
      <section className="integration-card" id="integration">
        <div className="integration-head">
          <div>
            <span className="kicker">INTEGRATION</span>
            <h2>Send a test event</h2>
          </div>
        </div>
        {integrationCode ? (
          <>
            <div className="example-window">
              <div className="code-topline">
                <span>
                  <i />
                  <i />
                  <i /> TERMINAL / CURL
                </span>
                <button
                  type="button"
                  className="copy-code"
                  data-hs-copy="integration-code"
                >
                  Copy code
                </button>
              </div>
              <pre id="integration-code">
                <code>{integrationCode}</code>
              </pre>
            </div>
            <p className="code-caption">
              Set <code>HOOKSTRIDE_API_KEY</code> in your backend environment.
            </p>
          </>
        ) : (
          <div className="empty-code">
            Add an active destination and your example request will appear here.
          </div>
        )}
      </section>
      <section className="connections-section" id="connections">
        <div className="section-line">
          <div>
            <span className="kicker">INBOUND GATEWAY</span>
            <h2>Incoming webhooks</h2>
          </div>
        </div>

        <Link
          className="workspace-button workspace-button-alt"
          href={"/dashboard/projects/" + projectId + "/incoming"}
        >
          Manage incoming connections ↗
        </Link>
      </section>
      {canDelete ? <DeleteProject id={project.id} name={project.name} /> : null}
    </div>
  );
}
