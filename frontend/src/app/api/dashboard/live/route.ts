import { NextRequest, NextResponse } from "next/server";
import { djangoFetch } from "@/lib/backend";
import { readDeliveryMetrics } from "@/lib/delivery-metrics";
import { sessionToken, validRequestOrigin, SESSION_COOKIE, MFA_COOKIE } from "@/lib/session";

const headers = { "Cache-Control": "private, no-store" };
const uuid = /^[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$/i;
type Row = Record<string, unknown>;
const record = (v: unknown): v is Row => !!v && typeof v === "object" && !Array.isArray(v);
const reply = (data: unknown, status = 200) => NextResponse.json(data, { status, headers });
const failure = (status: number) => reply({ detail: status === 401 ? "Session expired. Sign in again." : status === 403 ? "Permission denied." : status === 404 ? "Resource unavailable." : status === 405 ? "This backend operation is not available." : "Backend request failed." }, [400, 401, 403, 404, 405, 409, 429].includes(status) ? status : 503);

async function read(token: string, path: string) {
  try {
    const response = await djangoFetch(path, { signal: AbortSignal.timeout(5000) }, token);
    return { status: response.status, data: await response.json().catch(() => null) as unknown, keyEdit: response.headers.get("X-Hookstride-API-Key-Edit") === "1" };
  } catch { return { status: 503, data: null }; }
}
function productionProjects(value: unknown): Row[] | null {
  if (!Array.isArray(value) || !value.every(p => record(p) &&
    typeof p.id === "string" && uuid.test(p.id) && typeof p.account_id === "string" &&
    uuid.test(p.account_id) && typeof p.name === "string" && typeof p.slug === "string" &&
    p.environment === "production" && p.is_active === true)) return null;
  return value;
}

// An invalid environment must be rejected by the deployed backend. A legacy
// backend silently ignores this query parameter, so even an empty list alone
// is not sufficient evidence that environment-qualified writes are supported.
async function environmentGate(token: string) {
  const probe = await read(token, "/control/v2/projects/?environment=hookstride_invalid_environment");
  if (probe.status === 400 && record(probe.data) && Array.isArray(probe.data.environment)) return null;
  if ([401, 403, 429, 503].includes(probe.status)) return failure(probe.status);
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
  const gate = await environmentGate(token);
  if (gate) return gate;
  const query = request.nextUrl.searchParams;
  const section = query.get("section");
  const projectId = query.get("project");
  if (section === "workspace") {
    const accountId=query.get("account");
    if(!accountId||!uuid.test(accountId)||query.size!==2||query.getAll("section").length!==1||query.getAll("account").length!==1)return failure(400);
    return workspaceInventory(token,accountId);
  }
  if (section === "reference-routing") {
    const page=query.get("page")??"1";
    if(!projectId||!uuid.test(projectId)||!/^[1-9]\d{0,3}$/.test(page)||[...query.keys()].some(k=>!["section","project","page"].includes(k)||query.getAll(k).length!==1))return failure(400);
    return referenceInventory(token,projectId,page);
  }
  if (section === "logs" || section === "event-detail") {
    if(!projectId||!uuid.test(projectId)||query.getAll("project").length!==1||query.getAll("section").length!==1)return failure(400);
    return inspectorRead(token,projectId,section,query);
  }
  if (section === "delivery-contract") {
    const destination = query.get("destination");
    if (!projectId || !uuid.test(projectId) || !destination || !uuid.test(destination) || query.size !== 3 ||
      ["section","project","destination"].some(k=>query.getAll(k).length!==1)) return failure(400);
    return deliveryContractRead(token, projectId, destination);
  }
  if (!section && !projectId && query.size === 0) {
    const [profile, inventory] = await Promise.all([
      read(token, "/control/v2/me/"),
      read(token, "/control/v2/projects/?environment=production"),
    ]);
    if (profile.status !== 200) return failure(profile.status);
    if (inventory.status !== 200) return failure(inventory.status);
    const projects = productionProjects(inventory.data);
    if (!record(profile.data) || !record(profile.data.user) ||
      typeof profile.data.user.email !== "string" || !Array.isArray(profile.data.memberships) ||
      !profile.data.memberships.every(m => record(m) && typeof m.account_id === "string" && uuid.test(m.account_id)) ||
      !projects || !projects.every(p => (profile.data as Row).memberships instanceof Array &&
        ((profile.data as Row).memberships as Row[]).some(m => m.account_id === p.account_id)))
      return failure(502);
    const { user, memberships } = profile.data;
    const ownerProject = projects.find(p => p.role === "owner");
    const [create, deletion, workspaceCreate] = await Promise.all([
      supportsMethod(token, "/control/v2/projects/", "POST"),
      ownerProject ? supportsMethod(token, "/control/v2/projects/" + ownerProject.id + "/", "DELETE") : false,
      !memberships.some(m=>record(m)&&m.role==="owner") && supportsMethod(token,"/control/v2/workspaces/","POST"),
    ]);
    return reply({ user, memberships, projects, capabilities: { create, deletion, workspaceCreate:!!workspaceCreate } });
  }
  const page = query.get("page");
  if ((page !== null && (!["destinations", "sources", "routing"].includes(section ?? "") || !/^[1-9]\d{0,3}$/.test(page) || query.getAll("page").length !== 1)) ||
      !projectId || !uuid.test(projectId) || !section ||
      !["overview", "billing", "logs", "destinations", "security", "sources", "routing"].includes(section) ||
      query.getAll("section").length !== 1 || query.getAll("project").length !== 1 || query.size !== (page === null ? 2 : 3))
    return failure(400);
  // Reject arbitrary or cross-environment IDs before accessing the selected resource.
  const inventory = await read(token, "/control/v2/projects/?environment=production");
  if (inventory.status !== 200) return failure(inventory.status);
  const projects = productionProjects(inventory.data);
  if (!projects) return failure(502);
  if (!projects.some(p => p.id === projectId)) return failure(404);
  const root = "/control/v2/projects/" + projectId + "/";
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
    return reply({ keys: list, catalog: catalog.status === 200 ? catalog.data : null, canManage, create, edit: !!edit, remove: !!remove });
  }
  if (section === "sources" || section === "routing") {
    return ingressInventory(token, root, projects.some(p => p.id === projectId && ["owner", "admin", "developer"].includes(String(p.role))), page ?? "1");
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
    const [create, edit, remove, rotate] = await Promise.all([
      canManage && supportsMethod(token, root + "destinations/", "POST"),
      canManage && first && supportsMethod(token, root + "destinations/" + first.id + "/", "PATCH"),
      canManage && first && supportsMethod(token, root + "destinations/" + first.id + "/", "DELETE"),
      canManage && first && supportsMethod(token, root + "destinations/" + first.id + "/rotate-secret/", "POST"),
    ]);
    return reply({ results: payload.results.map(destinationMetadata), count: payload.count,
      hasNext: payload.next !== null, hasPrevious: payload.previous !== null, page: Number(page ?? "1"),
      capabilities: {create: !!create, edit: !!edit, remove: !!remove, rotate: !!rotate} });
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
  if (record(body) && typeof body.destination_action === "string") return destinationMutation(token, body);
  if (record(body) && typeof body.ingress_action === "string") return ingressMutation(token, body);
  if (record(body) && typeof body.workspace_action === "string") return workspaceMutation(token,body);
  if (record(body) && typeof body.reference_action === "string") return referenceMutation(token,body);
  if (record(body) && typeof body.contract_action === "string") return deliveryContractMutation(token, body);
  if (!record(body) || typeof body.account_id !== "string" || !uuid.test(body.account_id) ||
    typeof body.name !== "string" || !body.name.trim() || body.name.trim().length > 120 ||
    Object.keys(body).some(k => k !== "account_id" && k !== "name")) return failure(400);
  const gate = await environmentGate(token);
  if (gate) return gate;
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
  const gate = await environmentGate(token);
  if (gate) return gate;
  const inventory = await read(token, "/control/v2/projects/?environment=production");
  if (inventory.status !== 200) return failure(inventory.status);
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
  const allowed = action === "create" ? ["key_action", "project_id", "name", "expires_days"] :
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
  const gate = await environmentGate(token);
  if (gate) return gate;
  const inventory = await read(token, "/control/v2/projects/?environment=production");
  if (inventory.status !== 200) return failure(inventory.status);
  const projects = productionProjects(inventory.data);
  if (!projects) return failure(502);
  const project = projects.find(p => p.id === projectId);
  if (!project) return failure(404);
  if (!["owner", "admin", "developer"].includes(String(project.role))) return failure(403);
  const root = "/control/v2/projects/" + projectId + "/api-keys/";
  if (action !== "create") {
    const keys = await read(token, root);
    if (keys.status !== 200) return failure(keys.status);
    if (!Array.isArray(keys.data)) return failure(502);
    const key = keys.data.find(k => record(k) && k.id === keyId);
    if (!record(key)) return failure(404);
    if (action === "edit" && (keys.keyEdit !== true || key.is_active !== true || key.revoked_at || (typeof key.expires_at === "string" && Date.parse(key.expires_at) <= Date.now()))) return failure(409);
    if (action === "delete" && key.name !== body.confirmation_name) return failure(400);
    if (action === "rotate" && key.scopes !== null) return reply({detail:"Only explicitly standard project keys can be rotated by this integration."}, 409);
  }
  const path = action === "create" ? root : root + keyId + (action === "rotate" ? "/rotate/" : action === "delete" ? "/delete/" : "/");
  const method = action === "revoke" ? "DELETE" : action === "edit" ? "PATCH" : "POST";
  if (!await supportsMethod(token, path, method)) return failure(405);
  try {
    const response = await djangoFetch(path, {
      method, signal: AbortSignal.timeout(10000),
      ...(action === "create" ? {body: JSON.stringify({name: (body.name as string).trim(), expires_days: body.expires_days})} :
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
        !uuid.test(issued.api_key.id)) return failure(502);
    // One-time response only; never forward arbitrary upstream fields.
    return reply({ key: issued.key, id: issued.api_key.id }, 201);
  } catch { return failure(503); }
}

function validDestination(value: unknown): value is Row & {id: string; name: string; url: string; is_active: boolean} {
  return record(value) && typeof value.id === "string" && uuid.test(value.id) &&
    typeof value.name === "string" && typeof value.url === "string" && typeof value.is_active === "boolean";
}
function destinationMetadata(value: Row) {
  return { id: value.id, name: value.name, url: value.url, is_active: value.is_active,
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
async function destinationMutation(token: string, body: Row) {
  const action = body.destination_action;
  const projectId = body.project_id;
  if (typeof projectId !== "string" || !uuid.test(projectId) ||
      !["create", "edit", "status", "auto_replay", "delete", "rotate"].includes(String(action))) return failure(400);
  const common = ["destination_action", "project_id"];
  const allowed = action === "create" ? [...common, "name", "url"] :
    [...common, "destination_id", ...(action === "edit" ? ["name", "url"] :
      action === "status" ? ["is_active"] : action === "auto_replay" ? ["auto_replay_enabled"] :
      action === "delete" ? ["confirmation_name"] : [])];
  if (Object.keys(body).some(k => !allowed.includes(k))) return failure(400);
  const id = body.destination_id;
  if (action !== "create" && (typeof id !== "string" || !uuid.test(id))) return failure(400);
  if ((action === "create" || action === "edit") &&
      (typeof body.name !== "string" || !body.name.trim() || body.name.trim().length > 120 || !destinationUrl(body.url)))
    return reply({detail:"A name and valid HTTPS receiver URL are required."}, 400);
  if (action === "status" && typeof body.is_active !== "boolean") return failure(400);
  if (action === "auto_replay" && typeof body.auto_replay_enabled !== "boolean") return failure(400);
  if (action === "delete" && typeof body.confirmation_name !== "string") return failure(400);
  const gate = await environmentGate(token);
  if (gate) return gate;
  const inventory = await read(token, "/control/v2/projects/?environment=production");
  if (inventory.status !== 200) return failure(inventory.status);
  const projects = productionProjects(inventory.data);
  if (!projects) return failure(502);
  const project = projects.find(p => p.id === projectId);
  if (!project) return failure(404);
  if (!["owner", "admin", "developer"].includes(String(project.role))) return failure(403);
  const root = "/control/v2/projects/" + projectId + "/destinations/";
  const detail = root + id + "/";
  if (action !== "create") {
    const existing = await read(token, detail);
    if (existing.status !== 200) return failure(existing.status);
    if (!validDestination(existing.data) || existing.data.id !== id) return failure(502);
    if (action === "delete" && body.confirmation_name !== existing.data.name) return failure(400);
    if (action === "auto_replay" && existing.data.auto_replay_available !== true) return reply({detail:"Automatic replay is unavailable for this destination."}, 409);
  }
  const path = action === "create" ? root : action === "rotate" ? detail + "rotate-secret/" : detail;
  const method = action === "create" || action === "rotate" ? "POST" : action === "delete" ? "DELETE" : "PATCH";
  if (!await supportsMethod(token, path, method)) return failure(405);
  const payload = action === "create" || action === "edit" ? {name: (body.name as string).trim(), url: body.url} :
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
      if (!record(data) || !validDestination(data.destination) ||
          typeof data.signing_secret !== "string" || !data.signing_secret) return failure(502);
      return reply({destination: destinationMetadata(data.destination), signing_secret: data.signing_secret}, 201);
    }
    if (action === "rotate") {
      if (!record(data) || data.endpoint !== id || typeof data.signing_secret !== "string" || !data.signing_secret) return failure(502);
      return reply({id, signing_secret: data.signing_secret});
    }
    if (!validDestination(data) || data.id !== id) return failure(502);
    return reply({destination: destinationMetadata(data)});
  } catch { return failure(503); }
}

const providers = ["custom", "paystack", "github", "stripe", "shopify"];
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
  const ingestUrl = origin && path === "/ingest/v2/<source_id>/" && typeof source.id === "string" && uuid.test(source.id)
    ? origin + "/ingest/v2/" + source.id + "/" : null;
  return {id:source.id,name:source.name,provider:source.provider,routing:source.routing,is_active:source.is_active,
    advanced_conditions:source.advanced_conditions === true,reference_path:source.reference_path,created_at:source.created_at,
    runtime:source.runtime,ingest_url:ingestUrl};
}
function validRoute(v: unknown): v is Row {
  return record(v) && [v.id,v.source,v.endpoint].every(id=>typeof id === "string" && uuid.test(id)) &&
    typeof v.event_pattern === "string" && typeof v.is_active === "boolean";
}
async function ingressInventory(token:string, root:string, canManage:boolean, page:string) {
  const [sources, routes, destinations] = await Promise.all([
    read(token,root+"incoming/sources/"),read(token,root+"incoming/routes/"),read(token,root+"destinations/?page="+page),
  ]);
  if (sources.status !== 200) return failure(sources.status);
  if (routes.status !== 200) return failure(routes.status);
  if (destinations.status !== 200) return failure(destinations.status);
  const a=sources.data, b=routes.data, d=destinations.data;
  if (!record(a) || !Array.isArray(a.sources) || !a.sources.every(validSource) ||
      !record(b) || !Array.isArray(b.routes) || !b.routes.every(validRoute) ||
      !record(d) || !Array.isArray(d.results) || !d.results.every(validDestination) ||
      !(d.next === null || typeof d.next === "string") || !(d.previous === null || typeof d.previous === "string")) return failure(502);
  const [createSource, createRoute, createConditions] = await Promise.all([
    canManage && supportsMethod(token,root+"incoming/sources/","POST"),
    canManage && supportsMethod(token,root+"incoming/routes/","POST"),
    // Dedicated typed endpoint exists on backend-dev and main. Never fall back
    // to legacy incoming/routes/: older serializers can silently discard conditions.
    canManage && supportsMethod(token,root+"incoming/condition-routes/","POST"),
  ]);
  // Only public metadata; signing credentials are never part of inventory.
  const sourceList = a.sources.map(src=>sourceMetadata(src,a.ingest_path));
  const routeList = b.routes.map(route=>({id:route.id,source:route.source,endpoint:route.endpoint,
    event_pattern:route.event_pattern,is_active:route.is_active,conditions:route.conditions,match_path:route.match_path,match_value:route.match_value}));
  return reply({sources:sourceList,routes:routeList,destinations:d.results.map(destinationMetadata),
    destinationPage:Number(page),hasNext:d.next!==null,hasPrevious:d.previous!==null,
    shopifyAvailable:!!secureOrigin(a.shopify_ingest_origin),
    capabilities:{createSource,createRoute,createConditions,updateSecret:canManage}});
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
    !["create_source","provider_secret","create_route","create_condition_route"].includes(String(action))) return failure(400);
  const common=["ingress_action","project_id"];
  const allowed=action==="create_source"?[...common,"name","provider","signing_secret","default_destination"]:
    action==="provider_secret"?[...common,"source_id","signing_secret"]:
    [...common,"source_id","destination_id","event_pattern",...(action==="create_condition_route"?["conditions"]:[])];
  if(Object.keys(body).some(k=>!allowed.includes(k)))return failure(400);
  if(action==="create_source"){
    if(!shortString(body.name,120)||typeof body.provider!=="string"||!providers.includes(body.provider))return failure(400);
    if(body.provider==="custom" && body.signing_secret!==undefined)return failure(400);
    if(body.provider!=="custom" && body.provider!=="stripe" && !shortString(body.signing_secret,255))return failure(400);
    if(body.signing_secret!==undefined && !shortString(body.signing_secret,255))return failure(400);
    if(body.provider==="stripe" && body.signing_secret!==undefined && !String(body.signing_secret).startsWith("whsec_"))return failure(400);
    if(body.default_destination!==undefined && (typeof body.default_destination!=="string"||!uuid.test(body.default_destination)))return failure(400);
    if(body.provider==="shopify" && !body.default_destination)return failure(400);
  } else {
    if(typeof body.source_id!=="string"||!uuid.test(body.source_id))return failure(400);
    if(action==="provider_secret" && !shortString(body.signing_secret,255))return failure(400);
    if(action!=="provider_secret" && (typeof body.destination_id!=="string"||!uuid.test(body.destination_id)||
       !shortString(body.event_pattern,160)))return failure(400);
    if(action==="create_condition_route"&&!validConditions(body.conditions))return reply({detail:"Use a valid all/any condition set with 1–5 equality or existence rules."},400);
  }
  const gate=await environmentGate(token);
  if(gate)return gate;
  const inventory=await read(token,"/control/v2/projects/?environment=production");
  if(inventory.status!==200)return failure(inventory.status);
  const projects=productionProjects(inventory.data);
  if(!projects)return failure(502);
  const project=projects.find(p=>p.id===projectId);
  if(!project)return failure(404);
  if(!["owner","admin","developer"].includes(String(project.role)))return failure(403);
  const root="/control/v2/projects/"+projectId+"/";
  const result=await read(token,root+"incoming/sources/");
  if(result.status!==200)return failure(result.status);
  if(!record(result.data)||!Array.isArray(result.data.sources)||!result.data.sources.every(validSource))return failure(502);
  const source=result.data.sources.find(v=>v.id===body.source_id);
  if(action!=="create_source"&&!source)return failure(404);
  if(action==="create_source"&&body.provider==="shopify"&&!secureOrigin(result.data.shopify_ingest_origin))return failure(409);
  if(action==="provider_secret"&&(!source||source.provider==="custom"||(source.provider==="stripe"&&!String(body.signing_secret).startsWith("whsec_"))))return failure(400);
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
    action==="create_condition_route"?"incoming/condition-routes/":"incoming/routes/");
  if(!await supportsMethod(token,path,"POST"))return failure(405);
  const payload=action==="create_source"?{name:String(body.name).trim(),provider:body.provider,routing:"rules",
      ...(body.signing_secret!==undefined?{signing_secret:body.signing_secret}:{}),
      ...(body.default_destination?{default_destination:body.default_destination}:{})}:
    action==="provider_secret"?{signing_secret:body.signing_secret}:
    {source:body.source_id,endpoint:body.destination_id,event_pattern:String(body.event_pattern).trim(),
      ...(action==="create_condition_route"?{conditions:body.conditions}:{})};
  try{
    const response=await djangoFetch(path,{method:"POST",signal:AbortSignal.timeout(15000),body:JSON.stringify(payload)},token);
    if(response.status!==(action==="provider_secret"?200:201))return failure(response.status);
    const data:unknown=await response.json();
    if(action==="provider_secret")return record(data)&&data.updated===true?reply({updated:true}):failure(502);
    if(!record(data)||typeof data.id!=="string"||!uuid.test(data.id))return failure(502);
    if(action==="create_source"){
      if(!validSource(data)||data.provider!==body.provider)return failure(502);
      if(data.provider==="custom"&&(typeof data.signing_secret!=="string"||!data.signing_secret))return failure(502);
      return reply({source:sourceMetadata(data,result.data.ingest_path),...(data.provider==="custom"?{signing_secret:data.signing_secret}:{})},201);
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
async function contractAccess(token:string, projectId:string, destination:string) {
  const inventory=await read(token,"/control/v2/projects/?environment=production");
  if(inventory.status!==200)return {error:failure(inventory.status)};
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
async function deliveryContractRead(token:string,projectId:string,destination:string) {
  const access=await contractAccess(token,projectId,destination);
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
  const gate=await environmentGate(token);
  if(gate)return gate;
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

const eventStates=["pending","delivering","delivered","failed"];
function eventSummary(value:unknown) {
  if(!record(value)||typeof value.id!=="string"||!uuid.test(value.id)||
    typeof value.event_type!=="string"||!eventStates.includes(String(value.status)))return null;
  const keys=["id","endpoint","destination_name","replayed_from","event_type","status","attempt_count","last_error",
    "next_attempt_at","created_at","delivered_at","origin","api_key_name","api_key_identifier","client_user_agent","auto_replayed_at"];
  return Object.fromEntries(keys.filter(key=>Object.hasOwn(value,key)).map(key=>[key,value[key]]));
}
async function inspectorRead(token:string,projectId:string,section:string,query:URLSearchParams){
  const inventory=await read(token,"/control/v2/projects/?environment=production");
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
      if(!record(data)||data.id!==event||!Array.isArray(data.attempts)||!data.attempts.every(record))return failure(502);
      const summary=eventSummary(data);
      if(!summary)return failure(502);
      const fields=["attempt_number","status_code","duration_ms","internal_pre_dispatch_ms","receiver_response_ms","due_wait_ms",
        "created_at","request_method","request_url","request_headers","request_body","response_headers","response_body","error"];
      const attempts=data.attempts.map(a=>Object.fromEntries(fields.filter(k=>Object.hasOwn(a,k)).map(k=>[k,a[k]])));
      // The backend's SafeEventDetail serializer already redacts payload and trace data.
      // Preserve the exact returned JSON for display instead of rounding numeric IDs.
      return reply({event:summary,endpoint_url:data.endpoint_url,payload_json:rawObjectMember(raw,"payload"),
        attempts,inbound:record(data.inbound)?Object.fromEntries(["message_id","source_name","provider","received_at","route_count"].filter(k=>Object.hasOwn(data.inbound as Row,k)).map(k=>[k,(data.inbound as Row)[k]])):null});
    }catch{return failure(503);}
  }
  const permitted=["section","project","page","q","status","origin","event_type","http_status","from_date","to_date"];
  if([...query.keys()].some(k=>!permitted.includes(k)||query.getAll(k).length!==1))return failure(400);
  const page=query.get("page")??"1";
  if(!/^[1-9]\d{0,5}$/.test(page))return failure(400);
  const params=new URLSearchParams({page,page_size:"25"});
  for(const key of permitted.slice(3)){
    const value=query.get(key);
    if(!value)continue;
    if(value.includes("\u0000")||value.length>(key==="event_type"?160:120))return failure(400);
    if(key==="status"&&!eventStates.includes(value))return failure(400);
    if(key==="origin"&&!["api","incoming","replay"].includes(value))return failure(400);
    if(key==="http_status"&&!/^[1-5]\d\d$/.test(value))return failure(400);
    if((key==="from_date"||key==="to_date")&&!/^\d{4}-\d{2}-\d{2}$/.test(value))return failure(400);
    params.set(key,value);
  }
  const result=await read(token,root+"?"+params);
  if(result.status!==200)return failure(result.status);
  const data=result.data;
  if(!record(data)||!Array.isArray(data.results)||typeof data.count!=="number"||
    !Number.isSafeInteger(data.count)||data.count<0||!(data.next===null||typeof data.next==="string")||
    !(data.previous===null||typeof data.previous==="string"))return failure(502);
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
async function referenceAccess(token:string,projectId:string){
  const inventory=await read(token,"/control/v2/projects/?environment=production");
  if(inventory.status!==200)return {error:failure(inventory.status)};
  const projects=productionProjects(inventory.data);
  if(!projects)return {error:failure(502)};
  const project=projects.find(p=>p.id===projectId);
  if(!project)return {error:failure(404)};
  return {root:"/control/v2/projects/"+projectId+"/",canManage:["owner","admin","developer"].includes(String(project.role))};
}
async function referenceInventory(token:string,projectId:string,page:string){
  const access=await referenceAccess(token,projectId);
  if(access.error)return access.error;
  const root=access.root!;
  const [sourceResult,bindingResult,keyResult,destResult]=await Promise.all([
    read(token,root+"incoming/sources/"),read(token,root+"incoming/bindings/"),
    read(token,root+"incoming/registration-keys/"),read(token,root+"destinations/?page="+page)]);
  for(const result of [sourceResult,bindingResult,keyResult,destResult])if(result.status!==200)return failure(result.status);
  const a=sourceResult.data,b=bindingResult.data,k=keyResult.data,d=destResult.data;
  if(!record(a)||!Array.isArray(a.sources)||!a.sources.every(validSource)||
     !record(b)||!Array.isArray(b.bindings)||!b.bindings.every(validReferenceBinding)||
     !record(k)||!Array.isArray(k.keys)||!k.keys.every(validRegistrationKey)||
     !record(d)||!Array.isArray(d.results)||!d.results.every(validDestination)||
     !(d.next===null||typeof d.next==="string")||!(d.previous===null||typeof d.previous==="string"))return failure(502);
  const sources=a.sources.filter(src=>src.routing==="reference");
  const ids=new Set(sources.map(src=>src.id));
  if(b.bindings.some(item=>!ids.has(item.source))||k.keys.some(item=>!ids.has(item.source)))return failure(502);
  const active=k.keys.find(item=>item.is_active===true);
  const [createBinding,createKey,revoke]=await Promise.all([
    access.canManage&&supportsMethod(token,root+"incoming/bindings/","POST"),
    access.canManage&&supportsMethod(token,root+"incoming/registration-keys/","POST"),
    access.canManage&&!!active&&supportsMethod(token,root+"incoming/registration-keys/"+active.id+"/revoke/","POST")]);
  return reply({sources:sources.map(src=>sourceMetadata(src,a.ingest_path)),
    bindings:b.bindings.map(item=>({id:item.id,source:item.source,endpoint:item.endpoint,reference:item.reference})),
    keys:k.keys.map(item=>({id:item.id,source:item.source,endpoint:item.endpoint,name:item.name,masked_key:item.masked_key,expires_at:item.expires_at,is_active:item.is_active})),
    bindingCapacity:b.capacity,keyCapacity:k.capacity,destinations:d.results.map(destinationMetadata),page:Number(page),
    hasNext:d.next!==null,hasPrevious:d.previous!==null,
    capabilities:{createBinding:!!createBinding,createKey:!!createKey,revoke:!!revoke}});
}
async function referenceMutation(token:string,body:Row){
  const action=body.reference_action,projectId=body.project_id;
  if(typeof projectId!=="string"||!uuid.test(projectId)||!["bind","issue","revoke"].includes(String(action)))return failure(400);
  const fields=["reference_action","project_id",...(action==="revoke"?["key_id","confirmation_name"]:
    ["source_id","destination_id",...(action==="bind"?["reference"]:["name","expires_days"])])];
  if(Object.keys(body).some(k=>!fields.includes(k)))return failure(400);
  if(action==="revoke"){
    if(typeof body.key_id!=="string"||!uuid.test(body.key_id)||!shortString(body.confirmation_name,120))return failure(400);
  }else{
    if(typeof body.source_id!=="string"||!uuid.test(body.source_id)||typeof body.destination_id!=="string"||!uuid.test(body.destination_id))return failure(400);
    if(action==="bind"&&!shortString(body.reference,255))return failure(400);
    if(action==="issue"&&(!shortString(body.name,120)||typeof body.expires_days!=="number"||!Number.isInteger(body.expires_days)||body.expires_days<1||body.expires_days>365))return failure(400);
  }
  const gate=await environmentGate(token);if(gate)return gate;
  const access=await referenceAccess(token,projectId);
  if(access.error)return access.error;if(!access.canManage)return failure(403);
  const root=access.root!;
  const sources=await read(token,root+"incoming/sources/");
  if(sources.status!==200)return failure(sources.status);
  if(!record(sources.data)||!Array.isArray(sources.data.sources)||!sources.data.sources.every(validSource))return failure(502);
  let path:string,payload:Row;
  if(action==="revoke"){
    const inventory=await read(token,root+"incoming/registration-keys/");
    if(inventory.status!==200)return failure(inventory.status);
    if(!record(inventory.data)||!Array.isArray(inventory.data.keys)||!inventory.data.keys.every(validRegistrationKey))return failure(502);
    const key=inventory.data.keys.find(k=>k.id===body.key_id);
    if(!key||!sources.data.sources.some(src=>src.id===key.source&&src.routing==="reference"))return failure(404);
    if(key.name!==body.confirmation_name||key.is_active!==true)return failure(409);
    path=root+"incoming/registration-keys/"+body.key_id+"/revoke/";payload={};
  }else{
    if(!sources.data.sources.some(src=>src.id===body.source_id&&src.routing==="reference"&&src.is_active===true&&src.runtime!=="go"))return failure(409);
    const endpoint=await read(token,root+"destinations/"+body.destination_id+"/");
    if(endpoint.status!==200)return failure(endpoint.status);
    if(!validDestination(endpoint.data)||endpoint.data.id!==body.destination_id||!endpoint.data.is_active)return failure(409);
    path=root+(action==="bind"?"incoming/bindings/":"incoming/registration-keys/");
    payload={source:body.source_id,endpoint:body.destination_id,...(action==="bind"?{reference:body.reference}:{name:body.name,expires_days:body.expires_days})};
  }
  if(!await supportsMethod(token,path,"POST"))return failure(405);
  try{
    const response=await djangoFetch(path,{method:"POST",signal:AbortSignal.timeout(10000),body:JSON.stringify(payload)},token);
    if(!(action==="bind"?[200,201]:action==="issue"?[201]:[200]).includes(response.status))return failure(response.status);
    const data:unknown=await response.json();
    if(!record(data))return failure(502);
    if(action==="revoke")return data.revoked===true?reply({revoked:true}):failure(502);
    if(typeof data.id!=="string"||!uuid.test(data.id))return failure(502);
    if(action==="bind")return typeof data.created==="boolean"?reply({id:data.id,created:data.created},response.status):failure(502);
    return typeof data.key==="string"&&data.key?reply({id:data.id,key:data.key},201):failure(502);
  }catch{return failure(503);}
}

const workspaceRoles=["owner","admin","developer","contributor","viewer"];
const assignableRoles=workspaceRoles.slice(1);
function workspaceRole(value:unknown):value is string{return typeof value==="string"&&workspaceRoles.includes(value);}
function validWorkspaceDetails(value:unknown,id:string):value is Row {
  return record(value)&&value.id===id&&typeof value.name==="string"&&workspaceRole(value.role);
}
function validTeamMember(v:unknown):v is Row & {id:string;email:string;role:string;user_id:string} {
  return record(v)&&typeof v.id==="string"&&uuid.test(v.id)&&typeof v.email==="string"&&workspaceRole(v.role)&&typeof v.user_id==="string";
}
function validTeamInvitation(v:unknown):v is Row & {id:string;email:string;role:string;expires_at:string} {
  return record(v)&&typeof v.id==="string"&&uuid.test(v.id)&&typeof v.email==="string"&&workspaceRole(v.role)&&typeof v.expires_at==="string";
}
function validWorkspaceTeam(v:unknown,id:string):v is Row & {members:ReturnType<typeof teamMembers>;invitations:ReturnType<typeof teamInvitations>;role:string;can_invite?:boolean}{
  return record(v)&&record(v.account)&&v.account.id===id&&workspaceRole(v.role)&&
    (v.can_invite===undefined||typeof v.can_invite==="boolean")&&Array.isArray(v.members)&&v.members.every(validTeamMember)&&
    Array.isArray(v.invitations)&&v.invitations.every(validTeamInvitation);
}
function teamMembers(){return [] as (Row & {id:string;email:string;role:string;user_id:string})[];}
function teamInvitations(){return [] as (Row & {id:string;email:string;role:string;expires_at:string})[];}
async function workspaceAccess(token:string,accountId:string){
  const profile=await read(token,"/control/v2/me/");
  if(profile.status!==200)return {error:failure(profile.status)};
  if(!record(profile.data)||!record(profile.data.user)||!Array.isArray(profile.data.memberships))return {error:failure(502)};
  const member=profile.data.memberships.find(m=>record(m)&&m.account_id===accountId);
  if(!record(member)||!workspaceRole(member.role))return {error:failure(404)};
  return {root:"/control/v2/workspaces/"+accountId+"/",role:member.role,userId:String(profile.data.user.id),name:typeof member.account_name==="string"?member.account_name:null};
}
async function workspaceInventory(token:string,accountId:string){
  const access=await workspaceAccess(token,accountId);
  if(access.error)return access.error;
  const root=access.root!;
  const settings=await read(token,root);
  const legacy=settings.status===404||settings.status===405;
  if(!legacy&&settings.status!==200)return failure(settings.status);
  if(!legacy&&(!validWorkspaceDetails(settings.data,accountId)||settings.data.role!==access.role))return failure(502);
  const details=legacy?{id:accountId,name:access.name,role:access.role,project_allowance:null}:settings.data as Row;
  if(typeof details.name!=="string")return failure(502);
  const admin=["owner","admin"].includes(access.role!);
  const [rename,removeWorkspace]=await Promise.all([!legacy&&access.role==="owner"&&supportsMethod(token,root,"PATCH"),!legacy&&access.role==="owner"&&supportsMethod(token,root,"DELETE")]);
  const workspace={id:details.id,name:details.name,role:details.role,project_allowance:details.project_allowance};
  if(!admin)return reply({workspace,team:null,teamStatus:"restricted",capabilities:{rename:!!rename,removeWorkspace:!!removeWorkspace}});
  const result=await read(token,root+"team/");
  if(result.status!==200)return reply({workspace,team:null,teamStatus:"unavailable",capabilities:{rename:!!rename,removeWorkspace:!!removeWorkspace}});
  const team=result.data;
  if(!validWorkspaceTeam(team,accountId)||team.role!==access.role)return failure(502);
  const target=team.members.find(m=>m.role!=="owner"&&m.user_id!==access.userId&&(access.role==="owner"||m.role!=="admin"));
  const invitation=team.invitations.find(i=>access.role==="owner"||i.role!=="admin");
  const [invite,manageMember,resend,revoke,transfer]=await Promise.all([
    team.can_invite===true&&supportsMethod(token,root+"team/","POST"),
    !!target&&supportsMethod(token,root+"members/"+target.id+"/","POST"),
    team.can_invite===true&&!!invitation&&supportsMethod(token,root+"invitations/"+invitation.id+"/resend/","POST"),
    !!invitation&&supportsMethod(token,root+"invitations/"+invitation.id+"/revoke/","POST"),
    access.role==="owner"&&!!target&&supportsMethod(token,root+"owner/transfer/","POST")]);
  return reply({workspace,teamStatus:"available",team:{can_invite:team.can_invite===true,
    members:team.members.map(m=>({id:m.id,email:m.email,role:m.role,is_self:m.user_id===access.userId})),
    invitations:team.invitations.map(i=>({id:i.id,email:i.email,role:i.role,expires_at:i.expires_at}))},
    capabilities:{rename:!!rename,removeWorkspace:!!removeWorkspace,transfer:!!transfer,invite:!!invite,manageMember:!!manageMember,resend:!!resend,revoke:!!revoke}});
}
async function workspaceMutation(token:string,body:Row){
  const action=body.workspace_action,id=body.account_id;
  if(action==="create")return workspaceCreateMutation(token,body);
  if(typeof id!=="string"||!uuid.test(id)||!["rename","invite","role","remove","resend","revoke","delete","transfer"].includes(String(action)))return failure(400);
  const keys=["workspace_action","account_id",...(action==="rename"?["name"]:action==="delete"?["confirmation_name"]:action==="transfer"?["member_id","confirm_email","code"]:action==="invite"?["email","role"]:
    action==="role"?["member_id","role"]:action==="remove"?["member_id","confirmation_email"]:
    ["invitation_id",...(action==="revoke"?["confirmation_email"]:[])])];
  if(Object.keys(body).some(k=>!keys.includes(k)))return failure(400);
  if(action==="rename"&&!shortString(body.name,120))return failure(400);
  if(action==="delete"&&!shortString(body.confirmation_name,120))return failure(400);
  if(action==="transfer"&&(typeof body.member_id!=="string"||!uuid.test(body.member_id)||!shortString(body.confirm_email,150)||typeof body.code!=="string"||body.code.trim().length<6||body.code.length>32))return failure(400);
  if(action==="invite"&&(!shortString(body.email,150)||!/^\S+@\S+\.\S+$/.test(body.email)))return failure(400);
  if((action==="invite"||action==="role")&&(typeof body.role!=="string"||!assignableRoles.includes(body.role)))return failure(400);
  if((action==="role"||action==="remove")&&(typeof body.member_id!=="string"||!uuid.test(body.member_id)))return failure(400);
  if((action==="resend"||action==="revoke")&&(typeof body.invitation_id!=="string"||!uuid.test(body.invitation_id)))return failure(400);
  if((action==="remove"||action==="revoke")&&!shortString(body.confirmation_email,150))return failure(400);
  const gate=await environmentGate(token);if(gate)return gate;
  const access=await workspaceAccess(token,id);
  if(access.error)return access.error;
  const root=access.root!,owner=access.role==="owner";
  if(!owner&&access.role!=="admin")return failure(403);
  let path=root,method="POST",payload:Row={};
  if(action==="rename"){
    if(!owner)return failure(403);
    method="PATCH";payload={name:String(body.name).trim()};
  }else if(action==="delete"){
    if(!owner)return failure(403);
    const current=await read(token,root);
    if(current.status!==200)return failure(current.status);
    if(!validWorkspaceDetails(current.data,id)||current.data.role!=="owner"||current.data.name!==body.confirmation_name)return failure(400);
    method="DELETE";payload={confirmation_name:body.confirmation_name};
  }else{
    const result=await read(token,root+"team/");
    if(result.status!==200)return failure(result.status);
    const team=result.data;
    if(!validWorkspaceTeam(team,id)||team.role!==access.role)return failure(502);
    if((action==="invite"||action==="resend")&&team.can_invite!==true)return failure(403);
    if(body.role==="admin"&&!owner)return failure(403);
    if(action==="invite"){path=root+"team/";payload={email:body.email,role:body.role};}
    else if(action==="transfer"){
      if(!owner)return failure(403);
      const m=team.members.find(m=>m.id===body.member_id);
      if(!m||m.role==="owner"||m.user_id===access.userId||m.email!==body.confirm_email)return failure(400);
      path=root+"owner/transfer/";payload={member_id:m.id,confirm_email:body.confirm_email,code:String(body.code).trim()};
    }
    else if(action==="role"||action==="remove"){
      const m=team.members.find(m=>m.id===body.member_id);
      if(!m)return failure(404);
      if(m.role==="owner"||m.user_id===access.userId||(!owner&&m.role==="admin"))return failure(403);
      if(action==="remove"&&m.email!==body.confirmation_email)return failure(400);
      path=root+"members/"+m.id+"/";payload={action,...(action==="role"?{role:body.role}:{})};
    }else{
      const invite=team.invitations.find(i=>i.id===body.invitation_id);
      if(!invite)return failure(404);
      if(!owner&&invite.role==="admin")return failure(403);
      if(action==="revoke"&&invite.email!==body.confirmation_email)return failure(400);
      path=root+"invitations/"+invite.id+"/"+action+"/";
    }
  }
  if(!await supportsMethod(token,path,method))return failure(405);
  try{
    const response=await djangoFetch(path,{method,signal:AbortSignal.timeout(15000),body:JSON.stringify(payload)},token);
    if(action==="delete")return response.status===204?new NextResponse(null,{status:204,headers}):failure(response.status);
    if(response.status!==(action==="invite"||action==="resend"?201:200))return failure(response.status);
    const result:unknown=await response.json();
    if(action==="rename")return validWorkspaceDetails(result,id)&&result.name===payload.name?reply({updated:true}):failure(502);
    if(!record(result))return failure(502);
    if(action==="transfer"){
      if(result.transferred!==true)return failure(502);
      const response=reply({transferred:true});
      response.cookies.set(SESSION_COOKIE,"",{path:"/",maxAge:0});
      response.cookies.set(MFA_COOKIE,"",{path:"/",maxAge:0});
      return response;
    }
    if(action==="invite"||action==="resend")return result.sent===true&&typeof result.id==="string"&&uuid.test(result.id)?reply({sent:true,id:result.id},201):failure(502);
    const key=action==="revoke"?"revoked":"updated";
    return result[key]===true?reply({[key]:true}):failure(502);
  }catch{return failure(503);}
}

async function workspaceCreateMutation(token:string,body:Row){
  if(Object.keys(body).sort().join(",")!=="name,request_id,workspace_action"||!shortString(body.name,120)||typeof body.request_id!=="string"||!uuid.test(body.request_id))return failure(400);
  const gate=await environmentGate(token);if(gate)return gate;
  const profile=await read(token,"/control/v2/me/");
  if(profile.status!==200)return failure(profile.status);
  if(!record(profile.data)||!Array.isArray(profile.data.memberships)||!profile.data.memberships.every(record))return failure(502);
  // The backend serializes ownership and idempotency checks. Allow a retry
  // with the same request ID even if the first request already created a workspace.
  const path="/control/v2/workspaces/";
  if(!await supportsMethod(token,path,"POST"))return failure(405);
  try{
    const response=await djangoFetch(path,{method:"POST",signal:AbortSignal.timeout(15000),body:JSON.stringify({name:body.name.trim(),request_id:body.request_id})},token);
    if(![200,201].includes(response.status))return failure(response.status);
    const result:unknown=await response.json();
    if(!record(result)||typeof result.account_id!=="string"||!uuid.test(result.account_id)||typeof result.project_id!=="string"||!uuid.test(result.project_id))return failure(502);
    return reply({account_id:result.account_id,project_id:result.project_id},response.status);
  }catch{return failure(503);}
}
