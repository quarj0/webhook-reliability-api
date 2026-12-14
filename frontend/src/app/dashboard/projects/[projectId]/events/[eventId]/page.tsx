import Link from "next/link";
import { notFound, redirect } from "next/navigation";

import {
  DeliveryAttemptTimeline,
  JsonPanel,
} from "@/components/delivery-attempt-timeline";
import { ReplayButton } from "@/components/replay-button";
import { guidanceForDelivery } from "@/lib/delivery-diagnostics";
import { boundedBackendRead } from "@/lib/bounded-backend-read";
import { parseEventDetail } from "@/lib/activity-read";
import { djangoFetch } from "@/lib/backend";
import { deliveryTimeLabel } from "@/lib/delivery-time";
import { sessionToken } from "@/lib/session";
import type { Project } from "@/lib/types";

export const metadata = { title: "Delivery inspector" };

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
    boundedBackendRead<Project>(signal => djangoFetch("/control/v1/projects/" + projectId + "/", { signal }, token), r => r.json(), 5000),
    boundedBackendRead(signal => djangoFetch("/control/v1/projects/" + projectId + "/events/" + eventId + "/", { signal }, token), async r => parseEventDetail(await r.json(), eventId), 5000),
  ]);
  if (projectResponse?.status === 404 || eventResponse?.status === 404) notFound();
  if (projectResponse?.status === 401 || eventResponse?.status === 401) redirect("/login");
  const project = projectResponse?.data;
  const event = eventResponse?.data;
  if (!project || !event) return (
    <div className="workspace-main">
      <p role="alert" className="error">Could not load event details.</p>
      <Link className="workspace-back" href={"/dashboard/projects/" + projectId + "/events"}>Back to delivery logs</Link>
    </div>
  );
  const canReplay =
    ["owner", "admin", "developer"].includes(project.role ?? "") &&
    ["delivered", "failed"].includes(event.status);
  const lastAttempt = event.attempts.reduce<
    (typeof event.attempts)[number] | null
  >(
    (latest, attempt) =>
      latest === null || attempt.attempt_number > latest.attempt_number
        ? attempt
        : latest,
    null,
  );
  const guidance = guidanceForDelivery(
    event.status,
    lastAttempt?.status_code ?? null,
    Boolean(event.next_attempt_at),
  );
  return (
    <div className="workspace-main activity-explorer">
      <header className="workspace-heading">
        <div>
          <Link
            className="workspace-back"
            href={"/dashboard/projects/" + projectId + "/events"}
          >
            ← Back to delivery logs
          </Link>
          <p className="kicker">DELIVERY INSPECTOR</p>
          <h1>{event.event_type}</h1>
          <p>
            {project.name} ·{" "}
            {new Date(event.created_at).toLocaleString("en-GB", {
              timeZone: "UTC",
              dateStyle: "medium",
              timeStyle: "medium",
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
      <section className="workspace-card activity-overview">
        <div className="workspace-card-head">
          <h2>Delivery overview</h2>
          <span className="workspace-muted">
            Sensitive fields and credentials are redacted.
          </span>
        </div>
        <dl className="event-facts activity-facts">
          <div>
            <dt>Event ID</dt>
            <dd>{event.id}</dd>
          </div>
          <div>
            <dt>Destination</dt>
            <dd>{event.destination_name}</dd>
          </div>
          <div>
            <dt>Endpoint</dt>
            <dd>{event.endpoint_url}</dd>
          </div>
          <div>
            <dt>Origin</dt>
            <dd>{event.origin}</dd>
          </div>
          <div>
            <dt>Attempts</dt>
            <dd>{event.attempt_count}</dd>
          </div>
          {event.delivered_at && (
            <div>
              <dt>Delivered in</dt>
              <dd>{deliveryTimeLabel(event.created_at, event.delivered_at)}</dd>
            </div>
          )}
          {event.status === "failed" && !event.next_attempt_at && (
            <div>
              <dt>Retries</dt>
              <dd>
                None scheduled · stopped after {event.attempt_count}{" "}
                {event.attempt_count === 1 ? "attempt" : "attempts"}
              </dd>
            </div>
          )}
          <div>
            <dt>API key</dt>
            <dd>
              {event.api_key_identifier
                ? event.api_key_name + " · " + event.api_key_identifier
                : "Not recorded"}
            </dd>
          </div>
          {event.client_user_agent && (
            <div>
              <dt>Client</dt>
              <dd>{event.client_user_agent}</dd>
            </div>
          )}
          {event.next_attempt_at && (
            <div>
              <dt>Next retry</dt>
              <dd>
                {new Date(event.next_attempt_at).toLocaleString("en-GB", {
                  timeZone: "UTC",
                })}{" "}
                UTC
              </dd>
            </div>
          )}
          {event.replayed_from && (
            <div>
              <dt>Replayed from</dt>
              <dd>
                <Link
                  className="workspace-back"
                  href={
                    "/dashboard/projects/" +
                    projectId +
                    "/events/" +
                    event.replayed_from
                  }
                >
                  {event.replayed_from}
                </Link>
              </dd>
            </div>
          )}
        </dl>
        {event.inbound && (
          <section className="activity-inbound">
            <h2>Incoming provider</h2>
            <p>
              {event.inbound.source_name} · {event.inbound.provider}
            </p>
            <p className="workspace-muted">
              Accepted{" "}
              {new Date(event.inbound.received_at).toLocaleString("en-GB", {
                timeZone: "UTC",
              })}{" "}
              UTC · {event.inbound.route_count} routed destinations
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
          <section
            className="activity-diagnostic"
            aria-labelledby="delivery-guidance-heading"
          >
            <h2 id="delivery-guidance-heading">What to check next</h2>
            <strong>{guidance.title}</strong>
            <p>{guidance.detail}</p>
            <Link href="/docs#receive-webhooks" className="workspace-back">
              Receiver setup and signature verification →
            </Link>
          </section>
        )}
        <JsonPanel label="Event payload (redacted)" value={event.payload} />
      </section>
      <DeliveryAttemptTimeline
        attempts={event.attempts}
        endpointUrl={event.endpoint_url}
      />
    </div>
  );
}
