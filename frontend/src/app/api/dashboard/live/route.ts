import { destinationHealth } from "@/lib/destination-health";
import { subscriptionSummary } from "@/lib/project-subscription";
import { parseDeliverySecurityPosture } from "@/lib/delivery-security-posture";
import { publicAccountSummary } from "@/lib/account-profile";
import { creditHoldStatus, eventStates, pollingProgress, validCreditHold } from "@/lib/activity-read";
import { allowedEventScopes, issuedKeyMatches, requestedEventScopes, scopeCatalogMetadata } from "@/lib/scoped-event-keys";
import { sourceMetric } from "@/lib/source-inventory-metrics";
import { isManagedSourceProvider, managedSourceSetup } from "@/lib/native-source-setup";
import { NextRequest, NextResponse } from "next/server";
import { checkLocalPreview, previewEnvironment, retryDelay } from "@/lib/local-preview";
import { djangoFetch } from "@/lib/backend";
import { parseDashboardRecoverySettings } from "@/lib/project-recovery";
import { parseDestinationMTLS } from "@/lib/destination-mtls";
import { parseReplayCapabilities, parseReplayReceipt, parseReplayBatch } from "@/lib/dashboard-manual-replay";
import { readDeliveryMetrics } from "@/lib/delivery-metrics";
import { parseAdvancedAnalytics, isAnalyticsWindow, legacyAnalyticsProjection, analyticsContractHeader, analyticsHistogramContract } from "@/lib/advanced-analytics";
import { validateThroughput, isThroughputWindow } from "@/lib/delivery-throughput";
import { sessionToken, validRequestOrigin } from "@/lib/session";
import { validateDestinationObservations } from "@/lib/destination-observability";

