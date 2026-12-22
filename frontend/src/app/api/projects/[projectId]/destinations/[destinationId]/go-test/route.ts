import { NextResponse } from "next/server";

import { djangoFetch, readResponse } from "@/lib/backend";
import { sessionToken, validRequestOrigin } from "@/lib/session";
import { TEST_STUDIO_WORKFLOW, validStudioDraft, matchedStudioReceipt } from "@/lib/dashboard-test-studio";

const uuid = /^[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$/i;
const deliveryKey = /^whrks?_[a-f0-9]{16}_[A-Za-z0-9_-]{43}$/;
const headers = { "Cache-Control": "private, no-store" };
const reply = (body: unknown, status: number) => NextResponse.json(body, { status, headers });
const fail = (detail: string, status: number) => reply({ detail }, status);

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

export async function POST(
  request: Request,
  context: {
    params: Promise<{ projectId: string; destinationId: string }>;
  },
) {
  if (!validRequestOrigin(request)) return fail("Invalid origin.", 403);
  const token = await sessionToken();
  if (!token) return fail("Sign in to send a test.", 401);

  const { projectId, destinationId } = await context.params;
  const key = request.headers.get("X-Hookstride-Delivery-Key") ?? "";
  if (!uuid.test(projectId) || !uuid.test(destinationId) || !deliveryKey.test(key))
    return fail("Enter a valid active project delivery API key.", 400);
  const draft = await readDraft(request);
  const requestId = draft?.request_id;
  if (!draft || typeof requestId !== "string" || !uuid.test(requestId))
    return fail("Enter a valid test request.", 400);
  const studio = draft.workflow === TEST_STUDIO_WORKFLOW;
  const allowed = studio ? ["request_id", "workflow", "event_type", "payload_json"] : ["request_id"];
  if (Object.keys(draft).some(field => !allowed.includes(field))
      || (studio && !validStudioDraft(draft.event_type, draft.payload_json)))
    return fail("Enter a valid event type and JSON payload up to 256 KiB.", 400);

  try {
    // Never send custom payloads to the old quick-test route: older controllers
    // may otherwise discard extra fields and accept a different, fixed event.
    const path = `/control/v2/projects/${projectId}/destinations/${destinationId}/go-test/`
      + (studio ? "studio/" : "");
    const response = await djangoFetch(path, {
      method: "POST",
      headers: { "X-Hookstride-Delivery-Key": key },
      body: JSON.stringify(draft),
      signal: AbortSignal.timeout(8000),
    }, token);
    if (response.status === 404)
      return fail("Dashboard tests are unavailable for this destination.", 404);
    const result = await readResponse(response);
    if (!studio) return reply(result, response.status);
    if (response.status === 202) {
      const id = matchedStudioReceipt(result, projectId, destinationId, requestId);
      if (id) return reply({
        id, project: projectId, destination: destinationId, request_id: requestId,
        workflow: TEST_STUDIO_WORKFLOW,
      }, 202);
    } else if ([400, 401, 403, 409, 429].includes(response.status)) {
      const reason = result && typeof result === "object" ? result as Record<string, unknown> : {};
      return reply({
        detail: typeof reason.detail === "string" ? reason.detail : "The test was not accepted.",
        ...(reason.code === "IDEMPOTENCY_KEY_CONFLICT" ? { code: reason.code } : {}),
      }, response.status);
    }
  } catch { /* Preserve uncertainty if transport or the acceptance reply is interrupted. */ }
  return fail("Test confirmation is unavailable. Retry this same test.", 503);
}
