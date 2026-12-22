/* eslint-disable @typescript-eslint/ban-ts-comment */
// @ts-nocheck
"use client";
import { creditHoldStatus, pollingStatus } from "@/lib/activity-read";

import { availableEventScopes } from "@/lib/scoped-event-keys";

import { managedSourceSetup, MANAGED_SOURCE_OPTIONS } from "@/lib/native-source-setup";
import { useState, useEffect, useCallback } from "react";
import { destinationObservationDisplay } from "@/lib/destination-observability";
import { ApiKeysSection } from "./api-keys-section";
import { dashboardRecoveryDisplay, parseDashboardRecoverySettings } from "@/lib/project-recovery";
import { InboundMTLS } from "./inbound-mtls";
import { parseReplayCapabilities } from "@/lib/dashboard-manual-replay";
import { LiveDestinations } from "./live-destinations";
import { LiveIngress } from "./live-ingress";
import { LiveInspector } from "./live-inspector";
import { displaySourceMetric } from "@/lib/source-inventory-metrics";

const root = "/api/dashboard/live";
const blankAccount = Object.freeze({ fullName: "Account", email: "", id: "" });
const empty = Object.freeze([]);
const card = "rounded-xl border border-zinc-800 bg-[#111113] p-4 space-y-2";
const text = (v) => (typeof v === "string" && v.length ? v : "—");
const count = (v) =>
  typeof v === "number" && Number.isFinite(v) && v >= 0
    ? v.toLocaleString()
    : "—";
const listOf = (v) =>
  Array.isArray(v) ? v : Array.isArray(v?.results) ? v.results : null;
const readable = new Set([
  "overview",
  "logs",
  "destinations",
  "security",
  "billing",
  "sources",
  "routing",
]);

export async function liveRequest(path, options = {}) {
  const response = await fetch(path, {
    ...options,
    cache: "no-store",
    credentials: "same-origin",
    headers: {
      Accept: "application/json",
      ...(options.body ? { "Content-Type": "application/json" } : {}),
      ...options.headers,
    },
  });
  if (response.status === 204) return null;
  const data = await response.json().catch(() => null);
  if (!response.ok || data === null) {
    const error = new Error(
      typeof data?.detail === "string"
        ? data.detail
        : "Backend request failed.",
    );
    error.status = response.status;
    throw error;
  }
  return data;
}

export function useLiveInventory(enabled, testing = false) {
  const [state, setState] = useState({
    status: "loading",
    account: blankAccount,
    projects: empty,
    memberships: empty,
    error: "",
  });
  const [version, setVersion] = useState(0);
  const refresh = useCallback(() => {
    setState((prev) => ({ ...prev, status: "loading" }));
    setVersion((v) => v + 1);
  }, []);
  useEffect(() => {
    if (!enabled) return;
    const controller = new AbortController();
    liveRequest(testing ? "/api/dashboard/testing?section=workspaces" : root, { signal: controller.signal })
      .then((data) => {
        if (controller.signal.aborted) return;
        if (
          !data.user ||
          !Array.isArray(data.projects) ||
          (testing && data.projects.length !== 0) ||
          !Array.isArray(data.memberships)
        )
          throw new Error("Invalid dashboard response.");
        const user = data.user;
        setState({
          status: "ready",
          error: "",
          account: {
            id: user.id,
            email: user.email,
            fullName:
              [user.first_name, user.last_name].filter(Boolean).join(" ") ||
              user.email ||
              "Account",
          },
          memberships: data.memberships,
          capabilities: data.capabilities,
          projects: data.projects.map((p) => ({
            id: p.id,
            name: p.name,
            slug: p.slug,
            environment: "Production",
            role: p.role,
            accountId: p.account_id,
            accountName: p.account_name,
            planFeatures: p.workspace_plan_features,
          })),
        });
      })
      .catch((error) => {
        if (controller.signal.aborted) return;
        if (error.status === 401) {
          window.location.replace("/login");
          return;
        }
        setState({
            status: "error",
            account: blankAccount,
            projects: empty,
            memberships: empty,
            error: error.message || "Workspace unavailable.",
          });
      });
    return () => controller.abort();
  }, [enabled, version, testing]);
  const applyWorkspaceName = useCallback((id, name) => {
    setState((previous) => ({
      ...previous,
      memberships: previous.memberships.map((membership) =>
        membership.account_id === id ? { ...membership, account_name: name } : membership,
      ),
      projects: previous.projects.map((project) =>
        project.accountId === id ? { ...project, accountName: name } : project,
      ),
    }));
  }, []);
  return { ...state, refresh, applyWorkspaceName };
}

