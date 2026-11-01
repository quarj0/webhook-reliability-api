import { NextRequest, NextResponse } from "next/server";

import { djangoFetch, readResponse } from "@/lib/backend";
import { cookieOptions, sealToken, SESSION_COOKIE, validRequestOrigin } from "@/lib/session";

type Verified = { token?: string; expires_at?: string; user?: unknown; detail?: string };

export async function POST(request: NextRequest) {
  if (!validRequestOrigin(request)) return NextResponse.json({ detail: "Invalid origin." }, { status: 403 });
  let body: { challenge?: string; code?: string };
  try { body = await request.json(); } catch {
    return NextResponse.json({ detail: "Invalid request." }, { status: 400 });
  }
  if (typeof body.challenge !== "string" || typeof body.code !== "string") {
    return NextResponse.json({ detail: "Challenge and verification code are required." }, { status: 400 });
  }
  try {
    const response = await djangoFetch("/control/v1/auth/email/verify/", {
      method: "POST",
      body: JSON.stringify({ challenge: body.challenge, code: body.code }),
    });
    const data = (await readResponse(response)) as Verified;
    if (!response.ok) {
      return NextResponse.json({ detail: data.detail || "Verification failed.", requires_legacy_mfa: response.status === 403 }, { status: response.status });
    }
    if (typeof data.token !== "string" || !data.expires_at) {
      return NextResponse.json({ detail: "Invalid authentication response." }, { status: 502 });
    }
    const result = NextResponse.json({ user: data.user });
    result.cookies.set(SESSION_COOKIE, sealToken(data.token), cookieOptions(data.expires_at));
    return result;
  } catch {
    return NextResponse.json({ detail: "Authentication service unavailable." }, { status: 503 });
  }
}
