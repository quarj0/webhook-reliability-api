import Link from "next/link";
import { notFound, redirect } from "next/navigation";

import { ReplayButton } from "@/components/replay-button";
import { guidanceForDelivery } from "@/lib/delivery-diagnostics";
import { djangoFetch } from "@/lib/backend";
import { deliveryTimeLabel } from "@/lib/delivery-time";
import { sessionToken } from "@/lib/session";
import type { DeliveryEventDetail, Project } from "@/lib/types";

export const metadata = { title: "Delivery inspector" };

function JsonPanel({ label, value }: { label: string; value: unknown }) {
  return (
    <section className="activity-log-panel">
      <h3>{label}</h3>
      <pre className="event-json">{typeof value === "string"
        ? value
        : JSON.stringify(value ?? {}, null, 2)}</pre>
    </section>
  );
}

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
    djangoFetch("/control/v1/projects/" + projectId + "/events/" + eventId + "/", {}, token),
  ]);
  if (projectResponse.status === 404 || eventResponse.status === 404)
    notFound();
  if (projectResponse.status === 401 || eventResponse.status === 401)
    redirect("/login");
  if (!projectResponse.ok || !eventResponse.ok) {
    return <p role="alert" className="error">Could not load event details.</p>;
  }
  const [project, event] = await Promise.all([
    projectResponse.json() as Promise<Project>,
    eventResponse.json() as Promise<DeliveryEventDetail>,
  ]);
  const canReplay = ["owner", "admin", "developer"].includes(project.role ?? "") &&
    ["delivered", "failed"].includes(event.status);
  const lastAttempt = event.attempts.reduce<typeof event.attempts[number] | null>(
    (latest, attempt) =>
      latest === null || attempt.attempt_number > latest.attempt_number ? attempt : latest,
    null,
  );
  const guidance = guidanceForDelivery(
    event.status, lastAttempt?.status_code ?? null, Boolean(event.next_attempt_at),
  );
  return (
    <div className="workspace-main activity-explorer">
      <header className="workspace-heading">
        <div>
          <Link className="workspace-back" href={"/dashboard/projects/" + projectId + "/events"}>
            ← Back to delivery logs
          </Link>
          <p className="kicker">DELIVERY INSPECTOR</p>
          <h1>{event.event_type}</h1>
          <p>{project.name} · {new Date(event.created_at).toLocaleString("en-GB", {
            timeZone: "UTC", dateStyle: "medium", timeStyle: "medium",
          })} UTC</p>
        </div>
        <div className="workspace-actions">
          <span className={"activity-status status-" + event.status}>{event.status}</span>
          {canReplay && <ReplayButton projectId={projectId} eventId={eventId}/>}
        </div>
      </header>
      <section className="workspace-card activity-overview">
        <div className="workspace-card-head">
          <h2>Delivery overview</h2>
          <span className="workspace-muted">Sensitive fields and credentials are redacted.</span>
        </div>
        <dl className="event-facts activity-facts">
          <div><dt>Event ID</dt><dd>{event.id}</dd></div>
          <div><dt>Destination</dt><dd>{event.destination_name}</dd></div>
          <div><dt>Endpoint</dt><dd>{event.endpoint_url}</dd></div>
          <div><dt>Origin</dt><dd>{event.origin}</dd></div>
          <div><dt>Attempts</dt><dd>{event.attempt_count}</dd></div>
          {event.delivered_at && (
            <div><dt>Delivered in</dt><dd>{deliveryTimeLabel(event.created_at, event.delivered_at)}</dd></div>
          )}
          {event.status === "failed" && !event.next_attempt_at && (
            <div><dt>Retries</dt><dd>None scheduled · stopped after {event.attempt_count} {event.attempt_count === 1 ? "attempt" : "attempts"}</dd></div>
          )}
          <div><dt>API key</dt><dd>
            {event.api_key_identifier
              ? event.api_key_name + " · " + event.api_key_identifier
              : "Not recorded"}
          </dd></div>
          {event.client_user_agent && (
            <div><dt>Client</dt><dd>{event.client_user_agent}</dd></div>
          )}
          {event.next_attempt_at && (
            <div><dt>Next retry</dt><dd>{new Date(event.next_attempt_at).toLocaleString("en-GB", {
              timeZone: "UTC",
            })} UTC</dd></div>
          )}
          {event.replayed_from && (
            <div><dt>Replayed from</dt><dd>
              <Link className="workspace-back" href={
                "/dashboard/projects/" + projectId + "/events/" + event.replayed_from
              }>{event.replayed_from}</Link>
            </dd></div>
          )}
        </dl>
        {event.inbound && (
          <section className="activity-inbound">
            <h2>Incoming provider</h2>
            <p>{event.inbound.source_name} · {event.inbound.provider}</p>
            <p className="workspace-muted">
              Accepted {new Date(event.inbound.received_at).toLocaleString("en-GB", {
                timeZone: "UTC",
              })} UTC · {event.inbound.route_count} routed destinations
            </p>
            <code className="activity-id">{event.inbound.message_id}</code>
          </section>
        )}
        {event.last_error && (
          <div className="event-info" role="status">
            <h2>Last delivery error</h2>
            <p>{event.last_error}</p>
          </div>
        )}
        {event.status !== "delivered" && (
          <section className="activity-diagnostic" aria-labelledby="delivery-guidance-heading">
            <h2 id="delivery-guidance-heading">What to check next</h2>
            <strong>{guidance.title}</strong>
            <p>{guidance.detail}</p>
            <Link href="/docs#receive-webhooks" className="workspace-back">
              Receiver setup and signature verification →
            </Link>
          </section>
        )}
        <JsonPanel label="Event payload (redacted)" value={event.payload}/>
      </section>
      <section className="workspace-card" aria-labelledby="attempt-heading">
        <div className="workspace-card-head">
          <h2 id="attempt-heading">Delivery timeline</h2>
          <span className="workspace-badge">{event.attempts.length} recorded attempts</span>
        </div>
        {event.attempts.length ? event.attempts.map((attempt) => (
          <article className="activity-attempt" key={attempt.attempt_number}>
            <div className="activity-attempt-heading">
              <div>
                <strong>Attempt {attempt.attempt_number}</strong>
                <small>{new Date(attempt.created_at).toLocaleString("en-GB", {
                  timeZone: "UTC", dateStyle: "medium", timeStyle: "medium",
                })} UTC</small>
              </div>
              <div>
                <span className={"activity-status " +
                  (attempt.status_code && attempt.status_code >= 200 &&
                    attempt.status_code < 300 ? "status-delivered" : "status-failed")}>
                  {attempt.status_code ? "HTTP " + attempt.status_code : "Connection error"}
                </span>
                {attempt.duration_ms != null &&
                  <span className="workspace-muted"> · {attempt.duration_ms} ms</span>}
              </div>
            </div>
            {attempt.error && <p className="activity-error">{attempt.error}</p>}
            <div className="activity-request-line">
              <strong>{attempt.request_method || "POST"}</strong>
              <span>{attempt.request_url || event.endpoint_url}</span>
            </div>
            <div className="activity-inspect-grid">
              <JsonPanel label="Request headers" value={attempt.request_headers}/>
              <JsonPanel label="Response headers" value={attempt.response_headers}/>
              <JsonPanel label="Request body" value={attempt.request_body || "Not recorded"}/>
              <JsonPanel label="Response body" value={attempt.response_body || "Empty response"}/>
            </div>
          </article>
        )) : <p className="workspace-muted">No delivery attempts yet.</p>}
      </section>
    </div>
  );
}
