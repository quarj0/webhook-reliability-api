import { createHash, randomBytes } from "node:crypto";
import { NextRequest, NextResponse } from "next/server";
import { sealToken } from "@/lib/session";
import { googleRedirectUri, googleRequestMatchesCallback } from "@/lib/google-redirect";
import { googleBackendMatchesSite, googleSignInEnabled } from "@/lib/google-signin-policy";
import { authenticatedReturnDestination } from "@/lib/support-ticket";

const GOOGLE_AUTHORIZE = "https://accounts.google.com/o/oauth2/v2/auth";
export const runtime = "nodejs";

export async function GET(request: NextRequest) {
  const clientId = process.env.GOOGLE_OAUTH_CLIENT_ID;
  const secret = process.env.GOOGLE_OAUTH_CLIENT_SECRET;
  const siteOrigin = process.env.HOOKSTRIDE_PUBLIC_SITE_ORIGIN;
  const redirect = new URL("/login", request.url);
  const signup = request.nextUrl.searchParams.get("intent") === "signup";
  if (signup) redirect.searchParams.set("signup", "1");
  const next = authenticatedReturnDestination(
    request.nextUrl.searchParams.get("next"),
  );
  if (next) redirect.searchParams.set("next", next);
  const fail = (detail: string) => {
    redirect.searchParams.set("google_error", detail);
    return NextResponse.redirect(redirect, { headers: { "Cache-Control": "no-store" } });
  };
  if (!googleSignInEnabled(siteOrigin)) {
    return fail("Google sign-in is unavailable for this site.");
  }
  if (!googleBackendMatchesSite(siteOrigin, process.env.HOOKSTRIDE_BACKEND_ORIGIN)) {
    return fail("Google sign-in is not configured for this environment.");
  }
  let callback: URL;
  try {
    callback = new URL(googleRedirectUri({
      explicitUri: process.env.HOOKSTRIDE_GOOGLE_REDIRECT_URI,
      siteOrigin,
      requestUrl: request.url,
      requestHost: request.headers.get("host"),
    }));
  } catch {
    return fail("Google sign-in callback is incorrectly configured.");
  }
  // Do not mint a host-only state cookie on a preview/www/loopback alias;
  // start at the configured callback origin and carry only validated intent.
  if (!googleRequestMatchesCallback(request, callback)) {
    const start = new URL("/api/auth/google/start", callback.origin);
    if (signup) start.searchParams.set("intent", "signup");
    if (next) start.searchParams.set("next", next);
    return NextResponse.redirect(start, { headers: { "Cache-Control": "no-store" } });
  }
  if (!clientId || !secret) {
    return fail("Google sign-in is not configured for this environment. Use email or SSO instead.");
  }

  const state = randomBytes(32).toString("base64url");
  const nonce = randomBytes(32).toString("base64url");
  const verifier = randomBytes(48).toString("base64url");
  const challenge = createHash("sha256").update(verifier).digest("base64url");
  const query = new URL(GOOGLE_AUTHORIZE);
  for (const [name, value] of Object.entries({
    client_id: clientId,
    redirect_uri: callback.href,
    response_type: "code",
    scope: "openid email profile",
    state,
    nonce,
    code_challenge: challenge,
    code_challenge_method: "S256",
    prompt: "select_account",
  }))
    query.searchParams.set(name, value);

  const result = NextResponse.redirect(query, {
    headers: { "Cache-Control": "no-store" },
  });
  result.cookies.set(
    "hookstride_google_oauth",
    sealToken(
      JSON.stringify({
        state,
        nonce,
        verifier,
        redirectUri: callback.href,
        next,
        signup,
        createdAt: Date.now(),
      }),
    ),
    {
      httpOnly: true,
      secure: process.env.NODE_ENV === "production",
      sameSite: "lax",
      path: "/api/auth/google",
      maxAge: 600,
    },
  );
  return result;
}
