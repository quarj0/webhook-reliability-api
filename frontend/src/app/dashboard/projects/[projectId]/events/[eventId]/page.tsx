import Link from "next/link";
import { notFound, redirect } from "next/navigation";

import { ReplayButton } from "@/components/replay-button";
import { djangoFetch } from "@/lib/backend";
import { sessionToken } from "@/lib/session";
import type { DeliveryEventDetail, Project } from "@/lib/types";

export default async function EventDetailPage({
  params,
}: {
  params: Promise<{ projectId: string; eventId: string }>;
}) {
  const { projectId, eventId } = await params;
  if (![projectId, eventId].every((id) => /^[a-f0-9-]{36}$/i.test(id)))
    notFound();
  const token = await sessionToken();
  if (!token) redirect("/login");
  const [projectResponse, eventResponse] = await Promise.all([
    djangoFetch("/control/v1/projects/" + projectId + "/", {}, token),
    djangoFetch(
      "/control/v1/projects/" + projectId + "/events/" + eventId + "/",
      {},
      token,
    ),
  ]);
  if (projectResponse.status === 404 || eventResponse.status === 404)
    notFound();
  if (projectResponse.status === 401 || eventResponse.status === 401)
    redirect("/login");
  if (!projectResponse.ok || !eventResponse.ok)
    return (
      <p role="alert" className="error">
        Could not load event details.
      </p>
    );
  const [project, event] = await Promise.all([
    projectResponse.json() as Promise<Project>,
    eventResponse.json() as Promise<DeliveryEventDetail>,
  ]);
  const canReplay =
    ["owner", "admin", "developer"].includes(project.role ?? "") &&
    ["delivered", "failed"].includes(event.status);
  return (
    <div className="workspace-main">
      <header className="workspace-heading">
        <div>
          <Link
            className="workspace-back"
            href={"/dashboard/projects/" + projectId + "/events"}
          >
            ← Back to activity
          </Link>
          <p className="kicker">EVENT DETAILS</p>
          <h1>{event.event_type}</h1>
          <p>
            {project.name} ·{" "}
            {new Date(event.created_at).toLocaleString("en-GB", {
              day: "numeric",
              month: "short",
              year: "numeric",
              hour: "2-digit",
              minute: "2-digit",
              timeZone: "UTC",
            })}{" "}
            UTC
          </p>
        </div>
        <div className="workspace-actions">
          <span className={"activity-status status-" + event.status}>
            {event.status}
          </span>
          {canReplay && (
            <ReplayButton projectId={projectId} eventId={eventId} />
          )}
        </div>
      </header>
      <section className="event-detail-card">
        <dl className="event-facts">
          <div>
            <dt>Event ID</dt>
            <dd>{event.id}</dd>
          </div>
          <div>
            <dt>Destination</dt>
            <dd>{event.endpoint}</dd>
          </div>
          <div>
            <dt>Attempts</dt>
            <dd>{event.attempt_count}</dd>
          </div>
          {event.delivered_at && (
            <div>
              <dt>Delivered</dt>
              <dd>
                {new Date(event.delivered_at).toLocaleString("en-GB", {
                  timeZone: "UTC",
                })}{" "}
                UTC
              </dd>
            </div>
          )}
        </dl>
        {event.last_error && (
          <div className="event-info">
            <h2>Last delivery error</h2>
            <p>{event.last_error}</p>
          </div>
        )}
        <h2>Payload</h2>
        <pre className="event-json">
          {JSON.stringify(event.payload, null, 2)}
        </pre>
        <h2>Delivery attempts</h2>
        {event.attempts.length ? (
          event.attempts.map((attempt) => (
            <div className="attempt" key={attempt.attempt_number}>
              <div>
                <strong>Attempt {attempt.attempt_number}</strong>
                <span>
                  {attempt.status_code
                    ? "HTTP " + attempt.status_code
                    : "Connection error"}
                </span>
              </div>
              <small>
                {new Date(attempt.created_at).toLocaleString("en-GB", {
                  timeZone: "UTC",
                })}{" "}
                UTC
                {attempt.duration_ms != null
                  ? " · " + attempt.duration_ms + "ms"
                  : ""}
              </small>
              {attempt.error && <p>{attempt.error}</p>}
              {attempt.response_body && (
                <details>
                  <summary>Response body</summary>
                  <pre className="event-json">{attempt.response_body}</pre>
                </details>
              )}
            </div>
          ))
        ) : (
          <p className="workspace-muted">No delivery attempts yet.</p>
        )}
      </section>
    </div>
  );
}
