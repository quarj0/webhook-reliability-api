import { NextRequest, NextResponse } from "next/server";
import { djangoFetch } from "@/lib/backend";
import { sessionToken, validRequestOrigin } from "@/lib/session";

const uuid = /^[a-f\d]{8}(?:-[a-f\d]{4}){3}-[a-f\d]{12}$/i;
const roles = new Set(["owner", "admin", "developer", "contributor", "viewer"]);
const id = (value: unknown): value is string => typeof value === "string" && uuid.test(value);
const record = (value: unknown): value is Record<string, unknown> =>
  value !== null && typeof value === "object" && !Array.isArray(value);
const headers = { "Cache-Control": "private, no-store" };
async function boundedInput(request: NextRequest): Promise<unknown> {
  if (!request.body || !/^application\/json(?:;|$)/i.test(request.headers.get("content-type") ?? "")) return null;
  const reader = request.body.getReader();
  const chunks: Uint8Array[] = []; let size = 0;
  try {
    for (;;) {
      const { done, value } = await reader.read();
      if (done) break;
      size += value.byteLength;
      if (size > 16 * 1024) { await reader.cancel(); return null; }
      chunks.push(value);
    }
    const bytes = new Uint8Array(size); let offset = 0;
    for (const chunk of chunks) { bytes.set(chunk, offset); offset += chunk.byteLength; }
    return JSON.parse(new TextDecoder("utf-8", { fatal: true }).decode(bytes));
  } catch { return null; }
}
const response = (value: unknown, status = 200) => NextResponse.json(value, { status, headers });
const fail = (status: number) => response({
  detail: status === 404 ? "Testing workspace or project is unavailable." : "Testing request failed.",
}, [400, 401, 403, 404, 409, 429].includes(status) ? status : 503);

function project(value: unknown, workspace: string, expected?: string) {
  if (!record(value) || !id(value.id) || (expected !== undefined && value.id !== expected) ||
      value.account_id !== workspace || value.environment !== "testing" ||
      typeof value.name !== "string" || value.name.length > 100 || value.name.trim() === "" ||
      value.is_active !== true || typeof value.role !== "string" || !roles.has(value.role) ||
      typeof value.updated_at !== "string" || !Number.isFinite(Date.parse(value.updated_at))) return null;
  return {
    id: value.id, account_id: workspace, name: value.name, environment: "testing",
    is_active: true, role: value.role, updated_at: value.updated_at,
  };
}

function receipt(value: unknown) {
  if (!record(value) || !id(value.id) || value.status !== "simulated" ||
      typeof value.submitted_at !== "string" || typeof value.expires_at !== "string" ||
      Date.parse(value.expires_at) - Date.parse(value.submitted_at) !== 48 * 60 * 60 * 1000) return null;
  return {
    id: value.id, status: "simulated", submitted_at: value.submitted_at, expires_at: value.expires_at,
  };
}

function name(value: unknown) {
  return typeof value === "string" && value.trim().length > 0 && value.trim().length <= 100 &&
    !Array.from(value).some(char => char.charCodeAt(0) < 32 || char.charCodeAt(0) === 127) ? value.trim() : null;
}

