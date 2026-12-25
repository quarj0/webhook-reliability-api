import { Search, ChevronDown, Link2 } from "lucide-react";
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
const METHOD_STYLE: Record<string, string> = {
  get: "border-sky-500/30 bg-sky-500/10 text-sky-400",
  post: "border-emerald-500/30 bg-emerald-500/10 text-emerald-400",
  put: "border-amber-500/30 bg-amber-500/10 text-amber-300",
  patch: "border-amber-500/30 bg-amber-500/10 text-amber-300",
  delete: "border-rose-500/30 bg-rose-500/10 text-rose-400",
};
function credentialVariable(auth: string, illustrative = false) {
  switch (auth) {
    case "project": return illustrative ? "YOUR_PROJECT_API_KEY" : "HOOKSTRIDE_API_KEY";
    case "registration": return illustrative ? "YOUR_REGISTRATION_KEY" : "HOOKSTRIDE_REGISTRATION_KEY";
    case "control": return illustrative ? "YOUR_CONTROL_TOKEN" : "HOOKSTRIDE_CONTROL_TOKEN";
    default: return "";
  }
}
function authLabel(auth: string) {
  if (auth === "none") return "Public";
  if (auth === "project") return "Project key";
  if (auth === "registration") return "Registration key";
  return "Control token";
}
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
      <section className="reference space-y-6" id="reference">
        <div className="flex flex-wrap items-end justify-between gap-4">
          <div className="space-y-2">
            <span className="font-mono text-[11px] uppercase tracking-wider text-orange-400">
              API REFERENCE · {catalog.version}
            </span>
            {embedded ? (
              <h2 className="text-2xl font-semibold tracking-tight text-zinc-100">API Reference</h2>
            ) : (
              <h1 className="text-3xl font-bold tracking-tight text-zinc-50 sm:text-4xl">Endpoints and request formats</h1>
            )}
            <p>
              {embedded
                ? "Documented integration and management operations, with credential types and request examples."
                : "Documented integration and management operations. Availability depends on your project and environment. Project API keys, short-lived control tokens and scoped registration keys are different credentials."}
            </p>
            <p className="muted">For the conditional held receipt, retryable quota errors and upcoming metering terms, read <Link className="guide-link" href="/docs#credit-metering">Credit metering &amp; delivery continuity</Link>.</p>
            <p className="muted">The count represents documented HTTP method and path combinations, not internal service routes. For migration from legacy configuration, use a control token and explicit project ID, not a project delivery key. Older deployments may still expose compatibility routes; validate v2 health before changing clients.</p>
          </div>
          <span className="inline-flex rounded-lg border border-zinc-800 bg-[#111113] px-2.5 py-1 font-mono text-[11px] text-zinc-300">Raw JSON</span>
        </div>
        {!embedded && (
          <p>
            Destination payload formats are project-dependent.{" "}
            <Link href="/docs#payload-transformation">
              Compare the standard envelope, original JSON and field mapping.
            </Link>
          </p>
        )}
        <div className="space-y-3 rounded-xl border border-zinc-800/90 bg-[#111113] p-3.5">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div className="relative min-w-0 flex-1 max-w-md">
              <Search className="pointer-events-none absolute left-3 top-2.5 h-4 w-4 text-zinc-500" aria-hidden="true" />
              <input id="endpoint-search" type="search" placeholder="Find an endpoint... (press /)" autoComplete="off" aria-label="Search API endpoints"
                className="w-full rounded-lg border border-zinc-800 bg-[#09090b] py-2 pl-9 pr-9 font-mono text-xs text-zinc-100 placeholder:text-zinc-500 focus:border-orange-500/70" />
              <kbd className="pointer-events-none absolute right-2.5 top-2 rounded border border-zinc-800 bg-[#111113] px-1.5 py-0.5 font-mono text-[10px] text-zinc-500">/</kbd>
            </div>
            <div className="flex items-center gap-3 font-mono text-xs text-zinc-400">
              <span id="endpoint-count" aria-live="polite">{catalog.endpoints.length} endpoints</span>
              <button type="button" data-doc-reset="" className="rounded border border-zinc-700 bg-zinc-900 px-2 py-1 text-[11px] text-zinc-200 hover:bg-zinc-800">Reset</button>
            </div>
          </div>
          <div className="flex flex-wrap items-center gap-2 border-t border-zinc-800/70 pt-3 text-[11px]">
            <div role="group" aria-label="HTTP method" className="flex flex-wrap items-center gap-1">
              <span className="mx-1 font-mono text-[10px] uppercase text-zinc-500">Method</span>
              {["all", ...new Set(catalog.endpoints.map((entry) => entry.method))].map((value) =>
                <button key={value} type="button" data-doc-facet="method" value={value} aria-pressed={value === "all"}
                  className="rounded-md border border-zinc-800 bg-[#09090b] px-2 py-0.5 font-mono text-zinc-400 hover:text-zinc-100 aria-pressed:border-orange-500/50 aria-pressed:bg-orange-500/15 aria-pressed:text-orange-300">{value === "all" ? "All" : value}</button>)}
            </div>
            <div role="group" aria-label="Credential type" className="flex flex-wrap items-center gap-1">
              <span className="mx-1 font-mono text-[10px] uppercase text-zinc-500">Auth</span>
              {["all", ...new Set(catalog.endpoints.map((entry) => entry.auth))].map((value) =>
                <button key={value} type="button" data-doc-facet="auth" value={value} aria-pressed={value === "all"}
                  className="rounded-md border border-zinc-800 bg-[#09090b] px-2 py-0.5 font-mono text-zinc-400 hover:text-zinc-100 aria-pressed:border-emerald-500/50 aria-pressed:bg-emerald-500/15 aria-pressed:text-emerald-300">{value === "all" ? "All" : value === "none" ? "Public" : value === "project" ? "Project key" : value === "registration" ? "Registration key" : "Control token"}</button>)}
            </div>
          </div>
        </div>
        <div className="space-y-10">
        {groups.map((group) => (
          <div
            className="endpoint-group space-y-3 scroll-mt-24"
            id={group.id}
            data-endpoint-group
            key={group.id}
          >
            <div className="flex items-baseline justify-between gap-4 border-b border-zinc-800/80 pb-2">
              <div>
                <h2 className="text-base font-semibold text-zinc-100">{group.title}</h2>
                <p className="text-xs text-zinc-400">{group.description}</p>
              </div>
              <span data-endpoint-group-count="" className="shrink-0 rounded border border-zinc-800 bg-[#0c0c0e] px-2 py-0.5 font-mono text-[10px] text-zinc-400">{catalog.endpoints.filter((item) => item.group === group.id).length} routes</span>
            </div>
            {catalog.endpoints
              .filter((endpoint) => endpoint.group === group.id)
              .map((endpoint) => (
                <details
                  className="endpoint-card group overflow-hidden rounded-xl border border-zinc-800/90 bg-[#111113] scroll-mt-24"
                  data-method={endpoint.method}
                  data-auth={endpoint.auth}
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
                  <summary className="flex cursor-pointer list-none items-center justify-between gap-3 px-4 py-3 hover:bg-zinc-900/50">
                    <div className="flex min-w-0 items-center gap-3">
                      <span className={`shrink-0 rounded border px-2 py-0.5 font-mono text-[10px] font-semibold uppercase ${METHOD_STYLE[endpoint.method.toLowerCase()] ?? "border-zinc-700 bg-zinc-900 text-zinc-300"}`}>{endpoint.method}</span>
                      <div className="min-w-0">
                        <div className="truncate font-mono text-xs font-medium text-zinc-100">{endpoint.path}</div>
                        <div className="truncate text-[11px] text-zinc-400">{endpoint.title}</div>
                      </div>
                    </div>
                    <div className="flex shrink-0 items-center gap-2">
                      <span className="hidden rounded-full border border-zinc-800 bg-[#09090b] px-2 py-0.5 font-mono text-[10px] text-zinc-400 sm:inline">{authLabel(endpoint.auth)}</span>
                      <ChevronDown className="h-4 w-4 text-zinc-500 transition-transform group-open:rotate-180" aria-hidden="true" />
                    </div>
                  </summary>
                  <div className="endpoint-detail space-y-4 border-t border-zinc-800/80 bg-[#0c0c0e] p-4">
                    <div className="endpoint-overview flex flex-wrap items-start justify-between gap-2">
                      <p className="max-w-2xl text-xs leading-relaxed text-zinc-400">{endpoint.description}</p>
                      <div className="flex flex-wrap items-center gap-2">
                        <button type="button" data-copy-endpoint-link={endpointId(endpoint.method, endpoint.path)}
                          className="inline-flex items-center gap-1 rounded-md border border-zinc-800 bg-[#111113] px-2 py-0.5 font-mono text-[10px] text-zinc-400 hover:text-zinc-100">
                          <Link2 className="h-3 w-3" aria-hidden="true" /> Permalink
                        </button>
                        <span className="rounded-md border border-emerald-500/25 bg-emerald-500/10 px-2 py-0.5 font-mono text-[10px] text-emerald-300">HTTP {endpoint.status}</span>
                        <span className="auth-badge">{authLabel(endpoint.auth)}</span>
                      </div>
                    </div>
                    <div className="grid grid-cols-1 gap-4 lg:grid-cols-2 [&>*]:min-w-0">
                      <div>
                        <div className="code-header">
                          <span>Request body</span>
                        </div>
                        {endpoint.body === null ? (
                          <div className="no-body">
                            No JSON request body required.
                          </div>
                        ) : (
                          <div className="docs-copy-box docs-copy-box-json">
                            <pre className="json-preview" tabIndex={0} aria-label="Request body example">
                              <code id={endpointId(endpoint.method, endpoint.path) + "-body"}>{JSON.stringify(endpoint.body, null, 2)}</code>
                            </pre>
                            <button type="button" className="mini-copy docs-copy-icon docs-copy-inside" data-copy-target={endpointId(endpoint.method, endpoint.path) + "-body"} aria-label="Copy request body"><DocsCopyGlyph /></button>
                          </div>
                        )}
                        <div className="code-header response-head">
                          <span>
                            Example response <b>{endpoint.status}</b>
                          </span>
                        </div>
                        <div className="docs-copy-box docs-copy-box-json">
                          <pre className="json-preview" tabIndex={0} aria-label="Response example">
                            <code id={endpointId(endpoint.method, endpoint.path) + "-response"}>{endpoint.response === null
                              ? "204 No Content"
                              : JSON.stringify(endpoint.response, null, 2)}</code>
                          </pre>
                          <button type="button" className="mini-copy docs-copy-icon docs-copy-inside" data-copy-target={endpointId(endpoint.method, endpoint.path) + "-response"} aria-label="Copy response example"><DocsCopyGlyph /></button>
                        </div>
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
                        </div>
                        <div className="docs-copy-box docs-copy-box-snippet">
                        <pre className="snippet-preview" data-snippet="curl" tabIndex={0} aria-label="cURL code example">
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
                                  credentialVariable(endpoint.auth) +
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
                          tabIndex={0} aria-label="JavaScript code example"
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
                                          credentialVariable(endpoint.auth, true),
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
                          tabIndex={0} aria-label="Python code example"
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
                                          credentialVariable(endpoint.auth, true),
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
                        <button type="button" data-copy-snippet="true" className="mini-copy docs-copy-icon docs-copy-inside" aria-label="Copy code"><DocsCopyGlyph /></button>
                        </div>
                      </div>
                    </div>
                  </div>
                </details>
              ))}
          </div>
        ))}
        </div>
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
                  "Invalid request, destination, or payload",
                  "Correct the schema, destination or Idempotency-Key. The canonical JSON payload must not exceed 256 KiB per destination.",
                ],
                [
                  "401",
                  "Missing, invalid or expired credentials",
                  "Check the credential type and validity; project keys, registration keys and control tokens are not interchangeable.",
                ],
                [
                  "403",
                  "Insufficient permissions",
                  "Use the required role, key scope and plan entitlement.",
                ],
                [
                  "404",
                  "Unknown or inaccessible resource",
                  "Check the resource ID and project scope.",
                ],
                [
                  "409",
                  "IDEMPOTENCY_KEY_CONFLICT or EVENT_NOT_REPLAYABLE",
                  "Retry the original request unchanged; use a new key only for a genuinely new event. Inspect replay eligibility before retrying a replay.",
                ],
                [
                  "413",
                  "Request body exceeds its endpoint limit",
                  "Reduce the body or batch size. A payload above 256 KiB can instead fail validation with 400.",
                ],
                [
                  "429",
                  "Quota or rate limit exceeded (EVENT_QUOTA_EXCEEDED)",
                  "Check allowance or rate limits, respect Retry-After and back off. Reuse the same key when retrying the same logical event.",
                ],
                [
                  "429",
                  "CREDIT_HOLD_BUFFER_FULL",
                  "No event was accepted. Retry-After: 60; wait for funding or buffer capacity. Reuse the original key.",
                ],
                [
                  "503",
                  "Temporary service pressure (SERVICE_BUSY or REQUEST_UNCONFIRMED)",
                  "Respect Retry-After (1 second for these Go intake responses), use backoff, and retry the same request and key. An unconfirmed request may already have been accepted.",
                ],
              ].map(([status, meaning, action]) => (
                <tr key={status + meaning}>
                  <td>{status}</td>
                  <td>{meaning}</td>
                  <td>{action}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        <p className="muted-caption">
          HTTP 201 means a new funded event was accepted; HTTP 200 can return an existing idempotent receipt.
          HTTP 202 with <code>held_for_credits</code> is a negotiated success in a commissioned Go deployment,
          not an error or confirmation of delivery. Legacy Django intake may return 402 with <code>EVENT_CREDITS_EXHAUSTED</code>; the Go v2 intake quota contract uses retryable 429.
          {" "}<Link href="/docs#credit-metering" className="guide-link">Credit metering &amp; delivery continuity →</Link>
        </p>
        <p className="muted-caption">Examples are illustrative and never contain real API keys.{" "}
          <Link href="/docs#webhook-security" className="guide-link">Signing and retry guide →</Link>
        </p>
      </section>
    </>
  );
}
