import { DocsCopyGlyph } from "@/components/docs-copy-glyph";
import Link from "next/link";
import catalog from "@/data/api-catalog.json";
import { docsApiBaseUrl } from "@/lib/docs-api-base";

const groups = [
  {
    id: "webhook",
    title: "Webhook delivery API",
    description: "Go v2 event intake, replay and delivery history. Project API key authentication.",
  },
  {
    id: "ingress",
    title: "Incoming webhook gateway",
    description: "Signed provider callbacks use /ingest/v2/{source_id}/. Configure connections and routing with the control API.",
  },
  {
    id: "control",
    title: "Account Control API",
    description:
      "Workspace and project administration with a separate control token.",
  },
];
const endpointId = (method: string, path: string) =>
  "endpoint-" +
  method.toLowerCase() +
  "-" +
  path
    .replace(/[^a-z0-9]+/gi, "-")
    .replace(/^-|-$/g, "")
    .toLowerCase();

export async function ReferenceContent({
  embedded = false,
}: {
  embedded?: boolean;
}) {
  const baseUrl = await docsApiBaseUrl();
  return (
    <>
      <section className="doc-section reference" id="reference">
        <div className="section-heading">
          <div>
            <span className="section-overline">
              API REFERENCE · {catalog.version}
            </span>
            {embedded ? (
              <h2>The API reference</h2>
            ) : (
              <h1 className="hs-ref-title">Endpoints and request formats</h1>
            )}
            <p>
              {embedded
                ? "Everything you need to integrate, manage, and troubleshoot."
                : "Documented integration and management operations. Availability depends on your project and environment. Project API keys and short-lived control tokens are different credentials."}
            </p>
            <p className="muted">The count represents documented HTTP method and path combinations, not internal service routes. For migration from legacy configuration, use a control token and explicit project ID, not a project delivery key. Production may still serve existing v1 routes pending cutover. For existing production integrations, use the <a className="underline" href="https://api.hookstride.com/docs/">deployed v1 documentation</a> while those routes remain active. Validate live v2 health and endpoint availability before migrating; this is the v2 reference, not a production deployment receipt.</p>
          </div>
        </div>
        {!embedded && (
          <p>
            Destination payload formats are project-dependent.{" "}
            <Link href="/docs#payload-transformation">
              Compare the standard envelope, original JSON and field mapping.
            </Link>
          </p>
        )}
        <div className="reference-toolbar">
          <label className="search-box">
            <span aria-hidden="true">⌕</span>
            <input
              id="endpoint-search"
              type="search"
              placeholder="Find an endpoint..."
              autoComplete="off"
              aria-label="Search API endpoints"
            />
            <kbd>/</kbd>
          </label>
          <span
            className="endpoint-count"
            id="endpoint-count"
            aria-live="polite"
          >
            {catalog.endpoints.length} endpoints
          </span>
        </div>
        {groups.map((group) => (
          <div
            className="endpoint-group"
            id={group.id}
            data-endpoint-group
            key={group.id}
          >
            <div className="group-header">
              <div>
                <h2>{group.title}</h2>
                <p>{group.description}</p>
              </div>
              <span className="group-rule" />
            </div>
            {catalog.endpoints
              .filter((endpoint) => endpoint.group === group.id)
              .map((endpoint) => (
                <details
                  className="endpoint-card"
                  data-endpoint-card
                  data-search={[
                    endpoint.method,
                    endpoint.path,
                    endpoint.title,
                    endpoint.description,
                  ]
                    .join(" ")
                    .toLowerCase()}
                  id={endpointId(endpoint.method, endpoint.path)}
                  key={endpoint.method + endpoint.path}
                >
                  <summary>
                    <span
                      className={
                        "method method-" + endpoint.method.toLowerCase()
                      }
                    >
                      {endpoint.method}
                    </span>
                    <span className="endpoint-summary">
                      <strong>{endpoint.path}</strong>
                      <small>{endpoint.title}</small>
                    </span>
                    <span className="endpoint-chevron" aria-hidden="true">
                      ⌄
                    </span>
                  </summary>
                  <div className="endpoint-detail">
                    <div className="endpoint-overview">
                      <div>
                        <span className="tag">{endpoint.status} response</span>
                        <h3>{endpoint.title}</h3>
                        <p>{endpoint.description}</p>
                      </div>
                      <div className="auth-badge">
                        {endpoint.auth === "none"
                          ? "Public"
                          : endpoint.auth === "project"
                            ? "Project key"
                            : endpoint.auth === "registration"
                              ? "Registration key"
                              : "Control token"}
                      </div>
                    </div>
                    <div className="endpoint-columns">
                      <div>
                        <div className="code-header">
                          <span>Request body</span>
                        </div>
                        {endpoint.body === null ? (
                          <div className="no-body">
                            No JSON request body required.
                          </div>
                        ) : (
                          <pre className="json-preview">
                            <code>
                              {JSON.stringify(endpoint.body, null, 2)}
                            </code>
                          </pre>
                        )}
                        <div className="code-header response-head">
                          <span>
                            Example response <b>{endpoint.status}</b>
                          </span>
                        </div>
                        <pre className="json-preview">
                          <code>
                            {endpoint.response === null
                              ? "204 No Content"
                              : JSON.stringify(endpoint.response, null, 2)}
                          </code>
                        </pre>
                      </div>
                      <div>
                        <div className="snippet-head">
                          <div
                            className="snippet-tabs"
                            role="group"
                            aria-label="Code language"
                          >
                            <button
                              type="button"
                              className="snippet-tab active"
                              data-snippet-tab="curl"
                              aria-pressed="true"
                            >
                              cURL
                            </button>
                            <button
                              type="button"
                              className="snippet-tab"
                              data-snippet-tab="javascript"
                              aria-pressed="false"
                            >
                              JavaScript
                            </button>
                            <button
                              type="button"
                              className="snippet-tab"
                              data-snippet-tab="python"
                              aria-pressed="false"
                            >
                              Python
                            </button>
                          </div>
                          <button
                            type="button"
                            data-copy-snippet="true"
                            className="mini-copy docs-copy-icon"
                           aria-label="Copy code"><DocsCopyGlyph /></button>
                        </div>
                        <pre className="snippet-preview" data-snippet="curl">
                          <code
                            id={
                              endpointId(endpoint.method, endpoint.path) +
                              "-curl"
                            }
                          >
                            {[
                              "curl -X " +
                                endpoint.method +
                                " '" +
                                baseUrl +
                                endpoint.path +
                                "'",
                              endpoint.auth === "none"
                                ? ""
                                : '  -H "Authorization: Bearer $' +
                                  (endpoint.auth === "project"
                                    ? "HOOKSTRIDE_API_KEY"
                                    : "HOOKSTRIDE_CONTROL_TOKEN") +
                                  '"',
                              endpoint.body === null
                                ? ""
                                : '  -H "Content-Type: application/json"',
                              endpoint.body === null
                                ? ""
                                : "  -d '" +
                                  JSON.stringify(endpoint.body) +
                                  "'",
                            ]
                              .filter(Boolean)
                              .join(" \\\n")}
                          </code>
                        </pre>
                        <pre
                          className="snippet-preview"
                          data-snippet="javascript"
                          hidden
                        >
                          <code>
                            {[
                              'const response = await fetch("' +
                                baseUrl +
                                endpoint.path +
                                '", {',
                              '  method: "' + endpoint.method + '",',
                              "  headers: " +
                                JSON.stringify(
                                  endpoint.auth === "none"
                                    ? {}
                                    : {
                                        Authorization:
                                          "Bearer " +
                                          (endpoint.auth === "project"
                                            ? "YOUR_PROJECT_API_KEY"
                                            : "YOUR_CONTROL_TOKEN"),
                                        ...(endpoint.body === null
                                          ? {}
                                          : {
                                              "Content-Type":
                                                "application/json",
                                            }),
                                      },
                                ) +
                                ",",
                              ...(endpoint.body === null
                                ? []
                                : [
                                    "  body: JSON.stringify(" +
                                      JSON.stringify(endpoint.body) +
                                      "),",
                                  ]),
                              "});",
                              'if (!response.ok) throw new Error("Request failed: "+response.status);',
                            ].join("\n")}
                          </code>
                        </pre>
                        <pre
                          className="snippet-preview"
                          data-snippet="python"
                          hidden
                        >
                          <code>
                            {[
                              "import json",
                              "import requests",
                              "",
                              "response = requests.request(",
                              '    "' +
                                endpoint.method +
                                '", "' +
                                baseUrl +
                                endpoint.path +
                                '",',
                              "    headers=" +
                                JSON.stringify(
                                  endpoint.auth === "none"
                                    ? {}
                                    : {
                                        Authorization:
                                          "Bearer " +
                                          (endpoint.auth === "project"
                                            ? "YOUR_PROJECT_API_KEY"
                                            : "YOUR_CONTROL_TOKEN"),
                                      },
                                ) +
                                ",",
                              ...(endpoint.body === null
                                ? []
                                : [
                                    "    json=json.loads(" +
                                      JSON.stringify(
                                        JSON.stringify(endpoint.body),
                                      ) +
                                      "),",
                                  ]),
                              "    timeout=20,",
                              ")",
                              "response.raise_for_status()",
                            ].join("\n")}
                          </code>
                        </pre>
                      </div>
                    </div>
                  </div>
                </details>
              ))}
          </div>
        ))}
        <p id="no-results" className="no-results" hidden>
          No matching endpoints. Try a different method, path or keyword.
        </p>
      </section>
      <section className="doc-section" id="errors">
        <div className="section-heading">
          <div>
            <span className="section-overline">ERRORS</span>
            <h2>Errors &amp; limits</h2>
            <p>Predictable HTTP responses help integrations recover safely.</p>
          </div>
        </div>
        <div className="error-table-wrap">
          <table className="error-table">
            <thead>
              <tr>
                <th scope="col">Status</th>
                <th scope="col">Meaning</th>
                <th scope="col">Action</th>
              </tr>
            </thead>
            <tbody>
              {[
                [
                  "400",
                  "Invalid request or parameters",
                  "Correct the body, filter or URL.",
                ],
                [
                  "401",
                  "Invalid or expired credentials",
                  "Check your bearer token or API key.",
                ],
                [
                  "403",
                  "Insufficient permissions",
                  "Use an appropriately authorized role.",
                ],
                [
                  "404",
                  "Unknown or inaccessible resource",
                  "Check the ID and project scope.",
                ],
                [
                  "409",
                  "Idempotency conflict",
                  "Use new idempotency data or replay a terminal event.",
                ],
                [
                  "402",
                  "Prepaid Flex credits exhausted",
                  "Review billing and purchase eligible credits.",
                ],
                [
                  "429",
                  "Quota or rate limit exceeded",
                  "Check the active allowance or retry after the rate limit.",
                ],
              ].map(([status, meaning, action]) => (
                <tr key={status}>
                  <td>{status}</td>
                  <td>{meaning}</td>
                  <td>{action}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        <div className="guide-grid">
          <article className="info-card">
            <h3>Request rate limits</h3>
            <p>
              The existing standard project-key delivery API has a default limit of
              600 requests per minute per project. This is a request limit,
              not an event allowance or a guaranteed delivery throughput.
              Other endpoints and intake paths may have separate limits.
            </p>
            <p>
              On a temporary HTTP 429, honor the Retry-After header when
              supplied. Otherwise, use capped exponential backoff with jitter
              and reduce concurrent requests.
            </p>
          </article>
          <article className="info-card">
            <h3>Event allowances and safe retries</h3>
            <p>
              An HTTP 429 with code EVENT_QUOTA_EXCEEDED means the event
              allowance is exhausted, not that a short retry delay will help.
              Check the active allowance before sending new events. For HTTP
              402, review the available Flex credits in Billing.
            </p>
            <p>
              When retrying an uncertain event submission, reuse its original
              idempotency key and unchanged request body. For legacy v1 delivery, manual replay creates a new billable event;
              it is not an idempotent submission retry. Verify current plan
              terms before using v2 replay.
            </p>
          </article>
          <article className="info-card">
            <h3>Delivery history and export</h3>
            <p>
              Export available event records before they expire. Delivery
              history is not a permanent archive; maintain your own records
              when your application needs long-term audit evidence.
              See the <Link href="/privacy">Privacy Policy</Link> for
              retention and deletion information.
            </p>
          </article>
        </div>
        <p className="muted-caption">
          Examples are illustrative and never contain real API keys.
          <Link href="/docs" className="guide-link">
            Read the signing and retry guide →
          </Link>
        </p>
      </section>
    </>
  );
}
