import { NextRequest, NextResponse } from "next/server";
import { djangoFetch, readResponse } from "@/lib/backend";
import { sessionToken, validRequestOrigin } from "@/lib/session";

const uuid = /^[a-f0-9-]{36}$/i;
type Params = { params: Promise<{ projectId: string; sourceId: string }> };
async function target(context: Params) {
  const { projectId, sourceId } = await context.params;
  return uuid.test(projectId) && uuid.test(sourceId)
    ? "/control/v1/projects/" + projectId + "/incoming/sources/" + sourceId + "/"
    : null;
}

async function proxy(context: Params, method: "GET" | "PATCH" | "DELETE", payload?: unknown) {
  const url = await target(context);
  if (!url) return NextResponse.json({ detail: "Invalid connection." }, { status: 400 });
  const token = await sessionToken();
  if (!token) return NextResponse.json({ detail: "Sign in first." }, { status: 401 });
  try {
    const result = await djangoFetch(url, {
      method,
      ...(payload !== undefined ? { body: JSON.stringify(payload) } : {}),
    }, token);
    return NextResponse.json(await readResponse(result), {
      status: result.status, headers: { "Cache-Control": "private, no-store" },
    });
  } catch {
    return NextResponse.json({ detail: "Connection operation unavailable." }, { status: 503 });
  }
}

export async function GET(_request: NextRequest, context: Params) {
  return proxy(context, "GET");
}

export async function PATCH(request: NextRequest, context: Params) {
  if (!validRequestOrigin(request))
    return NextResponse.json({ detail: "Invalid origin." }, { status: 403 });
  if (!request.headers.get("content-type")?.startsWith("application/json"))
    return NextResponse.json({ detail: "Expected JSON." }, { status: 415 });
  let input: unknown;
  try {
    const text = await request.text();
    if (text.length > 600) return NextResponse.json({ detail: "Request too long." }, { status: 413 });
    input = JSON.parse(text);
  } catch {
    return NextResponse.json({ detail: "Invalid JSON." }, { status: 400 });
  }
  if (!input || typeof input !== "object" || Array.isArray(input))
    return NextResponse.json({ detail: "Invalid update." }, { status: 400 });
  const data = input as Record<string, unknown>;
  if (!Object.keys(data).length ||
    Object.keys(data).some((key) => !["name", "reference_path", "is_active"].includes(key)) ||
    (data.name !== undefined &&
      (typeof data.name !== "string" || !data.name.trim() || data.name.length > 120)) ||
    (data.reference_path !== undefined &&
      (typeof data.reference_path !== "string" || data.reference_path.length > 160)) ||
    (data.is_active !== undefined && typeof data.is_active !== "boolean"))
    return NextResponse.json({ detail: "Only name, reference field, and status can change." }, { status: 400 });
  return proxy(context, "PATCH", input);
}

export async function DELETE(request: NextRequest, context: Params) {
  if (!validRequestOrigin(request))
    return NextResponse.json({ detail: "Invalid origin." }, { status: 403 });
  return proxy(context, "DELETE");
}
