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
  if (token) {
    try {
      await djangoFetch("/control/v1/auth/logout/", { method: "POST" }, token);
    } catch {
      /* The browser session is still cleared. */
    }
  }
  const result = NextResponse.json({ success: true });
  result.cookies.set(SESSION_COOKIE, "", { path: "/", maxAge: 0 });
  result.cookies.set(MFA_COOKIE, "", { path: "/", maxAge: 0 });
  return result;
}
