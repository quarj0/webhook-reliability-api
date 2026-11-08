import { NextRequest, NextResponse } from "next/server";

import { djangoFetch } from "@/lib/backend";
import {
  MFA_COOKIE,
  SESSION_COOKIE,
  sessionToken,
  validRequestOrigin,
} from "@/lib/session";

export async function POST(request: NextRequest) {
  if (!validRequestOrigin(request))
    return NextResponse.json({ detail: "Invalid origin." }, { status: 403 });
  const token = await sessionToken();
  let revoked = !token;
  if (token) {
    try {
      const backend = await djangoFetch(
        "/control/v1/auth/logout/",
        { method: "POST" },
        token,
      );
      revoked = backend.ok || backend.status === 401;
    } catch {
      revoked = false;
    }
  }
  // Clear the browser session regardless, but disclose backend failures.
  const result = NextResponse.json(
    { success: true, revocation_unconfirmed: !revoked },
    { headers: { "Cache-Control": "no-store" } },
  );
  result.cookies.set(SESSION_COOKIE, "", { path: "/", maxAge: 0 });
  result.cookies.set(MFA_COOKIE, "", { path: "/", maxAge: 0 });
  return result;
}
