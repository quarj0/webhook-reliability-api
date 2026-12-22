import { createHash, randomBytes } from "node:crypto";
import { NextRequest, NextResponse } from "next/server";
import { sealToken } from "@/lib/session";
import { googleRedirectUri } from "@/lib/google-redirect";
import { googleSignInEnabled } from "@/lib/google-signin-policy";
import { authenticatedReturnDestination } from "@/lib/support-ticket";

const GOOGLE_AUTHORIZE = "https://accounts.google.com/o/oauth2/v2/auth";
export const runtime = "nodejs";

export async function GET(request: NextRequest) {
  const clientId = process.env.GOOGLE_OAUTH_CLIENT_ID;
  const secret = process.env.GOOGLE_OAUTH_CLIENT_SECRET;
  const redirect = new URL("/login", request.url);
  const next = authenticatedReturnDestination(
    request.nextUrl.searchParams.get("next"),
  );
  if (next) redirect.searchParams.set("next", next);
  if (!googleSignInEnabled(process.env.HOOKSTRIDE_PUBLIC_SITE_ORIGIN)) {
    redirect.searchParams.set(
      "google_error",
      "Google sign-in is disabled on the development site.",
    );
    return NextResponse.redirect(redirect);
  }
  if (!clientId || !secret) {
    redirect.searchParams.set(
      "google_error",
      "Google sign-in is not configured for this environment.",
    );
    return NextResponse.redirect(redirect);
  }
  // Cloudflare already binds HOOKSTRIDE_PUBLIC_SITE_ORIGIN per environment.
  // Prefer that canonical origin over the request host, so www and the apex
  // share one registered Google callback without another Worker binding.
  // An explicit redirect URI is still supported for local/test deployments.
  const redirectUri = googleRedirectUri({
    explicitUri: process.env.HOOKSTRIDE_GOOGLE_REDIRECT_URI,
    siteOrigin: process.env.HOOKSTRIDE_PUBLIC_SITE_ORIGIN,
    requestUrl: request.url,
  });
  const callback = new URL(redirectUri);
  if (
    callback.pathname !== "/api/auth/google/callback" ||
    (process.env.NODE_ENV === "production" && callback.protocol !== "https:")
  ) {
    redirect.searchParams.set(
      "google_error",
      "Google sign-in callback is incorrectly configured.",
    );
    return NextResponse.redirect(redirect);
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

  const signup = request.nextUrl.searchParams.get("intent") === "signup";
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
