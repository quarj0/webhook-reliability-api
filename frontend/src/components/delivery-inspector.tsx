"use client";

import Link from "next/link";
import { Copy, Link2, RotateCcw, X } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import toast from "react-hot-toast";

import { JsonPanel } from "@/components/delivery-attempt-timeline";
import { DeliveryInspectorTabs, type DeliveryInspectorSection } from "@/components/delivery-inspector-tabs";
import { ReplayButton } from "@/components/replay-button";
import { attemptDuration, attemptTimingLabel, inspectorTime } from "@/lib/inspector-display";
import { parseEventDetail, readActivity } from "@/lib/activity-read";
import type { DeliveryEventDetail } from "@/lib/types";

export function DeliveryInspector({
  projectId,
  eventId,
  initialAttempt,
  canReplay,
  onReplayed,
  onClose,
}: {
  projectId: string;
  eventId: string;
  initialAttempt?: number;
  canReplay: boolean;
  onReplayed?: (id: string) => void;
  onClose: () => void;
}) {
  const [result, setResult] = useState<
    DeliveryEventDetail | "unavailable" | null
  >(null);
  const [retry, setRetry] = useState(0);
  const [section, setSection] = useState<DeliveryInspectorSection>("Request");
  const [attemptNumber, setAttemptNumber] = useState(initialAttempt);
  const dialog = useRef<HTMLDialogElement>(null);
  const detailPath = `/projects/${projectId}/events/${eventId}`;
  const fullPath = "/dashboard" + detailPath;

  function dismiss() {
    dialog.current?.close();
    onClose();
  }

  useEffect(() => {
    const element = dialog.current;
    if (!element) return;
    element.showModal();
    return () => element.close();
  }, []);

  useEffect(() => {
    const controller = new AbortController();
    void readActivity("/api" + detailPath, value => parseEventDetail(value, eventId), controller.signal)
      .then(detail => { if (!controller.signal.aborted) setResult(detail ?? "unavailable"); });
    return () => controller.abort();
  }, [detailPath, eventId, retry]);

  const event = result && result !== "unavailable" ? result : null;
  const attempt =
    event?.attempts.find((item) => item.attempt_number === attemptNumber) ??
    event?.attempts.reduce<(typeof event.attempts)[number] | undefined>(
      (latest, item) =>
        !latest || item.attempt_number > latest.attempt_number ? item : latest,
      undefined,
    );

  return (
    <dialog
      ref={dialog}
      className="delivery-inspector"
      aria-labelledby="delivery-inspector-heading"
      onCancel={(event) => {
        event.preventDefault();
        dismiss();
      }}
      onClick={(event) => {
        if (event.target !== event.currentTarget) return;
        const bounds = event.currentTarget.getBoundingClientRect();
        if (event.clientX < bounds.left || event.clientX > bounds.right)
          dismiss();
      }}
    >
      <header className="delivery-inspector-header">
        <h2 id="delivery-inspector-heading">Delivery details</h2>
        <div className="inspector-detail-actions">
          <button type="button" className="inspector-icon-button" aria-label="Copy event ID" title="Copy event ID"
            onClick={async () => {
              try {
                await navigator.clipboard.writeText(eventId);
                toast.success("Event ID copied.");
              } catch {
                toast.error("Could not copy the event ID.");
              }
            }}>
            <Copy size={16} aria-hidden="true" />
          </button>
          <button
            type="button"
            className="inspector-icon-button"
            aria-label="Copy delivery link"
            title="Copy delivery link"
            onClick={async () => {
              try {
                await navigator.clipboard.writeText(
                  new URL(fullPath, window.location.origin).href,
                );
                toast.success("Delivery link copied.");
              } catch {
                toast.error("Could not copy the delivery link.");
              }
            }}
          >
            <Link2 size={16} aria-hidden />
          </button>
          {canReplay && event && ["delivered", "failed"].includes(event.status) ? (
            <ReplayButton projectId={projectId} eventId={eventId} label="Replay Event" iconOnly className="inspector-icon-button" onReplayed={onReplayed} />
          ) : <button type="button" className="inspector-icon-button" disabled aria-label="Replay Event unavailable"
            title="Replay is unavailable for this delivery or role"><RotateCcw size={16} aria-hidden="true" /></button>}
          <button
            type="button"
            className="inspector-icon-button"
            aria-label="Close"
            onClick={dismiss}
          >
            <X size={17} aria-hidden />
          </button>
        </div>
      </header>
      <div className="delivery-inspector-content">
        {result === null && <p role="status">Loading delivery details…</p>}
        {result === "unavailable" && (
          <div role="alert">Could not load delivery details. <button type="button" className="workspace-button workspace-button-alt" onClick={() => { setResult(null); setRetry(n => n + 1); }}>Retry</button></div>
        )}
        {event && (
          <>
            <dl className="inspector-summary">
              <div>
                <dt>Event</dt>
                <dd>
                  <code>{event.event_type}</code>
                </dd>
              </div>
              <div>
                <dt>Status</dt>
                <dd>
                  <span className={"activity-status status-" + event.status}>
                    {event.status}
                  </span>
                </dd>
              </div>
              <div>
                <dt>HTTP</dt>
                <dd>{attempt?.status_code ?? "—"}</dd>
              </div>
              <div>
                <dt title="Receiver response measures dispatch to response headers; attempt duration is the recorded delivery operation when receiver response is unavailable.">{attemptTimingLabel(attempt)}</dt>
                <dd>{attemptDuration(attempt)}</dd>
              </div>
              {attempt?.due_wait_ms != null && (
                <div>
                  <dt title="Time the delivery was eligible for processing before a worker claimed it; excludes scheduled retry delays.">Queue wait</dt>
                  <dd>{attempt.due_wait_ms} ms</dd>
                </div>
              )}
              {attempt?.internal_pre_dispatch_ms != null && (
                <div>
                  <dt title="Worker processing before dispatch, including claiming and preparing the signed request.">Pre-dispatch processing</dt>
                  <dd>{attempt.internal_pre_dispatch_ms} ms</dd>
                </div>
              )}
              <div>
                <dt>Destination</dt>
                <dd>{event.destination_name}</dd>
              </div>
              <div>
                <dt>URL</dt>
                <dd>
                  <code>{event.endpoint_url || "—"}</code>
                </dd>
              </div>
              <div>
                <dt>Origin</dt>
                <dd>{event.origin}</dd>
              </div>
            </dl>
            <DeliveryInspectorTabs section={section} onChange={setSection} />
            <section className="inspector-detail-section" aria-label={section}>
              {section === "Overview" && (
                <>
                  <dl className="inspector-summary">
                    <div>
                      <dt>Event ID</dt>
                      <dd>
                        <code>{event.id}</code>
                      </dd>
                    </div>
                    <div>
                      <dt>Accepted</dt>
                      <dd>{inspectorTime(event.created_at)} UTC</dd>
                    </div>
                    {event.next_attempt_at && (
                      <div>
                        <dt>Next retry</dt>
                        <dd>{inspectorTime(event.next_attempt_at)} UTC</dd>
                      </div>
                    )}
                  </dl>
                  <JsonPanel
                    label="Event payload (redacted)"
                    value={event.payload}
                  />
                  <Link className="workspace-back" href={fullPath}>
                    Open full delivery details
                  </Link>
                </>
              )}
              {section === "Attempts" && (
                <>
                  <h3>Delivery timeline</h3>
                  {event.attempts.length === 0 && (
                    <p>No delivery attempts yet.</p>
                  )}
                  {event.attempts.map((item) => (
                    <button
                      className="inspector-attempt-button"
                      type="button"
                      key={item.attempt_number}
                      aria-pressed={
                        item.attempt_number === attempt?.attempt_number
                      }
                      onClick={() => {
                        setAttemptNumber(item.attempt_number);
                        setSection("Request");
                      }}
                    >
                      <strong>Attempt {item.attempt_number}</strong>
                      <span>
                        {item.status_code
                          ? "HTTP " + item.status_code
                          : "No HTTP status"}{" "}
                        · {attemptDuration(item)}
                      </span>
                      <small>
                        {inspectorTime(item.created_at)}
                        {item.error ? " · " + item.error : ""}
                      </small>
                    </button>
                  ))}
                </>
              )}
              {(section === "Request" || section === "Response") &&
                (!attempt ? (
                  <p>No delivery attempts yet.</p>
                ) : section === "Request" ? (
                  <>
                    <h3>Request · attempt {attempt.attempt_number}</h3>
                    <p className="inspector-request-line">
                      <code>
                        {attempt.request_method || "POST"}{" "}
                        {attempt.request_url || event.endpoint_url}
                      </code>
                    </p>
                    <JsonPanel
                      label="Headers"
                      value={attempt.request_headers}
                    />
                    <JsonPanel
                      label="Body"
                      value={attempt.request_body || "Not recorded"}
                    />
                  </>
                ) : (
                  <>
                    <h3>Response · attempt {attempt.attempt_number}</h3>
                    {attempt.error && (
                      <p className="activity-error">{attempt.error}</p>
                    )}
                    <JsonPanel
                      label="Headers"
                      value={attempt.response_headers}
                    />
                    <JsonPanel
                      label="Body"
                      value={attempt.response_body || "Not recorded"}
                    />
                  </>
                ))}
            </section>
          </>
        )}
      </div>
    </dialog>
  );
}
