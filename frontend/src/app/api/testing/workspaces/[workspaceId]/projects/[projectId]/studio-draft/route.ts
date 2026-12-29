import { NextResponse } from "next/server";
import { djangoFetch } from "@/lib/backend";
import { sessionToken, validRequestOrigin } from "@/lib/session";
import { matchedTestingStudioDraft, studioScopeHeaders, validDraftId, validTestingStudioConfiguration, type TestingDraftScope } from "@/lib/studio-draft";

const headers = {"Cache-Control":"private, no-store"};
const reply = (value: unknown, status: number) => NextResponse.json(value, {status, headers});
const fail = (detail: string, status: number) => reply({detail}, status);
type RouteContext = { params: Promise<{ projectId: string; workspaceId: string }> };
const path = (scope: TestingDraftScope) => `/control/v2/testing/workspaces/${scope.workspace}/projects/${scope.project}/studio-draft/`;
const maxBody = 6 * 32 * 1024 + 1024;

async function boundedJSON(stream: ReadableStream<Uint8Array> | null): Promise<unknown> {
  const reader = stream?.getReader();
  if (!reader) return null;
  const decoder = new TextDecoder("utf-8", {fatal:true});
  const parts: string[] = [];
  let size = 0;
  try {
    for (;;) {
      const next = await reader.read();
      if (next.done) break;
      size += next.value.byteLength;
      if (size > maxBody) { await reader.cancel(); return null; }
      parts.push(decoder.decode(next.value, {stream:true}));
    }
    parts.push(decoder.decode());
    return JSON.parse(parts.join(""));
  } catch { await reader.cancel().catch(() => {}); return null; }
}

function scopeFrom(request: Request, {projectId:project, workspaceId}: {projectId:string;workspaceId:string}): TestingDraftScope | null {
  const actor = request.headers.get("X-Hookstride-Studio-Actor");
  const workspace = request.headers.get("X-Hookstride-Studio-Workspace");
  if (!validDraftId(project) || !validDraftId(actor) || !validDraftId(workspace) || workspaceId !== workspace
      || request.headers.get("X-Hookstride-Project-Environment") !== "v1:testing"
      || new URL(request.url).search !== "" || request.headers.has("X-Hookstride-Delivery-Key")) return null;
  return {actor, workspace, project, environment:"testing"};
}

function denied(status: number) {
  if (status === 401) return fail("Sign in again to access your saved Studio configuration.", 401);
  if (status === 403) return fail("Your current dashboard session or role cannot access this configuration.", 403);
  if (status === 404) return fail("Saved Studio configuration is unavailable.", 404);
  if (status === 400) return fail("Enter a valid Studio configuration.", 400);
  if (status === 409) return fail("Configuration changed elsewhere. Reload before saving again.", 409);
  if (status === 429) return fail("Too many draft saves. Try again shortly.", 429);
  return fail("Saved Studio configuration is unavailable.", 503);
}

export async function GET(request: Request, context: RouteContext) {
  const site = request.headers.get("sec-fetch-site");
  if (site && site !== "same-origin" && site !== "none") return fail("Invalid origin.",403);
  const token = await sessionToken();
  if (!token) return denied(401);
  const scope = scopeFrom(request, await context.params);
  if (!scope) return denied(400);
  try {
    const response = await djangoFetch(path(scope), {
      method: "GET", headers: studioScopeHeaders(scope), signal: AbortSignal.timeout(8000),
    }, token);
    if (response.status === 503) {
      const rejection = await boundedJSON(response.body);
      if (rejection && typeof rejection === "object" &&
          (rejection as Record<string,unknown>).code === "STUDIO_DRAFT_BUSY")
        return reply({code:"STUDIO_DRAFT_BUSY",detail:"Studio configuration is temporarily busy."},503);
    }
    if (response.status !== 200) return denied(response.status);
    const result = matchedTestingStudioDraft(await boundedJSON(response.body), scope, false);
    if (result) return reply(result, 200);
  } catch { /* No unverified or cached configuration. */ }
  return denied(503);
}

export async function PUT(request: Request, context: RouteContext) {
  if (!validRequestOrigin(request)) return fail("Invalid origin.",403);
  const token = await sessionToken();
  if (!token) return denied(401);
  const scope = scopeFrom(request, await context.params);
  if (!scope) return denied(400);
  const raw = await boundedJSON(request.body);
  if (!raw || typeof raw !== "object" || Array.isArray(raw)) return denied(400);
  const row = raw as Record<string, unknown>;
  const {revision, ...draft} = row;
  if (Object.keys(row).length !== 6 || !(revision === null || validDraftId(revision))
      || !validTestingStudioConfiguration(draft)) return denied(400);
  try {
    const response = await djangoFetch(path(scope), {
      method:"PUT", headers: studioScopeHeaders(scope), signal:AbortSignal.timeout(8000),
      body:JSON.stringify({revision, ...draft}),
    }, token);
    if (response.status === 400) {
      const rejection = await boundedJSON(response.body);
      if (rejection && typeof rejection === "object" &&
          (rejection as Record<string,unknown>).code === "STUDIO_CREDENTIAL_NOT_SAVED")
        return reply({code:"STUDIO_CREDENTIAL_NOT_SAVED",detail:"Remove Hookstride credentials before saving."},400);
      return denied(400);
    }
    if (response.status === 503) {
      const rejection = await boundedJSON(response.body);
      if (rejection && typeof rejection === "object" &&
          (rejection as Record<string,unknown>).code === "STUDIO_DRAFT_BUSY")
        return reply({code:"STUDIO_DRAFT_BUSY",detail:"Studio configuration is temporarily busy."},503);
    }
    if (response.status !== 200) return denied(response.status);
    const result = matchedTestingStudioDraft(await boundedJSON(response.body), scope, true);
    if (result) return reply(result, 200);
  } catch { /* An uncertain write must never be silently retried. */ }
  return denied(503);
}
