import Link from "next/link";
import { waitLabel, type DeliveryMetrics } from "@/lib/delivery-metrics";

export function DeliveryHealth({
  metrics,
  projectId,
  stale = false,
}: {
  metrics: DeliveryMetrics | null;
  projectId: string;
  stale?: boolean;
}) {
  const queue = metrics?.queue;
  const stalled = Boolean(
    queue &&
    ((queue.blocked_credentials ?? 0) > 0 ||
      queue.expired_leases > 0 ||
      (queue.oldest_due_wait_seconds ?? 0) > 60),
  );
  const state =
    stale || !queue
      ? "Updates unavailable"
      : stalled
        ? "Needs attention"
        : queue.pending + queue.delivering > 0
          ? "Delivering"
          : "Queue clear";
  return (
    <section
      className="delivery-health"
      aria-labelledby="delivery-health-heading"
    >
      <div className="workspace-card-head">
        <div>
          <h2 id="delivery-health-heading">Delivery health</h2>
          <p className="workspace-muted">
            {metrics
              ? `Current queue · delivery results from the last ${metrics.window.days === 1 ? "24 hours" : metrics.window.days + " days"}`
              : "Current queue and recent delivery results"}
          </p>
        </div>
        <span
          data-state={
            stale || !queue
              ? "unavailable"
              : stalled
                ? "warning"
                : queue.pending + queue.delivering > 0
                  ? "busy"
                  : "clear"
          }
          className={
            "workspace-badge" +
            (stalled && !stale ? " delivery-health-warning" : "")
          }
        >
          {state}
        </span>
      </div>
      {queue ? (
        <>
          <dl className="delivery-health-grid">
            <div>
              <dt>Ready to send</dt>
              <dd>{queue.due_pending.toLocaleString()}</dd>
            </div>
            <div>
              <dt>Scheduled</dt>
              <dd>{queue.scheduled_pending.toLocaleString()}</dd>
            </div>
            <div>
              <dt>In progress</dt>
              <dd>{queue.active_leases.toLocaleString()}</dd>
            </div>
            <div>
              <dt>Longest ready wait</dt>
              <dd>{waitLabel(queue.oldest_due_wait_seconds)}</dd>
            </div>
          </dl>
          {queue.expired_leases > 0 && (
            <p role="status" className="delivery-health-warning">
              {queue.expired_leases.toLocaleString()} interrupted{" "}
              {queue.expired_leases === 1 ? "attempt is" : "attempts are"}{" "}
              awaiting automatic recovery.
            </p>
          )}
          {(queue.blocked_credentials ?? 0) > 0 && (
            <p role="status" className="delivery-health-warning">
              Delivery is paused for {queue.blocked_credentials} events because
              destination credentials are unavailable.{" "}
              <Link href="/support">Contact Hookstride Support</Link>.
            </p>
          )}
          {stale && (
            <p role="status" className="workspace-muted">
              Showing the last available snapshot. Live updates are paused.
            </p>
          )}
        </>
      ) : (
        <p className="workspace-muted">
          Queue measurements are unavailable.{" "}
          <Link href={"/dashboard/projects/" + projectId + "/events"}>
            Check individual deliveries in the delivery logs
          </Link>
          .
        </p>
      )}
      {metrics && (
        <p className="workspace-muted delivery-health-caption">
          Snapshot{" "}
          {new Date(metrics.window.end).toLocaleTimeString("en-GB", {
            hour: "2-digit",
            minute: "2-digit",
            timeZone: "UTC",
          })}{" "}
          UTC
        </p>
      )}
      {metrics && (
        <p className="delivery-health-results">
          <strong>
            {metrics.events.recovered_after_retry.toLocaleString()}
          </strong>{" "}
          recovered after retry ·{" "}
          <strong>{metrics.events.failed.toLocaleString()}</strong> failed
          permanently ·{" "}
          <strong>
            {metrics.events.terminal_success_rate === null
              ? "—"
              : metrics.events.terminal_success_rate.toFixed(1) + "%"}
          </strong>{" "}
          completed successfully
        </p>
      )}
      <p className="workspace-muted delivery-health-caption">
        Success excludes events still waiting. These project results are not
        service uptime.{" "}
        <Link
          href={"/dashboard/projects/" + projectId + "/events?metrics_days=1"}
        >
          Inspect delivery activity →
        </Link>
      </p>
    </section>
  );
}
