import { NextRequest, NextResponse } from "next/server";
import { djangoFetch, readResponse } from "@/lib/backend";
import { sessionToken, validRequestOrigin } from "@/lib/session";

export const dynamic = "force-dynamic";
const uuid = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
const headers = { "Cache-Control": "private, no-store" };
function error(detail: string, status: number) {
  return NextResponse.json({ detail }, { status, headers });
}

async function proxy(request: NextRequest, write: boolean) {
  const id = request.nextUrl.searchParams.get("ticket") ?? "";
  const page = request.nextUrl.searchParams.get("page") ?? "1";
  const unread = !id && !write && request.nextUrl.searchParams.get("unread") === "1";
  if ((id && !uuid.test(id)) || (write && !id) || !/^\d{1,4}$/.test(page)) {
    return error("Invalid support request.", 400);
  }
  if (write && (!validRequestOrigin(request) || !request.headers.get("content-type")?.startsWith("application/json"))) {
    return error("Invalid request.", 403);
  }
  try {
    const token = await sessionToken();
    if (!token) return error("Sign in to access human support.", 401);
    let body: string | undefined;
    if (write) {
      const raw = await request.text();
      if (raw.length > 24000) return error("Message too long.", 413);
      let data: unknown;
      try { data = JSON.parse(raw); } catch { return error("Invalid message.", 400); }
      if (!data || typeof data !== "object" || Array.isArray(data)) return error("Invalid message.", 400);
      const input = data as Record<string, unknown>;
      const action = input.action ?? "message";
      const version = typeof input.version === "string" && input.version.length <= 40;
      if (action === "presence" && Object.keys(input).length === 1) {
        body = JSON.stringify({action});
      } else if (action === "read" && typeof input.message_id === "string" && /^[1-9]\d{0,18}$/.test(input.message_id)) {
        body = JSON.stringify({action, message_id: input.message_id});
      } else if (action === "reopen" && version) {
        body = JSON.stringify({action, version: input.version});
      } else if (action === "rate" && version && typeof input.rating === "number" &&
                 Number.isInteger(input.rating) && input.rating >= 1 && input.rating <= 5) {
        body = JSON.stringify({action, version: input.version, rating: input.rating});
      } else if (action === "message" && version && typeof input.message === "string" &&
                 input.message.trim() && input.message.length <= 4000) {
        body = JSON.stringify({action, message: input.message, version: input.version});
      } else return error("Invalid support action.", 400);
    }
    const path = "/control/v1/support/human/" + (id ? id + "/" : "") + (write ? "" : unread ? "?unread=1" : "?page=" + page);
    const response = await djangoFetch(path, write ? {method:"POST", body} : {}, token);
    return NextResponse.json(await readResponse(response), {status: response.status, headers});
  } catch {
    return error("Human support is temporarily unavailable.", 503);
  }
}

export function GET(request: NextRequest) { return proxy(request, false); }
export function POST(request: NextRequest) { return proxy(request, true); }
