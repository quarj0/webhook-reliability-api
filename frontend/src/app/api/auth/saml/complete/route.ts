import { NextRequest, NextResponse } from "next/server";
import { djangoFetch, readResponse } from "@/lib/backend";
import { attestLoginMetadata } from "@/lib/login-metadata";
import { browserLoginHeaders } from "@/lib/login-metadata-values";
import { cookieOptions, MFA_COOKIE, sealSessionToken, SESSION_COOKIE, validRequestOrigin } from "@/lib/session";

const headers = { "Cache-Control": "private, no-store" };
const reply = (detail: string, status: number) => NextResponse.json({ detail }, { status, headers });

export async function POST(request: NextRequest) {
  if (!validRequestOrigin(request)) return reply("Invalid origin.", 403);
  const body = await request.json().catch(() => null) as { challenge?: unknown; code?: unknown } | null;
  if (!body || Object.keys(body).length !== 2 ||
      typeof body.challenge !== "string" || !/^[a-zA-Z0-9_-]{32,128}$/.test(body.challenge) ||
      typeof body.code !== "string" || body.code.length < 6 || body.code.length > 32) {
    return reply("Enter your authenticator or recovery code.", 400);
  }
  try {
    const upstream = await djangoFetch("/control/v2/auth/saml/complete/", {
      method: "POST", headers: browserLoginHeaders(request),
      body: JSON.stringify({ challenge: body.challenge, code: body.code }),
      signal: AbortSignal.timeout(8000),
    });
    const data = await readResponse(upstream) as { token?: unknown; expires_at?: unknown };
    if (!upstream.ok) return reply("Unable to complete SSO. Check your code or sign in again.",
      [400, 401, 403, 429].includes(upstream.status) ? upstream.status : 503);
    if (typeof data.token !== "string" || !data.token.startsWith("whrsam_") ||
        typeof data.expires_at !== "string") return reply("Invalid SSO response.", 502);
    const response = NextResponse.json({ success: true }, { headers });
    response.cookies.set(SESSION_COOKIE, sealSessionToken(data.token, data.expires_at),
      cookieOptions(data.expires_at));
    response.cookies.set(MFA_COOKIE, "", { path: "/", maxAge: 0 });
    await attestLoginMetadata(request, data.token);
    return response;
  } catch {
    return reply("SSO service unavailable.", 503);
  }
}
