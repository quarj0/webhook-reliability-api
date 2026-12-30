import { NextRequest, NextResponse } from "next/server";

import { publicAccountSummary } from "@/lib/account-profile";
import { djangoFetch, readResponse } from "@/lib/backend";
import { attestLoginMetadata } from "@/lib/login-metadata";
import { browserLoginHeaders } from "@/lib/login-metadata-values";
import {
  cookieOptions,
  MFA_COOKIE,
  sealPendingMfaProof,
  sealSessionToken,
  SESSION_COOKIE,
  validRequestOrigin,
} from "@/lib/session";

type Verified = {
  token?: string;
  expires_at?: string;
  user?: unknown;
  detail?: string;
  requires_mfa?: boolean;
  enrollment_required?: boolean;
  can_skip_enrollment?: boolean;
  challenge?: string;
};

export async function POST(request: NextRequest) {
  if (!validRequestOrigin(request))
    return NextResponse.json({ detail: "Invalid origin." }, { status: 403 });
  let body: { challenge?: string; code?: string };
  try {
    body = await request.json();
  } catch {
    return NextResponse.json({ detail: "Invalid request." }, { status: 400 });
  }
  if (typeof body.challenge !== "string" || typeof body.code !== "string") {
    return NextResponse.json(
      { detail: "Challenge and verification code are required." },
      { status: 400 },
    );
  }
  try {
    const response = await djangoFetch("/control/v2/auth/email/verify/", {
      method: "POST",
      headers: browserLoginHeaders(request, { "X-Hookstride-MFA-Flow": "next" }),
      body: JSON.stringify({ challenge: body.challenge, code: body.code }),
    });
    const data = (await readResponse(response)) as Verified;
    if (!response.ok) {
      return NextResponse.json(
        {
          detail: data.detail || "Verification failed.",
          requires_legacy_mfa: response.status === 403,
        },
        { status: response.status },
      );
    }
    if (response.status === 202 && data.requires_mfa && data.challenge) {
      const result = NextResponse.json({
        requires_mfa: true,
        enrollment_required: Boolean(data.enrollment_required),
      });
      result.cookies.set(
        MFA_COOKIE,
        sealPendingMfaProof({
          challenge: data.challenge,
          enrollmentRequired: Boolean(data.enrollment_required),
          canSkip: data.can_skip_enrollment === true,
        }),
        cookieOptions(new Date(Date.now() + 600_000).toISOString()),
      );
      return result;
    }
    if (typeof data.token !== "string" || !data.expires_at) {
      return NextResponse.json(
        { detail: "Invalid authentication response." },
        { status: 502 },
      );
    }
    const result = NextResponse.json(
      { user: publicAccountSummary(data.user) },
      { headers: { "Cache-Control": "no-store" } },
    );
    result.cookies.set(
      SESSION_COOKIE,
      sealSessionToken(data.token, data.expires_at),
      cookieOptions(data.expires_at),
    );
    await attestLoginMetadata(request, data.token);
    return result;
  } catch {
    return NextResponse.json(
      { detail: "Authentication service unavailable." },
      { status: 503 },
    );
  }
}