const headers = { "Cache-Control": "private, no-store" };
const uuid = /^[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$/i;
type Row = Record<string, unknown>;
const record = (v: unknown): v is Row => !!v && typeof v === "object" && !Array.isArray(v);
const reply = (data: unknown, status = 200) => NextResponse.json(data, { status, headers });
const failure = (status: number) => reply({ detail: status === 401 ? "Session expired. Sign in again." : status === 403 ? "Permission denied." : status === 404 || status === 410 ? "Resource unavailable." : status === 405 ? "This backend operation is not available." : "Backend request failed." }, [400, 401, 403, 404, 405, 409, 410, 429].includes(status) ? status : 503);

async function read(token: string, path: string, signal?: AbortSignal, headers?: HeadersInit) {
  try {
    const timeout = AbortSignal.timeout(5000);
    const response = await djangoFetch(path, { headers, signal: signal ? AbortSignal.any([signal, timeout]) : timeout }, token);
    return { status: response.status, data: await response.json().catch(() => null) as unknown, environmentReceipt: response.headers.get("X-Hookstride-Project-Environment"), retryAfter: response.headers.get("Retry-After"), keyEdit: response.headers.get("X-Hookstride-API-Key-Edit") === "1", destinationTest: response.headers.get("X-Hookstride-Go-Destination-Test") === "1", studioTest: response.headers.get("X-Hookstride-Test-Studio") === "v1", standardWebhooks: response.headers.get("X-Hookstride-Standard-Webhooks") === "1",
      destinationPacing: response.headers.get("X-Hookstride-Destination-Pacing") === "v1",
      pollingGroupLimit: [1,3,10].includes(Number(response.headers.get("X-Hookstride-Polling-Consumer-Group-Limit")))
        ? Number(response.headers.get("X-Hookstride-Polling-Consumer-Group-Limit")) : 0 };
  } catch { return { status: 503, data: null }; }
}
// Advanced resource groups have a larger but explicitly bounded payload and
// query budget. Do not change ordinary dashboard reads or relay arbitrary JSON.
async function readAdvancedAnalytics(token: string, path: string, signal: AbortSignal) {
  const maxBytes = 4 * 1024 * 1024;
  try {
    const response = await djangoFetch(path, { signal: AbortSignal.any([signal, AbortSignal.timeout(20000)]) }, token);
    const declared = response.headers.get("content-length");
    if ((declared !== null && (!/^\d+$/.test(declared) || Number(declared) > maxBytes)) || !response.body) {
      await response.body?.cancel();
      return { status: 503, data: null };
    }
    const reader = response.body.getReader();
    const decoder = new TextDecoder("utf-8", { fatal: true });
    let total = 0, raw = "";
    try {
      while (true) {
        const { done, value } = await reader.read();
        if (done) break;
        total += value.byteLength;
        if (total > maxBytes) { await reader.cancel(); return { status: 503, data: null }; }
        raw += decoder.decode(value, { stream: true });
      }
      raw += decoder.decode();
      return { status: response.status, data: JSON.parse(raw) as unknown };
    } catch {
      await reader.cancel().catch(() => undefined);
      return { status: response.ok ? 503 : response.status, data: null };
    } finally {
      reader.releaseLock();
    }
  } catch { return { status: 503, data: null }; }
}

function productionProjects(value: unknown): Row[] | null {
  if (!Array.isArray(value) || !value.every(p => record(p) &&
    typeof p.id === "string" && uuid.test(p.id) && typeof p.account_id === "string" &&
    uuid.test(p.account_id) && typeof p.name === "string" && typeof p.slug === "string" &&
    p.environment === "production" && p.is_active === true)) return null;
  return value;
}

// Require the explicit version and environment receipt on the SAME trusted,
// uncached, authenticated inventory response, including empty inventories.
// Legacy deployments without it fail closed without issuing an invalid request.
function environmentGate(inventory: Awaited<ReturnType<typeof read>>) {
  if (inventory.status !== 200) return failure(inventory.status);
  if (inventory.environmentReceipt === "v1:production") return null;
  return reply({ detail: "This backend has not enabled the environment-qualified project contract. Production integration is unavailable." }, 409);
}

async function supportsMethod(token: string, path: string, method: string) {
  try {
    const response = await djangoFetch(path, { method: "OPTIONS", signal: AbortSignal.timeout(5000) }, token);
    return response.ok && (response.headers.get("allow") ?? "").split(",").some(value => value.trim().toUpperCase() === method);
  } catch { return false; }
}

export async function GET(request: NextRequest) {
  const token = await sessionToken();
  if (!token) return failure(401);
  // No project resource is read until the trusted, fresh inventory and
  // its exact Production receipt both succeed. No cache or synthetic probe.
  const invalid = () => failure(400);
  const preflight = async (report = false) => {
    const inventory = await read(token, "/control/v2/projects/?environment=production", request.signal,
      report ? { "X-Hookstride-Project-Report": "1" } : undefined);
    return [environmentGate(inventory), inventory] as const;
  };
  const query = request.nextUrl.searchParams;
  const section = query.get("section");
  const projectId = query.get("project");
  if (section === "advanced-analytics") {
    const window = query.get("window");
    const contract = request.headers.get(analyticsContractHeader);
    if (contract !== null && contract !== analyticsHistogramContract) return invalid();
    if (!projectId || !uuid.test(projectId) || !isAnalyticsWindow(window) || query.size !== 3 ||
      ["section", "project", "window"].some(k => query.getAll(k).length !== 1)) return invalid();
    const [gate, inventory] = await preflight();
    if (gate) return gate;
    if (inventory.status !== 200) return failure(inventory.status);
    const projects = productionProjects(inventory.data);
    if (!projects) return failure(502);
    const selected = projects.find(p => p.id === projectId);
    if (!selected) return failure(404);
    if (!["owner", "admin", "developer", "contributor", "viewer"].includes(String(selected.role))) return failure(403);
    const result = await readAdvancedAnalytics(token, "/control/v2/projects/" + projectId + "/advanced-analytics/?window=" + window, request.signal);
    if (result.status === 403 && record(result.data) && result.data.code === "PLAN_FEATURE_REQUIRED")
      return reply({ detail: "Advanced analytics is included with Team and Custom.", code: "PLAN_FEATURE_REQUIRED" }, 403);
    if (result.status === 503 && record(result.data) && result.data.code === "ANALYTICS_WINDOW_TOO_LARGE")
      return reply({ detail: "Choose a shorter analytics time range.", code: "ANALYTICS_WINDOW_TOO_LARGE" }, 503);
    if (result.status !== 200) return failure(result.status);
    const snapshot = parseAdvancedAnalytics(result.data, projectId, window);
    if (!snapshot) return failure(502);
    const response = reply(contract === analyticsHistogramContract ? snapshot : legacyAnalyticsProjection(snapshot));
    response.headers.append("Vary", analyticsContractHeader);
    return response;
  }
  if (section === "throughput") {
    const window = query.get("window");
    if (!projectId || !uuid.test(projectId) || !isThroughputWindow(window) || query.size !== 3 ||
      ["section", "project", "window"].some(k => query.getAll(k).length !== 1)) return invalid();
    const [gate, inventory] = await preflight();
    if (gate) return gate;
    if (inventory.status !== 200) return failure(inventory.status);
    const projects = productionProjects(inventory.data);
    if (!projects) return failure(502);
    if (!projects.some(p => p.id === projectId)) return failure(404);
    const result = await read(token, "/control/v2/projects/" + projectId + "/delivery-throughput/?window=" + window);
    if (result.status === 403 && record(result.data) && result.data.code === "PLAN_FEATURE_REQUIRED")
      return reply({ detail: "This time range is unavailable on your current plan." }, 403);
    if (result.status !== 200) return failure(result.status);
    const snapshot = validateThroughput(result.data, projectId, window);
    return snapshot ? reply(snapshot) : failure(502);
  }
  if (section === "reference-routing") {
    const page=query.get("page")??"1",sourcePage=query.get("sourcePage")??"1";
    if(!projectId||!uuid.test(projectId)||!/^[1-9]\d{0,3}$/.test(page)||
       !/^[1-9]\d{0,3}$/.test(sourcePage)||Number(sourcePage)>1001||
       [...query.keys()].some(k=>!["section","project","page","sourcePage"].includes(k)||query.getAll(k).length!==1))return invalid();
    const [gate, inventory] = await preflight();
    if (gate) return gate;
    return referenceInventory(token,projectId,page,inventory,Number(sourcePage));
  }
  if (section === "logs" || section === "event-detail" || section === "dead-letter") {
    if(!projectId||!uuid.test(projectId)||query.getAll("project").length!==1||query.getAll("section").length!==1)return invalid();
    const [gate, inventory] = await preflight();
    if (gate) return gate;
    return inspectorRead(token,projectId,section,query,inventory);
  }
  if (section === "delivery-contract") {
    const destination = query.get("destination");
    if (!projectId || !uuid.test(projectId) || !destination || !uuid.test(destination) || query.size !== 3 ||
      ["section","project","destination"].some(k=>query.getAll(k).length!==1)) return invalid();
    const [gate, inventory] = await preflight();
    if (gate) return gate;
    return deliveryContractRead(token, projectId, destination, inventory);
  }
  if (!section && !projectId && query.size === 0) {
    const [[gate, inventory], profile] = await Promise.all([
      preflight(true),
      read(token, "/control/v2/me/", request.signal),
    ]);
    if (gate) return gate;
    if (profile.status !== 200) return failure(profile.status);
    if (inventory.status !== 200) return failure(inventory.status);
    const projects = productionProjects(inventory.data);
    if (!record(profile.data) || !record(profile.data.user) ||
      typeof profile.data.user.email !== "string" || !Array.isArray(profile.data.memberships) ||
      !profile.data.memberships.every(m => record(m) && typeof m.account_id === "string" && uuid.test(m.account_id)) ||
      !projects || !projects.every(p => (profile.data as Row).memberships instanceof Array &&
        ((profile.data as Row).memberships as Row[]).some(m => m.account_id === p.account_id)))
      return failure(502);
    const user = publicAccountSummary(profile.data.user);
    if (!user) return failure(502);
    const { memberships } = profile.data;
    const ownerProject = projects.find(p => p.role === "owner");
    const [create, deletion] = await Promise.all([
      supportsMethod(token, "/control/v2/projects/", "POST"),
      ownerProject ? supportsMethod(token, "/control/v2/projects/" + ownerProject.id + "/", "DELETE") : false,
    ]);
    return reply({ user, memberships, projects, capabilities: { create, deletion } });
  }
  const page = query.get("page");
  const sourceSection=section==="sources"||section==="routing";
  const sourceSelection=sourceSection?parseSourceSelection(query):null;
  const allowedKeys=["section","project",
    ...(section === "destination-health" ? ["destination"] : []),
    ...(section === "billing" ? ["subscription"] : []),...(page===null?[]:["page"]),
    ...(sourceSection?["sourcePage","sourceLimit","sourceQuery","sourceProvider","sourceStatus","sourceSort","routePage"]:[])];
  if ((query.has("subscription") && query.get("subscription") !== "1") ||
      (section === "destination-health" && !uuid.test(query.get("destination") ?? "")) ||
      (sourceSection&&!sourceSelection)||
      [...query.keys()].some(k=>!allowedKeys.includes(k)||query.getAll(k).length!==1)||
      (page !== null && (!["destinations", "sources", "routing"].includes(section ?? "") || !/^[1-9]\d{0,3}$/.test(page) || query.getAll("page").length !== 1)) ||
      !projectId || !uuid.test(projectId) || !section ||
      !["local-preview", "destination-health", "overview", "billing", "logs", "destinations", "security", "sources", "routing", "recovery-settings", "replay-capabilities", "security-posture"].includes(section) ||
      query.getAll("section").length !== 1 || query.getAll("project").length !== 1)
    return invalid();
  // Reject arbitrary or cross-environment IDs before accessing the selected resource.
  const [gate, inventory] = await preflight();
  if (gate) {
    if (section === "local-preview" && inventory.status === 429 && inventory.retryAfter &&
        retryDelay(inventory.retryAfter) !== null) gate.headers.set("Retry-After", inventory.retryAfter);
    return gate;
  }
  if (inventory.status !== 200) return failure(inventory.status);
  const projects = productionProjects(inventory.data);
  if (!projects) return failure(502);
  if (!projects.some(p => p.id === projectId)) return failure(404);
  const root = "/control/v2/projects/" + projectId + "/";
  if (section === "local-preview") {
    const allowed = projects.some(p => p.id === projectId && ["owner","admin","developer"].includes(String(p.role)));
    if (!allowed || !previewEnvironment(process.env.HOOKSTRIDE_PUBLIC_API_ORIGIN, process.env.HOOKSTRIDE_BACKEND_ORIGIN))
      return reply({available:false, reason:"restricted"},403);
    const check = await checkLocalPreview(process.env.HOOKSTRIDE_PUBLIC_API_ORIGIN ?? "", signal =>
      djangoFetch(root+"local-sessions/", {signal:AbortSignal.any([signal,request.signal])}, token));
    const response = reply(check.result, check.status);
    if (check.retryAfter) response.headers.set("Retry-After", check.retryAfter);
    return response;
  }
  if (section === "destination-health") {
    const id = query.get("destination")!.toLowerCase();
    const result = await read(token, root + "destinations/" + id + "/health/", request.signal);
    if (result.status !== 200) return failure(result.status);
    const snapshot = destinationHealth(result.data, projectId, id);
    return snapshot ? reply(snapshot) : failure(502);
  }
  // Only the read-only billing panel needs subscription details. Other pages
  // share the usage request and must not incur an extra backend call.
  if (section === "billing" && query.has("subscription")) {
    const [usage, subscription] = await Promise.all([
      read(token, root + "usage/", request.signal),
      read(token, root + "subscription/", request.signal),
    ]);
    if (subscription.status === 401) return failure(401);
    if (usage.status !== 200) return failure(usage.status);
    if (!record(usage.data)) return failure(502);
    return reply({
      allowance: usage.data.allowance,
      subscription: subscription.status === 200 ? subscriptionSummary(subscription.data) : null,
    });
  }
  if (section === "security-posture") {
    if (!projects.some(p => p.id === projectId && ["owner", "admin", "developer", "viewer"].includes(String(p.role)))) return failure(403);
    const result = await read(token, root + "delivery-security/");
    if (result.status !== 200) return failure(result.status);
    const posture = parseDeliverySecurityPosture(result.data, projectId);
    return posture ? reply(posture) : failure(502);
  }
  if (section === "replay-capabilities") {
    if (!projects.some(p=>p.id===projectId && ["owner","admin","developer"].includes(String(p.role)))) return failure(403);
    const result = await read(token, root + "events/bulk-replay/");
    if (result.status !== 200) return failure(result.status);
    const capabilities = parseReplayCapabilities(result.data);
    return capabilities ? reply({project:projectId,capabilities}) : failure(409);
  }
  if (section === "recovery-settings") {
    const response = await read(token, root + "recovery-settings/");
    if (response.status !== 200) return failure(response.status);
    const policy = parseDashboardRecoverySettings(response.data);
    return policy ? reply({project: projectId, policy}) : failure(502);
  }
  if (section === "overview") {
    const [usage, response] = await Promise.all([
      read(token, root + "usage/"),
      djangoFetch(root + "delivery-metrics/?days=1", { signal: AbortSignal.timeout(5000) }, token).catch(() => null),
    ]);
    if (usage.status !== 200) return failure(usage.status);
    if (response?.status === 401) return failure(401);
    const metrics = await readDeliveryMetrics(response);
    return reply({ usage: usage.data, metrics });
  }
  if (section === "security") {
    const admin = projects.some(p => p.id === projectId && ["owner", "admin"].includes(String(p.role)));
    const [keys, catalog] = await Promise.all([
      read(token, root + "api-keys/"), read(token, root + "api-keys/scopes/"),
    ]);
    if (keys.status !== 200) return failure(keys.status);
    if (catalog.status === 401) return failure(401);
    // Return metadata only, never a plaintext credential even if an upstream
    // response unexpectedly grows additional fields.
    if (!Array.isArray(keys.data) || !keys.data.every(record)) return failure(502);
    const list = keys.data.map(k => ({
      id: k.id, name: k.name, masked_key: k.masked_key, is_active: k.is_active,
      expires_at: k.expires_at, revoked_at: k.revoked_at, scopes: k.scopes,
      created_at: k.created_at,
    }));
    const canManage = projects.some(p => p.id === projectId && ["owner", "admin", "developer"].includes(String(p.role)));
    const create = canManage && await supportsMethod(token, root + "api-keys/", "POST");
    const activeKey = list.find(k => typeof k.id === "string" && uuid.test(k.id) && k.is_active === true && !k.revoked_at);
    const anyKey = list.find(k => typeof k.id === "string" && uuid.test(k.id));
    const [edit, remove] = await Promise.all([
      canManage && keys.keyEdit === true && !!activeKey && supportsMethod(token, root + "api-keys/" + activeKey.id + "/", "PATCH"),
      canManage && !!anyKey && supportsMethod(token, root + "api-keys/" + anyKey.id + "/delete/", "POST"),
    ]);
    return reply({ keys: list, catalog: catalog.status === 200 ? scopeCatalogMetadata(catalog.data) : null, canManage, create, edit: !!edit, remove: !!remove, inboundMtls: admin });
  }
  if (section === "sources" || section === "routing") {
    return ingressInventory(token, root, projects.some(p => p.id === projectId && ["owner", "admin", "developer"].includes(String(p.role))), page ?? "1", sourceSelection!);
  }
  if (section === "destinations") {
    const result = await read(token, root + "destinations/?page=" + (page ?? "1"));
    if (result.status !== 200) return failure(result.status);
    const payload = result.data;
    if (!record(payload) || !Array.isArray(payload.results) || !payload.results.every(validDestination) ||
        typeof payload.count !== "number" || !Number.isInteger(payload.count) || payload.count < 0 ||
        !(payload.next === null || typeof payload.next === "string") ||
        !(payload.previous === null || typeof payload.previous === "string")) return failure(502);
    const canManage = projects.some(p => p.id === projectId && ["owner", "admin", "developer"].includes(String(p.role)));
    const first = payload.results[0];
    const firstHTTP = payload.results.find(destination => destination.transport === "http");
    // Polling has its own leased progress, not HTTP observations. Legacy unknown
    // transport retains existing observability but never enables mTLS.
    const ids = payload.results.filter(destination => destination.transport !== "polling").map(destination => destination.id);
    // Destination inventory pages contain at most 50 rows. Do not accept
    // arbitrary caller-chosen IDs for the observability fan-out.
    const observationRequest = ids.length > 0 && ids.length <= 50 && new Set(ids).size === ids.length
      ? read(token, root + "destinations/observability/?" +
        new URLSearchParams(ids.map(id => ["destination", id])))
      : Promise.resolve(null);
    const canAdmin = projects.some(p => p.id === projectId && ["owner","admin"].includes(String(p.role)));
    const [create, edit, remove, rotate, reveal, observed, mtls] = await Promise.all([
      canManage && supportsMethod(token, root + "destinations/", "POST"),
      canManage && first && supportsMethod(token, root + "destinations/" + first.id + "/", "PATCH"),
      canManage && first && supportsMethod(token, root + "destinations/" + first.id + "/", "DELETE"),
      canManage && firstHTTP && supportsMethod(token, root + "destinations/" + firstHTTP.id + "/dashboard-rotate-secret/", "POST"),
      canManage && firstHTTP && supportsMethod(token, root + "destinations/" + firstHTTP.id + "/dashboard-reveal-secret/", "POST"),
      observationRequest,
      canAdmin && firstHTTP ? read(token, root + "destinations/" + firstHTTP.id + "/mtls/") : null,
    ]);
    if (observed?.status === 401 || mtls?.status === 401) return failure(401);
    const observations = observed?.status === 200
      ? validateDestinationObservations(observed.data, projectId, ids)
      : null;
    // These test flags only allow opening the signed-in test UI. The exact
    // selected destination must pass its separate session-readiness GET before dispatch.
    return reply({ results: payload.results.map(destination => ({
      ...destinationMetadata(destination), observation: observations?.get(destination.id) ?? null,
    })), count: payload.count,
      hasNext: payload.next !== null, hasPrevious: payload.previous !== null, page: Number(page ?? "1"),
      capabilities: {create: !!create, edit: !!edit, remove: !!remove, rotate: !!rotate, reveal: !!reveal, test: canManage, testStudio: canManage, standardWebhooks: !!create && result.standardWebhooks === true, pollingCreate: !!create && !!result.pollingGroupLimit, mtls: mtls?.status === 200 && !!parseDestinationMTLS(mtls.data),
        dispatchRate: !!edit && result.destinationPacing === true}, pollingGroupLimit: result.pollingGroupLimit ?? 0 });
  }
  const path = section === "billing" ? "usage/" : "events/?page_size=25";
  const result = await read(token, root + path);
  return result.status === 200 ? reply(result.data) : failure(result.status);
}

export async function POST(request: NextRequest) {
  if (!validRequestOrigin(request)) return failure(403);
  const token = await sessionToken();
  if (!token) return failure(401);
  const body: unknown = await request.json().catch(() => null);
  if (record(body) && typeof body.key_action === "string") return keyMutation(token, body);
  if (record(body) && typeof body.replay_action === "string") return dashboardManualReplay(token, body);
  if (record(body) && body.recovery_action === "configure") return configureRecovery(token, body);
  if (record(body) && typeof body.destination_action === "string") return destinationMutation(token, body);
  if (record(body) && typeof body.ingress_action === "string") return ingressMutation(token, body);
  if (record(body) && typeof body.reference_action === "string") return referenceMutation(token,body);
  if (record(body) && typeof body.contract_action === "string") return deliveryContractMutation(token, body);
  if (!record(body) || typeof body.account_id !== "string" || !uuid.test(body.account_id) ||
    typeof body.name !== "string" || !body.name.trim() || body.name.trim().length > 120 ||
    Object.keys(body).some(k => k !== "account_id" && k !== "name")) return failure(400);
  const inventory = await read(token, "/control/v2/projects/?environment=production");
  const gate = environmentGate(inventory);
  if (gate) return gate;
  if (!productionProjects(inventory.data)) return failure(502);
  if (!await supportsMethod(token, "/control/v2/projects/", "POST")) return failure(405);
  try {
    // Membership, quota and uniqueness are authoritative on the backend.
    // Do not request an initial credential or trust a browser environment.
    const response = await djangoFetch("/control/v2/projects/", {
      method: "POST", signal: AbortSignal.timeout(10000),
      body: JSON.stringify({ account_id: body.account_id, name: body.name.trim(), environment: "production" }),
    }, token);
    if (response.status !== 201) return failure(response.status);
    const created: unknown = await response.json();
    if (!record(created) || typeof created.id !== "string" || !uuid.test(created.id) ||
      created.environment !== "production" || created.account_id !== body.account_id)
      return failure(502);
    return reply({ id: created.id }, 201);
  } catch { return failure(503); }
}

export async function DELETE(request: NextRequest) {
  if (!validRequestOrigin(request)) return failure(403);
  const token = await sessionToken();
  if (!token) return failure(401);
  const body: unknown = await request.json().catch(() => null);
  if (!record(body) || typeof body.project_id !== "string" || !uuid.test(body.project_id) ||
      typeof body.confirmation_name !== "string" ||
      Object.keys(body).some(k => k !== "project_id" && k !== "confirmation_name")) return failure(400);
  const inventory = await read(token, "/control/v2/projects/?environment=production");
  const gate = environmentGate(inventory);
  if (gate) return gate;
  const projects = productionProjects(inventory.data);
  if (!projects) return failure(502);
  const project = projects.find(p => p.id === body.project_id);
  if (!project) return failure(404);
  if (project.role !== "owner") return failure(403);
  if (project.name !== body.confirmation_name) return failure(400);
  if (!await supportsMethod(token, "/control/v2/projects/" + body.project_id + "/", "DELETE")) return failure(405);
  try {
    const response = await djangoFetch("/control/v2/projects/" + body.project_id + "/", {
      method: "DELETE", signal: AbortSignal.timeout(10000),
      body: JSON.stringify({ confirmation_name: body.confirmation_name }),
    }, token);
    if (response.status !== 204) return failure(response.status);
    return new NextResponse(null, { status: 204, headers });
  } catch { return failure(503); }
}

async function keyMutation(token: string, body: Row) {
  const action = body.key_action;
  const projectId = body.project_id;
  if (typeof projectId !== "string" || !uuid.test(projectId) ||
      !["create", "rotate", "revoke", "edit", "delete"].includes(String(action))) return failure(400);
  const allowed = action === "create" ? ["key_action", "project_id", "name", "expires_days", "scopes"] :
    ["key_action", "project_id", "key_id", ...(action === "edit" ? ["name", "expires_days"] : action === "delete" ? ["confirmation_name"] : [])];
  if (Object.keys(body).some(k => !allowed.includes(k))) return failure(400);
  const keyId = body.key_id;
  if (action === "create") {
    if (typeof body.name !== "string" || !body.name.trim() || body.name.trim().length > 120 ||
        typeof body.expires_days !== "number" || !Number.isInteger(body.expires_days) ||
        body.expires_days < 1 || body.expires_days > 3650) return failure(400);
  } else if (typeof keyId !== "string" || !uuid.test(keyId)) return failure(400);
  if (action === "edit" && ((body.name === undefined && body.expires_days === undefined) ||
      (body.name !== undefined && !shortString(body.name,120)) ||
      (body.expires_days !== undefined && (typeof body.expires_days !== "number" || !Number.isInteger(body.expires_days) || body.expires_days < 1 || body.expires_days > 3650)))) return failure(400);
  if (action === "delete" && typeof body.confirmation_name !== "string") return failure(400);
  const inventory = await read(token, "/control/v2/projects/?environment=production");
  const gate = environmentGate(inventory);
  if (gate) return gate;
  const projects = productionProjects(inventory.data);
  if (!projects) return failure(502);
  const project = projects.find(p => p.id === projectId);
  if (!project) return failure(404);
  if (!["owner", "admin", "developer"].includes(String(project.role))) return failure(403);
  const root = "/control/v2/projects/" + projectId + "/api-keys/";
  let expectedScopes: string[] | null = null;
  if (action === "create" && "scopes" in body) {
    expectedScopes = requestedEventScopes(body.scopes);
    if (!expectedScopes) return failure(400);
  }
  if (action !== "create") {
    const keys = await read(token, root);
    if (keys.status !== 200) return failure(keys.status);
    if (!Array.isArray(keys.data)) return failure(502);
    const key = keys.data.find(k => record(k) && k.id === keyId);
    if (!record(key)) return failure(404);
    if (action === "edit" && (keys.keyEdit !== true || key.is_active !== true || key.revoked_at || (typeof key.expires_at === "string" && Date.parse(key.expires_at) <= Date.now()))) return failure(409);
    if (action === "delete" && key.name !== body.confirmation_name) return failure(400);
    if (action === "rotate" && key.scopes !== null) {
      expectedScopes = requestedEventScopes(key.scopes);
      if (!expectedScopes) return reply({detail:"These key scopes cannot be rotated."}, 409);
    }
  }
  if (expectedScopes) {
    const catalog = await read(token, root + "scopes/");
    if (catalog.status !== 200) return failure(catalog.status);
    if (!allowedEventScopes(expectedScopes, catalog.data))
      return reply({detail:"The selected project permissions are not available for this project."}, 409);
  }
  const path = action === "create" ? root : root + keyId + (action === "rotate" ? "/rotate/" : action === "delete" ? "/delete/" : "/");
  const method = action === "revoke" ? "DELETE" : action === "edit" ? "PATCH" : "POST";
  if (!await supportsMethod(token, path, method)) return failure(405);
  try {
    const response = await djangoFetch(path, {
      method, signal: AbortSignal.timeout(10000),
      ...(action === "create" ? {body: JSON.stringify({name: (body.name as string).trim(), expires_days: body.expires_days,
        ...(expectedScopes ? {scopes: expectedScopes} : {})})} :
        action === "edit" ? {body: JSON.stringify({...(typeof body.name === "string" ? {name:body.name.trim()} : {}), ...(body.expires_days !== undefined ? {expires_days:body.expires_days} : {})})} :
        action === "rotate" || action === "delete" ? {body: "{}"} : {}),
    }, token);
    if (action === "revoke" || action === "delete") return response.status === 204 ? new NextResponse(null, {status:204, headers}) : failure(response.status);
    if (action === "edit") {
      if (response.status !== 200) return failure(response.status);
      const changed: unknown = await response.json();
      return record(changed) && changed.id === keyId ? reply({id:keyId}) : failure(502);
    }
    if (response.status !== 201) return failure(response.status);
    const issued: unknown = await response.json();
    if (!record(issued) || typeof issued.key !== "string" || !issued.key ||
        !record(issued.api_key) || typeof issued.api_key.id !== "string" ||
        !uuid.test(issued.api_key.id) || !issuedKeyMatches(expectedScopes, issued.api_key.scopes, issued.key))
      return failure(502);
    // One-time response only; never forward arbitrary upstream fields.
    return reply({ key: issued.key, id: issued.api_key.id }, 201);
  } catch { return failure(503); }
}

function validDestination(value: unknown): value is Row & {id: string; name: string; url: string; is_active: boolean} {
  return record(value) && typeof value.id === "string" && uuid.test(value.id) &&
    typeof value.name === "string" && typeof value.url === "string" && typeof value.is_active === "boolean" &&
    (value.transport === "polling"
      ? value.url === "" && value.signing_protocol === null &&
        value.auto_replay_available === false && value.auto_replay_enabled === false
      : (value.transport === undefined || value.transport === "http") &&
        (value.signing_protocol === undefined || value.signing_protocol === "hookstride_hmac" ||
          value.signing_protocol === "standard_webhooks"));
}
function destinationMetadata(value: Row) {
  return { id: value.id, name: value.name, url: value.url, is_active: value.is_active,
    transport: value.transport === "http" || value.transport === "polling" ? value.transport : null,
    signing_protocol: value.transport === "polling" ? null : value.signing_protocol === "standard_webhooks" ? "standard_webhooks" : "hookstride_hmac",
    auto_replay_available: value.auto_replay_available, auto_replay_enabled: value.auto_replay_enabled,
    created_at: value.created_at, updated_at: value.updated_at };
}
function destinationUrl(value: unknown): value is string {
  if (typeof value !== "string" || value.length > 2048) return false;
  try {
    const parsed = new URL(value);
    return parsed.protocol === "https:" && !parsed.username && !parsed.password && !parsed.hash;
  } catch { return false; }
}
async function dashboardManualReplay(token:string,body:Row) {
  const {replay_action:action,project_id:projectId,request_id:requestId,event_ids:eventIDs} = body;
  if (Object.keys(body).some(k=>!["replay_action","project_id","request_id","event_ids"].includes(k)) ||
      (action!=="single"&&action!=="bulk") || typeof projectId!=="string" || !uuid.test(projectId) ||
      typeof requestId!=="string" || !uuid.test(requestId) || !Array.isArray(eventIDs) ||
      eventIDs.length<1 || eventIDs.length>25 || (action==="single"&&eventIDs.length!==1) ||
      !eventIDs.every((id:unknown)=>typeof id==="string"&&uuid.test(id)&&id===id.toLowerCase()) ||
      new Set(eventIDs).size!==eventIDs.length) return failure(400);
  const inventory=await read(token,"/control/v2/projects/?environment=production");
  const gate=environmentGate(inventory);
  if(gate)return gate;
  const projects=productionProjects(inventory.data);
  if(!projects)return failure(502);
  const project=projects.find(p=>p.id===projectId);
  if(!project)return failure(404);
  if(!["owner","admin","developer"].includes(String(project.role)))return failure(403);
  const prefix="/control/v2/projects/"+projectId+"/events/";
  const capability=await read(token,prefix+"bulk-replay/");
  if(capability.status!==200)return failure(capability.status);
  const policy=parseReplayCapabilities(capability.data);
  if(!policy || !policy.manual_available || (action==="bulk" && !policy.available))return failure(403);
  const ids=(eventIDs as string[]).toSorted();
  try{
    if (policy.runtime === "django") {
      if (policy.receipt_protocol !== "django-v1") return failure(409);
      const response = await djangoFetch(prefix+"dashboard-replay/", {
        method:"POST", signal:AbortSignal.timeout(12000),
        body:JSON.stringify({mode:action,request_id:requestId,event_ids:ids}),
      },token);
      if (!response.ok) return failure(response.status);
      const rows = parseReplayBatch(await response.json(),ids);
      if (response.status !== 200 || !rows || rows.some(row=>!row.id) ||
          new Set(rows.map(row=>row.id)).size !== ids.length || rows.some(row=>ids.includes(row.id!)))
        return failure(502);
      return reply({project:projectId,request_id:requestId,results:rows,queued:rows.length});
    }
    const response=await djangoFetch(prefix+(action==="single"?ids[0]+"/replay/":"bulk-replay/"),{
      method:"POST",signal:AbortSignal.timeout(12000),body:JSON.stringify({
        request_id:requestId,...(action==="bulk"?{event_ids:ids}:{})
      }),
    },token);
    if(!response.ok)return failure(response.status);
    const data:unknown=await response.json();
    if(action==="single"){
      const receipt=parseReplayReceipt(data,ids[0]);
      if(!receipt||!receipt.id||receipt.status!==response.status)return failure(502);
      return reply({project:projectId,request_id:requestId,results:[receipt],queued:1},response.status);
    }
    const rows=parseReplayBatch(data,ids);
    if(response.status!==200||!rows)return failure(502);
    return reply({project:projectId,request_id:requestId,results:rows,queued:rows.filter(row=>row.id).length});
  }catch{return failure(503);}
}

async function configureRecovery(token: string, body: Row) {
  const {project_id: projectId, destination_id: destinationId, trigger, max_replays_per_event: cap} = body;
  if (Object.keys(body).some(k => !["recovery_action","project_id","destination_id","trigger","max_replays_per_event"].includes(k)) ||
      typeof projectId !== "string" || !uuid.test(projectId) || typeof destinationId !== "string" ||
      !uuid.test(destinationId) || (trigger !== "successful_delivery" && trigger !== "scheduled_sweeps") ||
      typeof cap !== "number" || !Number.isSafeInteger(cap) || cap < 1 || cap > 10) return failure(400);
  const inventory = await read(token, "/control/v2/projects/?environment=production");
  const gate = environmentGate(inventory);
  if (gate) return gate;
  const projects = productionProjects(inventory.data);
  if (!projects) return failure(502);
  const project = projects.find(p => p.id === projectId);
  if (!project) return failure(404);
  if (!["owner", "admin", "developer"].includes(String(project.role))) return failure(403);
  const path = "/control/v2/projects/" + projectId + "/recovery-settings/";
  const current = await read(token, path);
  if (current.status !== 200) return failure(current.status);
  const policy = parseDashboardRecoverySettings(current.data);
  if (!policy) return failure(502);
  const row = policy.destinations.find(d => d.id === destinationId);
  if (!row) return failure(404);
  if (!row.active || !row.enabled || !policy.configurable || !policy.available ||
      !policy.available_triggers.includes(trigger) || cap > policy.plan_max_replays_per_event) return failure(403);
  if (!await supportsMethod(token, path, "PATCH")) return failure(405);
  try {
    const response = await djangoFetch(path, {method:"PATCH", signal:AbortSignal.timeout(15000),
      body:JSON.stringify({enabled:true,destination_id:destinationId,trigger,max_replays_per_event:cap})}, token);
    if (response.status !== 200) return failure(response.status);
    const updated = parseDashboardRecoverySettings(await response.json());
    const saved = updated?.destinations.find(d => d.id === destinationId);
    if (!saved || saved.trigger !== trigger || saved.max_replays_per_event !== cap || !saved.enabled) return failure(502);
    return reply({project:projectId, policy:updated});
  } catch { return failure(503); }
}

async function destinationMutation(token: string, body: Row) {
  const action = body.destination_action;
  const projectId = body.project_id;
  if (typeof projectId !== "string" || !uuid.test(projectId) ||
      !["create", "edit", "status", "auto_replay", "delete", "rotate", "reveal", "challenge"].includes(String(action))) return failure(400);
  const common = ["destination_action", "project_id"];
  const replayFields = ["auto_replay_enabled", "auto_replay_trigger", "auto_replay_max_replays"];
  const allowed = action === "create" ? [...common, "name", "url", "signing_protocol", "transport", ...replayFields] :
    [...common, "destination_id", ...(action === "edit" ? ["name", "url"] :
      action === "status" ? ["is_active"] : action === "auto_replay" ? ["auto_replay_enabled"] :
      action === "delete" ? ["confirmation_name"] : action === "rotate" ? ["confirm", "expected_updated_at", "challenge", "code"] :
      action === "reveal" ? ["challenge","code"] : action === "challenge" ? ["operation","expected_updated_at","confirm"] : [])];
  if (Object.keys(body).some(k => !allowed.includes(k))) return failure(400);
  const id = body.destination_id;
  if (action !== "create" && (typeof id !== "string" || !uuid.test(id))) return failure(400);
  if (action === "challenge") {
    if (!["reveal","rotate"].includes(String(body.operation)) ||
        typeof body.expected_updated_at !== "string" || body.expected_updated_at.length > 40 ||
        !Number.isFinite(Date.parse(body.expected_updated_at)) ||
        (body.operation === "rotate" ? body.confirm !== true : "confirm" in body)) return failure(400);
    try {
      const response = await djangoFetch(
        "/control/v2/projects/" + projectId + "/destinations/" + id + "/dashboard-secret-challenge/",
        {method:"POST", signal:AbortSignal.timeout(15000), body:JSON.stringify({
          operation:body.operation, expected_updated_at:body.expected_updated_at,
          ...(body.operation === "rotate" ? {confirm:true} : {}),
        })}, token);
      const data:unknown = await response.json().catch(()=>null);
      if (response.status !== 201) return failure(response.status);
      if (!record(data) || typeof data.challenge !== "string" || !uuid.test(data.challenge) ||
          !["totp","email"].includes(String(data.method)) || data.expires_in !== 300) return failure(502);
      return reply({challenge:data.challenge, method:data.method, expires_in:300},201);
    } catch { return failure(503); }
  }
  // The dedicated dashboard action validates current browser session, exact
  // Production scope, HTTP endpoint and role in one locked source transaction.
  // No sequential inventory/detail/OPTIONS requests or fallback to legacy rotate.
  if (action === "reveal" || action === "rotate") {
    if (action === "rotate" && (body.confirm !== true ||
        typeof body.expected_updated_at !== "string" ||
        body.expected_updated_at.length > 40 || !Number.isFinite(Date.parse(body.expected_updated_at))))
      return failure(400);
    const hasProof = "challenge" in body || "code" in body;
    if (hasProof && (typeof body.challenge !== "string" || !uuid.test(body.challenge) ||
        typeof body.code !== "string" || !/^[0-9]{6}(?:[0-9]{2})?$/.test(body.code))) return failure(400);
    const proof = hasProof ? {challenge:body.challenge,code:body.code} : {};
    const uncertain = () => reply({detail: action === "rotate"
      ? "Rotation outcome unavailable. Refresh and verify the current signing secret before trying again."
      : "Signing secret unavailable. Try again."}, 503);
    try {
      const response = await djangoFetch(
        "/control/v2/projects/" + projectId + "/destinations/" + id + "/dashboard-" + action + "-secret/",
        {method:"POST", signal:AbortSignal.timeout(15000), body:JSON.stringify(action === "rotate"
          ? {confirm:true, expected_updated_at:body.expected_updated_at,...proof} : proof)}, token);
      const data: unknown = await response.json().catch(() => null);
      if (response.status === 403 && record(data) && data.code === "DESTINATION_REAUTH_REQUIRED")
        return reply({detail:"Verify this sensitive action.", code:data.code,
          ...(["totp","email"].includes(String(data.method)) ? {method:data.method} : {})}, 403);
      if (response.status === 403 && hasProof)
        return reply({detail:"Invalid, expired or unavailable verification.",code:"DESTINATION_VERIFICATION_INVALID"},403);
      if (response.status === 409 && action === "rotate")
        return reply({detail:"Destination changed or rotation unavailable. Verify the current signing secret before retrying."}, 409);
      if (!response.ok) return response.status >= 500 ? uncertain() : failure(response.status);
      if (!record(data) || data.endpoint !== id) return uncertain();
      if (action === "reveal") {
        if (typeof data.signing_secret !== "string" || !data.signing_secret || data.signing_secret.length > 256)
          return uncertain();
        return reply({id, signing_secret:data.signing_secret});
      }
      if ("signing_secret" in data || typeof data.updated_at !== "string" ||
          !Number.isFinite(Date.parse(data.updated_at)) || data.updated_at === body.expected_updated_at ||
          !["pending","not_required"].includes(String(data.projection_state))) return uncertain();
      return reply({id, updated_at:data.updated_at, projection_state:data.projection_state});
    } catch { return uncertain(); }
  }
  if ((action === "create" || action === "edit") &&
      (typeof body.name !== "string" || !body.name.trim() || body.name.trim().length > 120))
    return reply({detail:"A destination name is required."}, 400);
  if (action === "create" && body.transport !== undefined && body.transport !== "http" && body.transport !== "polling")
    return failure(400);
  let polling = action === "create" && body.transport === "polling";
  const registrationReplay = action === "create" && replayFields.some(field => field in body);
  if (polling && ("url" in body || "signing_protocol" in body || registrationReplay)) return failure(400);
  if (registrationReplay && (typeof body.auto_replay_enabled !== "boolean" ||
      (body.auto_replay_enabled === true
        ? typeof body.auto_replay_trigger !== "string" || typeof body.auto_replay_max_replays !== "number" ||
          !Number.isSafeInteger(body.auto_replay_max_replays) || body.auto_replay_max_replays < 1
        : "auto_replay_trigger" in body || "auto_replay_max_replays" in body))) return failure(400);
  if (action === "create" && !polling && !destinationUrl(body.url))
    return reply({detail:"A valid HTTPS receiver URL is required."}, 400);
  if (action === "create" && body.signing_protocol !== undefined &&
      (body.signing_protocol !== "hookstride_hmac" && body.signing_protocol !== "standard_webhooks")) return failure(400);
  if (action === "status" && typeof body.is_active !== "boolean") return failure(400);
  if (action === "auto_replay" && typeof body.auto_replay_enabled !== "boolean") return failure(400);
  if (action === "delete" && typeof body.confirmation_name !== "string") return failure(400);
  const inventory = await read(token, "/control/v2/projects/?environment=production");
  const gate = environmentGate(inventory);
  if (gate) return gate;
  const projects = productionProjects(inventory.data);
  if (!projects) return failure(502);
  const project = projects.find(p => p.id === projectId);
  if (!project) return failure(404);
  if (!["owner", "admin", "developer"].includes(String(project.role))) return failure(403);
  const root = "/control/v2/projects/" + projectId + "/destinations/";
  const detail = root + id + "/";
  if (registrationReplay && body.auto_replay_enabled === true) {
    const recovery = await read(token, "/control/v2/projects/" + projectId + "/recovery-settings/");
    if (recovery.status !== 200) return failure(recovery.status);
    const policy = parseDashboardRecoverySettings(recovery.data);
    if (!policy?.available || !policy.configurable) return reply({detail:"Automatic replay is unavailable for this project."},409);
    if (!policy.available_triggers.some(trigger => trigger === body.auto_replay_trigger) ||
        (body.auto_replay_max_replays as number) > policy.plan_max_replays_per_event)
      return reply({detail:"Choose a recovery trigger and replay cap included in your plan."},400);
  }
  let standard = body.signing_protocol === "standard_webhooks";
  if (action === "create" && (standard || polling)) {
    const available = await read(token, root);
    if (available.status !== 200) return failure(available.status);
    if (standard && available.standardWebhooks !== true) return reply({detail:"Standard Webhooks is unavailable for this project."}, 409);
    if (polling && !available.pollingGroupLimit) return reply({detail:"Polling Streams are unavailable for this project."}, 409);
  }
  // Both checks follow fresh project authorization. Neither performs a write.
  const replayMethod = action === "auto_replay" ? supportsMethod(token, detail, "PATCH") : null;
  if (action !== "create") {
    const existing = await read(token, detail);
    if (existing.status !== 200) return failure(existing.status);
    if (!validDestination(existing.data) || existing.data.id !== id) return failure(502);
    standard = existing.data.signing_protocol === "standard_webhooks";
    polling = existing.data.transport === "polling";
    if (polling && ["auto_replay","delete"].includes(String(action)))
      return reply({detail:"Use polling consumer management or pause this stream to preserve history."}, 409);
    if (action === "edit" && (polling ? "url" in body : !destinationUrl(body.url))) return failure(400);
    if (action === "delete" && body.confirmation_name !== existing.data.name) return failure(400);
    if (action === "auto_replay" && existing.data.auto_replay_available !== true) return reply({detail:"Automatic replay is unavailable for this destination."}, 409);
  }
  const path = action === "create" ? root : detail;
  const method = action === "create" ? "POST" : action === "delete" ? "DELETE" : "PATCH";
  if (!await (replayMethod ?? supportsMethod(token, path, method))) return failure(405);
  const payload = action === "create" || action === "edit" ? {
    name: (body.name as string).trim(),
    ...(polling ? (action === "create" ? {transport:"polling"} : {}) : {url:body.url}),
    ...(action === "create" && standard ? {signing_protocol:"standard_webhooks"} : {}),
    ...(registrationReplay ? body.auto_replay_enabled === true ? {
      auto_replay_enabled:true, auto_replay_trigger:body.auto_replay_trigger,
      auto_replay_max_replays:body.auto_replay_max_replays,
    } : {auto_replay_enabled:false} : {}),
  } :
    action === "status" ? {is_active: body.is_active} : action === "auto_replay" ? {auto_replay_enabled: body.auto_replay_enabled} : {};
  try {
    const response = await djangoFetch(path, {method, signal: AbortSignal.timeout(15000),
      ...(method === "DELETE" ? {} : {body: JSON.stringify(payload)})}, token);
    if (action === "delete") {
      if (response.status === 409) return reply({detail:"This destination may have existing deliveries or routing references. Pause it instead to preserve history."}, 409);
      return response.status === 204 ? new NextResponse(null, {status:204, headers}) : failure(response.status);
    }
    if (response.status !== (action === "create" ? 201 : 200)) return failure(response.status);
    const data: unknown = await response.json();
    if (action === "create") {
      if (polling) {
        if (!record(data) || !validDestination(data.destination) || data.destination.transport !== "polling" ||
            "signing_secret" in data) return failure(502);
        return reply({destination:destinationMetadata(data.destination)},201);
      }
      if (!record(data) || !validDestination(data.destination) || data.destination.transport === "polling" ||
          typeof data.signing_secret !== "string" || !data.signing_secret ||
          (standard && (data.destination.signing_protocol !== "standard_webhooks" || !data.signing_secret.startsWith("whsec_"))) ||
          (!standard && data.destination.signing_protocol === "standard_webhooks")) return failure(502);
      return reply({destination: destinationMetadata(data.destination), signing_secret: data.signing_secret}, 201);
    }
    if (!validDestination(data) || data.id !== id) return failure(502);
    return reply({destination: destinationMetadata(data)});
  } catch { return failure(503); }
}

const providers = ["custom", "paystack", "github", "stripe", "shopify"];
const managedIngestPath = "/ingest/v2/<source_id>/";
type SourceSelection={page:number;limit:number;routePage:number;params:URLSearchParams};
function parseSourceSelection(query:URLSearchParams):SourceSelection|null {
  const page=query.get("sourcePage")??"1",size=query.get("sourceLimit")??"100",routePage=query.get("routePage")??"1";
  if(![page,size,routePage].every(v=>/^[1-9]\d{0,4}$/.test(v))||
    Number(size)>100||(Number(page)-1)*Number(size)>100000||(Number(routePage)-1)*100>100000)return null;
  const q=query.get("sourceQuery")??"",provider=query.get("sourceProvider")??"",status=query.get("sourceStatus")??"",sort=query.get("sourceSort")??"name";
  if(q.length>300||(provider&&!/^[a-z0-9_-]{1,20}$/.test(provider))||
    (status&&!["active","paused"].includes(status))||!["name","routes","newest","volume"].includes(sort))return null;
  return {page:Number(page),limit:Number(size),routePage:Number(routePage),params:new URLSearchParams({
    limit:size,offset:String((Number(page)-1)*Number(size)),sort,
    ...(q?{q}:{}),...(provider?{provider}:{}),...(status?{status}:{}),
  })};
}
function sourcePageMetadata(value:Row,length:number,selection:SourceSelection){
  const offset=(selection.page-1)*selection.limit;
  if(typeof value.count!=="number"||!Number.isSafeInteger(value.count)||value.count<0||
    value.limit!==selection.limit||value.offset!==offset||length>selection.limit||
    length>Math.max(0,value.count-offset))return null;
  const counts:Record<string,number>={};
  if(value.provider_counts!==undefined){
    if(!record(value.provider_counts)||Object.keys(value.provider_counts).length>250)return null;
    for(const [provider,total] of Object.entries(value.provider_counts)){
      if(!/^[a-z0-9_-]{1,20}$/.test(provider)||typeof total!=="number"||!Number.isSafeInteger(total)||total<0)return null;
      counts[provider]=total;
    }
  }
  return {page:selection.page,limit:selection.limit,count:value.count,providerCounts:counts,
    sortApplied:["name","routes","newest","volume"].includes(String(value.sort_applied))?value.sort_applied:null};
}
function scopedSourceReceipt(value:Row,project:string){
  const policy=record(value.connection_count_policy)?value.connection_count_policy:null;
  return value.project_id===project||(!policy&&value.project_id===undefined);
}
function sourceLookup(root:string,id:unknown){
  return root+"incoming/sources/?"+new URLSearchParams({source_id:String(id),q:String(id),limit:"1"});
}
function advertisedManagedProviders(inventory: Row) {
  return inventory.ingest_path === managedIngestPath ? managedSourceSetup(inventory.native_setup_providers) : [];
}
function validSource(v: unknown): v is Row & {id:string; name:string; provider:string; routing:string; is_active:boolean} {
  return record(v) && typeof v.id === "string" && uuid.test(v.id) && typeof v.name === "string" &&
    typeof v.provider === "string" && typeof v.routing === "string" && typeof v.is_active === "boolean";
}
function secureOrigin(value: unknown): string | null {
  if (typeof value !== "string" || !value) return null;
  try {
    const url = new URL(value);
    return url.protocol === "https:" && !url.username && !url.password && !url.search && !url.hash &&
      ["", "/", "/go", "/go/"].includes(url.pathname) ? url.origin : null;
  } catch { return null; }
}
function sourceMetadata(source: Row, path: unknown) {
  const origin = source.runtime === "go" ? secureOrigin(source.ingest_origin) :
    secureOrigin(process.env.HOOKSTRIDE_BACKEND_ORIGIN);
  // Never invent a public endpoint from preview data or from an unrecognized path.
  const ingestUrl = origin && path === managedIngestPath && typeof source.id === "string" && uuid.test(source.id)
    ? origin + "/ingest/v2/" + source.id + "/" : null;
  return {id:source.id,name:source.name,provider:source.provider,routing:source.routing,is_active:source.is_active,
    advanced_conditions:source.advanced_conditions === true,reference_path:source.reference_path,created_at:source.created_at,
    runtime:source.runtime,ingest_url:ingestUrl,
    accepted_24h:sourceMetric(source.accepted_24h),
    connected_destinations:sourceMetric(source.connected_destinations)};
}
function validRoute(v: unknown): v is Row {
  return record(v) && [v.id,v.source,v.endpoint].every(id=>typeof id === "string" && uuid.test(id)) &&
    typeof v.event_pattern === "string" && typeof v.is_active === "boolean";
}
async function ingressInventory(token:string, root:string, canManage:boolean, page:string, selection:SourceSelection) {
  const [sources, routes, destinations] = await Promise.all([
    read(token,root+"incoming/sources/?"+selection.params),
    read(token,root+"incoming/routes/?"+new URLSearchParams({limit:"100",offset:String((selection.routePage-1)*100)})),
    read(token,root+"destinations/?page="+page),
  ]);
  if (sources.status !== 200) return failure(sources.status);
  if (routes.status !== 200) return failure(routes.status);
  if (destinations.status !== 200) return failure(destinations.status);
  const a=sources.data, b=routes.data, d=destinations.data;
  if (!record(a) || !Array.isArray(a.sources) || !a.sources.every(validSource) ||
      !record(b) || !Array.isArray(b.routes) || !b.routes.every(validRoute) ||
      !record(d) || !Array.isArray(d.results) || !d.results.every(validDestination) ||
      !(d.next === null || typeof d.next === "string") || !(d.previous === null || typeof d.previous === "string")) return failure(502);
  const project=root.split("/")[4];
  if(!scopedSourceReceipt(a,project)||
    (record(a.connection_count_policy)?b.project_id!==project:b.project_id!==undefined&&b.project_id!==project))return failure(502);
  const sourcePagination=sourcePageMetadata(a,a.sources.length,selection);
  const routeOffset=(selection.routePage-1)*100;
  if(!sourcePagination||b.routes.length>100||
    (b.count!==undefined&&(!Number.isSafeInteger(b.count)||typeof b.count!=="number"||b.count<0||
    b.limit!==100||b.offset!==routeOffset||b.routes.length>Math.max(0,b.count-routeOffset))))return failure(502);
  const [createSource, createRoute, createConditions, renameSource] = await Promise.all([
    canManage && (a.source_creation_supported === undefined
      ? supportsMethod(token,root+"incoming/sources/","POST")
      : a.project_id === project && a.source_creation_supported === true),
    canManage && supportsMethod(token,root+"incoming/routes/","POST"),
    // Dedicated typed endpoint exists on backend-dev and main. Never fall back
    // to legacy incoming/routes/: older serializers can silently discard conditions.
    canManage && supportsMethod(token,root+"incoming/condition-routes/","POST"),
    canManage && !!a.sources[0] && supportsMethod(token,root+"incoming/sources/"+a.sources[0].id+"/","PATCH"),
  ]);
  // Only public metadata; signing credentials are never part of inventory.
  const sourceList = a.sources.map(src=>sourceMetadata(src,a.ingest_path));
  const routeList = b.routes.map(route=>({id:route.id,source:route.source,endpoint:route.endpoint,
    event_pattern:route.event_pattern,is_active:route.is_active,conditions:route.conditions,match_path:route.match_path,match_value:route.match_value}));
  return reply({sources:sourceList,routes:routeList,destinations:d.results.map(destinationMetadata),
    sourcePagination,routePagination:{page:selection.routePage,hasNext:typeof b.count==="number"&&b.count>routeOffset+b.routes.length,hasPrevious:selection.routePage>1},
    destinationPage:Number(page),hasNext:d.next!==null,hasPrevious:d.previous!==null,
    shopifyAvailable:!!secureOrigin(a.shopify_ingest_origin),
    nativeSetupProviders:createSource ? advertisedManagedProviders(a) : [],
    customSetupAvailable:createSource && a.go_custom_enabled === true && a.ingest_path === managedIngestPath,
    referenceSetupAvailable:createSource && a.go_custom_enabled === true && a.go_reference_enabled === true && a.ingest_path === managedIngestPath,
    capabilities:{createSource,createRoute,createConditions,renameSource,updateSecret:canManage,
      localPreview:canManage && !!previewEnvironment(process.env.HOOKSTRIDE_PUBLIC_API_ORIGIN,process.env.HOOKSTRIDE_BACKEND_ORIGIN),
      previewEnvironment:canManage ? previewEnvironment(process.env.HOOKSTRIDE_PUBLIC_API_ORIGIN,process.env.HOOKSTRIDE_BACKEND_ORIGIN) : null}});
}
function shortString(v:unknown, max:number): v is string {
  return typeof v === "string" && v.trim().length > 0 && v.length <= max;
}
function validConditions(value:unknown): boolean {
  if (!record(value) || Object.keys(value).sort().join(",") !== "mode,rules" ||
      !["all","any"].includes(String(value.mode)) || !Array.isArray(value.rules) ||
      value.rules.length < 1 || value.rules.length > 5 || JSON.stringify(value).length > 4096) return false;
  return value.rules.every(rule=>{
    if (!record(rule) || typeof rule.path !== "string" || rule.path.length>160 ||
      !/^[A-Za-z_][A-Za-z0-9_]*(\.[A-Za-z_][A-Za-z0-9_]*){0,7}$/.test(rule.path) ||
      rule.path.split(".").some(x=>["__proto__","constructor","prototype"].includes(x))) return false;
    if (rule.op === "exists") return Object.keys(rule).sort().join(",") === "op,path";
    const v=rule.value;
    return rule.op === "eq" && Object.keys(rule).sort().join(",") === "op,path,value" &&
      (v===null || typeof v==="boolean" || (typeof v==="string" && v.length<=255) ||
        (typeof v==="number" && Number.isFinite(v) && Math.abs(v)<=Number.MAX_SAFE_INTEGER));
  });
}
async function ingressMutation(token:string, body:Row) {
  const action=body.ingress_action, projectId=body.project_id;
  if (typeof projectId!=="string" || !uuid.test(projectId) ||
    !["create_source","rename_source","provider_secret","create_route","create_condition_route"].includes(String(action))) return failure(400);
  const common=["ingress_action","project_id"];
  const allowed=action==="create_source"?[...common,"name","provider","signing_secret","default_destination","routing","reference_path"]:
    action==="provider_secret"?[...common,"source_id","signing_secret"]:
    action==="rename_source"?[...common,"source_id","name"]:
    [...common,"source_id","destination_id","event_pattern",...(action==="create_condition_route"?["conditions"]:[])];
  if(Object.keys(body).some(k=>!allowed.includes(k)))return failure(400);
  const managedCreate=action==="create_source" && isManagedSourceProvider(body.provider);
  const customCreate=action==="create_source" && body.provider==="custom";
  const referenceCreate=customCreate && body.routing==="reference";
  if(action==="create_source"){
    if(!shortString(body.name,120)||typeof body.provider!=="string"||(!providers.includes(body.provider)&&!managedCreate))return failure(400);
    if(body.provider==="custom" && body.signing_secret!==undefined)return failure(400);
    if(body.provider!=="custom" && body.provider!=="stripe" && !shortString(body.signing_secret,255))return failure(400);
    if(body.signing_secret!==undefined && !shortString(body.signing_secret,255))return failure(400);
    if(["stripe","standard_webhooks"].includes(String(body.provider)) && body.signing_secret!==undefined && !String(body.signing_secret).startsWith("whsec_"))return failure(400);
    if(body.default_destination!==undefined && (typeof body.default_destination!=="string"||!uuid.test(body.default_destination)))return failure(400);
    if(body.routing!==undefined && body.routing!=="rules" && !referenceCreate)return failure(400);
    if(body.reference_path!==undefined && (!referenceCreate || typeof body.reference_path!=="string" ||
      body.reference_path.length>160 || (body.reference_path!=="" && !/^[A-Za-z_][A-Za-z0-9_]*(\.[A-Za-z_][A-Za-z0-9_]*)*$/.test(body.reference_path))))return failure(400);
    if(referenceCreate && body.default_destination!==undefined)return failure(400);
    if(!referenceCreate && (body.provider==="shopify" || managedCreate || customCreate) && !body.default_destination)return failure(400);
  } else {
    if(typeof body.source_id!=="string"||!uuid.test(body.source_id))return failure(400);
    if(action==="provider_secret" && !shortString(body.signing_secret,255))return failure(400);
    if(action==="rename_source" && !shortString(body.name,120))return failure(400);
    if((action==="create_route"||action==="create_condition_route") && (typeof body.destination_id!=="string"||!uuid.test(body.destination_id)||
       !shortString(body.event_pattern,160)))return failure(400);
    if(action==="create_condition_route"&&!validConditions(body.conditions))return reply({detail:"Use a valid all/any condition set with 1–5 equality or existence rules."},400);
  }
  const inventory=await read(token,"/control/v2/projects/?environment=production");
  const gate=environmentGate(inventory);
  if(gate)return gate;
  const projects=productionProjects(inventory.data);
  if(!projects)return failure(502);
  const project=projects.find(p=>p.id===projectId);
  if(!project)return failure(404);
  if(!["owner","admin","developer"].includes(String(project.role)))return failure(403);
  const root="/control/v2/projects/"+projectId+"/";
  const result=await read(token,action==="create_source"?root+"incoming/sources/?limit=1":sourceLookup(root,body.source_id));
  if(result.status!==200)return failure(result.status);
  if(!record(result.data)||!Array.isArray(result.data.sources)||!result.data.sources.every(validSource))return failure(502);
  if(!scopedSourceReceipt(result.data,projectId))return failure(502);
  const source=result.data.sources.find(v=>v.id===body.source_id);
  if(action!=="create_source"&&!source)return failure(404);
  if(managedCreate && !advertisedManagedProviders(result.data).includes(String(body.provider)))return failure(409);
  if(customCreate && (result.data.go_custom_enabled !== true || result.data.ingest_path !== managedIngestPath))return failure(409);
  if(referenceCreate && result.data.go_reference_enabled !== true)return failure(409);
  if(action==="create_source"&&body.provider==="shopify"&&!secureOrigin(result.data.shopify_ingest_origin))return failure(409);
  if(action==="provider_secret"&&(!source||source.provider==="custom"||(["stripe","standard_webhooks"].includes(String(source.provider))&&!String(body.signing_secret).startsWith("whsec_"))))return failure(400);
  if((action==="create_route"||action==="create_condition_route")&&
    (!source||source.routing!=="rules"||source.is_active!==true||
      (source.provider==="shopify"&&!["*","shopify.event"].includes(String(body.event_pattern)))||
      (action==="create_condition_route"&&source.advanced_conditions!==true)))return failure(409);
  const destination=action==="create_source"?body.default_destination:body.destination_id;
  if(typeof destination==="string"){
    const d=await read(token,root+"destinations/"+destination+"/");
    if(d.status!==200)return failure(d.status);
    if(!validDestination(d.data)||d.data.id!==destination||!d.data.is_active)return failure(409);
  }
  const path=root+(action==="create_source"?"incoming/sources/":action==="provider_secret"?"incoming/sources/"+body.source_id+"/secret/":
    action==="rename_source"?"incoming/sources/"+body.source_id+"/":
    action==="create_condition_route"?"incoming/condition-routes/":"incoming/routes/");
  const method=action==="rename_source"?"PATCH":"POST";
  if(!await supportsMethod(token,path,method))return failure(405);
  const payload=action==="create_source"?{name:String(body.name).trim(),provider:body.provider,routing:referenceCreate?"reference":"rules",
      ...(referenceCreate?{reference_path:body.reference_path??""}:{}),
      ...(body.signing_secret!==undefined?{signing_secret:body.signing_secret}:{}),
      ...(body.default_destination?{default_destination:body.default_destination}:{})}:
    action==="provider_secret"?{signing_secret:body.signing_secret}:
    action==="rename_source"?{name:String(body.name).trim()}:
    {source:body.source_id,endpoint:body.destination_id,event_pattern:String(body.event_pattern).trim(),
      ...(action==="create_condition_route"?{conditions:body.conditions}:{})};
  try{
    const response=await djangoFetch(path,{method,signal:AbortSignal.timeout(15000),body:JSON.stringify(payload)},token);
    if(response.status!==(["provider_secret","rename_source"].includes(String(action))?200:201))return failure(response.status);
    const data:unknown=await response.json();
    if(action==="provider_secret")return record(data)&&data.updated===true?reply({updated:true}):failure(502);
    if(action==="rename_source")return record(data)&&data.id===body.source_id&&data.name===String(body.name).trim()
      ?reply({id:data.id,name:data.name}):failure(502);
    if(!record(data)||typeof data.id!=="string"||!uuid.test(data.id))return failure(502);
    if(action==="create_source"){
      if(!validSource(data)||data.provider!==body.provider)return failure(502);
      if(data.provider==="custom"&&(typeof data.signing_secret!=="string"||!data.signing_secret))return failure(502);
      const metadata=sourceMetadata(data,result.data.ingest_path);
      if(referenceCreate && (metadata.runtime!=="go" || metadata.routing!=="reference" || metadata.is_active!==true || !metadata.ingest_url ||
        metadata.reference_path!==(body.reference_path??"") || data.default_route!=null))return failure(502);
      if(!referenceCreate && (managedCreate || customCreate) && (metadata.runtime!=="go" || metadata.routing!=="rules" || metadata.is_active!==true || !metadata.ingest_url ||
        !validRoute(data.default_route) || data.default_route.source!==data.id || data.default_route.endpoint!==body.default_destination ||
        data.default_route.event_pattern!=="*" || data.default_route.is_active!==true))return failure(502);
      return reply({source:metadata,...(data.provider==="custom"?{signing_secret:data.signing_secret}:{})},201);
    }
    if(action==="create_condition_route" && !validConditions(data.conditions)) return failure(502);
    return reply({id:data.id},201);
  }catch{return failure(503);}
}

function formatValid(v:unknown): v is string { return typeof v==="string" && ["envelope","raw","mapped"].includes(v); }
function mapPath(v:string,max:number) {
  return v.length<=160 && v.split(".").length<=max && v.split(".").every(part=>/^[A-Za-z_][A-Za-z0-9_]*$/.test(part)&&!["__proto__","prototype","constructor"].includes(part));
}
function fieldMapValid(format:unknown, value:unknown): boolean {
  if(!formatValid(format)||!record(value))return false;
  const entries=Object.entries(value);
  if(format!=="mapped")return entries.length===0;
  if(entries.length<1||entries.length>24||JSON.stringify(value).length>4096)return false;
  const keys=Object.keys(value);
  return entries.every(([target,source])=>mapPath(target,5)&&
    !keys.some(other=>other!==target&&(other.startsWith(target+".")||target.startsWith(other+".")))&&
    (typeof source==="string" ? mapPath(source,8)&&(["event.id","event.type","event.created_at"].includes(source)||(source==="payload"||source.startsWith("payload."))) :
      record(source)&&Object.keys(source).length===1&&"const" in source&&
      (source.const===null||typeof source.const==="boolean"||(typeof source.const==="string"&&source.const.length<=255)||
      (typeof source.const==="number"&&Number.isFinite(source.const)))));
}
async function contractAccess(token:string, projectId:string, destination:string, scopedInventory?: Awaited<ReturnType<typeof read>>) {
  const inventory=scopedInventory ?? await read(token,"/control/v2/projects/?environment=production");
  const gate=environmentGate(inventory);
  if(gate)return {error:gate};
  const projects=productionProjects(inventory.data);
  if(!projects)return {error:failure(502)};
  const project=projects.find(p=>p.id===projectId);
  if(!project)return {error:failure(404)};
  const root="/control/v2/projects/"+projectId+"/";
  const result=await read(token,root+"destinations/"+destination+"/");
  if(result.status!==200)return {error:failure(result.status)};
  if(!validDestination(result.data)||result.data.id!==destination)return {error:failure(502)};
  return {root, path:root+"destinations/"+destination+"/delivery/", canManage:["owner","admin","developer"].includes(String(project.role))};
}
function contractMetadata(data:unknown,destination:string,fieldMapJson:string) {
  if(!record(data)||data.endpoint!==destination||!formatValid(data.payload_format)||!record(data.field_map)||
     !["signed","bearer","api_key"].includes(String(data.auth_mode))||typeof data.credential_configured!=="boolean")return null;
  return {endpoint:data.endpoint,payload_format:data.payload_format,field_map:data.field_map,
    auth_mode:data.auth_mode,credential_configured:data.credential_configured,field_map_json:fieldMapJson};
}
async function deliveryContractRead(token:string,projectId:string,destination:string, inventory: Awaited<ReturnType<typeof read>>) {
  const access=await contractAccess(token,projectId,destination,inventory);
  if(access.error)return access.error;
  const data=await readContract(token,access.path!,destination);
  if(data.status!==200)return failure(data.status);
  const contract=data.contract;
  if(!contract)return failure(502);
  const [save,preview]=await Promise.all([access.canManage&&supportsMethod(token,access.path!,"POST"),
    access.canManage?read(token,access.root!+"delivery-preview/"):Promise.resolve({status:403,data:null})]);
  return reply({contract,canSave:!!save,canPreview:preview.status===200&&record(preview.data)&&preview.data.available===true});
}
async function deliveryContractMutation(token:string,body:Row) {
  const action=body.contract_action, project=body.project_id, destination=body.destination_id;
  if((action!=="save"&&action!=="preview")||typeof project!=="string"||!uuid.test(project)||typeof destination!=="string"||!uuid.test(destination))return failure(400);
  const allowed=["contract_action","project_id","destination_id","payload_format","field_map_json",...(action==="preview"?["event_type","payload_json"]:[])];
  let mapping:unknown;
  try { if(typeof body.field_map_json!=="string"||body.field_map_json.length>4096)return failure(400); mapping=JSON.parse(body.field_map_json); } catch{return failure(400);}
  if(Object.keys(body).some(k=>!allowed.includes(k))||!fieldMapValid(body.payload_format,mapping))
    return reply({detail:"Choose a valid format and bounded field map."},400);
  if(action==="preview"){
    if(!shortString(body.event_type,160)||typeof body.payload_json!=="string"||new TextEncoder().encode(body.payload_json).length>16384)return failure(400);
    try{JSON.parse(body.payload_json);}catch{return failure(400);}
  }
  const access=await contractAccess(token,project,destination);
  if(access.error)return access.error;
  if(!access.canManage)return failure(403);
  const current=await readContract(token,access.path!,destination);
  if(current.status!==200)return failure(current.status);
  if(!current.contract)return failure(502);
  const path=action==="save"?access.path!:access.root!+"delivery-preview/";
  if(action==="preview"){
    const available=await read(token,path);
    if(available.status!==200)return failure(available.status);
    if(!record(available.data)||available.data.available!==true)return failure(409);
  }
  if(!await supportsMethod(token,path,"POST"))return failure(405);
  // Do not send auth_mode or credential: transformation changes must preserve existing receiver auth.
  const payload='{"payload_format":'+JSON.stringify(body.payload_format)+',"field_map":'+body.field_map_json+
    (action==="preview"?',"event_type":'+JSON.stringify(body.event_type)+',"payload":'+body.payload_json:"")+ "}";
  if(new TextEncoder().encode(payload).length>24576)return failure(400);
  try{
    const response=await djangoFetch(path,{method:"POST",signal:AbortSignal.timeout(10000),body:payload},token);
    if(response.status!==200)return response.status===403?reply({detail:"This operation is unavailable for your current plan or role."},403):failure(response.status);
    const raw=await response.text();
    const data:unknown=JSON.parse(raw);
    if(action==="save"){
      const mapJson=rawObjectMember(raw,"field_map");
      const contract=mapJson===null?null:contractMetadata(data,destination,mapJson);
      return contract&&contract.payload_format===body.payload_format?reply({contract}):failure(502);
    }
    if(!record(data)||typeof data.body!=="string"||typeof data.bytes!=="number"||data.bytes<0||data.bytes>65536||
      new TextEncoder().encode(data.body).length!==data.bytes||data.payload_format!==body.payload_format)return failure(502);
    return reply({body:data.body,bytes:data.bytes,payload_format:data.payload_format});
  }catch{return failure(503);}
}

// Locate an exact top-level JSON value without reserializing its numeric tokens.
// JSON.parse validates syntax first; this scanner only identifies value boundaries.
function rawObjectMember(raw:string,key:string):string|null {
  let i=0;const ws=()=>{while(i<raw.length&&/\s/.test(raw[i]))i++;};
  const stringEnd=()=>{i++;while(i<raw.length){const ch=raw[i++];if(ch==="\\")i++;else if(ch==='"')return;}throw Error("Invalid JSON string");};
  const valueEnd=()=>{const start=i;if(raw[i]==='"'){stringEnd();return;}
    if(raw[i]==="{"||raw[i]==="["){let depth=0;do{const ch=raw[i];if(ch==='"'){stringEnd();continue;}if(ch==="{"||ch==="[")depth++;else if(ch==="}"||ch==="]")depth--;i++;}while(i<raw.length&&depth>0);return;}
    while(i<raw.length&&!/[\s,}\]]/.test(raw[i]))i++;if(start===i)throw Error("Invalid JSON value");};
  try{ws();if(raw[i++]!=="{")return null;ws();let found:string|null=null;
    while(raw[i]!=="}"&&i<raw.length){if(raw[i]!=='"')return null;const start=i;stringEnd();const name=JSON.parse(raw.slice(start,i));ws();if(raw[i++]!==":")return null;ws();const valueStart=i;valueEnd();
      if(name===key)found=raw.slice(valueStart,i);
      ws();if(raw[i]===","){i++;ws();}else if(raw[i]!=="}")return null;
    }return found;
  }catch{return null;}
}
async function readContract(token:string,path:string,destination:string){
  try{const response=await djangoFetch(path,{signal:AbortSignal.timeout(5000)},token);
    if(response.status!==200)return {status:response.status,contract:null};
    const raw=await response.text(), data:unknown=JSON.parse(raw), map=rawObjectMember(raw,"field_map");
    return {status:200,contract:map===null?null:contractMetadata(data,destination,map)};
  }catch{return {status:503,contract:null};}
}

