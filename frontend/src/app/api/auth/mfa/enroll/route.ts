import { NextRequest, NextResponse } from "next/server";

import { djangoFetch, readResponse } from "@/lib/backend";
import { pendingMfaProof, validRequestOrigin } from "@/lib/session";

export async function POST(request: NextRequest) {
  if (!validRequestOrigin(request))
    return NextResponse.json({ detail: "Invalid origin." }, { status: 403 });
  const pending = await pendingMfaProof();
  if (!pending)
    return NextResponse.json({ detail: "Sign in again." }, { status: 401 });
  if (!pending.enrollmentRequired)
    return NextResponse.json(
      { detail: "MFA is already enrolled." },
      { status: 400 },
    );
  try {
    const response = await djangoFetch("/control/v1/auth/mfa/enroll/", {
      method: "POST",
      body: JSON.stringify({ challenge: pending.challenge }),
    });
    return NextResponse.json(await readResponse(response), {
      status: response.status,
      headers: { "Cache-Control": "no-store" },
    });
  } catch {
    return NextResponse.json(
      { detail: "MFA service unavailable." },
      { status: 503 },
    );
  }
}