function Notice({ children }) {
  return (
    <p role="status" className={card + " text-xs text-zinc-400"}>
      {children}
    </p>
  );
}
function Metric({ label, value }) {
  return (
    <div className={card}>
      <h3 className="text-xs text-zinc-400">{label}</h3>
      <p className="text-xl font-semibold text-zinc-100">{value}</p>
    </div>
  );
}
function Grid({ children }) {
  return (
    <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">{children}</div>
  );
}

export function LiveDashboardContent({
  section,
  projectId,
  account,
  memberships,
  onNavigate,
}) {
  const [state, setState] = useState({ loading: true, data: null, error: "" });
  const [version, setVersion] = useState(0);
  useEffect(() => {
    if (!projectId || !readable.has(section)) return;
    const controller = new AbortController();
    const params = new URLSearchParams({ section, project: projectId });
    liveRequest(root + "?" + params, { signal: controller.signal })
      .then((data) => {
        if (!controller.signal.aborted)
          setState({ loading: false, data, error: "" });
      })
      .catch((error) => {
        if (!controller.signal.aborted)
          setState({
            loading: false,
            data: null,
            error: error.message || "Data unavailable.",
          });
      });
    return () => controller.abort();
  }, [section, projectId, version]);
  if (section === "account")
    return (
      <section className={card}>
        <h2 className="font-semibold text-sm">Personal Account</h2>
        <p className="text-sm">{account.fullName}</p>
        <p className="text-xs text-zinc-400 break-all">{account.email}</p>
      </section>
    );
  if (section === "workspace")
    return (
      <Grid>
        {memberships.length ? (
          memberships.map((m) => (
            <div className={card} key={m.account_id}>
              <h2 className="font-semibold text-sm">{text(m.account_name)}</h2>
              <p className="text-xs text-zinc-400">Your role: {text(m.role)}</p>
              <p className="text-xs text-zinc-400">
                Project creation:{" "}
                {m.can_create_project === true
                  ? "Available"
                  : m.can_create_project === false
                    ? "Unavailable"
                    : ["owner", "admin"].includes(m.role)
                      ? "Subject to backend limits"
                      : "Unavailable"}
              </p>
            </div>
          ))
        ) : (
          <Notice>No workspace memberships found.</Notice>
        )}
      </Grid>
    );
  if (!readable.has(section))
    return (
      <Notice>
        This section is not connected to a verified backend contract yet.
      </Notice>
    );
  if (!projectId)
    return (
      <div className={card}>
        <h2 className="font-semibold">
          Create your first project to start routing webhooks
        </h2>
        <button
          className="rounded-lg bg-indigo-600 px-3 py-2 text-xs"
          onClick={() => onNavigate("projects")}
        >
          Open Projects Settings
        </button>
      </div>
    );
  if (state.loading) return <Notice>Loading live data…</Notice>;
  if (state.error)
    return (
      <Notice>
        {state.error}{" "}
        <button
          className="underline text-indigo-300"
          onClick={() => {
            setState({ loading: true, data: null, error: "" });
            setVersion((v) => v + 1);
          }}
        >
          Retry
        </button>
      </Notice>
    );
  const data = state.data;
  if (section === "overview" || section === "billing") {
    const allowance = (section === "overview" ? data?.usage : data)?.allowance;
    const metrics = data?.metrics;
    return (
      <div className="space-y-5">
        {section === "overview" && (
          <>
            <h2 className="text-sm font-semibold">Last 24 hours</h2>
            {metrics?.events ? (
              <Grid>
                <Metric label="Events" value={count(metrics.events.total)} />
                <Metric
                  label="Delivered"
                  value={count(metrics.events.delivered)}
                />
                <Metric label="Failed" value={count(metrics.events.failed)} />
                <Metric label="Pending" value={count(metrics.events.pending)} />
              </Grid>
            ) : (
              <Notice>Delivery metrics unavailable.</Notice>
            )}
          </>
        )}
        <h2 className="text-sm font-semibold">Workspace allowance</h2>
        {allowance ? (
          <Grid>
            <Metric label="Plan" value={text(allowance.effective_plan)} />
            <Metric
              label="Events remaining"
              value={count(allowance.events_remaining)}
            />
            <Metric label="Event quota" value={count(allowance.event_quota)} />
            <Metric
              label="Flex credits remaining"
              value={count(allowance.flex_credits_remaining)}
            />
          </Grid>
        ) : (
          <Notice>Usage unavailable.</Notice>
        )}
      </div>
    );
  }
  if (section === "logs")
    return (
      <LiveInspector
        projectId={projectId}
        initial={data}
        request={liveRequest}
      />
    );
  if (section === "security")
    return <LiveKeys projectId={projectId} initial={data} />;
  if (section === "destinations")
    return (
      <LiveDestinations
        projectId={projectId}
        initial={data}
        request={liveRequest}
      />
    );
  if (section === "sources" || section === "routing")
    return (
      <LiveIngress
        projectId={projectId}
        section={section}
        initial={data}
        request={liveRequest}
      />
    );
  const items = listOf(data);
  return (
    <div className="space-y-5">
      {items === null ? (
        <Notice>Inventory unavailable.</Notice>
      ) : items.length === 0 ? (
        <Notice>No records found.</Notice>
      ) : (
        <div className="rounded-xl border border-zinc-800 overflow-x-auto bg-[#111113]">
          <table className="w-full text-left text-xs">
            <thead className="text-zinc-500 uppercase">
              <tr>
                {(section === "logs"
                  ? ["Event", "Destination", "Status", "Created"]
                  : ["Name", "URL", "Status"]
                ).map((x) => (
                  <th key={x} className="p-3">
                    {x}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody className="divide-y divide-zinc-800">
              {items.map((item, i) => (
                <tr key={item.id || i}>
                  {section === "logs" ? (
                    <>
                      <td className="p-3">
                        {text(item.event_type)}
                        <div className="font-mono text-zinc-500">
                          {text(item.id)}
                        </div>
                      </td>
                      <td className="p-3">{text(item.destination_name)}</td>
                      <td className="p-3">{text(item.status)}</td>
                      <td className="p-3">{text(item.created_at)}</td>
                    </>
                  ) : (
                    <>
                      <td className="p-3">{text(item.name)}</td>
                      <td className="p-3 break-all">{text(item.url)}</td>
                      <td className="p-3">
                        {item.is_active === true
                          ? "Active"
                          : item.is_active === false
                            ? "Paused"
                            : "Unknown"}
                      </td>
                    </>
                  )}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {section === "logs" && items !== null && (
        <p className="text-xs text-zinc-400">
          Showing the first page of delivery history.
        </p>
      )}
    </div>
  );
}

export function LiveKeys({ projectId, initial }) {
  const [snapshot, setSnapshot] = useState(initial);
  const [error, setError] = useState("");
  useEffect(() => {
    if (initial !== undefined || !projectId) return;
    const controller = new AbortController();
    liveRequest(
      root +
        "?" +
        new URLSearchParams({ section: "security", project: projectId }),
      { signal: controller.signal },
    )
      .then((data) => {
        if (!controller.signal.aborted) {
          setSnapshot(data);
          setError("");
        }
      })
      .catch((e) => {
        if (!controller.signal.aborted)
          setError(e.message || "API key inventory unavailable.");
      });
    return () => controller.abort();
  }, [initial, projectId]);
  const keys = Array.isArray(snapshot?.keys)
    ? snapshot.keys.map((k) => ({
        id: k.id,
        name: text(k.name),
        maskedKey: text(k.masked_key),
        prefix: "",
        last4: "",
        scopes: Array.isArray(k.scopes)
          ? k.scopes.filter((s) => typeof s === "string")
          : [],
        standard:
          k.scopes === null
            ? true
            : Array.isArray(k.scopes)
              ? false
              : undefined,
        createdAt: k.created_at,
        expiresAt: k.expires_at ?? null,
        expiryKnown: k.expires_at !== undefined,
        status: k.is_active === true && !k.revoked_at ? "active" : "revoked",
      }))
    : [];
  const availableScopes = availableEventScopes(snapshot?.catalog);
  const scopeOptions = (
    Array.isArray(snapshot?.catalog?.scopes) ? snapshot.catalog.scopes : []
  )
    .filter((scope) => typeof scope?.id === "string" && scope.id.length > 0)
    .map((scope) => ({
      id: scope.id,
      title: typeof scope.title === "string" ? scope.title : undefined,
      group: typeof scope.group === "string" ? scope.group : undefined,
      desc: typeof scope.description === "string" ? scope.description : "",
      available: availableScopes.includes(scope.id),
    }));
  async function mutate(action, payload) {
    const result = await liveRequest(root, {
      method: "POST",
      body: JSON.stringify({
        key_action: action,
        project_id: projectId,
        ...payload,
      }),
    });
    // Keep the one-time secret available even if the post-mutation read fails.
    try {
      const next = await liveRequest(
        root +
          "?" +
          new URLSearchParams({ section: "security", project: projectId }),
      );
      setSnapshot(next);
      setError("");
    } catch {
      setError(
        "Change accepted, but the key inventory could not be refreshed. Reopen this section to refresh before another mutation.",
      );
      setSnapshot((prev) => ({
        ...prev,
        canManage: false,
        create: false,
        edit: false,
        remove: false,
      }));
    }
    return result;
  }
  if (!Array.isArray(snapshot?.keys))
    return (
      <>
        <ApiKeysSection
          environment="Production"
          projectId={projectId}
          apiKeys={[]}
          setApiKeys={() => {}}
          live={{
            canManage: false,
            canCreate: false,
            canEdit: false,
            canDelete: false,
            mutate,
          }}
        />
        {error && <Notice>{error}</Notice>}
      </>
    );
  return (
    <div className="space-y-5">
      {error && <Notice>{error}</Notice>}
      <ApiKeysSection
        environment="Production"
        projectId={projectId}
        apiKeys={keys}
        setApiKeys={() => {}}
        live={{
          canManage: snapshot.canManage === true,
          canCreate: snapshot.create === true,
          canEdit: snapshot.edit === true,
          canDelete: snapshot.remove === true,
          scopeOptions,
          mutate,
        }}
      />
      {snapshot.inboundMtls === true && <InboundMTLS key={projectId} projectId={projectId} />}
    </div>
  );
}

// The original dashboard's data model, not a second presentation layer.
const providerNames = {
  custom: "Custom HMAC",
  stripe: "Stripe",
  paystack: "Paystack",
  github: "GitHub",
  shopify: "Shopify",
};
const shown = (v) => (typeof v === "number" || typeof v === "string" ? v : "—");
export function liveEventRecord(event, detail) {
  const attempts = (detail?.attempts ?? []).map((a) => ({
    attempt: a.attempt_number,
    timestamp: a.created_at,
    status: shown(a.status_code),
    durationMs: shown(a.duration_ms),
    note: a.error || "",
  }));
  const last = detail?.attempts?.at(-1);
  const creditHold = creditHoldStatus(event.status) ? { state: event.status, expiresAt: event.credit_hold_expires_at } : null;
  return {
    id: event.id,
    eventType: event.event_type,
    source: detail?.inbound?.provider ?? event.origin ?? "—",
    destinationId: event.endpoint,
    destinationName: event.destination_name ?? "—",
    destinationUrl: detail?.endpoint_url ?? "—",
    transport: event.transport === "polling" || event.transport === "http" ? event.transport : null,
    polling: event.transport === "polling" ? event.polling : null,
    creditHold,
    status: creditHoldStatus(event.status) ?? (event.transport === "polling" ? (pollingStatus(event) ?? "Polling · Unavailable") :
      {
        delivered: "Delivered",
        failed: "Failed / DLQ",
        pending: "Pending",
        delivering: "Delivering",
      }[event.status] ?? event.status),
    httpCode: shown(last?.status_code),
    latencyMs: shown(last?.duration_ms),
    timestamp: event.created_at,
    idempotencyKey: "—",
    payload: event.status === "expired_for_credits" ? "Payload removed" : (detail?.payload_json ?? "—"),
    payloadIsRaw: typeof detail?.payload_json === "string",
    headers: last?.request_headers ?? {},
    attempts,
    attemptCount: event.attempt_count,
    timing: {
      dnsMs: "—",
      tcpMs: "—",
      tlsMs: "—",
      receiverMs: shown(last?.receiver_response_ms),
    },
  };
}
const noResources = Object.freeze({
  sources: [],
  destinations: [],
  connections: [],
  events: [],
  eventCount: null,
  overview: null,
  destinationCapabilities: {},
  replayCapabilities: null,
  sourceCapabilities: {},
  nativeSetupProviders: [],
  customSetupAvailable: false,
  loading: false,
});
export function useLiveResources(enabled, projectId) {
  const [snapshot, setSnapshot] = useState(null);
  const [version, setVersion] = useState(0);
  const refresh = useCallback(() => {
    setSnapshot((prev) => (prev ? { ...prev, loading: true } : prev));
    setVersion((v) => v + 1);
  }, []);
  useEffect(() => {
    if (!enabled || !projectId) return;
    const controller = new AbortController();
    const get = (section, params = {}) =>
      liveRequest(
        root +
          "?" +
          new URLSearchParams({ section, project: projectId, ...params }),
        { signal: controller.signal },
      );
    async function destinations() {
      const result = await get("destinations");
      if (!Array.isArray(result?.results)) throw Error("Invalid destinations");
      const items = [...result.results];
      let page = 1,
        next = result.hasNext;
      while (next && page < 40) {
        const more = await get("destinations", { page: String(++page) });
        if (!Array.isArray(more?.results)) throw Error("Invalid destinations");
        items.push(...more.results);
        next = more.hasNext;
      }
      if (next)
        throw Error("Destination inventory exceeds the supported read limit.");
      return { ...result, results: items };
    }
    Promise.allSettled([
      destinations(),
      get("sources"),
      get("logs"),
      get("overview"),
      get("recovery-settings"),
      get("replay-capabilities").catch(()=>null),
    ]).then((results) => {
      if (controller.signal.aborted) return;
      const [d, ingress, logs, overview, recovery, replay] = results.map((x) =>
        x.status === "fulfilled" ? x.value : null,
      );
      const sources = (
        Array.isArray(ingress?.sources) ? ingress.sources : []
      ).map((src) => ({
        id: src.id,
        name: src.name,
        provider: providerNames[src.provider] ?? MANAGED_SOURCE_OPTIONS.find(([slug]) => slug === src.provider)?.[1] ?? src.provider,
        ingestUrl: src.ingest_url ?? "—",
        status: src.is_active ? "Active" : "Paused",
        verification: "—",
        deduplication: null,
        accepted24h: displaySourceMetric(src.accepted_24h),
        connectedDestinations: displaySourceMetric(src.connected_destinations),
        routing: src.routing,
      }));
      const recoveryPolicy = recovery?.project === projectId ? parseDashboardRecoverySettings(recovery.policy) : null;
      const rows = (Array.isArray(d?.results) ? d.results : []).map((ep) => ({
        id: ep.id,
        name: ep.name,
        url: ep.url,
        status: ep.is_active ? "Active" : "Paused",
        ...destinationObservationDisplay(ep.observation, ep.id),
        secret: "",
        transport: ep.transport === "http" || ep.transport === "polling" ? ep.transport : null,
        signingProtocol: ep.transport === "polling" ? null : ep.signing_protocol === "standard_webhooks" ? "standard_webhooks" : "hookstride_hmac",
        lastDelivery: "—",
        subscribedTypes: [],
        autoReplayAvailable: ep.auto_replay_available === true,
        autoReplay: dashboardRecoveryDisplay(recoveryPolicy, ep.id, ep.is_active === true,
          ep.auto_replay_available === true, ep.auto_replay_enabled === true),
      }));
      const connections = (
        Array.isArray(ingress?.routes) ? ingress.routes : []
      ).map((route) => ({
        id: route.id,
        sourceId: route.source,
        destinationId: route.endpoint,
        sourceName:
          sources.find((x) => x.id === route.source)?.name ?? route.source,
        destinationName:
          rows.find((x) => x.id === route.endpoint)?.name ?? route.endpoint,
        eventFilter: route.event_pattern,
        contractMode: "—",
        forwarded24h: "—",
        conditions: Array.isArray(route.conditions?.rules)
          ? route.conditions.rules
          : [],
      }));
      setSnapshot({
        projectId,
        loading: false,
        sources,
        destinations: rows,
        connections,
        events: (Array.isArray(logs?.results) ? logs.results : []).map((ev) =>
          liveEventRecord(ev),
        ),
        eventCount: typeof logs?.count === "number" ? logs.count : null,
        overview,
        destinationCapabilities: d?.capabilities ?? {},
        replayCapabilities: replay?.project === projectId ? parseReplayCapabilities(replay.capabilities) : null,
        sourceCapabilities: ingress?.capabilities ?? {},
        customSetupAvailable: ingress?.capabilities?.createSource === true && Array.isArray(ingress.sources) && ingress.customSetupAvailable === true,
        nativeSetupProviders: ingress?.capabilities?.createSource === true && Array.isArray(ingress.sources) ? managedSourceSetup(ingress.nativeSetupProviders) : [],
        failed: results.some((x) => x.status === "rejected"),
      });
    });
    return () => controller.abort();
  }, [enabled, projectId, version]);
  const refreshEvents = useCallback(async (signal) => {
    if (!enabled || !projectId || signal?.aborted) return;
    const data = await liveRequest(root + "?" + new URLSearchParams({section:"logs",project:projectId}), {signal});
    if (!Array.isArray(data?.results) || typeof data.count!=="number") throw Error("Delivery history unavailable.");
    if (signal?.aborted) return;
    setSnapshot(prev => prev?.projectId===projectId ? {
      ...prev, events:data.results.map(ev=>liveEventRecord(ev)), eventCount:data.count,
    } : prev);
  },[enabled,projectId]);
  return {
    ...(snapshot?.projectId === projectId
      ? snapshot
      : { ...noResources, loading: enabled && !!projectId }),
    refresh,
    refreshEvents,
  };
}
