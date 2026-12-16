import { useEffect, useRef, useState } from "react";
import { Copy, RotateCcw, X } from "lucide-react";

import { JsonPanel } from "../delivery-attempt-timeline";
import { DeliveryInspectorTabs } from "../delivery-inspector-tabs";
import { inspectorTime } from "../../lib/inspector-display";
import { StatusPill } from "./primitives";

const appearance = {
  "--surface": "var(--console-panel)",
  "--ink": "var(--console-text)",
  "--line": "var(--console-border)",
  "--muted": "var(--console-muted)",
  "--soft": "var(--console-canvas)",
  "--teal": "var(--console-accent)",
};

function NotRecorded() {
  return <p className="text-xs text-[var(--console-muted)]">Not recorded for simulated deliveries.</p>;
}

export function EventInspectorDrawer(props) {
  return props.selectedEvent
    ? <SandboxDeliveryInspector key={props.selectedEvent.id} {...props} />
    : null;
}

function SandboxDeliveryInspector({ selectedEvent: event, copiedId, onCopy, onReplay, onClose, initialAttempt }) {
  const dialog = useRef(null);
  const [section, setSection] = useState("Request");
  const [attemptNumber, setAttemptNumber] = useState(initialAttempt);
  const attempts = event.attempts ?? [];
  const attempt = attempts.find(item => item.attempt === attemptNumber) ??
    attempts.reduce((latest, item) => (!latest || item.attempt > latest.attempt ? item : latest), undefined);
  const acceptedAt = Date.parse(event.timestamp);
  const hasPayload = event.payload !== undefined;
  const hasHeaders = event.headers != null;

  useEffect(() => {
    const element = dialog.current;
    element?.showModal();
    return () => element?.close();
  }, []);

  function dismiss() {
    dialog.current?.close();
    onClose();
  }

  return (
    <dialog
      ref={dialog}
      className="delivery-inspector"
      style={appearance}
      aria-labelledby="delivery-inspector-heading"
      onCancel={e => { e.preventDefault(); dismiss(); }}
      onClick={e => {
        if (e.target !== e.currentTarget) return;
        const bounds = e.currentTarget.getBoundingClientRect();
        if (e.clientX < bounds.left || e.clientX > bounds.right) dismiss();
      }}
    >
      <header className="delivery-inspector-header">
        <h2 id="delivery-inspector-heading">Delivery details</h2>
        <div className="inspector-detail-actions">
          <button type="button" className="inspector-icon-button" aria-label="Copy event ID"
            title={copiedId === "inspector-event-id" ? "Copied" : "Copy event ID"}
            onClick={() => onCopy(event.id, "inspector-event-id")}>
            <Copy size={16} aria-hidden />
          </button>
          <button type="button" className="inspector-icon-button" onClick={() => onReplay(event.id)}
            aria-label="Replay Event" title="Simulate replay">
            <RotateCcw size={16} aria-hidden />
          </button>
          <button type="button" className="inspector-icon-button" aria-label="Close" onClick={dismiss}>
            <X size={17} aria-hidden />
          </button>
        </div>
      </header>
      <div className="delivery-inspector-content">
        <dl className="inspector-summary">
          <div><dt>Event</dt><dd><code>{event.eventType}</code></dd></div>
          <div><dt>Status</dt><dd><StatusPill status={event.status} /></dd></div>
          <div><dt>HTTP</dt><dd>{attempt?.status ?? "—"}</dd></div>
          <div><dt>Attempt duration</dt><dd>{typeof attempt?.durationMs === "number" ? attempt.durationMs + " ms" : "—"}</dd></div>
          <div><dt>Destination</dt><dd>{event.destinationName || "—"}</dd></div>
          <div><dt>URL</dt><dd><code>{event.destinationUrl || "—"}</code></dd></div>
          <div><dt>Origin</dt><dd>{event.source || event.direction || "Test Mode"}</dd></div>
        </dl>
        <DeliveryInspectorTabs section={section} onChange={setSection} />
        <section className="inspector-detail-section" aria-label={section}>
          {section === "Overview" && <>
            <dl className="inspector-summary">
              <div><dt>Event ID</dt><dd><code>{event.id}</code></dd></div>
              {event.parentEventId && <div><dt>Replayed from</dt><dd><code>{event.parentEventId}</code></dd></div>}
              <div><dt>Accepted</dt><dd>{Number.isFinite(acceptedAt) ? inspectorTime(event.timestamp) + " UTC" : "—"}</dd></div>
              {event.idempotencyKey && <div><dt>Idempotency</dt><dd><code>{event.idempotencyKey}</code></dd></div>}
              {typeof event.signatureVerified === "boolean" && <div><dt>HMAC</dt><dd>{event.signatureVerified ? "Verified (simulated)" : "Not verified"}</dd></div>}
              {event.timing && <>
                <div><dt>DNS / TCP / TLS</dt><dd>{[event.timing.dnsMs, event.timing.tcpMs, event.timing.tlsMs]
                  .map(value => Number.isFinite(value) ? value + " ms" : "—").join(" / ")}</dd></div>
                <div><dt>Receiver time</dt><dd>{Number.isFinite(event.timing.receiverMs) ? event.timing.receiverMs + " ms" : "—"}</dd></div>
              </>}
            </dl>
            {hasPayload ? <>
              <button type="button" className="inspector-icon-button" aria-label="Copy event payload"
                onClick={() => onCopy(JSON.stringify(event.payload, null, 2), "pay")} title={copiedId === "pay" ? "Copied" : "Copy event payload"}>
                <Copy size={16} aria-hidden />
              </button>
              <JsonPanel label="Event payload (simulated)" value={event.payload} />
            </> : <NotRecorded />}
          </>}
          {section === "Attempts" && <>
            <h3>Delivery timeline</h3>
            {attempts.length === 0 && <p>No delivery attempts yet.</p>}
            {attempts.map(item => (
              <button key={item.attempt} className="inspector-attempt-button" type="button" aria-pressed={item.attempt === attempt?.attempt}
                onClick={() => { setAttemptNumber(item.attempt); setSection("Request"); }}>
                <strong>Attempt {item.attempt}</strong>
                <span>{item.status != null ? "HTTP " + item.status : "No HTTP status"} · {typeof item.durationMs === "number" ? item.durationMs + " ms" : "—"}</span>
                {(item.timestamp || item.note) && <small>{[item.timestamp, item.note].filter(Boolean).join(" · ")}</small>}
              </button>
            ))}
          </>}
          {(section === "Request" || section === "Response") && (!attempt ? <p>No delivery attempts yet.</p> :
            section === "Request" ? <>
              <h3>Request · attempt {attempt.attempt}</h3>
              <p className="text-xs text-[var(--console-muted)]">This shows simulated event data. No network traffic leaves Test Mode.</p>
              {hasHeaders && <>
                <button type="button" className="inspector-icon-button" aria-label="Copy request headers"
                  onClick={() => onCopy(JSON.stringify(event.headers, null, 2), "hdr")} title={copiedId === "hdr" ? "Copied" : "Copy request headers"}>
                  <Copy size={16} aria-hidden />
                </button>
                <JsonPanel label="Headers (simulated)" value={event.headers} />
              </>}
              {hasPayload && <JsonPanel label="Body (simulated)" value={event.payload} />}
              {!hasHeaders && !hasPayload && <NotRecorded />}
            </> : <>
              <h3>Response · attempt {attempt.attempt}</h3>
              {attempt.status != null && <p>Simulated HTTP {attempt.status}</p>}
              {attempt.note && <p>{attempt.note}</p>}
              <NotRecorded />
            </>)}
        </section>
      </div>
    </dialog>
  );
}