export async function GET(request: NextRequest) {
  const token = await sessionToken();
  if (!token) return fail(401);
  const q = request.nextUrl.searchParams;
  if ([...q.keys()].some(k => !["workspace", "project", "section", "after"].includes(k) ||
      q.getAll(k).length !== 1)) return fail(400);
  // Resolve canonical account membership independently from Production
  // project inventory; Testing remains usable even if Production is down.
  if (q.size === 1 && q.get("section") === "workspaces") {
    try {
      const result = await djangoFetch("/control/v2/me/", { signal: AbortSignal.timeout(5000) }, token);
      if (result.status !== 200) return fail(result.status);
      const body: unknown = await result.json();
      if (!record(body) || !record(body.user) ||
          !(typeof body.user.id === "number" || id(body.user.id)) ||
          typeof body.user.email !== "string" ||
          !Array.isArray(body.memberships) || !body.memberships.every(m =>
            record(m) && id(m.account_id) && typeof m.account_name === "string" &&
            typeof m.role === "string" && roles.has(m.role)) ||
          new Set(body.memberships.map(m => m.account_id)).size !== body.memberships.length) return fail(502);
      const user = {id:body.user.id,email:body.user.email,
        first_name:typeof body.user.first_name === "string" ? body.user.first_name : "",
        last_name:typeof body.user.last_name === "string" ? body.user.last_name : ""};
      const memberships = body.memberships.map(m => ({
        account_id:m.account_id,account_name:m.account_name,role:m.role,
      }));
      return response({ user, memberships, projects: [], capabilities: {} });
    } catch { return fail(503); }
  }
  const workspace = q.get("workspace");
  const projectId = q.get("project");
  const section = q.get("section");
  const after = q.get("after");
  if (!id(workspace) || (projectId !== null && !id(projectId)) ||
      (section !== null && (section !== "simulations" || !projectId)) ||
      (after !== null && (section !== "simulations" || !id(after)))) return fail(400);
  const root = "/control/v2/testing/workspaces/" + workspace + "/projects/";
  const url = root + (projectId ? projectId + "/" : "") +
    (section ? "simulations/" + (after ? "?after=" + after : "") : "");
  try {
    const result = await djangoFetch(url, { signal: AbortSignal.timeout(5000) }, token);
    if (result.status !== 200) return fail(result.status);
    const body: unknown = await result.json();
    if (section === "simulations") {
      if (!record(body) || !Array.isArray(body.results) || body.results.length > 50 ||
          (body.next_after !== null && !id(body.next_after))) return fail(502);
      const rows = body.results.map(receipt);
      if (rows.some(row => row === null) || new Set(rows.map(row => row?.id)).size !== rows.length ||
          (body.next_after !== null && rows.at(-1)?.id !== body.next_after)) return fail(502);
      return response({ results: rows, next_after: body.next_after });
    }
    if (projectId) {
      const row = project(body, workspace, projectId);
      return row ? response(row) : fail(502);
    }
    if (!record(body) || !Array.isArray(body.projects) || typeof body.limit !== "number" ||
        !Number.isSafeInteger(body.limit) || body.limit < 1 ||
        body.projects.length > Math.max(10, body.limit)) return fail(502);
    const rows = body.projects.map(value => project(value, workspace));
    if (rows.some(row => row === null) || new Set(rows.map(row => row?.id)).size !== rows.length) return fail(502);
    return response({ projects: rows, limit: body.limit });
  } catch {
    return fail(503);
  }
}

export async function POST(request: NextRequest) {
  if (!validRequestOrigin(request)) return fail(403);
  const token = await sessionToken();
  if (!token) return fail(401);
  if (request.nextUrl.searchParams.size) return fail(400);
  const data: unknown = await boundedInput(request);
  if (!record(data) || !id(data.workspace_id)) return fail(400);
  const workspace = data.workspace_id;
  const projectId = data.project_id;
  const action = data.action;
  if (action !== "create_project" && action !== "rename_project" &&
      action !== "delete_project" && action !== "simulate") return fail(400);
  const creating = action === "create_project";
  const simulating = action === "simulate";
  const allowed = ["action", "workspace_id", ...(creating ? [] : ["project_id"]),
    simulating ? "request_id" : "name"];
  if (Object.keys(data).some(key => !allowed.includes(key)) || (!creating && !id(projectId))) {
    return fail(400);
  }
  const label = name(data.name);
  if (simulating ? !id(data.request_id) : label === null) return fail(400);
  const root = "/control/v2/testing/workspaces/" + workspace + "/projects/";
  const url = root + (creating ? "" : projectId + "/") + (simulating ? "simulations/" : "");
  const method = action === "delete_project" ? "DELETE" : action === "rename_project" ? "PATCH" : "POST";
  try {
    const result = await djangoFetch(url, {
      method, signal: AbortSignal.timeout(10000),
      body: JSON.stringify(simulating ? { request_id: data.request_id } : { name: label }),
    }, token);
    if (action === "delete_project") {
      return result.status === 204 ? new NextResponse(null, { status: 204, headers }) : fail(result.status);
    }
    if ((simulating && ![200, 201].includes(result.status)) ||
        (!simulating && result.status !== (creating ? 201 : 200))) return fail(result.status);
    const body: unknown = await result.json();
    const row = simulating ? receipt(body) : project(body, workspace, creating ? undefined : String(projectId));
    return row ? response(row, result.status) : fail(502);
  } catch {
    return fail(503);
  }
}
