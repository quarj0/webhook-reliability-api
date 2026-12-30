import { NextRequest, NextResponse } from "next/server";
import { djangoFetch, readResponse } from "@/lib/backend";
import { attestLoginMetadata } from "@/lib/login-metadata";
import { browserLoginHeaders } from "@/lib/login-metadata-values";
import { googleBackendMatchesSite, googleSignInEnabled } from "@/lib/google-signin-policy";
import { googleRedirectUri, googleRequestMatchesCallback } from "@/lib/google-redirect";
import { authenticatedReturnDestination } from "@/lib/support-ticket";
import {
  cookieOptions,
  MFA_COOKIE,
  sealPendingMfaProof,
  sealSessionToken,
  SESSION_COOKIE,
  unsealToken,
} from "@/lib/session";

export const runtime = "nodejs";

type State = {
  state: string;
  nonce: string;
  verifier: string;
  redirectUri: string;
  createdAt: number;
  signup?: boolean;
  next?: string | null;
};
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

function failure(request: NextRequest, detail: string, next?: string | null, signup = false) {
  const login = new URL("/login", request.url);
  login.searchParams.set("google_error", detail);
  if (signup) login.searchParams.set("signup", "1");
  if (next) login.searchParams.set("next", next);
  const result = NextResponse.redirect(login, {
    headers: { "Cache-Control": "no-store" },
  });
  result.cookies.set("hookstride_google_oauth", "", {
    path: "/api/auth/google",
    maxAge: 0,
  });
  return result;
}

export async function GET(request: NextRequest) {
  const siteOrigin = process.env.HOOKSTRIDE_PUBLIC_SITE_ORIGIN;
  if (!googleSignInEnabled(siteOrigin) ||
      !googleBackendMatchesSite(siteOrigin, process.env.HOOKSTRIDE_BACKEND_ORIGIN)) {
    return failure(request, "Google sign-in is unavailable for this environment.");
  }
  const raw = request.cookies.get("hookstride_google_oauth")?.value;
  const payload = raw ? unsealToken(raw) : null;
  let state: State;
  try {
    if (!payload) throw new Error();
    state = JSON.parse(payload) as State;
    if (
      !state.state ||
      !state.nonce ||
      !state.verifier ||
      !state.redirectUri ||
      !Number.isFinite(state.createdAt) ||
      Date.now() - state.createdAt > 600_000 ||
      state.createdAt > Date.now() + 60_000
    )
      throw new Error();
  } catch {
    return failure(request, "Google sign-in expired. Please try again.");
  }
  const params = request.nextUrl.searchParams;
  const next =
    typeof state.next === "string"
      ? authenticatedReturnDestination(state.next)
      : null;
  const destination = next ?? "/dashboard";
  const fail = (detail: string) => failure(request, detail, next, state.signup === true);
  try {
    const callback = new URL(googleRedirectUri({
      explicitUri: process.env.HOOKSTRIDE_GOOGLE_REDIRECT_URI,
      siteOrigin,
      requestUrl: request.url,
      requestHost: request.headers.get("host"),
    }));
    if (state.redirectUri !== callback.href || !googleRequestMatchesCallback(request, callback)) {
      return fail("Invalid Google sign-in callback. Please try again.");
    }
  } catch {
    return fail("Google sign-in callback is incorrectly configured.");
  }
  if (params.get("error"))
    return fail("Google sign-in was cancelled or declined.");
  if (params.get("state") !== state.state || !params.get("code")) {
    return fail("Invalid Google sign-in state. Please try again.");
  }
  const clientId = process.env.GOOGLE_OAUTH_CLIENT_ID;
  const clientSecret = process.env.GOOGLE_OAUTH_CLIENT_SECRET;
  if (!clientId || !clientSecret)
    return fail("Google sign-in is not configured.");

  try {
    const response = await fetch("https://oauth2.googleapis.com/token", {
      method: "POST",
      cache: "no-store",
      // Never forward the authorization code or client secret to a redirect.
      redirect: "manual",
      headers: { "Content-Type": "application/x-www-form-urlencoded" },
      body: new URLSearchParams({
        code: params.get("code")!,
        client_id: clientId,
        client_secret: clientSecret,
        redirect_uri: state.redirectUri,
        grant_type: "authorization_code",
        code_verifier: state.verifier,
      }),
      signal: AbortSignal.timeout(12000),
    });
    if (!response.ok) return fail("Google sign-in could not be completed.");
    const token = (await response.json()) as { id_token?: string };
    if (typeof token.id_token !== "string")
      return fail("Google did not return an identity token.");

    const django = await djangoFetch("/control/v2/auth/google/verify/", {
      method: "POST",
      headers: browserLoginHeaders(request, { "X-Hookstride-MFA-Flow": "next" }),
      body: JSON.stringify({
        id_token: token.id_token,
        nonce: state.nonce,
        signup: state.signup === true,
      }),
    });
    const verified = (await readResponse(django)) as Verified;
    if (!django.ok) {
      // Never send a raw ID or access token back to the browser.
      const detail =
        typeof verified.detail === "string"
          ? verified.detail
          : "Google verification failed. Sign in with email if your account is not linked.";
      return fail(detail.slice(0, 180));
    }
    if (django.status === 202 && verified.requires_mfa && verified.challenge) {
      const result = NextResponse.redirect(
        new URL("/mfa?next=" + encodeURIComponent(destination), request.url),
        { headers: { "Cache-Control": "no-store" } },
      );
      result.cookies.set(
        MFA_COOKIE,
        sealPendingMfaProof({
          challenge: verified.challenge,
          enrollmentRequired: Boolean(verified.enrollment_required),
          canSkip: verified.can_skip_enrollment === true,
        }),
        cookieOptions(new Date(Date.now() + 600_000).toISOString()),
      );
      result.cookies.set("hookstride_google_oauth", "", {
        path: "/api/auth/google",
        maxAge: 0,
      });
      return result;
    }
    if (!verified.token || !verified.expires_at) {
      return fail("Invalid response from Google sign-in. Try again.");
    }
    const result = NextResponse.redirect(new URL(destination, request.url), {
      headers: { "Cache-Control": "no-store" },
    });
    result.cookies.set(
      SESSION_COOKIE,
      sealSessionToken(verified.token, verified.expires_at),
      cookieOptions(verified.expires_at),
    );
    result.cookies.set("hookstride_google_oauth", "", {
      path: "/api/auth/google",
      maxAge: 0,
    });
    await attestLoginMetadata(request, verified.token);
    return result;
  } catch {
    return fail("Google sign-in is temporarily unavailable.");
  }
}
