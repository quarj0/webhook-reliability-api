import Link from "next/link";

import { ActivityResults } from "@/components/activity-results";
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

type FilterKey =
  | "q" | "status" | "event_type" | "endpoint" | "origin"
  | "source_id" | "http_status" | "from_date" | "to_date";
type Query = Partial<Record<FilterKey | "page" | "metrics_days", string>>;
type DeliveryWindowMetrics = {
  window: { days: number; start: string; end: string };
  events: {
    total: number; delivered: number; failed: number; pending: number;
    recovered_after_retry: number; terminal_success_rate: number | null;
  };
  attempts: { total: number; succeeded: number; mean_duration_ms: number | null };
};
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
        <h1>Activity</h1>
        <p role="alert" className="error">
          Could not load activity. Check the filters and try again.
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
  const metrics: DeliveryWindowMetrics | null = metricsResponse?.ok
    ? await metricsResponse.json() as DeliveryWindowMetrics
    : null;
  const canExport = ["owner", "admin", "developer"].includes(project.role ?? "");

  return (
    <div className="workspace-main activity-explorer">
      <header className="workspace-heading">
        <div>
          <Link className="workspace-back" href={"/dashboard/projects/" + projectId}>
            ← Overview
          </Link>
          <p className="kicker">ACTIVITY · {project.name}</p>
          <h1>Webhook delivery logs</h1>
          <p>Trace outgoing events, inspect every attempt and debug integrations without exposing secrets.</p>
        </div>
        <span className="workspace-badge">{stats.events.total.toLocaleString()} events</span>
      </header>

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

      <section className="workspace-card activity-filters" aria-label="Search activity">
        <div className="workspace-card-head">
          <h2>Find a delivery</h2>
          <span className="workspace-muted">All times UTC · Sensitive values redacted</span>
        </div>
        <form action={baseLink} method="get" className="activity-filter-grid">
          <label className="workspace-field activity-search">
            Search event ID, type or destination
            <input name="q" type="search" placeholder="payment.completed or event UUID"
              defaultValue={filters.get("q") ?? ""} maxLength={120}/>
          </label>
          <label className="workspace-field">
            Status
            <select name="status" defaultValue={filters.get("status") ?? ""}>
              {["", "pending", "delivering", "delivered", "failed"].map((value) => (
                <option key={value} value={value}>{value || "All statuses"}</option>
              ))}
            </select>
          </label>
          <label className="workspace-field">
            Origin
            <select name="origin" defaultValue={filters.get("origin") ?? ""}>
              <option value="">All origins</option>
              <option value="api">API</option>
              <option value="incoming">Incoming provider</option>
              <option value="replay">Manual replay</option>
            </select>
          </label>
          <label className="workspace-field">
            Destination
            <select name="endpoint" defaultValue={filters.get("endpoint") ?? ""}>
              <option value="">All destinations</option>
              {destinations.map((destination) => (
                <option key={destination.id} value={destination.id}>{destination.name}</option>
              ))}
            </select>
          </label>
          {sources.length > 0 && (
            <label className="workspace-field">
              Incoming source
              <select name="source_id" defaultValue={filters.get("source_id") ?? ""}>
                <option value="">All providers</option>
                {sources.map((source) => (
                  <option key={source.id} value={source.id}>
                    {source.name} ({source.provider})
                  </option>
                ))}
              </select>
            </label>
          )}
          <label className="workspace-field">
            Event type (exact)
            <input name="event_type" maxLength={160} placeholder="e.g. invoice.paid"
              defaultValue={filters.get("event_type") ?? ""}/>
          </label>
          <label className="workspace-field">
            HTTP status
            <input name="http_status" type="number" min="100" max="599"
              placeholder="e.g. 500" defaultValue={filters.get("http_status") ?? ""}/>
          </label>
          <label className="workspace-field">
            From
            <input name="from_date" type="date" defaultValue={filters.get("from_date") ?? ""}/>
          </label>
          <label className="workspace-field">
            To
            <input name="to_date" type="date" defaultValue={filters.get("to_date") ?? ""}/>
          </label>
          <div className="activity-filter-actions">
            <button type="submit" className="workspace-button">Apply filters</button>
            <Link href={baseLink} className="workspace-button workspace-button-alt">Clear</Link>
          </div>
        </form>
      </section>

      <ActivityResults
        key={projectId + ":" + search.toString()}
        projectId={projectId}
        initialEvents={events}
        initialFilters={Object.fromEntries(filters.entries())}
        initialPage={Number(page)}
        canExport={canExport}
      />
    </div>
  );
}
