import { NextRequest, NextResponse } from "next/server";
import { djangoFetch, readResponse } from "@/lib/backend";
import { sessionToken, validRequestOrigin } from "@/lib/session";

const uuid = /^[a-f0-9-]{36}$/i;
const providers = new Set(["custom", "paystack", "github", "stripe"]);
const modes = new Set(["rules", "reference"]);

function validCreate(value: unknown): value is Record<string, string> {
  if (!value || typeof value !== "object" || Array.isArray(value)) return false;
  const data = value as Record<string, unknown>;
  if (Object.keys(data).some((key) =>
    !["name", "provider", "routing", "reference_path", "signing_secret"].includes(key)))
    return false;
  return (
    typeof data.name === "string" && data.name.trim().length > 0 &&
    data.name.length <= 120 &&
    typeof data.provider === "string" && providers.has(data.provider) &&
    typeof data.routing === "string" && modes.has(data.routing) &&
    (data.reference_path === undefined ||
      (typeof data.reference_path === "string" && data.reference_path.length <= 160)) &&
    (data.signing_secret === undefined ||
      (typeof data.signing_secret === "string" && data.signing_secret.length <= 255)) &&
    (data.provider !== "custom" || !data.signing_secret) &&
    (["custom", "stripe"].includes(data.provider) || Boolean(data.signing_secret))
  );
}

type Params = { params: Promise<{ projectId: string }> };
const route = (projectId: string) =>
  "/control/v1/projects/" + projectId + "/incoming/sources/";

export async function GET(_request: NextRequest, context: Params) {
  const { projectId } = await context.params;
  if (!uuid.test(projectId)) return NextResponse.json({ detail: "Invalid project." }, { status: 400 });
  const token = await sessionToken();
  if (!token) return NextResponse.json({ detail: "Sign in to manage connections." }, { status: 401 });
  try {
    const result = await djangoFetch(route(projectId), {}, token);
    return NextResponse.json(await readResponse(result), {
      status: result.status, headers: { "Cache-Control": "private, no-store" },
    });
  } catch {
    return NextResponse.json({ detail: "Connections are unavailable." }, { status: 503 });
  }
}

export async function POST(request: NextRequest, context: Params) {
  if (!validRequestOrigin(request))
    return NextResponse.json({ detail: "Invalid origin." }, { status: 403 });
  const { projectId } = await context.params;
  if (!uuid.test(projectId)) return NextResponse.json({ detail: "Invalid project." }, { status: 400 });
  if (!request.headers.get("content-type")?.startsWith("application/json"))
    return NextResponse.json({ detail: "Expected JSON." }, { status: 415 });
  let input: unknown;
  try {
    const text = await request.text();
    if (text.length > 1800) return NextResponse.json({ detail: "Request too long." }, { status: 413 });
    input = JSON.parse(text);
  } catch {
    return NextResponse.json({ detail: "Invalid JSON." }, { status: 400 });
  }
  if (!validCreate(input))
    return NextResponse.json({ detail: "Check the connection fields." }, { status: 400 });
  const token = await sessionToken();
  if (!token) return NextResponse.json({ detail: "Sign in first." }, { status: 401 });
  try {
    const result = await djangoFetch(route(projectId),
      { method: "POST", body: JSON.stringify(input) }, token);
    return NextResponse.json(await readResponse(result), {
      status: result.status, headers: { "Cache-Control": "private, no-store" },
    });
  } catch {
    return NextResponse.json({ detail: "Unable to create the connection." }, { status: 503 });
  }
}
