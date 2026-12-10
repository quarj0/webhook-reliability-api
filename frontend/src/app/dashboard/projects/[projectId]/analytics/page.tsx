import Link from "next/link";
import { notFound, redirect } from "next/navigation";

import { DeliveryTrendChart } from "@/components/delivery-trend";
import { djangoFetch } from "@/lib/backend";
import { readDeliveryMetrics } from "@/lib/delivery-metrics";
import { sessionToken } from "@/lib/session";
import type { DeliveryStats, Project } from "@/lib/types";

export const metadata = { title: "Analytics" };

const reportingWindows = ["1", "7", "30"] as const;

export default async function AnalyticsPage({
  params,
  searchParams,
}: {
  params: Promise<{ projectId: string }>;
  searchParams: Promise<{ days?: string }>;
}) {
  const { projectId } = await params;
  if (!/^[a-f0-9-]{36}$/i.test(projectId)) notFound();
  const token = await sessionToken();
  if (!token) redirect("/login");

  const { days } = await searchParams;
  const windowDays = reportingWindows.find((value) => value === days) ?? "7";
  const projectPath = "/dashboard/projects/" + projectId;
  const analyticsPath = projectPath + "/analytics";
  const base = "/control/v1/projects/" + projectId + "/";
  const get = (path: string) =>
    djangoFetch(
      base + path,
      {
        signal: AbortSignal.timeout(3000),
      },
      token,
    ).catch(() => null);
  const [projectResponse, statsResponse, metricsResponse] = await Promise.all([
    get(""),
    get("delivery-stats/"),
    get("delivery-metrics/?days=" + windowDays),
  ]);

  if (projectResponse?.status === 401) redirect("/login");
  if (projectResponse?.status === 404) notFound();
  if (!projectResponse?.ok) {
    return (
      <div className="workspace-main">
        <h1>Analytics</h1>
        <p role="alert" className="error">
          {projectResponse?.status === 403
            ? "You don’t have access to this project."
            : "Project analytics are temporarily unavailable."}
        </p>
      </div>
    );
  }

  const [project, stats, metrics] = await Promise.all([
    projectResponse.json() as Promise<Project>,
    statsResponse?.ok
      ? (statsResponse
          .json()
          .catch(() => null) as Promise<DeliveryStats | null>)
      : null,
    readDeliveryMetrics(metricsResponse).catch(() => null),
  ]);
  const totals = stats?.events;
  return (
    <div className="workspace-main">
      <header className="workspace-heading">
        <div>
          <Link className="workspace-back" href={projectPath}>
            ← Overview
          </Link>
          <h1>Analytics</h1>
          <p>Delivery activity for {project.name}.</p>
        </div>
        <Link
          className="workspace-button workspace-button-alt"
          href={projectPath + "/events"}
        >
          Delivery logs
        </Link>
      </header>
      <div className="workspace-panels">
        <section className="workspace-card" aria-labelledby="analytics-totals">
          <h2 id="analytics-totals">Project delivery totals</h2>
          {totals ? (
            <>
              <div className="stats-row analytics-stats">
                {(
                  [
                    ["Total", totals.total],
                    ["Delivered", totals.delivered],
                    ["Failed", totals.failed],
                    ["Pending", totals.pending],
                  ] as const
                ).map(([label, value]) => (
                  <div key={label}>
                    <span>{label}</span>
                    <strong>{value.toLocaleString()}</strong>
                  </div>
                ))}
              </div>
              <p className="workspace-muted">
                {totals.total > 0
                  ? `${totals.success_rate.toFixed(2)}% of retained events were delivered. The total includes pending events.`
                  : "No delivery events recorded for this project yet."}
              </p>
            </>
          ) : (
            <p className="workspace-muted" role="status">
              Delivery totals are temporarily unavailable.
            </p>
          )}
        </section>

        <section
          className="workspace-card"
          aria-labelledby="analytics-performance"
        >
          <div className="workspace-card-head">
            <div>
              <h2 id="analytics-performance">Delivery performance</h2>
              <p className="workspace-muted">Reporting windows use UTC.</p>
            </div>
            <nav aria-label="Reporting window" className="workspace-actions">
              {reportingWindows.map((value) => (
                <Link
                  key={value}
                  href={analyticsPath + "?days=" + value}
                  className={
                    windowDays === value
                      ? "workspace-button"
                      : "workspace-button workspace-button-alt"
                  }
                  aria-current={windowDays === value ? "page" : undefined}
                >
                  {value === "1" ? "1 day" : value + " days"}
                </Link>
              ))}
            </nav>
          </div>
          {metrics ? (
            <>
              <div className="stats-row analytics-stats">
                {[
                  ["Accepted", metrics.events.total.toLocaleString()],
                  [
                    "Recovered after retry",
                    metrics.events.recovered_after_retry.toLocaleString(),
                  ],
                  [
                    "Delivery attempts",
                    metrics.attempts.total.toLocaleString(),
                  ],
                  [
                    "Terminal success",
                    metrics.events.terminal_success_rate === null
                      ? "—"
                      : metrics.events.terminal_success_rate.toFixed(2) + "%",
                  ],
                  [
                    "Mean attempt latency",
                    metrics.attempts.mean_duration_ms === null
                      ? "—"
                      : metrics.attempts.mean_duration_ms.toFixed(1) + " ms",
                  ],
                ].map(([label, value]) => (
                  <div key={label}>
                    <span>{label}</span>
                    <strong>{value}</strong>
                  </div>
                ))}
              </div>
              {(metrics.attempts.mean_internal_pre_dispatch_ms != null ||
                metrics.attempts.mean_receiver_response_ms != null) && (
                <div className="stats-row analytics-stats">
                  <div><span>Mean internal preparation</span><strong>{metrics.attempts.mean_internal_pre_dispatch_ms == null ? "—" : metrics.attempts.mean_internal_pre_dispatch_ms.toFixed(1) + " ms"}</strong></div>
                  <div><span>Mean time to response headers</span><strong>{metrics.attempts.mean_receiver_response_ms == null ? "—" : metrics.attempts.mean_receiver_response_ms.toFixed(1) + " ms"}</strong></div>
                  <div><span>Response samples</span><strong>{metrics.attempts.with_receiver_response?.toLocaleString() ?? "—"}</strong></div>
                </div>
              )}
              <p className="workspace-muted">
                Terminal success uses completed deliveries. The attempt count
                includes retries.
              </p>
              <DeliveryTrendChart trend={metrics.trend} />
            </>
          ) : (
            <p className="workspace-muted" role="status">
              Delivery performance is temporarily unavailable.
            </p>
          )}
        </section>
      </div>
    </div>
  );
}
