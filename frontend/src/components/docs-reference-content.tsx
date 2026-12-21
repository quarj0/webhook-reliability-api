"use client";

import React, { useEffect, useMemo, useRef, useState } from "react";
import Link from "next/link";
import { Check, ChevronDown, Link2, Search, ShieldCheck } from "lucide-react";
import catalog from "@/data/api-catalog.json";
import { DocsCopyGlyph } from "@/components/docs-copy-glyph";
import { toEndpointId } from "@/lib/docs-endpoint-id";

type CatalogEndpoint = (typeof catalog.endpoints)[number];

const GROUPS = [
  {
    id: "webhook",
    version: "v2",
    title: "Webhook delivery API",
    description:
      "API v2 event intake, replay, and delivery history. Project API key authentication.",
  },
  {
    id: "ingress",
    version: "v2",
    title: "Incoming webhook gateway",
    description:
      "Signed provider callbacks use /ingest/v2/{source_id}/. Configure connections and routing with the control API.",
  },
  {
    id: "control",
    version: "v2",
    title: "Account Control API",
    description:
      "Workspace and project administration with a separate short-lived control token.",
  },
  {
    id: "legacy",
    version: "v1",
    title: "Legacy v1 configuration",
    description:
      "Existing project-key configuration routes only. Prefer /control/v2/ for new management integrations.",
  },
] as const;

const ERROR_ROWS = [
  ["400", "Invalid request or parameters", "Correct the body, filter, or URL."],
  ["401", "Invalid or expired credentials", "Check your bearer token or API key."],
  ["402", "Prepaid Flex credits exhausted", "Review billing and purchase eligible credits."],
  ["403", "Insufficient permissions", "Use an appropriately authorized role."],
  ["404", "Unknown or inaccessible resource", "Check the ID and project scope."],
  ["409", "Idempotency conflict", "Use a new Idempotency-Key or replay a terminal event."],
  ["429", "Quota or rate limit exceeded", "Check your active allowance or wait for Retry-After."],
] as const;

const METHOD_STYLE: Record<string, string> = {
  get: "border-sky-500/30 bg-sky-500/10 text-sky-400",
  post: "border-emerald-500/30 bg-emerald-500/10 text-emerald-400",
  put: "border-amber-500/30 bg-amber-500/10 text-amber-300",
  patch: "border-amber-500/30 bg-amber-500/10 text-amber-300",
  delete: "border-rose-500/30 bg-rose-500/10 text-rose-400",
};

function formatAuthBadge(auth: string) {
  switch (auth) {
    case "none":
      return "Public";
    case "project":
      return "Project key";
    case "registration":
      return "Registration key";
    default:
      return "Control token";
  }
}

function bearerEnvVar(auth: string) {
  if (auth === "project") return "HOOKSTRIDE_API_KEY";
  if (auth === "registration") return "HOOKSTRIDE_REGISTRATION_KEY";
  return "HOOKSTRIDE_CONTROL_TOKEN";
}

function formatResponsePreview(
  endpoint: CatalogEndpoint,
  payloadMode: "raw" | "envelope",
) {
  if (endpoint.response === null) return "204 No Content";
  if (payloadMode === "raw") {
    return JSON.stringify(endpoint.response, null, 2);
  }
  return JSON.stringify(
    {
      api_version: endpoint.group === "legacy" ? "v1" : "v2",
      data: endpoint.response,
      meta: { request_id: "req_01J9EXAMPLE", delivery_mode: "durable_outbox" },
    },
    null,
    2,
  );
}

