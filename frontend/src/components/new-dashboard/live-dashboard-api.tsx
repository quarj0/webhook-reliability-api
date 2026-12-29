/* eslint-disable @typescript-eslint/ban-ts-comment */
// @ts-nocheck
"use client";
import { DashboardDate } from "../dashboard-date";
import { allowanceRemaining, flexBalance } from "@/lib/dashboard-allowance";
import { creditHoldStatus, pollingStatus } from "@/lib/activity-read";
import { accountProfileDisplay, publicAccountId } from "@/lib/account-profile";

import { availableEventScopes } from "@/lib/scoped-event-keys";

import { managedSourceSetup, MANAGED_SOURCE_OPTIONS } from "@/lib/native-source-setup";
import { useState, useEffect, useCallback, useRef, useMemo } from "react";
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
    if (["DESTINATION_REAUTH_REQUIRED","DESTINATION_VERIFICATION_INVALID"].includes(data?.code)) {
      error.code = data.code;
      if (["totp","email"].includes(data?.method)) error.method = data.method;
    }
    throw error;
  }
  return data;
}

export function useLiveInventory(enabled, testing = false) {
  // Re-entering an environment requires a new authenticated inventory
  // receipt. Same-mode navigation can retain its verified scoped snapshot.
  const mode = enabled ? (testing ? "testing" : "production") : "disabled";
  const [entry, setEntry] = useState({mode, epoch: 0});
  const epoch = entry.mode === mode ? entry.epoch : entry.epoch + 1;
  if (entry.mode !== mode) setEntry({mode, epoch});
  const blank = {epoch, status: "loading", account: blankAccount, projects: empty,
    memberships: empty, error: ""};
  const [state, setState] = useState(blank);
  const [version, setVersion] = useState(0);
  const refresh = useCallback(() => {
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
        setState(previous => previous.epoch > epoch ? previous : ({
          epoch,
          status: "ready",
          error: "",
          account: {
            id: publicAccountId(user),
            public_id: publicAccountId(user),
            ...("authentication_method" in user || "date_joined" in user
              ? accountProfileDisplay(user) : { authProvider: "—", createdAt: "—" }),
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
            report: p.report,
            observedAt: Date.now(),
          })),
        }));
      })
      .catch((error) => {
        if (controller.signal.aborted) return;
        if (error.status === 401) {
          window.location.replace("/login");
          return;
        }
        setState(previous => previous.epoch > epoch ? previous :
          previous.epoch === epoch && previous.status === "ready" && ![403, 404, 410].includes(error.status)
          ? { ...previous, error: error.message || "Workspace refresh unavailable." }
          : { epoch, status: "error", account: blankAccount, projects: empty, memberships: empty,
              error: error.message || "Workspace unavailable." });
      });
    return () => controller.abort();
  }, [enabled, version, testing, epoch]);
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
  return { ...(enabled && state.epoch === epoch ? state : blank), refresh, applyWorkspaceName };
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
  workspaceAllowance,
}) {
  const [state, setState] = useState({ loading: true, data: null, error: "" });
  const [version, setVersion] = useState(0);
  useEffect(() => {
    if (!projectId || !readable.has(section)) return;
    const controller = new AbortController();
    const params = new URLSearchParams({ section, project: projectId });
    if (section === "billing") params.set("subscription", "1");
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
    const allowance = workspaceAllowance !== undefined ? workspaceAllowance : (section === "overview" ? data?.usage : data)?.allowance;
    const metrics = data?.metrics;
    return (
      <div className="space-y-5">
        {section === "billing" && data?.subscription && (
          <Grid>
            <Metric label="Project plan" value={data.subscription.plan} />
            <Metric label="Subscription status" value={data.subscription.status} />
            {data.subscription.periodEnd && (
              <Metric label="Period ends" value={<DashboardDate value={data.subscription.periodEnd}/> } />
            )}
          </Grid>
        )}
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
              value={count(allowanceRemaining(allowance))}
            />
            <Metric label="Event quota" value={count(allowance.event_quota)} />
            <Metric
              label="Flex credits remaining"
              value={count(flexBalance(allowance))}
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
                      <td className="p-3"><DashboardDate value={item.created_at}/></td>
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
          setError(Array.isArray(data?.keys) ? "" : "API key inventory could not be verified.");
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
    let result;
    try { result = await liveRequest(root, {
      method: "POST",
      body: JSON.stringify({
        key_action: action,
        project_id: projectId,
        ...payload,
      }),
    }); } catch (error) {
      if (action === "delete" && [401,403,410].includes(error.status)) {
        setSnapshot(null); setError("API key inventory is no longer authorized.");
      }
      throw error;
    }
    if (action === "delete") {
      if (result !== null) throw new Error("Deletion could not be confirmed.");
      // A verified scoped 204 is authoritative; a failed subsequent read must
      // not resurrect the deleted row or enable further stale mutations.
      setSnapshot(previous => ({...previous, keys: previous.keys.filter(key=>key.id!==payload.key_id), canManage:false, create:false, edit:false, remove:false}));
    }
    // Keep the one-time secret available even if the post-mutation read fails.
    try {
      const next = await liveRequest(
        root +
          "?" +
          new URLSearchParams({ section: "security", project: projectId }),
      );
      if (action === "delete" && (!Array.isArray(next?.keys) || next.keys.some(key=>key.id===payload.key_id))) throw new Error("Inventory refresh could not confirm removal.");
      setSnapshot(next);
      setError("");
    } catch (error) {
      if (action === "delete" && [401,403,410].includes(error.status)) {
        setSnapshot(null); setError("API key inventory is no longer authorized.");
        return result;
      }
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
            inventoryState: error || initial !== undefined ? "unavailable" : "loading",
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
  const creditHold = creditHoldStatus(event.status) ? { state: event.status, expiresAt: event.credit_hold_expires_at } : null;
  const ordered = [...(creditHold ? [] : detail?.attempts ?? [])].sort((a,b)=>a.attempt_number-b.attempt_number);
  const attempts = ordered.map((a) => ({
    attempt: a.attempt_number,
    timestamp: a.created_at,
    status: shown(a.status_code),
    durationMs: shown(a.duration_ms),
    receiverMs: shown(a.receiver_response_ms),
    note: a.error || "",
  }));
  const last = ordered.at(-1);
  return {
    id: event.id,
    eventType: event.event_type,
    source: detail?.inbound?.provider ?? event.origin ?? "—",
    inboundEvidence: detail?.inbound ?? null,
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
    httpCode: creditHold ? "—" : shown(last ? last.status_code : event.last_http_status),
    latencyMs: creditHold ? "—" : shown(last ? last.receiver_response_ms : event.last_receiver_response_ms),
    timestamp: event.created_at,
    idempotencyKey: typeof event.idempotency_key === "string" && event.idempotency_key ? event.idempotency_key : "—",
    payload: creditHold ? null : (detail?.payload_json ?? "—"),
    payloadPreview: !creditHold && typeof event.payload_preview === "string" ? event.payload_preview : null,
    payloadIsRaw: !creditHold && typeof detail?.payload_json === "string",
    payloadAvailable: !creditHold && detail?.payload_json != null,
    headers: last?.request_headers ?? {},
    responseHeaders: last?.response_headers ?? {},
    signingProtocol: last?.request_signing_protocol ?? null,
    detailsAvailable: Boolean(detail),
    attempts,
    attemptCount: event.attempt_count,
    timing: {
      dnsMs: shown(last?.observed_dns_ms),
      tcpMs: shown(last?.observed_connect_ms),
      tlsMs: shown(last?.observed_tls_ms),
      receiverMs: creditHold ? "—" : shown(last ? last.receiver_response_ms : event.last_receiver_response_ms),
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
  usage: null,
  destinationCapabilities: {},
  replayCapabilities: null,
  sourceCapabilities: {},
  nativeSetupProviders: [],
  customSetupAvailable: false,
  referenceSetupAvailable: false,
  loading: false,
});
const resourceSets = Object.freeze({
  alerts: ["destinations", "usage"],
  overview: ["overview", "destinations", "recovery-settings", "logs"],
  logs: ["logs", "replay-capabilities", "destinations", "usage"],
  dlq: ["replay-capabilities", "destinations", "recovery-settings", "usage"],
  sources: ["sources", "destinations", "usage"], // Native source setup needs active receiver choices.
  destinations: ["destinations", "recovery-settings", "usage"],
  "test-studio": ["destinations", "usage"],
  routing: ["usage"], // The mounted routing panel owns its scoped inventory.
  projects: ["usage"],
  security: ["usage"],
  workspace: ["usage"],
});
const quotaOnly = Object.freeze(["usage"]);
const primaryResource = Object.freeze({
  overview: "overview", logs: "logs",
  sources: "sources", destinations: "destinations", "test-studio": "destinations",
});
const softExpiryMs = 30_000;
// Delivery reads can stay on screen for five minutes while a newer read replaces them.
// Quota, billing, keys, and payments are not in this set and still expire at 30 seconds.
const staleDisplayMs = 5 * 60 * 1000;
const revalidatedWhileShown = new Set([
  "overview", "logs", "destinations", "recovery-settings", "sources", "replay-capabilities",
]);
const refreshedNavs = new Set(["overview", "logs", "dlq", "sources", "destinations", "alerts", "test-studio"]);
function shownPart(section, part, now = Date.now()) {
  if (!part || part.failed || part.denied || part.data == null) return false;
  const age = now - part.fetchedAt;
  if (age < softExpiryMs) return true;
  return revalidatedWhileShown.has(section) && age < staleDisplayMs;
}

async function readProjectPart(section, project, signal, sourceSelection) {
  const provider = sourceSelection?.provider === "All" ? "" :
    [...Object.entries(providerNames), ...MANAGED_SOURCE_OPTIONS].find(([,label])=>label===sourceSelection?.provider)?.[0] ?? "";
  const get = (page) => liveRequest(root + "?" + new URLSearchParams({
    section: section === "usage" ? "billing" : section, project, ...(page ? { page: String(page) } : {}),
    ...(section==="sources"&&sourceSelection?{
      sourcePage:String(sourceSelection.page),sourceLimit:String(sourceSelection.limit),
      sourceQuery:sourceSelection.q.trim().slice(0,300),sourceProvider:provider,
      sourceStatus:sourceSelection.status==="All"?"":sourceSelection.status.toLowerCase(),
      sourceSort:sourceSelection.sort,
    }:{}),
  }), { signal: AbortSignal.any([signal, AbortSignal.timeout(8_000)]) });
  const first = await get();
  if (section === "overview" && (!first || typeof first.usage !== "object" || first.usage === null))
    throw new Error("Invalid project usage.");
  if (section === "usage" && (!first || typeof first.allowance !== "object" || first.allowance === null))
    throw new Error("Invalid project allowance.");
  if (section === "logs" && (!Array.isArray(first?.results) || typeof first.count !== "number"))
    throw new Error("Invalid delivery history.");
  if (section === "sources" && !Array.isArray(first?.sources))
    throw new Error("Invalid source inventory.");
  if (section !== "destinations") return first;
  if (!Array.isArray(first?.results)) throw new Error("Invalid destinations.");
  const items = [...first.results];
  let page = 1, next = first.hasNext;
  while (next && page < 40) {
    const more = await get(++page);
    if (!Array.isArray(more?.results)) throw new Error("Invalid destinations.");
    items.push(...more.results);
    next = more.hasNext;
  }
  if (next) throw new Error("Destination inventory exceeds the supported read limit.");
  return { ...first, results: items };
}

function projectResourceDisplay(projectId, entries) {
  const { destinations: d, sources: ingress, logs, overview, "recovery-settings": recovery,
    "replay-capabilities": replay } = Object.fromEntries(Object.entries(entries).map(([key, rec]) => [key, rec.data]));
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
    providerId: src.provider, runtime: src.runtime, is_active:src.is_active,
  }));
  const recoveryPolicy = recovery?.project === projectId ? parseDashboardRecoverySettings(recovery.policy) : null;
  const replayDisplay = ep => {
    const policy = dashboardRecoveryDisplay(recoveryPolicy, ep.id, ep.is_active === true,
      ep.auto_replay_available === true, ep.auto_replay_enabled === true);
    const until = entries["recovery-settings"]?.pending?.[ep.id];
    if (until && policy.policyKnown && policy.enabled && !policy.effective &&
        ep.is_active && ep.auto_replay_available && recoveryPolicy?.available) {
      return {...policy, status:"Auto-Replay pending", pendingUntil:until};
    }
    return policy;
  };
  const rows = (Array.isArray(d?.results) ? d.results : []).map((ep) => ({
    id: ep.id,
    name: ep.name,
    url: ep.url,
    status: ep.is_active ? "Active" : "Paused",
    ...destinationObservationDisplay(ep.observation, ep.id),
    secret: "",
    updatedAt: typeof ep.updated_at === "string" ? ep.updated_at : null,
    transport: ep.transport === "http" || ep.transport === "polling" ? ep.transport : null,
    signingProtocol: ep.transport === "polling" ? null : ep.signing_protocol === "standard_webhooks" ? "standard_webhooks" : "hookstride_hmac",
    lastDelivery: "—",
    subscribedTypes: [],
    autoReplayAvailable: ep.auto_replay_available === true,
    autoReplay: replayDisplay(ep),
  }));
  const sourceNames = new Map(sources.map(({id, name}) => [id, name]));
  const destinationNames = new Map(rows.map(({id, name}) => [id, name]));
  const connections = (
    Array.isArray(ingress?.routes) ? ingress.routes : []
  ).map((route) => ({
    id: route.id,
    sourceId: route.source,
    destinationId: route.endpoint,
    sourceName: sourceNames.get(route.source) ?? route.source,
    destinationName: destinationNames.get(route.endpoint) ?? route.endpoint,
    eventFilter: route.event_pattern,
    contractMode: "—",
    forwarded24h: "—",
    conditions: Array.isArray(route.conditions?.rules)
      ? route.conditions.rules
      : [],
  }));
  const pagination=ingress?.sourcePagination;
  const sourcePagination=pagination&&Number.isSafeInteger(pagination.count)&&pagination.count>=0&&
    Number.isSafeInteger(pagination.page)&&pagination.page>0&&Number.isSafeInteger(pagination.limit)&&pagination.limit>0
    ? {...pagination,providerCounts:Object.fromEntries(Object.entries(pagination.providerCounts??{}).map(([slug,count])=>
        [providerNames[slug]??MANAGED_SOURCE_OPTIONS.find(([key])=>key===slug)?.[1]??slug,count]))}:null;
  return {
    projectId,
    sources,
    sourcePagination,
    destinations: rows,
    connections,
    events: (Array.isArray(logs?.results) ? logs.results : []).map((ev) =>
      liveEventRecord(ev),
    ),
    eventCount: typeof logs?.count === "number" ? logs.count : null,
    overview,
    usage: entries.usage && (!entries.overview || entries.usage.fetchedAt >= entries.overview.fetchedAt)
      ? entries.usage.data : overview?.usage,
    destinationCapabilities: d?.capabilities ?? {},
    registrationRecovery: entries["recovery-settings"]?.failed ? null : recoveryPolicy,
    replayCapabilities: replay?.project === projectId ? parseReplayCapabilities(replay.capabilities) : null,
    sourceCapabilities: ingress?.capabilities ?? {},
    shopifyAvailable: ingress?.capabilities?.createSource === true && ingress.shopifyAvailable === true,
    customSetupAvailable: ingress?.capabilities?.createSource === true && Array.isArray(ingress.sources) && ingress.customSetupAvailable === true,
    referenceSetupAvailable: ingress?.capabilities?.createSource === true && ingress.referenceSetupAvailable === true,
    nativeSetupProviders: ingress?.capabilities?.createSource === true && Array.isArray(ingress.sources) ? managedSourceSetup(ingress.nativeSetupProviders) : [],
  };
}

// Only the mounted, authenticated scope can use these short-lived in-memory
// reads. A project/account/workspace/role change aborts and discards the data;
// nothing writes session/local storage or permits an operation at the backend.
function sourcePage(pages, current, key) {
  const selection = JSON.parse(key);
  if (!selection || selection.page !== 1 || selection.provider === "All") return pages?.get(key);
  const allKey = JSON.stringify({...selection, provider:"All"});
  const all = current?.sourceSelectionKey === allKey ? current : pages?.get(allKey);
  const data = all?.data;
  if (!data?.sourcePagination || all.failed || data.sources?.length !== data.sourcePagination.count) return pages?.get(key);
  const sources = data.sources.filter(({provider}) =>
    (providerNames[provider] ?? MANAGED_SOURCE_OPTIONS.find(([slug])=>slug===provider)?.[1] ?? provider) === selection.provider);
  return {...all, sourceSelectionKey:key, data:{...data, sources,
    sourcePagination:{...data.sourcePagination,count:sources.length}}};
}

export function useLiveResources(enabled, projectId, nav, identity, durableIdentity, sourceSelection, cache, inspectingDelivery) {
  const sourceSelectionKey=JSON.stringify(sourceSelection??null);
  const scope = enabled && projectId && identity ? identity + ":" + projectId : "";
  const needed = useMemo(() => nav === "overview" && inspectingDelivery
    ? [...resourceSets.overview, "logs", "replay-capabilities"]
    : resourceSets[nav] ?? quotaOnly, [nav, inspectingDelivery]);
  const primary = primaryResource[nav];
  const runtime = useRef(null);
  const [snapshot, setSnapshot] = useState(() => {
    const previous = cache?.get(scope);
    if (!durableIdentity || previous?.scope !== scope) return null;
    const now = Date.now();
    const entries = Object.fromEntries(Object.entries(previous.entries).filter(([section, part]) => shownPart(section, part, now)));
    const pages = new Map();
    for (const [key, part] of previous.pages ?? []) {
      if (shownPart("sources", part, now)) pages.set(key, part);
    }
    return entries && Object.keys(entries).length ? {scope, entries, pages} : null;
  });
  const [tick, setTick] = useState(0);
  useEffect(() => {
    if (!scope || !refreshedNavs.has(nav)) return;
    const check = () => { if (!document.hidden) setTick(v=>v+1); };
    const interval = window.setInterval(check, softExpiryMs);
    document.addEventListener("visibilitychange", check);
    return () => {
      window.clearInterval(interval);
      document.removeEventListener("visibilitychange", check);
    };
  }, [scope, nav]);
  const initial = useRef(snapshot);
  const [version, setVersion] = useState(0);
  const refresh = useCallback(() => setVersion(v => v + 1), []);

  useEffect(() => {
    if (!scope) return;
    const parts = initial.current?.scope === scope ? {...initial.current.entries} : {};
    const pages = new Map(initial.current?.scope === scope ? initial.current.pages : []);
    initial.current = null;
    cache?.clear();
    const context = { scope, pages, parts, inflight: new Map(), version: 0, denied: false, sourceSelectionKey: parts.sources?.sourceSelectionKey ?? null };
    runtime.current = context;
    const clear = () => {
      context.inflight.forEach(request => request.abort());
      context.inflight.clear();
      context.pages.clear();
      context.parts = {};
      if (runtime.current === context) runtime.current = null;
    };
    const restored = (event) => {
      if (event.persisted) window.location.reload(); // Re-authorize a restored document.
    };
    const pageHidden = () => { clear(); setSnapshot(null); };
    window.addEventListener("pagehide", pageHidden);
    window.addEventListener("pageshow", restored);
    return () => {
      window.removeEventListener("pagehide", pageHidden);
      window.removeEventListener("pageshow", restored);
      if (cache && durableIdentity && !context.denied) {
        cache.set(scope, {scope, pages:new Map(context.pages), entries: {...context.parts}});
      }
      clear();
    };
  }, [scope, cache, durableIdentity]);

  useEffect(() => {
    const context = runtime.current;
    if (!context || context.scope !== scope || context.denied) return;
    const forced = context.version !== version;
    const sourceChanged=context.sourceSelectionKey!==sourceSelectionKey;
    context.version = version;
    if (forced) context.pages.clear();
    if(sourceChanged){
      context.inflight.get("sources")?.abort();
      context.inflight.delete("sources");
      const cached=context.parts.sources;
      if(cached?.data&&!cached.data.sourcePagination){
        // Older bounded inventory responses still use the existing local filters.
        context.parts.sources={...cached,sourceSelectionKey};
      } else {
        if (!forced && cached?.data && !cached.failed) {
          context.pages.set(cached.sourceSelectionKey, cached);
          if (context.pages.size > 12) context.pages.delete(context.pages.keys().next().value);
        }
        const hit = sourcePage(context.pages, cached, sourceSelectionKey);
        if (hit && !forced) context.parts.sources = hit;
        else delete context.parts.sources;
      }
      context.sourceSelectionKey=sourceSelectionKey;
      setSnapshot({scope,pages:new Map(context.pages), entries:{...context.parts}});
    }
    for (const [section, request] of context.inflight) {
      if (!needed.includes(section) || forced) {
        request.abort();
        context.inflight.delete(section);
      }
    }
    if (forced) {
      // Refresh this visible route now; another page's old reads must be checked
      // next time it opens, without fetching all six resources on every action.
      context.parts = Object.fromEntries(Object.entries(context.parts).map(([key, entry]) =>
        [key, needed.includes(key) ? entry : {...entry, fetchedAt: 0}]));
    }
    const publish = () => setSnapshot({ scope, pages:new Map(context.pages), entries: {...context.parts} });
    for (const section of needed) {
      const cached = context.parts[section];
      if (section === "usage" && !forced && !cached && context.parts.overview?.data?.usage &&
          Date.now() - context.parts.overview.fetchedAt < softExpiryMs) continue;
      if (context.inflight.has(section) || (!forced && cached && Date.now() - cached.fetchedAt < softExpiryMs)) continue;
      const request = new AbortController();
      context.inflight.set(section, request);
      const ownsRequest = () => runtime.current === context && !context.denied &&
        context.inflight.get(section) === request && !request.signal.aborted;
      // Let an immediately disposed render cancel before issuing a network request.
      void Promise.resolve().then(() => ownsRequest()
        ? readProjectPart(section, projectId, request.signal, sourceSelection) : undefined).then(data => {
        if (!ownsRequest()) return;
        // A newer SSE catch-up can finish before the initial request.
        if (section === "logs" && context.parts.logs !== cached && context.parts.logs?.fromStream) return;
        const pending = {};
        if (section === "recovery-settings" && data?.project === projectId) {
          const policy = parseDashboardRecoverySettings(data.policy);
          for (const row of policy?.destinations ?? []) {
            const until = cached?.pending?.[row.id];
            if (policy.available && row.active && row.enabled && !row.effective && until > Date.now())
              pending[row.id] = until;
          }
        }
        context.parts[section] = { data, fetchedAt: Date.now(), failed: false,
          ...(section === "recovery-settings" ? {pending} : {}),
          ...(section==="sources"?{sourceSelectionKey}:{}) };
        publish();
      }).catch(error => {
        if (!ownsRequest()) return;
        if (error?.status === 401) {
          context.denied = true;
          context.inflight.forEach(active => active.abort());
          context.inflight.clear();
          context.parts = {};
          publish();
          window.location.replace("/login");
          return;
        }
        const unavailable = [403, 404, 410].includes(error?.status);
        if (unavailable) context.pages.clear();
        context.parts[section] = { data: unavailable ? null : context.parts[section]?.data ?? null,
          fetchedAt: Date.now(), failed: true, denied: unavailable,
          ...(section==="sources"?{sourceSelectionKey}:{}) };
        publish();
      }).finally(() => {
        if (context.inflight.get(section) === request) context.inflight.delete(section);
      });
    }
  }, [scope, projectId, needed, version, tick, sourceSelectionKey, sourceSelection]);

  const applyReplay = useCallback((saved, response) => {
    const ctx = runtime.current;
    if (!ctx || ctx.scope !== scope || ctx.denied) return;
    const inventory = ctx.parts.destinations;
    const recovery = ctx.parts["recovery-settings"];
    if (!inventory?.data?.results || !parseDashboardRecoverySettings(recovery?.data?.policy) || recovery.data.project !== projectId) {
      refresh();
      return;
    }
    // A pre-save read must never re-enable an old, confirmed policy.
    for (const section of ["destinations", "recovery-settings"]) {
      ctx.inflight.get(section)?.abort();
      ctx.inflight.delete(section);
    }
    const enabled = saved.auto_replay_enabled;
    ctx.parts.destinations = {...inventory, data:{...inventory.data,
      results:inventory.data.results.map(ep => ep.id !== saved.id ? ep :
        {...ep, auto_replay_enabled:enabled, auto_replay_available:saved.auto_replay_available ?? ep.auto_replay_available})}};
    const confirmed = response?.project === projectId && parseDashboardRecoverySettings(response.policy);
    const policy = confirmed || recovery.data.policy;
    const pending = {...recovery.pending};
    if (enabled) pending[saved.id] = Date.now() + 90_000;
    else delete pending[saved.id];
    ctx.parts["recovery-settings"] = {...recovery, pending, fetchedAt:0,
      data:{project:projectId, policy:{...policy, destinations:policy.destinations.map(row =>
        row.id === saved.id && !confirmed ? {...row, enabled, effective:false} : row)}}};
    setSnapshot({scope, pages:new Map(ctx.pages), entries:{...ctx.parts}});
    setTick(v => v + 1);
  }, [scope, projectId, refresh]);

  const discardHistory = useCallback(() => {
    const context = runtime.current;
    if (!scope || !context || context.scope !== scope || context.denied) return;
    context.inflight.get("logs")?.abort();
    context.inflight.delete("logs");
    context.parts.logs = { data: null, fetchedAt: Date.now(), failed: true, denied: true };
    setSnapshot({ scope, pages:new Map(context.pages), entries: {...context.parts} });
  }, [scope]);
  const refreshEvents = useCallback(async (signal) => {
    const context = runtime.current;
    if (!scope || !context || context.scope !== scope || context.denied || signal?.aborted) return;
    const data = await liveRequest(root + "?" + new URLSearchParams({section:"logs",project:projectId}), {signal})
      .catch(error => {
        if (runtime.current === context && !signal?.aborted && [401, 403, 404, 410].includes(error?.status)) {
          discardHistory();
          if (error.status === 401) window.location.replace("/login");
        }
        throw error;
      });
    if (!Array.isArray(data?.results) || typeof data.count !== "number") throw Error("Delivery history unavailable.");
    if (signal?.aborted || runtime.current !== context || context.denied) return;
    context.parts.logs = { data, fetchedAt: Date.now(), fromStream: true, failed: false };
    setSnapshot({ scope, pages:new Map(context.pages), entries: {...context.parts} });
  }, [scope, projectId, discardHistory]);

  const entries = useMemo(()=>{
    if(snapshot?.scope!==scope)return null;
    if(snapshot.entries.sources&&snapshot.entries.sources.sourceSelectionKey!==sourceSelectionKey){
      const {sources, ...other} = snapshot.entries;
      // An uncached selection is pending, not a resource record. Keep sibling
      // resources mounted while the source request catches up.
      if (sources.data && !sources.data.sourcePagination) return snapshot.entries;
      const hit = sourcePage(snapshot.pages, sources, sourceSelectionKey);
      return hit ? {...other, sources:hit} : other;
    }
    return snapshot.entries;
  },[snapshot,scope,sourceSelectionKey]);
  const data = useMemo(() => entries ? projectResourceDisplay(projectId, entries) : noResources, [projectId, entries]);
  const waitingForReplay = needed.includes("recovery-settings") &&
    data.destinations?.some(ep => ep.autoReplay?.pendingUntil);
  useEffect(() => {
    if (!waitingForReplay) return;
    const timer = window.setInterval(() => {
      const ctx = runtime.current;
      const entry = ctx?.parts["recovery-settings"];
      if (!entry || ctx.scope !== scope || ctx.denied || document.hidden || ctx.inflight.has("recovery-settings")) return;
      ctx.parts["recovery-settings"] = {...entry, fetchedAt:0};
      setTick(v => v + 1);
    }, 4000);
    return () => window.clearInterval(timer);
  }, [scope, waitingForReplay]);
  const phase = (part) => !entries?.[part] ? "loading"
    : entries[part].data ? "ready" : "unavailable";
  return {
    ...data,
    destinationPhase: phase("destinations"),
    historyPhase: phase("logs"),
    loading: Boolean(scope && needed.some(section => section !== "usage" && !entries?.[section])),
    revision: version,
    scopeKey: scope,
    durableIdentity: durableIdentity && projectId ? durableIdentity + ':' + projectId : '',
    usagePhase: !entries?.usage && !entries?.overview ? "loading" : data.usage ? "ready" : "unavailable",
    firstRead: Boolean(scope && primary && !entries?.[primary]),
    missingPrimary: Boolean(scope && primary && entries?.[primary]?.failed && !entries[primary].data),
    failed: needed.some(section => ["overview","logs","sources","destinations"].includes(section) && entries?.[section]?.failed),
    replaySettled: Boolean(entries?.["replay-capabilities"]),
    historySettled: Boolean(entries?.logs),
    historyRevision: entries?.logs,
    historyDenied: entries?.logs?.denied === true,
    sourcesConfirmed: Array.isArray(entries?.sources?.data?.sources),
    refresh, refreshEvents, discardHistory, applyReplay,
  };
}
