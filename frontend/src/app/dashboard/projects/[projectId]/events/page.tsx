import Link from "next/link";

import type { DeliveryMetrics } from "@/lib/delivery-metrics";
import { ActivityResults } from "@/components/activity-results";
import { ActivityDestinationSetup } from "@/components/activity-destination-setup";
import "@/styles/delivery-inspector.css";
import { notFound, redirect } from "next/navigation";

import { djangoFetch } from "@/lib/backend";
import { sessionToken } from "@/lib/session";
import type {
  DeliveryEvent,
  DeliveryStats,
  Destination,
  PageResult,
  Project,
} from "@/lib/types";

export const metadata = { title: "Delivery logs" };

type FilterKey =
  | "q" | "status" | "event_type" | "endpoint" | "origin"
  | "source_id" | "http_status" | "from_date" | "to_date";
type Query = Partial<Record<FilterKey | "page_size" | "page" | "metrics_days", string>>;
const filterKeys: FilterKey[] = [
  "q", "status", "event_type", "endpoint", "origin",
  "source_id", "http_status", "from_date", "to_date",
];
type IncomingSource = { id: string; name: string; provider: string };

export default async function EventsPage({
  params,
  searchParams,
}: {
  params: Promise<{ projectId: string }>;
  searchParams: Promise<Query>;
}) {
  const { projectId } = await params;
  const query = await searchParams;
  if (!/^[a-f0-9-]{36}$/i.test(projectId)) notFound();
  const token = await sessionToken();
  if (!token) redirect("/login");

  const page = /^[1-9]\d{0,3}$/.test(query.page ?? "") ? query.page! : "1";
  const filters = new URLSearchParams();
  for (const key of filterKeys) {
    const value = query[key];
    if (typeof value === "string" && value.length <= 160 && value) {
      filters.set(key, value);
    }
  }
  filters.set("page_size", ["5","10","20","50","100"].includes(query.page_size ?? "") ? query.page_size! : "5");
  const search = new URLSearchParams(filters);
  search.set("page", page);
  const metricsDays = ["1", "7", "30"].includes(query.metrics_days ?? "")
    ? query.metrics_days!
    : "7";
  const base = "/control/v1/projects/" + projectId + "/";
  const baseLink = "/dashboard/projects/" + projectId + "/events";
  const [projectResponse, eventResponse, statsResponse, destinationsResponse, sourcesResponse, metricsResponse] =
    await Promise.all([
      djangoFetch(base, {}, token),
      djangoFetch(base + "events/?" + search.toString(), {}, token),
      djangoFetch(base + "delivery-stats/", {}, token),
      djangoFetch(base + "destinations/", {}, token).catch(() => null),
      djangoFetch(base + "incoming/sources/", {}, token).catch(() => null),
      djangoFetch(base + "delivery-metrics/?days=" + metricsDays, {}, token).catch(() => null),
    ]);
  if ([projectResponse, eventResponse, statsResponse].some((r) => r.status === 401))
    redirect("/login");
  if (projectResponse.status === 404) notFound();
  if (!projectResponse.ok || !statsResponse.ok || !eventResponse.ok) {
    return (
      <div className="workspace-main">
        <h1>Delivery logs</h1>
        <p role="alert" className="error">
          Could not load the delivery logs. Check the filters and try again.
        </p>
        <Link href={baseLink} className="workspace-back">Clear filters</Link>
      </div>
    );
  }
  const [project, events, stats] = await Promise.all([
    projectResponse.json() as Promise<Project>,
    eventResponse.json() as Promise<PageResult<DeliveryEvent>>,
    statsResponse.json() as Promise<DeliveryStats>,
  ]);
  const destinations: Destination[] = destinationsResponse?.ok
    ? ((await destinationsResponse.json()) as PageResult<Destination>).results
    : [];
  const sources: IncomingSource[] = sourcesResponse?.ok
    ? ((await sourcesResponse.json()) as { sources: IncomingSource[] }).sources ?? []
    : [];
  const metrics: DeliveryMetrics | null = metricsResponse?.ok
    ? await metricsResponse.json() as DeliveryMetrics
    : null;
  const canExport = ["owner", "admin", "developer"].includes(project.role ?? "");

  return (
    <div className="workspace-main activity-explorer">
      <header className="workspace-heading">
        <div>
          <Link className="workspace-back" href={"/dashboard/projects/" + projectId}>
            ← Overview
          </Link>
          <p className="kicker">DELIVERY LOGS · {project.name}</p>
          <h1>Delivery inspector</h1>
          <p>Inspect signed deliveries, responses, and retries.</p>
        </div>
      </header>

      <ActivityResults
        key={projectId + ":" + search.toString()}
        projectId={projectId}
        initialEvents={events}
        initialFilters={Object.fromEntries(filters.entries())}
        fields={[
          {key:"status", label:"Delivery status", options:["pending","delivering","delivered","failed"].map(value => ({value,label:value}))},
          {key:"q", label:"Search event ID, type or destination"},
          {key:"event_type", label:"Exact event type"},
          {key:"origin", label:"Origin", options:["api","incoming","replay"].map(value => ({value,label:value}))},
          {key:"endpoint", label:"Destination", options:destinations.map(d => ({value:d.id,label:d.name}))},
          {key:"source_id", label:"Incoming source", options:sources.map(s => ({value:s.id,label:s.name}))},
          {key:"http_status", label:"HTTP status"},
          {key:"from_date", label:"From date (YYYY-MM-DD)"},
          {key:"to_date", label:"To date (YYYY-MM-DD)"},
        ]}
        initialPage={Number(page)}
        canExport={canExport}
      />
      <div className="inspector-secondary">
        {canExport && <ActivityDestinationSetup projectId={projectId}/>}
        <details className="inspector-project-summary" open={query.metrics_days !== undefined}>
          <summary>Project delivery summary</summary>
          <section className="stats-row" aria-label="Project delivery totals">
            {([
              ["TOTAL", stats.events.total],
              ["DELIVERED", stats.events.delivered],
              ["FAILED", stats.events.failed],
              ["PENDING", stats.events.pending],
            ] as const).map(([label, value]) => (
              <div key={label}><span>{label}</span><strong>{value.toLocaleString()}</strong></div>
            ))}
          </section>
          <p className="workspace-muted" style={{ margin: "8px 0 24px", fontSize: 12 }}>
            {stats.events.total > 0
              ? `Delivered share: ${stats.events.success_rate.toFixed(2)}% of ${stats.events.total.toLocaleString()} accepted events recorded for this project.`
              : "No accepted events recorded for this project yet."}
            {" "}Pending events are included in the denominator; this is not service uptime.
          </p>

          {metrics && (
            <section aria-label="Rolling delivery measurements" className="workspace-metrics-summary">
              <div className="workspace-card-head">
                <div>
                  <h2>Delivery performance</h2>
                  <p className="workspace-muted">Accepted events, including completed retries · UTC</p>
                </div>
                <nav aria-label="Metric reporting window" className="workspace-actions">
                  {(["1", "7", "30"] as const).map((days) => {
                    const args = new URLSearchParams(search);
                    args.set("metrics_days", days);
                    return (
                      <Link key={days} href={baseLink + "?" + args.toString()}
                        aria-current={metricsDays === days ? "page" : undefined}
                        className="text-link">
                        {days}d
                      </Link>
                    );
                  })}
                </nav>
              </div>
              <p>
                <strong>{metrics.events.total.toLocaleString()}</strong> accepted ·{" "}
                <strong>{metrics.events.recovered_after_retry.toLocaleString()}</strong> recovered after retry ·{" "}
                <strong>{metrics.attempts.total.toLocaleString()}</strong> delivery attempts ·{" "}
                <strong>{metrics.events.terminal_success_rate === null
                  ? "—" : metrics.events.terminal_success_rate.toFixed(2) + "%"}</strong> terminal success ·{" "}
                <strong>{metrics.attempts.mean_duration_ms === null
                  ? "—" : metrics.attempts.mean_duration_ms.toFixed(1) + " ms"}</strong> mean attempt latency
              </p>
              <p className="workspace-muted">
                Terminal success excludes pending events; attempts include retries.
                This is not service uptime or billable-event usage.
              </p>
            </section>
          )}

        </details>
      </div>
    </div>
  );
}
