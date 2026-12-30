import { NextRequest, NextResponse } from "next/server";

import { djangoFetch, readResponse } from "@/lib/backend";
import { attestLoginMetadata } from "@/lib/login-metadata";
import { browserLoginHeaders } from "@/lib/login-metadata-values";
import {
  cookieOptions,
  MFA_COOKIE,
  sealPendingMfaProof,
  sealSessionToken,
  SESSION_COOKIE,
  sessionToken,
  validRequestOrigin,
} from "@/lib/session";

export async function POST(request: NextRequest) {
  if (!validRequestOrigin(request))
    return NextResponse.json({ detail: "Invalid origin." }, { status: 403 });
  const token = await sessionToken();
  if (!token)
    return NextResponse.json({ detail: "Sign in again." }, { status: 401 });
  const body = (await request.json().catch(() => null)) as {
    action?: unknown;
    code?: unknown;
  } | null;
  const enabling = body?.action === "enable";
  if (
    !enabling &&
    (body?.action !== "disable" ||
      typeof body.code !== "string" ||
      body.code.length < 6 ||
      body.code.length > 32)
  )
    return NextResponse.json(
      { detail: "Enter an authenticator or recovery code." },
      { status: 400 },
    );
  try {
    const response = await djangoFetch(
      "/control/v2/security/authenticator/" +
        (enabling ? "start/" : "disable/"),
      {
        method: "POST",
        headers: browserLoginHeaders(request),
        body: enabling ? undefined : JSON.stringify({ code: body?.code }),
      },
      token,
    );
    const data = (await readResponse(response)) as {
      challenge?: string;
      token?: string;
      expires_at?: string;
      detail?: string;
    };
    if (!response.ok)
      return NextResponse.json(
        { detail: data.detail || "Could not change authenticator settings." },
        { status: response.status },
      );
    const result = NextResponse.json(
      { success: true },
      { headers: { "Cache-Control": "no-store" } },
    );
    if (enabling && data.challenge) {
      result.cookies.set(
        MFA_COOKIE,
        sealPendingMfaProof({
          challenge: data.challenge,
          enrollmentRequired: true,
        }),
        { ...cookieOptions(), maxAge: 600 },
      );
    } else if (!enabling && data.token && data.expires_at) {
      result.cookies.set(
        SESSION_COOKIE,
        sealSessionToken(data.token, data.expires_at),
        cookieOptions(data.expires_at),
      );
      result.cookies.set(MFA_COOKIE, "", { path: "/", maxAge: 0 });
      await attestLoginMetadata(request, data.token);
    } else {
      return NextResponse.json(
        { detail: "Invalid security service response." },
        { status: 502 },
      );
    }
    return result;
  } catch {
    return NextResponse.json(
      { detail: "Security service unavailable." },
      { status: 503 },
    );
  }
}