function eventSummary(value:unknown) {
  if(!record(value)||typeof value.id!=="string"||!uuid.test(value.id)||
    typeof value.event_type!=="string"||!eventStates.some(status=>status===value.status)||!validCreditHold(value)||!pollingProgress(value))return null;
  const keys=["id","endpoint","destination_name","replayed_from","event_type","status","attempt_count","last_error",
    "next_attempt_at","created_at","delivered_at","idempotency_key","last_http_status","last_receiver_response_ms","origin","api_key_name","api_key_identifier","client_user_agent","auto_replayed_at","transport","polling","credit_hold_expires_at"];
  const hold=creditHoldStatus(value.status);
  const summary=Object.fromEntries(keys.filter(key=>Object.hasOwn(value,key) &&
    (!hold || !["last_http_status","last_receiver_response_ms"].includes(key))).map(key=>[key,value[key]]));
  if (typeof value.payload_preview === "string" && value.payload_preview.length <= 321 &&
      !hold)
    summary.payload_preview=value.payload_preview;
  return summary;
}
async function inspectorRead(token:string,projectId:string,section:string,query:URLSearchParams, inventory: Awaited<ReturnType<typeof read>>){
  if(inventory.status!==200)return failure(inventory.status);
  const projects=productionProjects(inventory.data);
  if(!projects)return failure(502);
  if(!projects.some(p=>p.id===projectId))return failure(404);
  const root="/control/v2/projects/"+projectId+"/events/";
  if(section==="event-detail"){
    const event=query.get("event");
    if(!event||!uuid.test(event)||query.size!==3||query.getAll("event").length!==1)return failure(400);
    try{
      const response=await djangoFetch(root+event+"/",{signal:AbortSignal.timeout(8000)},token);
      if(response.status!==200)return failure(response.status);
      const raw=await response.text(), data:unknown=JSON.parse(raw);
      if(!record(data)||data.id!==event||!Array.isArray(data.attempts)||!data.attempts.every(record)||
        ((data.transport==="polling"||creditHoldStatus(data.status))&&data.attempts.length!==0))return failure(502);
      const summary=eventSummary(data);
      if(!summary)return failure(502);
      const fields=["attempt_number","status_code","duration_ms","internal_pre_dispatch_ms","receiver_response_ms","due_wait_ms",
        "created_at","request_method","request_url","request_headers","request_body","response_headers","response_body","error","request_signing_protocol","observed_dns_ms","observed_connect_ms","observed_tls_ms"];
      const attempts=data.attempts.map(a=>Object.fromEntries(fields.filter(k=>Object.hasOwn(a,k)).map(k=>[k,a[k]])));
      // The backend's SafeEventDetail serializer already redacts payload and trace data.
      // Preserve the exact returned JSON for display instead of rounding numeric IDs.
      return reply({event:summary,endpoint_url:data.endpoint_url,payload_json:creditHoldStatus(data.status)?null:rawObjectMember(raw,"payload"),
        attempts,inbound:record(data.inbound)?Object.fromEntries(["message_id","source_id","source_name","provider","received_at","route_count"].filter(k=>Object.hasOwn(data.inbound as Row,k)).map(k=>[k,(data.inbound as Row)[k]])):null});
    }catch{return failure(503);}
  }
  if(section==="dead-letter"){
    // Do not let an older backend silently ignore the queue filter and return history.
    const page=query.get("page")??"1";
    if(query.get("queue")!=="dead-letter" || !/^[1-9]\d{0,5}$/.test(page) ||
      [...query.keys()].some(k=>!["section","project","queue","page"].includes(k)||query.getAll(k).length!==1))return failure(400);
    const result=await read(token,root+"?"+new URLSearchParams({queue:"dead-letter",page,page_size:"25"}));
    if(result.status!==200)return failure(result.status);
    const data=result.data;
    if(!record(data)||data.queue!=="dead-letter"||!Array.isArray(data.results)||
      data.results.length>25||typeof data.count!=="number"||!Number.isSafeInteger(data.count)||data.count<data.results.length||
      !(data.next===null||typeof data.next==="string")||!(data.previous===null||typeof data.previous==="string")||
      !data.results.every(item=>record(item)&&item.status==="failed"&&item.transport==="http"))return failure(502);
    const offset=(Number(page)-1)*25;
    if((Number(page)>1&&offset>=data.count)||data.results.length!==Math.min(25,Math.max(0,data.count-offset))||
      (data.next!==null)!==(data.count>offset+data.results.length)||
      (data.previous!==null)!==(Number(page)>1))return failure(502);
    const items=data.results.map(eventSummary);
    if(items.some(item=>item===null)||new Set(items.map(item=>item?.id)).size!==items.length)return failure(502);
    return reply({queue:"dead-letter",project:projectId,results:items,count:data.count,page:Number(page),
      hasNext:data.next!==null,hasPrevious:data.previous!==null});
  }
  const permitted=["section","project","page","q","status","origin","event_type","http_status","http_class","endpoint","from_date","to_date"];
  if([...query.keys()].some(k=>(!permitted.includes(k)&&k!=="page_size")||query.getAll(k).length!==1))return failure(400);
  const page=query.get("page")??"1";
  if(!/^[1-9]\d{0,5}$/.test(page))return failure(400);
  const pageSize=query.get("page_size")??"25";
  if(!["5","10","20","25","50","100"].includes(pageSize))return failure(400);
  const params=new URLSearchParams({page,page_size:pageSize});
  for(const key of permitted.slice(3)){
    const value=query.get(key);
    if(!value)continue;
    if(value.includes("\u0000")||value.length>(key==="event_type"?160:120))return failure(400);
    if(key==="status"&&!eventStates.some(status=>status===value))return failure(400);
    if(key==="origin"&&!["api","incoming","replay"].includes(value))return failure(400);
    if(key==="http_status"&&!/^[1-5]\d\d$/.test(value))return failure(400);
    if(key==="http_class"&&(!["2xx","5xx"].includes(value)||query.has("http_status")))return failure(400);
    if(key==="endpoint"&&!uuid.test(value))return failure(400);
    if((key==="from_date"||key==="to_date")&&!/^\d{4}-\d{2}-\d{2}$/.test(value))return failure(400);
    params.set(key,value);
  }
  const result=await read(token,root+"?"+params);
  if(result.status!==200)return failure(result.status);
  const data=result.data;
  if(!record(data)||!Array.isArray(data.results)||typeof data.count!=="number"||
    !Number.isSafeInteger(data.count)||data.count<0||!(data.next===null||typeof data.next==="string")||
    !(data.previous===null||typeof data.previous==="string"))return failure(502);
  if(data.results.length>Number(pageSize))return failure(502);
  const items=data.results.map(eventSummary);
  if(items.some(item=>item===null))return failure(502);
  return reply({results:items,count:data.count,page:Number(page),hasNext:data.next!==null,hasPrevious:data.previous!==null});
}

