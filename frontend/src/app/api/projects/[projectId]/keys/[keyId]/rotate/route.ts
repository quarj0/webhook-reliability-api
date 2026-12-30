import { NextRequest, NextResponse } from "next/server";

import { djangoFetch, readResponse } from "@/lib/backend";
import { sessionToken, validRequestOrigin } from "@/lib/session";
import { allowedEventScopes, issuedKeyMatches, requestedEventScopes } from "@/lib/scoped-event-keys";

export async function POST(
  request: NextRequest,
  context: { params: Promise<{ projectId: string; keyId: string }> },
) {
  if (!validRequestOrigin(request))
    return NextResponse.json({ detail: "Invalid origin." }, { status: 403 });
  const { projectId, keyId } = await context.params;
  if (![projectId, keyId].every((id) => /^[a-f0-9-]{36}$/i.test(id))) {
    return NextResponse.json({ detail: "Invalid ID." }, { status: 400 });
  }
  const token = await sessionToken();
  if (!token)
    return NextResponse.json({ detail: "Not authenticated." }, { status: 401 });
  let body: { expires_days?: number };
  try {
    body = await request.json();
  } catch {
    return NextResponse.json({ detail: "Invalid request." }, { status: 400 });
  }
  if (
    !body || typeof body !== "object" || Array.isArray(body) ||
    Object.keys(body).some(k => k !== "expires_days") ||
    (body.expires_days !== undefined &&
      (!Number.isInteger(body.expires_days) || body.expires_days < 1 || body.expires_days > 3650))
  ) {
    return NextResponse.json(
      { detail: "Expiry must be 1–3650 days." },
      { status: 400 },
    );
  }
  try {
    const root = "/control/v2/projects/" + projectId + "/api-keys/";
    const listing = await djangoFetch(root, {}, token);
    if (!listing.ok) return NextResponse.json({ detail: "API key inventory unavailable." }, { status: listing.status });
    const keys: unknown = await readResponse(listing);
    const key = Array.isArray(keys) ? keys.find(entry => entry && entry.id === keyId) : null;
    if (!key || !("scopes" in key)) return NextResponse.json({ detail: "Key unavailable." }, { status: 404 });
    const expectedScopes = key.scopes === null ? null : requestedEventScopes(key.scopes);
    if (key.scopes !== null && !expectedScopes)
      return NextResponse.json({ detail: "Key permissions unavailable for rotation." }, { status: 409 });
    if (expectedScopes) {
      const catalog = await djangoFetch(root + "scopes/", {}, token);
      if (!catalog.ok || !allowedEventScopes(expectedScopes, await readResponse(catalog)))
        return NextResponse.json({ detail: "Key permissions unavailable for rotation." }, { status: 409 });
    }
    const response = await djangoFetch(
      "/control/v2/projects/" + projectId + "/api-keys/" + keyId + "/rotate/",
      {
        method: "POST",
        body: JSON.stringify({ expires_days: body.expires_days }),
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
      status: response.status, headers: { "Cache-Control": "private, no-store" },
    });
  } catch {
    return NextResponse.json(
      { detail: "API key service unavailable." },
      { status: 503 },
    );
  }
}
