"use client";

import styles from "./incoming-connections.module.css";

import Link from "next/link";
import { useState } from "react";

import type {
  IncomingBinding,
  IncomingRoute,
  IncomingSource,
} from "@/lib/console-entities";
import type { Destination } from "@/lib/types";

type Props = {
  projectId: string;
  source?: IncomingSource;
  destination?: Destination;
  routes: IncomingRoute[];
  bindings: IncomingBinding[];
  ingestOrigin?: string;
};

const testGuidance: Record<string, string> = {
  paystack:
    "Use Paystack's test environment to trigger a real test webhook. The signature is checked using the Paystack test secret configured on this source.",
  stripe:
    "Use Stripe's webhook testing tools with this endpoint's whsec_ signing secret. This is not your Stripe API key.",
  github:
    "Deliver a test payload from GitHub's repository webhook settings. Hookstride currently normalizes GitHub event types to github.event, so use that event pattern or *.",
  shopify:
    "Send a test webhook from your Shopify app with the Go ingest URL and app signing secret. Hookstride routes it as shopify.event.",
  custom:
    "Send an HMAC-signed JSON event from your own backend or gateway. The example below uses task.updated; no secret is embedded in the browser.",
};

function sampleEventType(routes: IncomingRoute[]) {
  const match = routes.find((r) => r.is_active);
  if (!match || match.event_pattern === "*") return "task.updated";
  return match.event_pattern.endsWith("*")
    ? match.event_pattern.slice(0, -1) + "updated"
    : match.event_pattern;
}

