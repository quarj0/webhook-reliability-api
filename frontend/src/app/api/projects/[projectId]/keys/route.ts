import { NextRequest, NextResponse } from "next/server";

import { djangoFetch, readResponse } from "@/lib/backend";
import { sessionToken, validRequestOrigin } from "@/lib/session";
import { allowedEventScopes, issuedKeyMatches, requestedEventScopes } from "@/lib/scoped-event-keys";

export async function POST(
  request: NextRequest,
  context: { params: Promise<{ projectId: string }> },
) {
  if (!validRequestOrigin(request))
    return NextResponse.json({ detail: "Invalid origin." }, { status: 403 });
  const { projectId } = await context.params;
  if (!/^[a-f0-9-]{36}$/i.test(projectId))
    return NextResponse.json(
      { detail: "Invalid project ID." },
      { status: 400 },
    );
  const token = await sessionToken();
  if (!token)
    return NextResponse.json({ detail: "Not authenticated." }, { status: 401 });
  let body: { name?: string; expires_days?: number; scopes?: unknown } | null;
  try {
    body = await request.json();
  } catch {
    return NextResponse.json({ detail: "Invalid JSON." }, { status: 400 });
  }
  if (
    typeof body?.name !== "string" ||
    !body.name.trim() ||
    body.name.trim().length > 120 ||
    !Number.isInteger(body.expires_days) ||
    body.expires_days! < 1 ||
    body.expires_days! > 3650
  ) {
    return NextResponse.json(
      { detail: "Valid key name and expiry are required." },
      { status: 400 },
    );
  }
  if (!body || Array.isArray(body) || Object.keys(body).some(k => !["name", "expires_days", "scopes"].includes(k)))
    return NextResponse.json({ detail: "Invalid key fields." }, { status: 400 });
  const expectedScopes = "scopes" in body ? requestedEventScopes(body.scopes) : null;
  if ("scopes" in body && !expectedScopes)
    return NextResponse.json({ detail: "Choose valid project permissions." }, { status: 400 });
  try {
    if (expectedScopes) {
      const catalog = await djangoFetch("/control/v2/projects/" + projectId + "/api-keys/scopes/", {}, token);
      if (!catalog.ok || !allowedEventScopes(expectedScopes, await readResponse(catalog)))
        return NextResponse.json({ detail: "Selected project permissions are unavailable." }, { status: 409 });
    }
    const response = await djangoFetch(
      "/control/v2/projects/" + projectId + "/api-keys/",
      {
        method: "POST",
        body: JSON.stringify({
          name: body.name.trim(),
          expires_days: body.expires_days,
          ...(expectedScopes ? { scopes: expectedScopes } : {}),
        }),
      },
      token,
    );
    const data = await readResponse(response);
    if (response.status === 201 && (
      !data || typeof data !== "object" || !("api_key" in data) ||
      !data.api_key || typeof data.api_key !== "object" || !("scopes" in data.api_key) ||
      !("key" in data) || !issuedKeyMatches(expectedScopes, data.api_key.scopes, data.key)
    )) return NextResponse.json({ detail: "Key receipt could not be confirmed." }, { status: 503 });
    return NextResponse.json(data, {
      status: response.status,
      headers: { "Cache-Control": "private, no-store" },
    });
  } catch {
    return NextResponse.json(
      { detail: "Backend unavailable." },
      { status: 503 },
    );
  }
}
