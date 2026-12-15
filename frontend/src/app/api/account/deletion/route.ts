import { randomBytes } from "node:crypto";
import { NextResponse } from "next/server";

import { djangoFetch, readResponse } from "@/lib/backend";
import { MFA_COOKIE, SESSION_COOKIE, cookieOptions, sessionToken, validRequestOrigin } from "@/lib/session";
import {
  ERASURE_BROWSER_COOKIE,
  erasureCookieOptions,
} from "@/lib/account-erasure-cookie";

export async function POST(request: Request) {
  if (!validRequestOrigin(request))
    return NextResponse.json({ detail: "Invalid origin." }, { status: 403 });
  const token = await sessionToken();
  if (!token)
    return NextResponse.json({ detail: "Sign in first." }, { status: 401 });
  const browser = randomBytes(32).toString("hex");
  try {
    const backend = await djangoFetch(
      "/control/v2/account/deletion/",
      {
        method: "POST",
        body: JSON.stringify({ browser }),
      },
      token,
    );
    const response = NextResponse.json(await readResponse(backend), {
      status: backend.status,
      headers: { "Cache-Control": "no-store" },
    });
    if (backend.status === 202) {
      response.cookies.set(
        ERASURE_BROWSER_COOKIE,
        browser,
        erasureCookieOptions,
      );
    }
    return response;
  } catch {
    return NextResponse.json(
      { detail: "Could not request account deletion." },
      { status: 503 },
    );
  }
}

export async function DELETE(request: Request) {
  if (!validRequestOrigin(request))
    return NextResponse.json({ detail: "Invalid origin." }, { status: 403 });
  const token = await sessionToken();
  if (!token)
    return NextResponse.json({ detail: "Sign in first." }, { status: 401 });
  const body = await request.json().catch(() => null);
  if (typeof body?.confirmation_email !== "string" || body.confirmation_email.length > 254)
    return NextResponse.json({ detail: "Enter the exact account email." }, { status: 400 });
  try {
    const backend = await djangoFetch("/control/v2/account/deletion/", {
      method: "DELETE",
      body: JSON.stringify({ confirmation_email: body.confirmation_email }),
    }, token);
    const response = NextResponse.json(await readResponse(backend), {
      status: backend.status,
      headers: { "Cache-Control": "no-store" },
    });
    if (backend.status === 202) {
      response.cookies.set(SESSION_COOKIE, "", { ...cookieOptions(), maxAge: 0 });
      response.cookies.set(MFA_COOKIE, "", { ...cookieOptions(), maxAge: 0 });
      response.cookies.set(ERASURE_BROWSER_COOKIE, "", { ...erasureCookieOptions, maxAge: 0 });
    }
    return response;
  } catch {
    return NextResponse.json({ detail: "Account deletion is temporarily unavailable." }, { status: 503 });
  }
}