export function IncomingTestGuide({
  projectId,
  source,
  destination,
  routes,
  bindings,
  ingestOrigin,
}: Props) {
  const [copyNotice, setCopyNotice] = useState("");
  const matchingRoutes = routes.filter(
    (r) =>
      source &&
      destination &&
      r.is_active &&
      r.source === source.id &&
      r.endpoint === destination.id,
  );
  const matchingBindings = bindings.filter(
    (b) =>
      source &&
      destination &&
      b.source === source.id &&
      b.endpoint === destination.id,
  );
  const isRouted =
    source?.routing === "reference"
      ? matchingBindings.length > 0
      : matchingRoutes.length > 0;
  const ingestUrl =
    source && ingestOrigin
      ? ingestOrigin + "/ingest/v1/" + source.id + "/"
      : "";
  const hasAdvanced = matchingRoutes.some(route => route.conditions != null &&
    (typeof route.conditions !== "object" || Object.keys(route.conditions).length > 0));
  const eventType = sampleEventType(matchingRoutes);
  const selector = matchingRoutes.find((r) => r.is_active && r.match_path);
  const referenceBinding = matchingBindings[0];
  const fieldPath =
    source?.routing === "reference" && referenceBinding
      ? source.reference_path || "data.reference"
      : selector?.match_path || "";
  const fieldValue =
    source?.routing === "reference" && referenceBinding
      ? referenceBinding.reference
      : selector?.match_value || "";
  const pathParts = fieldPath ? fieldPath.split(".") : [];
  const fieldLines = pathParts.length
    ? [
        "target = event",
        "for field in " + JSON.stringify(pathParts.slice(0, -1)) + ":",
        "    target = target.setdefault(field, {})",
        "target[" +
          JSON.stringify(pathParts.at(-1)) +
          "] = " +
          JSON.stringify(fieldValue),
      ]
    : [];
  const example = [
    "import os, json, time, uuid, hmac, hashlib",
    "from urllib.request import Request, urlopen",
    "",
    'url = os.environ["HOOKSTRIDE_INGEST_URL"]',
    'secret = os.environ["HOOKSTRIDE_INCOMING_SECRET"].encode("utf-8")',
    'event = {"id": str(uuid.uuid4()), "type": ' +
      JSON.stringify(eventType) +
      ",",
    '         "data": {"task_id": "TASK-104", "status": "done"}}',
    ...fieldLines,
    'body = json.dumps(event, separators=(",", ":")).encode("utf-8")',
    "stamp = str(int(time.time()))",
    'signature = hmac.new(secret, stamp.encode() + b"." + body, hashlib.sha256).hexdigest()',
    'headers = {"Content-Type": "application/json",',
    '           "X-Webhook-Timestamp": stamp,',
    '           "X-Webhook-Signature": "sha256=" + signature}',
    'request = Request(url, data=body, headers=headers, method="POST")',
    "with urlopen(request, timeout=15) as response:",
    "    print(response.status, response.read().decode())",
  ].join("\n");

  async function copy(value: string, kind: string) {
    try {
      await navigator.clipboard.writeText(value);
      setCopyNotice(kind + " copied.");
    } catch {
      setCopyNotice(
        "Clipboard access was blocked. Select and copy the text manually.",
      );
    }
  }

  return (
    <section
      className={`workspace-card incoming-test-panel ${styles.compactCard} ${styles.testPanel}`}
      id="incoming-test"
      aria-labelledby="incoming-test-heading"
    >
      <div className="workspace-card-head">
        <div>
          <p className="incoming-section-label">STEP 04 · TEST WEBHOOK</p>
          <h2 id="incoming-test-heading">Confirm a real delivery</h2>
          <p>
            Trigger a signed event, then verify the receiver and delivery
            activity. This screen does not send test events automatically.
          </p>
        </div>
      </div>
      {hasAdvanced && <p role="status" className="workspace-note">This destination has advanced route conditions. The example is a starting point only: adjust the JSON event to satisfy the saved conditions before signing and sending it. A successful ingestion alone does not prove that a route matched.</p>}
      <div
        className="incoming-readiness"
        aria-label="Connection test readiness"
      >
        <p>
          <strong>{source ? "✓" : "○"} Source:</strong>{" "}
          {source?.name || "Choose an incoming source"}
        </p>
        <p>
          <strong>{destination ? "✓" : "○"} Destination:</strong>{" "}
          {destination?.name || "Choose an active destination"}
        </p>
        <p>
          <strong>{isRouted ? "✓" : "○"} Routing:</strong>{" "}
          {isRouted
            ? "A matching route or binding exists"
            : "Create a route or reference binding first"}
        </p>
      </div>
      {!source ? (
        <p className="incoming-help">
          Start by creating a source in Step 01 and selecting it in Step 02.
        </p>
      ) : (
        <div className="incoming-test-instructions">
          <p>
            {testGuidance[source.provider] ||
              "Use the external sender's test webhook tool."}
          </p>
          <div className={styles.copyRows}>
            <div className={styles.copyRow}>
              <span>Source ID:</span>
              <button type="button" className={styles.copyValue}
                aria-label={`Copy Source ID value: ${source.id}`}
                onClick={() => void copy(source.id, "Source ID")}>
                <code>{source.id}</code>
              </button>
              <button type="button" className={styles.copyAction} onClick={() => void copy(source.id, "Source ID")}>
                Copy ID
              </button>
            </div>
            {ingestUrl && (
              <div className={styles.copyRow}>
                <span>Incoming HTTPS URL:</span>
                <button type="button" className={styles.copyValue}
                  aria-label={`Copy Incoming HTTPS URL value: ${ingestUrl}`}
                  onClick={() => void copy(ingestUrl, "Incoming URL")}>
                  <code>{ingestUrl}</code>
                </button>
                <button type="button" className={styles.copyAction} onClick={() => void copy(ingestUrl, "Incoming URL")}>
                  Copy URL
                </button>
              </div>
            )}
          </div>
          {!isRouted && (
            <p className="incoming-caution" role="note">
              A valid webhook can be accepted without a matching route, but it
              will not reach a destination. Configure Step 03 first.
            </p>
          )}
          {source.routing === "reference" && (
            <p className="incoming-help">
              Reference routing also requires a trusted reference to be
              registered for the selected destination; the signed payload must
              contain that exact reference.
            </p>
          )}
          {source.provider === "custom" && (
            <div className="incoming-sample">
              <div className="incoming-inline-heading">
                <h3>Example: task.updated</h3>
                <button
                  type="button"
                  className="workspace-button workspace-button-alt"
                  onClick={() => void copy(example, "Python example")}
                >
                  Copy Python
                </button>
              </div>
              <p>
                Run from a trusted terminal after setting{" "}
                <code>HOOKSTRIDE_INGEST_URL</code> and
                <code> HOOKSTRIDE_INCOMING_SECRET</code> privately. The secret
                was shown only when the source was created.
              </p>
              <pre>
                <code>{example}</code>
              </pre>
              {fieldPath && (
                <p className="incoming-help">
                  The sample includes your configured{" "}
                  {source.routing === "reference"
                    ? "trusted reference"
                    : "JSON field selector"}{" "}
                  so the selected receiver can match.
                </p>
              )}
              {source.routing === "reference" && !referenceBinding && (
                <p className="incoming-caution">
                  Register a trusted reference first; otherwise the signed event
                  will not route.
                </p>
              )}
            </div>
          )}
        </div>
      )}
      {copyNotice && (
        <p role="status" className="incoming-help">
          {copyNotice}
        </p>
      )}
      <div className="workspace-actions">
        <Link
          className="workspace-button workspace-button-alt"
          href={"/dashboard/projects/" + projectId + "/events"}
        >
          View delivery activity →
        </Link>
        <Link
          className="workspace-button workspace-button-alt"
          href={"/dashboard/projects/" + projectId + "/destinations"}
        >
          Review destinations →
        </Link>
      </div>
      <p className="incoming-security-note">
        Security: use test credentials, keep signing secrets server-side, and
        verify destination signatures. Never send real customer data in a test
        payload.
      </p>
    </section>
  );
}