function validReferenceBinding(v:unknown):v is Row & {id:string;source:string;endpoint:string;reference:string} {
  return record(v)&&[v.id,v.source,v.endpoint].every(id=>typeof id==="string"&&uuid.test(id))&&typeof v.reference==="string";
}
function validRegistrationKey(v:unknown):v is Row & {id:string;source:string;endpoint:string;name:string;masked_key:string;is_active:boolean;expires_at:string} {
  return record(v)&&[v.id,v.source,v.endpoint].every(id=>typeof id==="string"&&uuid.test(id))&&
    typeof v.name==="string"&&typeof v.masked_key==="string"&&typeof v.is_active==="boolean"&&typeof v.expires_at==="string";
}
async function referenceAccess(token:string,projectId:string,scopedInventory?: Awaited<ReturnType<typeof read>>){
  const inventory=scopedInventory ?? await read(token,"/control/v2/projects/?environment=production");
  const gate=environmentGate(inventory);
  if(gate)return {error:gate};
  const projects=productionProjects(inventory.data);
  if(!projects)return {error:failure(502)};
  const project=projects.find(p=>p.id===projectId);
  if(!project)return {error:failure(404)};
  return {root:"/control/v2/projects/"+projectId+"/",canManage:["owner","admin","developer"].includes(String(project.role))};
}
async function referenceInventory(token:string,projectId:string,page:string,inventory: Awaited<ReturnType<typeof read>>,sourcePage:number){
  const access=await referenceAccess(token,projectId,inventory);
  if(access.error)return access.error;
  const root=access.root!;
  const [sourceResult,bindingResult,keyResult,destResult]=await Promise.all([
    read(token,root+"incoming/sources/?"+new URLSearchParams({routing:"reference",limit:"100",offset:String((sourcePage-1)*100),sort:"name"})),read(token,root+"incoming/bindings/"),
    read(token,root+"incoming/registration-keys/"),read(token,root+"destinations/?page="+page)]);
  for(const result of [sourceResult,bindingResult,keyResult,destResult])if(result.status!==200)return failure(result.status);
  const a=sourceResult.data,b=bindingResult.data,k=keyResult.data,d=destResult.data;
  if(!record(a)||!Array.isArray(a.sources)||!a.sources.every(validSource)||
     !record(b)||!Array.isArray(b.bindings)||!b.bindings.every(validReferenceBinding)||
     !record(k)||!Array.isArray(k.keys)||!k.keys.every(validRegistrationKey)||
     !record(d)||!Array.isArray(d.results)||!d.results.every(validDestination)||
     !(d.next===null||typeof d.next==="string")||!(d.previous===null||typeof d.previous==="string"))return failure(502);
  if(!scopedSourceReceipt(a,projectId))return failure(502);
  const selection={page:sourcePage,limit:100,routePage:1,params:new URLSearchParams()};
  const sourcePagination=sourcePageMetadata(a,a.sources.length,selection);
  if(!sourcePagination)return failure(502);
  const sources=a.sources.filter(src=>src.routing==="reference");
  const ids=new Set(sources.map(src=>src.id));
  const bindings=b.bindings.filter(item=>ids.has(item.source));
  const keys=k.keys.filter(item=>ids.has(item.source));
  const active=keys.find(item=>item.is_active===true);
  const [createBinding,createKey,revoke,rotate,deleteBinding]=await Promise.all([
    access.canManage&&supportsMethod(token,root+"incoming/bindings/","POST"),
    access.canManage&&supportsMethod(token,root+"incoming/registration-keys/","POST"),
    access.canManage&&!!active&&supportsMethod(token,root+"incoming/registration-keys/"+active.id+"/revoke/","POST"),
    access.canManage&&!!active&&supportsMethod(token,root+"incoming/registration-keys/"+active.id+"/rotate/","POST"),
    access.canManage&&!!b.bindings[0]&&supportsMethod(token,root+"incoming/bindings/"+b.bindings[0].id+"/","DELETE")]);
  return reply({sources:sources.map(src=>sourceMetadata(src,a.ingest_path)),sourcePagination,
    goReferenceAvailable:a.go_reference_enabled===true,
    bindings:bindings.map(item=>({id:item.id,source:item.source,endpoint:item.endpoint,reference:item.reference})),
    keys:keys.map(item=>({id:item.id,source:item.source,endpoint:item.endpoint,name:item.name,masked_key:item.masked_key,expires_at:item.expires_at,is_active:item.is_active})),
    bindingCapacity:b.capacity,keyCapacity:k.capacity,destinations:d.results.map(destinationMetadata),page:Number(page),
    hasNext:d.next!==null,hasPrevious:d.previous!==null,
    capabilities:{createBinding:!!createBinding,createKey:!!createKey,revoke:!!revoke,rotate:!!rotate,deleteBinding:!!deleteBinding}});
}
async function referenceMutation(token:string,body:Row){
  const action=body.reference_action,projectId=body.project_id;
  if(typeof projectId!=="string"||!uuid.test(projectId)||!["bind","issue","revoke","rotate","delete"].includes(String(action)))return failure(400);
  if(action==="delete")return deleteReferenceBinding(token,projectId,body);
  const keyAction=action==="revoke" || action==="rotate";
  const fields=["reference_action","project_id",...(keyAction?["key_id","confirmation_name",...(action==="rotate"?["expires_days"]:[])]:
    ["source_id","destination_id",...(action==="bind"?["reference"]:["name","expires_days"])])];
  if(Object.keys(body).some(k=>!fields.includes(k)))return failure(400);
  if(keyAction){
    if(typeof body.key_id!=="string"||!uuid.test(body.key_id)||!shortString(body.confirmation_name,120))return failure(400);
    if(action==="rotate"&&(typeof body.expires_days!=="number"||!Number.isInteger(body.expires_days)||body.expires_days<1||body.expires_days>365))return failure(400);
  }else{
    if(typeof body.source_id!=="string"||!uuid.test(body.source_id)||typeof body.destination_id!=="string"||!uuid.test(body.destination_id))return failure(400);
    if(action==="bind"&&!shortString(body.reference,255))return failure(400);
    if(action==="issue"&&(!shortString(body.name,120)||typeof body.expires_days!=="number"||!Number.isInteger(body.expires_days)||body.expires_days<1||body.expires_days>365))return failure(400);
  }
  const access=await referenceAccess(token,projectId);
  if(access.error)return access.error;if(!access.canManage)return failure(403);
  const root=access.root!;
  let path:string,payload:Row;
  if(keyAction){
    const inventory=await read(token,root+"incoming/registration-keys/");
    if(inventory.status!==200)return failure(inventory.status);
    if(!record(inventory.data)||!Array.isArray(inventory.data.keys)||!inventory.data.keys.every(validRegistrationKey))return failure(502);
    const key=inventory.data.keys.find(k=>k.id===body.key_id);
    if(!key)return failure(404);
    const sources=await read(token,sourceLookup(root,key.source));
    if(sources.status!==200)return failure(sources.status);
    if(!record(sources.data)||!Array.isArray(sources.data.sources)||!sources.data.sources.every(validSource))return failure(502);
    if(!scopedSourceReceipt(sources.data,projectId))return failure(502);
    if(!sources.data.sources.some(src=>src.id===key.source&&src.routing==="reference"))return failure(404);
    if(key.name!==body.confirmation_name||key.is_active!==true)return failure(409);
    path=root+"incoming/registration-keys/"+body.key_id+"/"+action+"/";
    payload=action==="rotate"?{expires_days:body.expires_days}:{};
  }else{
    const sources=await read(token,sourceLookup(root,body.source_id));
    if(sources.status!==200)return failure(sources.status);
    if(!record(sources.data)||!Array.isArray(sources.data.sources)||!sources.data.sources.every(validSource))return failure(502);
    if(!scopedSourceReceipt(sources.data,projectId))return failure(502);
    const source=sources.data.sources.find(src=>src.id===body.source_id&&src.routing==="reference"&&src.is_active===true);
    if(!source||(source.runtime==="go"&&sources.data.go_reference_enabled!==true))return failure(409);
    const endpoint=await read(token,root+"destinations/"+body.destination_id+"/");
    if(endpoint.status!==200)return failure(endpoint.status);
    if(!validDestination(endpoint.data)||endpoint.data.id!==body.destination_id||!endpoint.data.is_active||
      (source.runtime==="go"&&endpoint.data.transport!=="http"))return failure(409);
    path=root+(action==="bind"?"incoming/bindings/":"incoming/registration-keys/");
    payload={source:body.source_id,endpoint:body.destination_id,...(action==="bind"?{reference:body.reference}:{name:body.name,expires_days:body.expires_days})};
  }
  if(!await supportsMethod(token,path,"POST"))return failure(405);
  try{
    const response=await djangoFetch(path,{method:"POST",signal:AbortSignal.timeout(10000),body:JSON.stringify(payload)},token);
    if(!(action==="bind"?[200,201]:action==="revoke"?[200]:[201]).includes(response.status))return failure(response.status);
    const data:unknown=await response.json();
    if(!record(data))return failure(502);
    if(action==="revoke")return data.revoked===true?reply({revoked:true}):failure(502);
    if(typeof data.id!=="string"||!uuid.test(data.id))return failure(502);
    if(action==="bind")return typeof data.created==="boolean"?reply({id:data.id,created:data.created},response.status):failure(502);
    return typeof data.key==="string"&&data.key?reply({id:data.id,key:data.key},201):failure(502);
  }catch{return failure(503);}
}


async function deleteReferenceBinding(token:string,projectId:string,body:Row) {
  if(Object.keys(body).some(key=>!["reference_action","project_id","binding_id","confirmation_reference"].includes(key))||
     typeof body.binding_id!=="string"||!uuid.test(body.binding_id)||!shortString(body.confirmation_reference,255))return failure(400);
  const access=await referenceAccess(token,projectId);
  if(access.error)return access.error;
  if(!access.canManage)return failure(403);
  const root=access.root!;
  const list=await read(token,root+"incoming/bindings/");
  if(list.status!==200)return failure(list.status);
  if(!record(list.data)||!Array.isArray(list.data.bindings)||!list.data.bindings.every(validReferenceBinding))return failure(502);
  const expected=list.data.bindings.find(item=>item.id===body.binding_id);
  if(!expected)return failure(404);
  if(expected.reference!==body.confirmation_reference)return failure(409);
  const path=root+"incoming/bindings/"+body.binding_id+"/";
  if(!await supportsMethod(token,path,"DELETE"))return failure(405);
  try{
    const response=await djangoFetch(path,{method:"DELETE",signal:AbortSignal.timeout(10000)},token);
    return response.status===204?reply({deleted:true}):failure(response.status);
  }catch{return failure(503);}
}
