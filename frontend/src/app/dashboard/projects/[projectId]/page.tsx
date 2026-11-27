import Link from "next/link";
import { notFound, redirect } from "next/navigation";
import { Suspense } from "react";

import { readDeliveryMetrics, type DeliveryMetrics } from "@/lib/delivery-metrics";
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
  const response = djangoFetch(root, {}, token);
  const optional = async <T,>(path: string, parse: (result: Response) => Promise<T>): Promise<T | null> => {
    try {
      const result = await djangoFetch(root + path, { signal: AbortSignal.timeout(3000) }, token);
      return result.ok ? await parse(result) : null;
    } catch {
      return null;
    }
  };
  const usage = optional<Usage>("usage/", result => result.json());
  const keys = optional<ApiKey[]>("api-keys/", result => result.json());
  const events = optional<PageResult<DeliveryEvent>>("events/?page_size=6", result => result.json());
  const destinations = optional<PageResult<Destination>>("destinations/", result => result.json());
  const metrics = optional("delivery-metrics/?days=1", readDeliveryMetrics);
  const apiOrigin = docsApiBaseUrl().catch(() => null);
  const projectResponse = await response;
  if (projectResponse.status === 404) notFound();
  if (projectResponse.status === 401) redirect("/login");
  if (!projectResponse.ok) {
    return <p role="alert" className="error">The project could not be loaded from the backend.</p>;
  }
  const project = await projectResponse.json() as Project;
  const canDelete = project.role === "owner" &&
    projectResponse.headers.get("allow")?.split(",").some(method => method.trim() === "DELETE");
  const canManageDestinations = ["owner", "admin", "developer"].includes(project.role ?? "");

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
      <Suspense fallback={<p className="workspace-muted" role="status">Loading delivery overview…</p>}>
        <ProjectDeliverySummary project={project} usage={usage} events={events} metrics={metrics}/>
      </Suspense>
      <section className="dashboard-two-col" aria-label="Project integration management">
        <div id="destinations" className="dashboard-destinations">
          <Suspense fallback={<p className="workspace-muted" role="status">Loading destinations…</p>}>
            <ProjectDestinations projectId={projectId} page={destinations} canManage={canManageDestinations}/>
          </Suspense>
        </div>
        <Suspense fallback={<p className="workspace-muted" role="status">Loading API keys…</p>}>
          <ProjectKeys projectId={projectId} keys={keys} canManage={canManageDestinations}/>
        </Suspense>
      </section>
      <Suspense fallback={<p className="workspace-muted" role="status">Loading the test event example…</p>}>
        <ProjectIntegration destinations={destinations} apiOrigin={apiOrigin}/>
      </Suspense>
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

async function ProjectDeliverySummary({ project, usage, events, metrics }: {
  project: Project;
  usage: Promise<Usage | null>;
  events: Promise<PageResult<DeliveryEvent> | null>;
  metrics: Promise<DeliveryMetrics | null>;
}) {
  const [snapshot, activityPage, deliveryMetrics] = await Promise.all([usage, events, metrics]);
  if (!snapshot?.current) return <p role="alert" className="error">Delivery usage is unavailable.</p>;
  const activity = Array.isArray(activityPage?.results) ? activityPage.results.slice(0, 6) : [];
  const projectId = project.id;
  return (
    <>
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
    </>
  );
}

async function ProjectDestinations({ projectId, page, canManage }: {
  projectId: string;
  page: Promise<PageResult<Destination> | null>;
  canManage: boolean;
}) {
  const result = await page;
  if (!Array.isArray(result?.results)) return (
    <p className="error" role="alert">
      Destinations could not be loaded. <Link href={`/dashboard/projects/${projectId}/destinations`}>Open destinations</Link>
    </p>
  );
  return <DestinationManager projectId={projectId} initial={result.results} canManage={canManage}/>;
}

async function ProjectKeys({ projectId, keys, canManage }: {
  projectId: string;
  keys: Promise<ApiKey[] | null>;
  canManage: boolean;
}) {
  const result = await keys;
  return Array.isArray(result) ? <KeyManager projectId={projectId} initialKeys={result} canManage={canManage}/>
    : <p className="error" role="alert">API keys could not be loaded.</p>;
}

async function ProjectIntegration({ destinations, apiOrigin: origin }: {
  destinations: Promise<PageResult<Destination> | null>;
  apiOrigin: Promise<string | null>;
}) {
  const [page, apiOrigin] = await Promise.all([destinations, origin]);
  const sampleDestination = Array.isArray(page?.results) ? page.results.find(item => item.is_active) : undefined;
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
  );
}