export function ReferenceContent({
  baseUrl,
  embedded = false,
}: {
  baseUrl: string;
  embedded?: boolean;
}) {
  const [query, setQuery] = useState("");
  const [methodFilter, setMethodFilter] = useState<string>("ALL");
  const [authFilter, setAuthFilter] = useState<string>("ALL");
  const [versionFilter, setVersionFilter] = useState<"ALL" | "v2" | "v1">("ALL");
  const [payloadMode, setPayloadMode] = useState<"raw" | "envelope">("raw");
  const [activeLangByKey, setActiveLangByKey] = useState<
    Record<string, "curl" | "js" | "py">
  >({});
  const [copiedKey, setCopiedKey] = useState<string | null>(null);
  const [copiedLinkId, setCopiedLinkId] = useState<string | null>(null);
  const searchRef = useRef<HTMLInputElement>(null);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (
        e.key === "/" &&
        !(e.target instanceof HTMLInputElement) &&
        !(e.target instanceof HTMLTextAreaElement) &&
        !e.metaKey &&
        !e.ctrlKey &&
        !e.altKey
      ) {
        e.preventDefault();
        searchRef.current?.focus();
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  const methods = useMemo(() => {
    const set = new Set(catalog.endpoints.map((e) => e.method.toUpperCase()));
    return ["ALL", ...Array.from(set)];
  }, []);

  const authScopes = useMemo(() => {
    const set = new Set(catalog.endpoints.map((e) => e.auth));
    return ["ALL", ...Array.from(set)];
  }, []);

  const allowedGroups = useMemo(() => {
    if (versionFilter === "ALL") return new Set<string>(GROUPS.map((g) => g.id));
    return new Set<string>(
      GROUPS.filter((g) => g.version === versionFilter).map((g) => g.id),
    );
  }, [versionFilter]);

  const filteredEndpoints = useMemo(() => {
    const term = query.trim().toLowerCase();
    return catalog.endpoints.filter((e) => {
      if (!allowedGroups.has(e.group)) return false;
      if (methodFilter !== "ALL" && e.method.toUpperCase() !== methodFilter) {
        return false;
      }
      if (authFilter !== "ALL" && e.auth !== authFilter) return false;
      if (!term) return true;
      return `${e.method} ${e.path} ${e.title} ${e.description}`
        .toLowerCase()
        .includes(term);
    });
  }, [query, allowedGroups, methodFilter, authFilter]);

  const hasActiveFilters =
    query.trim() !== "" ||
    methodFilter !== "ALL" ||
    authFilter !== "ALL" ||
    versionFilter !== "ALL";

  const resetFilters = () => {
    setQuery("");
    setMethodFilter("ALL");
    setAuthFilter("ALL");
    setVersionFilter("ALL");
  };

  const handleCopyCode = async (code: string, key: string) => {
    try {
      await navigator.clipboard.writeText(code);
      setCopiedKey(key);
      setTimeout(() => setCopiedKey(null), 1600);
    } catch {
      setCopiedKey(null);
    }
  };

  const handleCopyPermalink = async (id: string) => {
    try {
      const url = `${window.location.origin}${window.location.pathname}#${id}`;
      await navigator.clipboard.writeText(url);
      setCopiedLinkId(id);
      setTimeout(() => setCopiedLinkId(null), 1600);
    } catch {
      setCopiedLinkId(null);
    }
  };

  return (
    <div className="space-y-14">
      <section id="reference" className="space-y-6">
        <div className="flex flex-wrap items-end justify-between gap-4">
          <div className="space-y-2">
            <span className="font-mono text-[11px] uppercase tracking-wider text-orange-400">
              API Reference • {catalog.version}
            </span>
            {embedded ? (
              <h2 className="text-2xl font-semibold tracking-tight text-zinc-100">
                Complete API Reference
              </h2>
            ) : (
              <h1 className="text-3xl font-bold tracking-tight text-zinc-50 sm:text-4xl">
                Endpoints and request formats
              </h1>
            )}
            <p className="max-w-2xl text-sm text-zinc-400">
              Filter by HTTP method, credential scope, or API generation. Project API
              keys and short-lived control tokens are distinct credentials.
            </p>
          </div>

          {/* Payload View Mode */}
          <div
            className="inline-flex rounded-lg border border-zinc-800 bg-[#111113] p-0.5 font-mono text-[11px]"
            role="group"
            aria-label="Response payload mode"
          >
            {(
              [
                { id: "raw", label: "Raw JSON" },
                { id: "envelope", label: "Envelope preview" },
              ] as const
            ).map((mode) => (
              <button
                key={mode.id}
                type="button"
                onClick={() => setPayloadMode(mode.id)}
                className={`rounded-md px-2.5 py-1 transition-colors cursor-pointer ${
                  payloadMode === mode.id
                    ? "bg-orange-500 text-white"
                    : "text-zinc-400 hover:text-zinc-100"
                }`}
              >
                {mode.label}
              </button>
            ))}
          </div>
        </div>

        {/* Search + Multi-Facet Filter Bar */}
        <div className="space-y-3 rounded-xl border border-zinc-800/90 bg-[#111113] p-3.5">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div className="relative min-w-60 flex-1 max-w-md">
              <Search className="pointer-events-none absolute left-3 top-2.5 h-4 w-4 text-zinc-500" />
              <input
                ref={searchRef}
                id="endpoint-search"
                type="search"
                value={query}
                onChange={(e) => setQuery(e.target.value)}
                placeholder="Find an endpoint... (press /)"
                className="w-full rounded-lg border border-zinc-800 bg-[#09090b] py-2 pl-9 pr-9 font-mono text-xs text-zinc-100 placeholder:text-zinc-500 focus:border-orange-500/70 focus:outline-none"
              />
              <kbd className="pointer-events-none absolute right-2.5 top-2 rounded border border-zinc-800 bg-[#111113] px-1.5 py-0.5 font-mono text-[10px] text-zinc-500">
                /
              </kbd>
            </div>

            <div className="flex items-center gap-3 font-mono text-xs text-zinc-400">
              <span aria-live="polite">
                {filteredEndpoints.length}{" "}
                {filteredEndpoints.length === 1 ? "endpoint" : "endpoints"}
              </span>
              {hasActiveFilters && (
                <button
                  type="button"
                  onClick={resetFilters}
                  className="rounded border border-zinc-700 bg-zinc-900 px-2 py-1 text-[11px] text-zinc-200 hover:bg-zinc-800 cursor-pointer"
                >
                  Reset
                </button>
              )}
            </div>
          </div>

          <div className="flex flex-wrap items-center gap-2 border-t border-zinc-800/70 pt-3 text-[11px]">
            {/* Version */}
            <div className="flex items-center gap-1">
              <span className="mr-1 font-mono text-[10px] uppercase text-zinc-500">
                Gen
              </span>
              {(["ALL", "v2", "v1"] as const).map((ver) => (
                <button
                  key={ver}
                  type="button"
                  onClick={() => setVersionFilter(ver)}
                  className={`rounded-md border px-2 py-0.5 font-mono cursor-pointer ${
                    versionFilter === ver
                      ? "border-orange-500/50 bg-orange-500/15 text-orange-300"
                      : "border-zinc-800 bg-[#09090b] text-zinc-400 hover:text-zinc-100"
                  }`}
                >
                  {ver === "ALL" ? "All" : ver}
                </button>
              ))}
            </div>

            {/* Method */}
            <div className="flex flex-wrap items-center gap-1">
              <span className="mx-1 font-mono text-[10px] uppercase text-zinc-500">
                Method
              </span>
              {methods.map((m) => (
                <button
                  key={m}
                  type="button"
                  onClick={() => setMethodFilter(m)}
                  className={`rounded-md border px-2 py-0.5 font-mono uppercase cursor-pointer ${
                    methodFilter === m
                      ? "border-orange-500/50 bg-orange-500/15 text-orange-300"
                      : "border-zinc-800 bg-[#09090b] text-zinc-400 hover:text-zinc-100"
                  }`}
                >
                  {m === "ALL" ? "All" : m}
                </button>
              ))}
            </div>

            {/* Auth Scope */}
            <div className="flex flex-wrap items-center gap-1">
              <span className="mx-1 font-mono text-[10px] uppercase text-zinc-500">
                Auth
              </span>
              {authScopes.map((scope) => (
                <button
                  key={scope}
                  type="button"
                  onClick={() => setAuthFilter(scope)}
                  className={`rounded-md border px-2 py-0.5 font-mono cursor-pointer ${
                    authFilter === scope
                      ? "border-emerald-500/50 bg-emerald-500/15 text-emerald-300"
                      : "border-zinc-800 bg-[#09090b] text-zinc-400 hover:text-zinc-100"
                  }`}
                >
                  {scope === "ALL" ? "All" : formatAuthBadge(scope)}
                </button>
              ))}
            </div>
          </div>
        </div>

        {/* Endpoint Groups */}
        <div className="space-y-10">
          {GROUPS.map((group) => {
            if (!allowedGroups.has(group.id)) return null;
            const entries = filteredEndpoints.filter((e) => e.group === group.id);
            if (entries.length === 0) return null;

            return (
              <div key={group.id} id={group.id} className="space-y-3 scroll-mt-24">
                <div className="flex items-baseline justify-between gap-4 border-b border-zinc-800/80 pb-2">
                  <div>
                    <h2 className="text-base font-semibold text-zinc-100">
                      {group.title}
                    </h2>
                    <p className="text-xs text-zinc-400">{group.description}</p>
                  </div>
                  <span className="shrink-0 rounded border border-zinc-800 bg-[#0c0c0e] px-2 py-0.5 font-mono text-[10px] text-zinc-400">
                    {entries.length} {entries.length === 1 ? "route" : "routes"}
                  </span>
                </div>

                <div className="space-y-2.5">
                  {entries.map((endpoint) => {
                    const key = `${group.id}-${endpoint.method}-${endpoint.path}`;
                    const id = toEndpointId(endpoint.method, endpoint.path);
                    const lang = activeLangByKey[key] ?? "curl";
                    const envVar = bearerEnvVar(endpoint.auth);
                    const hasBody = endpoint.body !== null;

                    const curlCode = [
                      `curl -X ${endpoint.method} '${baseUrl}${endpoint.path}'`,
                      endpoint.auth === "none"
                        ? ""
                        : `  -H "Authorization: Bearer $${envVar}"`,
                      hasBody ? '  -H "Content-Type: application/json"' : "",
                      hasBody ? `  -d '${JSON.stringify(endpoint.body)}'` : "",
                    ]
                      .filter(Boolean)
                      .join(" \\\n");

                    const jsCode = [
                      `const response = await fetch("${baseUrl}${endpoint.path}", {`,
                      `  method: "${endpoint.method}",`,
                      `  headers: ${JSON.stringify(
                        endpoint.auth === "none"
                          ? {}
                          : {
                              Authorization: `Bearer <${envVar}>`,
                              ...(hasBody
                                ? { "Content-Type": "application/json" }
                                : {}),
                            },
                      )},`,
                      ...(hasBody
                        ? [`  body: JSON.stringify(${JSON.stringify(endpoint.body)}),`]
                        : []),
                      `});`,
                      `if (!response.ok) throw new Error("Request failed: " + response.status);`,
                    ].join("\n");

                    const pyCode = [
                      "import requests",
                      "",
                      "response = requests.request(",
                      `    "${endpoint.method}", "${baseUrl}${endpoint.path}",`,
                      `    headers=${JSON.stringify(
                        endpoint.auth === "none"
                          ? {}
                          : { Authorization: `Bearer <${envVar}>` },
                      )},`,
                      ...(hasBody
                        ? [`    json=${JSON.stringify(endpoint.body)},`]
                        : []),
                      "    timeout=20,",
                      ")",
                      "response.raise_for_status()",
                    ].join("\n");

                    const activeCode =
                      lang === "curl" ? curlCode : lang === "js" ? jsCode : pyCode;

                    return (
                      <details
                        key={key}
                        id={id}
                        className="group overflow-hidden rounded-xl border border-zinc-800/90 bg-[#111113] scroll-mt-24"
                      >
                        <summary className="flex cursor-pointer list-none items-center justify-between gap-3 px-4 py-3 hover:bg-zinc-900/50">
                          <div className="flex min-w-0 items-center gap-3">
                            <span
                              className={`shrink-0 rounded border px-2 py-0.5 font-mono text-[10px] font-semibold uppercase ${
                                METHOD_STYLE[endpoint.method.toLowerCase()] ??
                                "border-zinc-700 bg-zinc-900 text-zinc-300"
                              }`}
                            >
                              {endpoint.method}
                            </span>
                            <div className="min-w-0">
                              <div className="truncate font-mono text-xs font-medium text-zinc-100">
                                {endpoint.path}
                              </div>
                              <div className="truncate text-[11px] text-zinc-400">
                                {endpoint.title}
                              </div>
                            </div>
                          </div>
                          <div className="flex shrink-0 items-center gap-2">
                            <span className="hidden rounded-full border border-zinc-800 bg-[#09090b] px-2 py-0.5 font-mono text-[10px] text-zinc-400 sm:inline">
                              {formatAuthBadge(endpoint.auth)}
                            </span>
                            <ChevronDown className="h-4 w-4 text-zinc-500 transition-transform group-open:rotate-180" />
                          </div>
                        </summary>

                        <div className="space-y-4 border-t border-zinc-800/80 bg-[#0c0c0e] p-4">
                          <div className="flex flex-wrap items-start justify-between gap-2">
                            <p className="max-w-2xl text-xs leading-relaxed text-zinc-400">
                              {endpoint.description}
                            </p>
                            <div className="flex items-center gap-2">
                              <button
                                type="button"
                                onClick={() => handleCopyPermalink(id)}
                                className="inline-flex items-center gap-1 rounded-md border border-zinc-800 bg-[#111113] px-2 py-0.5 font-mono text-[10px] text-zinc-400 hover:text-zinc-100 cursor-pointer"
                              >
                                {copiedLinkId === id ? (
                                  <>
                                    <Check className="h-3 w-3 text-emerald-400" />
                                    Link copied
                                  </>
                                ) : (
                                  <>
                                    <Link2 className="h-3 w-3" />
                                    Permalink
                                  </>
                                )}
                              </button>
                              <span className="rounded-md border border-emerald-500/25 bg-emerald-500/10 px-2 py-0.5 font-mono text-[10px] text-emerald-300">
                                HTTP {endpoint.status}
                              </span>
                            </div>
                          </div>

                          <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
                            <div className="space-y-3">
                              <div>
                                <div className="mb-1.5 font-mono text-[10px] uppercase text-zinc-500">
                                  Request body
                                </div>
                                {!hasBody ? (
                                  <div className="rounded-lg border border-dashed border-zinc-800 bg-[#09090b] px-3 py-2 text-xs text-zinc-500">
                                    No JSON request body required.
                                  </div>
                                ) : (
                                  <pre className="overflow-x-auto rounded-lg border border-zinc-800 bg-[#09090b] p-3 font-mono text-[11px] text-zinc-300">
                                    <code>{JSON.stringify(endpoint.body, null, 2)}</code>
                                  </pre>
                                )}
                              </div>
                              <div>
                                <div className="mb-1.5 font-mono text-[10px] uppercase text-zinc-500">
                                  Example response ({endpoint.status} • {payloadMode})
                                </div>
                                <pre className="overflow-x-auto rounded-lg border border-zinc-800 bg-[#09090b] p-3 font-mono text-[11px] text-emerald-300">
                                  <code>{formatResponsePreview(endpoint, payloadMode)}</code>
                                </pre>
                              </div>
                            </div>

                            <div className="overflow-hidden rounded-xl border border-zinc-800 bg-[#09090b]">
                              <div className="flex items-center justify-between border-b border-zinc-800 bg-[#111113] px-3 py-1.5">
                                <div className="flex gap-1">
                                  {(
                                    [
                                      { id: "curl", label: "cURL" },
                                      { id: "js", label: "JavaScript" },
                                      { id: "py", label: "Python" },
                                    ] as const
                                  ).map((t) => (
                                    <button
                                      key={t.id}
                                      type="button"
                                      onClick={() =>
                                        setActiveLangByKey((prev) => ({
                                          ...prev,
                                          [key]: t.id,
                                        }))
                                      }
                                      className={`rounded px-2 py-0.5 font-mono text-[11px] cursor-pointer ${
                                        lang === t.id
                                          ? "border border-orange-500/30 bg-orange-500/20 text-orange-300"
                                          : "text-zinc-500 hover:text-zinc-200"
                                      }`}
                                    >
                                      {t.label}
                                    </button>
                                  ))}
                                </div>
                                <button
                                  type="button"
                                  onClick={() => handleCopyCode(activeCode, key)}
                                  aria-label="Copy code snippet"
                                  className="inline-flex items-center gap-1 rounded border border-zinc-800 bg-zinc-900 px-2 py-0.5 font-mono text-[10px] text-zinc-300 hover:bg-zinc-800 cursor-pointer"
                                >
                                  <DocsCopyGlyph
                                    state={copiedKey === key ? "copied" : "idle"}
                                    className="h-3 w-3"
                                  />
                                  {copiedKey === key ? "Copied" : "Copy"}
                                </button>
                              </div>
                              <pre className="overflow-x-auto p-3 font-mono text-[11px] leading-relaxed text-zinc-300">
                                <code>{activeCode}</code>
                              </pre>
                            </div>
                          </div>
                        </div>
                      </details>
                    );
                  })}
                </div>
              </div>
            );
          })}
        </div>

        {filteredEndpoints.length === 0 && (
          <div className="space-y-3 rounded-xl border border-dashed border-zinc-800 bg-[#111113] p-8 text-center">
            <p className="text-xs text-zinc-400">
              No endpoints match those filters.
            </p>
            <button
              type="button"
              onClick={resetFilters}
              className="rounded-lg border border-zinc-700 bg-zinc-900 px-3 py-1.5 font-mono text-xs text-zinc-100 hover:bg-zinc-800 cursor-pointer"
            >
              Clear filters
            </button>
          </div>
        )}
      </section>

      {/* Errors Table */}
      <section id="errors" className="space-y-4 scroll-mt-24">
        <div className="space-y-1">
          <span className="font-mono text-[11px] uppercase tracking-wider text-orange-400">
            Errors &amp; Limits
          </span>
          <h2 className="text-xl font-semibold text-zinc-100">
            HTTP status codes
          </h2>
        </div>

        <div className="overflow-x-auto rounded-xl border border-zinc-800/90 bg-[#111113]">
          <table className="min-w-full divide-y divide-zinc-800/80 text-left text-xs">
            <thead className="bg-[#0c0c0e] font-mono text-[10px] uppercase text-zinc-500">
              <tr>
                <th className="px-4 py-2.5">Status</th>
                <th className="px-4 py-2.5">Meaning</th>
                <th className="px-4 py-2.5">Recommended Action</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-zinc-800/60">
              {ERROR_ROWS.map(([status, meaning, action]) => (
                <tr key={status}>
                  <td className="px-4 py-2.5 font-mono font-semibold text-amber-300">
                    {status}
                  </td>
                  <td className="px-4 py-2.5 text-zinc-200">{meaning}</td>
                  <td className="px-4 py-2.5 text-zinc-400">{action}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>

        <div className="flex items-center gap-2 text-xs text-zinc-500">
          <ShieldCheck className="h-3.5 w-3.5 text-emerald-400" />
          <span>Examples never contain real API keys.</span>
          <Link
            href="/docs#webhook-security"
            className="font-mono text-orange-400 hover:text-orange-300"
          >
            Signing &amp; retry guide →
          </Link>
        </div>
      </section>
    </div>
  );
}