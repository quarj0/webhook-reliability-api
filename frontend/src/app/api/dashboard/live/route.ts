import { NextRequest, NextResponse } from "next/server";
import { djangoFetch } from "@/lib/backend";
import { readDeliveryMetrics } from "@/lib/delivery-metrics";
import { sessionToken, validRequestOrigin } from "@/lib/session";

const headers = { "Cache-Control": "private, no-store" };
const uuid = /^[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$/i;
type Row = Record<string, unknown>;
const record = (v: unknown): v is Row => !!v && typeof v === "object" && !Array.isArray(v);
const reply = (data: unknown, status = 200) => NextResponse.json(data, { status, headers });
const failure = (status: number) => reply({ detail: status === 401 ? "Session expired. Sign in again." : status === 403 ? "Permission denied." : status === 404 ? "Resource unavailable." : status === 405 ? "This backend operation is not available." : "Backend request failed." }, [400, 401, 403, 404, 405, 409, 429].includes(status) ? status : 503);

async function read(token: string, path: string) {
  try {
    const response = await djangoFetch(path, { signal: AbortSignal.timeout(5000) }, token);
    return { status: response.status, data: await response.json().catch(() => null) as unknown };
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
    const [create, deletion] = await Promise.all([
      supportsMethod(token, "/control/v2/projects/", "POST"),
      ownerProject ? supportsMethod(token, "/control/v2/projects/" + ownerProject.id + "/", "DELETE") : false,
    ]);
    return reply({ user, memberships, projects, capabilities: { create, deletion } });
  }
  if (!projectId || !uuid.test(projectId) || !section ||
      !["overview", "billing", "logs", "destinations", "security"].includes(section) ||
      query.getAll("section").length !== 1 || query.getAll("project").length !== 1 || query.size !== 2)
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
    return reply({ keys: list, catalog: catalog.status === 200 ? catalog.data : null, canManage, create });
  }
  const path = section === "billing" ? "usage/" : section === "logs" ? "events/?page_size=25" : "destinations/";
  const result = await read(token, root + path);
  return result.status === 200 ? reply(result.data) : failure(result.status);
}

export async function POST(request: NextRequest) {
  if (!validRequestOrigin(request)) return failure(403);
  const token = await sessionToken();
  if (!token) return failure(401);
  const body: unknown = await request.json().catch(() => null);
  if (record(body) && typeof body.key_action === "string") return keyMutation(token, body);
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
      !["create", "rotate", "revoke"].includes(String(action))) return failure(400);
  const allowed = action === "create" ? ["key_action", "project_id", "name", "expires_days"] :
    ["key_action", "project_id", "key_id"];
  if (Object.keys(body).some(k => !allowed.includes(k))) return failure(400);
  const keyId = body.key_id;
  if (action === "create") {
    if (typeof body.name !== "string" || !body.name.trim() || body.name.trim().length > 120 ||
        typeof body.expires_days !== "number" || !Number.isInteger(body.expires_days) ||
        body.expires_days < 1 || body.expires_days > 3650) return failure(400);
  } else if (typeof keyId !== "string" || !uuid.test(keyId)) return failure(400);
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
    if (action === "rotate" && key.scopes !== null) return reply({detail:"Only explicitly standard project keys can be rotated by this integration."}, 409);
  }
  const path = action === "create" ? root : root + keyId + (action === "rotate" ? "/rotate/" : "/");
  const method = action === "revoke" ? "DELETE" : "POST";
  if (!await supportsMethod(token, path, method)) return failure(405);
  try {
    const response = await djangoFetch(path, {
      method, signal: AbortSignal.timeout(10000),
      ...(action === "create" ? {body: JSON.stringify({name: (body.name as string).trim(), expires_days: body.expires_days})} :
        action === "rotate" ? {body: "{}"} : {}),
    }, token);
    if (action === "revoke") return response.status === 204 ? new NextResponse(null, {status:204, headers}) : failure(response.status);
    if (response.status !== 201) return failure(response.status);
    const issued: unknown = await response.json();
    if (!record(issued) || typeof issued.key !== "string" || !issued.key ||
        !record(issued.api_key) || typeof issued.api_key.id !== "string" ||
        !uuid.test(issued.api_key.id)) return failure(502);
    // One-time response only; never forward arbitrary upstream fields.
    return reply({ key: issued.key, id: issued.api_key.id }, 201);
  } catch { return failure(503); }
}
