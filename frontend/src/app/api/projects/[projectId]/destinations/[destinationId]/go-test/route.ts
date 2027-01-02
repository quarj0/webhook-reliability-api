import { NextResponse } from "next/server";

import { djangoFetch, readResponse } from "@/lib/backend";
import { sessionToken, validRequestOrigin } from "@/lib/session";
import {
  QUICK_TEST_WORKFLOW, TEST_STUDIO_WORKFLOW, validStudioDraft, matchedSessionTestReceipt,
  matchesSessionTestCapability, type SessionTestWorkflow,
} from "@/lib/dashboard-test-studio";

const uuid = /^[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$/i;
const headers = { "Cache-Control": "private, no-store" };
const reply = (body: unknown, status: number) => NextResponse.json(body, { status, headers });
const fail = (detail: string, status: number) => reply({ detail }, status);
type RouteContext = { params: Promise<{ projectId: string; destinationId: string }> };

function sessionPath(project: string, destination: string, workflow: SessionTestWorkflow) {
  return `/control/v2/projects/${project}/destinations/${destination}/go-test/`
    + (workflow === TEST_STUDIO_WORKFLOW ? "studio/session/" : "session/");
}

function denied(status: number, result?: unknown) {
  const code = result && typeof result === "object" ? (result as Record<string, unknown>).code : null;
  if (status === 401) return fail("Sign in again to send a test.", 401);
  if (status === 403) return fail("Your current project role or session does not permit test dispatch.", 403);
  if (status === 404) return fail("Dashboard session tests are unavailable for this destination.", 404);
  if (status === 400) return fail("Enter a valid test request.", 400);
  if (status === 429) return fail("Event allowance exhausted or test rate limited.", 429);
  if (status === 409 && code === "IDEMPOTENCY_KEY_CONFLICT")
    return reply({ code, detail: "This request ID was already used for a different event." }, 409);
  return fail("Test confirmation is unavailable. Retry this same test.", 503);
}

async function readDraft(request: Request): Promise<Record<string, unknown> | null> {
  const reader = request.body?.getReader();
  if (!reader) return null;
  const decoder = new TextDecoder("utf-8", { fatal: true });
  const parts: string[] = [];
  let length = 0;
  try {
    while (true) {
      const next = await reader.read();
      if (next.done) break;
      length += next.value.byteLength;
      // Raw JSON is at most 256 KiB. Its enclosing JSON string may use escapes.
      if (length > 6 * 256 * 1024 + 1024) {
        await reader.cancel();
        return null;
      }
      parts.push(decoder.decode(next.value, { stream: true }));
    }
    parts.push(decoder.decode());
    const value: unknown = JSON.parse(parts.join(""));
    return value && typeof value === "object" && !Array.isArray(value) ? value as Record<string, unknown> : null;
  } catch {
    await reader.cancel().catch(() => {});
    return null;
  }
}


export async function GET(request: Request, context: RouteContext) {
  const site = request.headers.get("sec-fetch-site");
  if (site && site !== "same-origin" && site !== "none") return fail("Invalid origin.", 403);
  if (request.headers.has("X-Hookstride-Delivery-Key")) return fail("Use your signed-in session.", 400);
  const token = await sessionToken();
  if (!token) return fail("Sign in to send a test.", 401);
  const { projectId, destinationId } = await context.params;
  const query = new URL(request.url).searchParams;
  const workflow = query.get("workflow");
  if (!uuid.test(projectId) || !uuid.test(destinationId)
      || [...query.keys()].some(key => key !== "workflow") || query.getAll("workflow").length !== 1
      || (workflow !== TEST_STUDIO_WORKFLOW && workflow !== QUICK_TEST_WORKFLOW))
    return fail("Enter a valid test request.", 400);
  try {
    const response = await djangoFetch(sessionPath(projectId, destinationId, workflow), {
      method: "GET", signal: AbortSignal.timeout(8000),
    }, token);
    if (response.status === 503) {
      const detail = await readResponse(response);
      if (detail && typeof detail === "object" &&
          (detail as Record<string, unknown>).code === "PROJECT_DELIVERY_PENDING")
        return reply({ code: "PROJECT_DELIVERY_PENDING",
          detail: "Production delivery setup is pending for this project. No test was sent." }, 503);
    }
    if (response.status >= 500) return fail("Dashboard session tests are not ready for this destination.", 503);
    if (response.status !== 200) return denied(response.status);
    const result = await readResponse(response);
    if (matchesSessionTestCapability(result, projectId, destinationId, workflow))
      return reply({ project: projectId, destination: destinationId, workflow,
        authorization: "dashboard_session", dispatch: "live" }, 200);
  } catch { /* No guessed readiness on transport or malformed response. */ }
  return fail("Dashboard session tests are not ready for this destination.", 503);
}

export async function POST(request: Request, context: RouteContext) {
  if (!validRequestOrigin(request)) return fail("Invalid origin.", 403);
  const token = await sessionToken();
  if (!token) return fail("Sign in to send a test.", 401);
  const { projectId, destinationId } = await context.params;
  if (!uuid.test(projectId) || !uuid.test(destinationId) || request.headers.has("X-Hookstride-Delivery-Key"))
    return fail("Use a valid project and destination with your signed-in session.", 400);
  const draft = await readDraft(request);
  const requestId = draft?.request_id;
  if (!draft || typeof requestId !== "string" || !uuid.test(requestId))
    return fail("Enter a valid test request.", 400);
  const studio = draft.workflow === TEST_STUDIO_WORKFLOW;
  const workflow = studio ? TEST_STUDIO_WORKFLOW : QUICK_TEST_WORKFLOW;
  const fields = studio ? ["request_id", "workflow", "event_type", "payload_json"] : ["request_id"];
  if (Object.keys(draft).length !== fields.length || Object.keys(draft).some(field => !fields.includes(field))
      || (studio && !validStudioDraft(draft.event_type, draft.payload_json)))
    return fail("Enter a valid event type and JSON payload up to 256 KiB.", 400);

  try {
    // Only the control session authorizes the private Go command. Never accept
    // or forward any delivery credential, fall back to keyed routes, or retry here.
    const response = await djangoFetch(sessionPath(projectId, destinationId, workflow), {
      method: "POST", body: JSON.stringify(draft), signal: AbortSignal.timeout(8000),
    }, token);
    const result = await readResponse(response);
    if (response.status !== 202) return denied(response.status, result);
    const id = matchedSessionTestReceipt(result, projectId, destinationId, requestId, workflow);
    if (id) return reply({ id, project: projectId, destination: destinationId, request_id: requestId,
      workflow, authorization: "dashboard_session" }, 202);
  } catch { /* Preserve uncertainty if transport or the acceptance reply is interrupted. */ }
  return fail("Test confirmation is unavailable. Retry this same test.", 503);
}
