import { NextRequest, NextResponse } from "next/server";

import { djangoFetch, readResponse } from "@/lib/backend";
import { attestLoginMetadata } from "@/lib/login-metadata";
import { browserLoginHeaders } from "@/lib/login-metadata-values";
import {
  cookieOptions,
  MFA_COOKIE,
  pendingMfaProof,
  sealSessionToken,
  SESSION_COOKIE,
  validRequestOrigin,
} from "@/lib/session";

type Completed = {
  token?: string;
  expires_at?: string;
  recovery_codes?: string[];
  detail?: string;
};

export async function POST(request: NextRequest) {
  if (!validRequestOrigin(request))
    return NextResponse.json({ detail: "Invalid origin." }, { status: 403 });
  const pending = await pendingMfaProof();
  if (!pending)
    return NextResponse.json({ detail: "Sign in again." }, { status: 401 });
  const body = (await request.json().catch(() => null)) as {
    code?: unknown;
    skip?: unknown;
  } | null;
  if (!body || typeof body !== "object") {
    return NextResponse.json({ detail: "Invalid request." }, { status: 400 });
  }
  const skipping =
    body.skip === true && pending.canSkip && pending.enrollmentRequired;
  if (
    !skipping &&
    (typeof body.code !== "string" ||
      body.code.length < 6 ||
      body.code.length > 32)
  ) {
    return NextResponse.json(
      { detail: "Enter an authenticator or recovery code." },
      { status: 400 },
    );
  }
  try {
    const response = await djangoFetch(
      skipping
        ? "/control/v2/auth/mfa/defer/"
        : "/control/v2/auth/mfa/complete/",
      {
        method: "POST",
        headers: browserLoginHeaders(request),
        body: JSON.stringify(
          skipping
            ? { challenge: pending.challenge }
            : { challenge: pending.challenge, code: body.code },
        ),
      },
    );
    const data = (await readResponse(response)) as Completed;
    if (!response.ok)
      return NextResponse.json(
        { detail: data.detail || "MFA verification failed." },
        { status: response.status },
      );
    if (!data.token || !data.expires_at)
      return NextResponse.json(
        { detail: "Invalid MFA response." },
        { status: 502 },
      );
    const result = NextResponse.json(
      { success: true, recovery_codes: data.recovery_codes ?? [] },
      { headers: { "Cache-Control": "no-store" } },
    );
    result.cookies.set(
      SESSION_COOKIE,
      sealSessionToken(data.token, data.expires_at),
      cookieOptions(data.expires_at),
    );
    result.cookies.set(MFA_COOKIE, "", { path: "/", maxAge: 0 });
    await attestLoginMetadata(request, data.token);
    return result;
  } catch {
    return NextResponse.json(
      { detail: "MFA service unavailable." },
      { status: 503 },
    );
  }
}
