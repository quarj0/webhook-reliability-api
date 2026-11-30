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
      if (typeof input.message !== "string" || !input.message.trim() || input.message.length > 4000 ||
          typeof input.version !== "string" || input.version.length > 40) return error("Invalid message.", 400);
      body = JSON.stringify({message: input.message, version: input.version});
    }
    const path = "/control/v1/support/human/" + (id ? id + "/" : "") + (write ? "" : "?page=" + page);
    const response = await djangoFetch(path, write ? {method:"POST", body} : {}, token);
    return NextResponse.json(await readResponse(response), {status: response.status, headers});
  } catch {
    return error("Human support is temporarily unavailable.", 503);
  }
}

export function GET(request: NextRequest) { return proxy(request, false); }
export function POST(request: NextRequest) { return proxy(request, true); }
