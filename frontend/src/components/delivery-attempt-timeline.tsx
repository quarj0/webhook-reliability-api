import { CopyIconButton } from "@/components/copy-icon-button";
import { formatInspectorJson } from "@/lib/inspector-json-display";
import type { DeliveryAttempt } from "@/lib/types";
import "@/styles/delivery-inspector.css";

export function JsonPanel({ label, value }: { label: string; value: unknown }) {
  const raw = typeof value === "string" ? value : (JSON.stringify(value ?? {}, null, 2) ?? "{}");
  return (
    <section className="activity-log-panel">
      <div className="activity-log-panel-heading">
        <h3>{label}</h3>
        <CopyIconButton value={raw} label={"Copy " + label} />
      </div>
      <pre className="event-json">{formatInspectorJson(raw)}</pre>
    </section>
  );
}

export function DeliveryAttemptTimeline({
  attempts,
  endpointUrl,
}: {
  attempts: DeliveryAttempt[];
  endpointUrl: string;
}) {
  return (
    <section className="workspace-card" aria-label="Delivery timeline">
      <div className="workspace-card-head">
        <h2>Delivery timeline</h2>
        <span className="workspace-badge">
          {attempts.length} recorded attempts
        </span>
      </div>
      {attempts.length ? (
        attempts.map((attempt) => (
          <article className="activity-attempt" key={attempt.attempt_number}>
            <div className="activity-attempt-heading">
              <div>
                <strong>Attempt {attempt.attempt_number}</strong>
                <small>
                  {new Date(attempt.created_at).toLocaleString("en-GB", {
                    timeZone: "UTC",
                    dateStyle: "medium",
                    timeStyle: "medium",
                  })}{" "}
                  UTC
                </small>
              </div>
              <div>
                <span
                  className={
                    "activity-status " +
                    (attempt.status_code &&
                    attempt.status_code >= 200 &&
                    attempt.status_code < 300
                      ? "status-delivered"
                      : "status-failed")
                  }
                >
                  {attempt.status_code
                    ? "HTTP " + attempt.status_code
                    : "Connection error"}
                </span>
                {attempt.duration_ms != null && (
                  <span className="workspace-muted">
                    {" "}
                    · {attempt.duration_ms} ms attempt duration
                  </span>
                )}
              </div>
            </div>
            {(attempt.due_wait_ms != null ||
              attempt.internal_pre_dispatch_ms != null ||
              attempt.receiver_response_ms != null) && (
              <dl className="activity-attempt-timings">
                {attempt.due_wait_ms != null && (
                  <div>
                    <dt title="Time eligible for processing before a worker claimed the delivery.">Queue wait</dt>
                    <dd>{attempt.due_wait_ms} ms</dd>
                  </div>
                )}
                {attempt.internal_pre_dispatch_ms != null && (
                  <div>
                    <dt title="Worker processing before dispatch, including preparing the request.">Pre-dispatch processing</dt>
                    <dd>{attempt.internal_pre_dispatch_ms} ms</dd>
                  </div>
                )}
                {attempt.receiver_response_ms != null && (
                  <div>
                    <dt title="Time from dispatch to receiving response headers.">Receiver response</dt>
                    <dd>{attempt.receiver_response_ms} ms</dd>
                  </div>
                )}
              </dl>
            )}
            {attempt.error && <p className="activity-error">{attempt.error}</p>}
            <div className="activity-request-line">
              <strong>{attempt.request_method || "POST"}</strong>
              <span>{attempt.request_url || endpointUrl}</span>
            </div>
            <div className="activity-inspect-grid">
              <JsonPanel
                label="Request headers"
                value={attempt.request_headers}
              />
              <JsonPanel
                label="Response headers"
                value={attempt.response_headers}
              />
              <JsonPanel
                label="Request body"
                value={attempt.request_body || "Not recorded"}
              />
              <JsonPanel
                label="Response body"
                value={attempt.response_body || "Empty response"}
              />
            </div>
          </article>
        ))
      ) : (
        <p className="workspace-muted">No delivery attempts yet.</p>
      )}
    </section>
  );
}
