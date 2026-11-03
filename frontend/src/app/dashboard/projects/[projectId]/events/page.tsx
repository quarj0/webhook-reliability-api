import Link from "next/link";
import { notFound, redirect } from "next/navigation";

import { djangoFetch } from "@/lib/backend";
import { sessionToken } from "@/lib/session";
import type {
  DeliveryEvent,
  DeliveryStats,
  PageResult,
  Project,
} from "@/lib/types";

export default async function EventsPage({
  params,
  searchParams,
}: {
  params: Promise<{ projectId: string }>;
  searchParams: Promise<{ status?: string; page?: string }>;
}) {
  const { projectId } = await params;
  const query = await searchParams;
  if (!/^[a-f0-9-]{36}$/i.test(projectId)) notFound();
  const token = await sessionToken();
  if (!token) redirect("/login");
  const status = ["pending", "delivering", "delivered", "failed"].includes(
    query.status ?? "",
  )
    ? query.status!
    : "";
  const page = /^[1-9]\d{0,3}$/.test(query.page ?? "") ? query.page! : "1";
  const base = "/control/v1/projects/" + projectId + "/";
  const search = new URLSearchParams({ page });
  if (status) search.set("status", status);
  const responses = await Promise.all([
    djangoFetch(base, {}, token),
    djangoFetch(base + "events/?" + search.toString(), {}, token),
    djangoFetch(base + "delivery-stats/", {}, token),
  ]);
  if (responses.some((x) => x.status === 401)) redirect("/login");
  if (responses[0].status === 404) notFound();
  if (responses.some((x) => !x.ok))
    return (
      <p role="alert" className="error">
        Could not load event history.
      </p>
    );
  const [project, events, stats] = await Promise.all([
    responses[0].json() as Promise<Project>,
    responses[1].json() as Promise<PageResult<DeliveryEvent>>,
    responses[2].json() as Promise<DeliveryStats>,
  ]);
  const baseLink = "/dashboard/projects/" + projectId + "/events";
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
          <p className="kicker">DELIVERY ACTIVITY</p>
          <h1>Webhook delivery history</h1>
          <p>Events for {project.name}.</p>
        </div>
        <span className="workspace-badge">{stats.events.total} events</span>
      </header>
      <section className="stats-row" aria-label="Delivery summary">
        {(
          [
            ["TOTAL", stats.events.total],
            ["DELIVERED", stats.events.delivered],
            ["FAILED", stats.events.failed],
            ["PENDING", stats.events.pending],
          ] as const
        ).map(([label, value]) => (
          <div key={label}>
            <span>{label}</span>
            <strong>{value.toLocaleString()}</strong>
          </div>
        ))}
      </section>
      <section className="workspace-card" aria-labelledby="events-heading">
        <div className="workspace-card-head">
          <div>
            <h2 id="events-heading">Delivery events</h2>
          </div>
        </div>
        <nav className="workspace-filter" aria-label="Filter delivery status">
          {["", "pending", "delivering", "delivered", "failed"].map((value) => (
            <Link
              key={value}
              href={baseLink + (value ? "?status=" + value : "")}
              className={
                "workspace-filter-link" +
                (status === value ? " is-current" : "")
              }
              aria-current={status === value ? "page" : undefined}
            >
              {value ? value.charAt(0).toUpperCase() + value.slice(1) : "All"}
            </Link>
          ))}
        </nav>
        {events.results.length ? (
          <div className="workspace-scroll">
            <table className="workspace-table">
              <thead>
                <tr>
                  <th>Event</th>
                  <th>Status</th>
                  <th>Attempts</th>
                  <th>Created (UTC)</th>
                  <th>Details</th>
                </tr>
              </thead>
              <tbody>
                {events.results.map((event) => (
                  <tr key={event.id}>
                    <td>
                      <strong>{event.event_type}</strong>
                      <br />
                      <code className="workspace-muted">{event.id}</code>
                    </td>
                    <td>
                      <span
                        className={"activity-status status-" + event.status}
                      >
                        {event.status}
                      </span>
                    </td>
                    <td>{event.attempt_count}</td>
                    <td>
                      {new Date(event.created_at).toLocaleString("en-GB", {
                        day: "numeric",
                        month: "short",
                        year: "numeric",
                        hour: "2-digit",
                        minute: "2-digit",
                        timeZone: "UTC",
                      })}
                    </td>
                    <td>
                      <Link
                        className="workspace-back"
                        href={baseLink + "/" + event.id}
                      >
                        View event ↗
                      </Link>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : (
          <div className="workspace-empty">No events match this filter.</div>
        )}
        <nav className="workspace-pagination" aria-label="Event pages">
          {Number(page) > 1 ? (
            <Link
              className="workspace-button workspace-button-alt"
              href={
                baseLink +
                "?" +
                new URLSearchParams({
                  ...(status ? { status } : {}),
                  page: String(Number(page) - 1),
                })
              }
            >
              ← Previous
            </Link>
          ) : (
            <span />
          )}
          <span className="workspace-muted">
            Page {page} · {events.count} events
          </span>
          {events.next ? (
            <Link
              className="workspace-button workspace-button-alt"
              href={
                baseLink +
                "?" +
                new URLSearchParams({
                  ...(status ? { status } : {}),
                  page: String(Number(page) + 1),
                })
              }
            >
              Next →
            </Link>
          ) : (
            <span />
          )}
        </nav>
      </section>
    </div>
  );
}
