import "server-only";

import {
  createCipheriv,
  createDecipheriv,
  createHash,
  randomBytes,
} from "node:crypto";
import { cookies } from "next/headers";

export const SESSION_COOKIE = "hookstride_web_session";
export const MFA_COOKIE = "hookstride_mfa_pending";

// The encrypted cookie must carry its own absolute expiry; Max-Age is
// enforced by the browser but can be bypassed if a cookie is replayed.
const WEB_SESSION_LIFETIME_MS = 12 * 60 * 60 * 1000;
const MFA_PENDING_LIFETIME_MS = 10 * 60 * 1000;

function key(): Buffer {
  const secret = process.env.HOOKSTRIDE_SESSION_SECRET;
  if (!secret || secret.length < 32) {
    throw new Error(
      "HOOKSTRIDE_SESSION_SECRET must contain at least 32 characters",
    );
  }
  return createHash("sha256").update(secret).digest();
}

export function sealToken(value: string): string {
  const iv = randomBytes(12);
  const cipher = createCipheriv("aes-256-gcm", key(), iv);
  const encrypted = Buffer.concat([
    cipher.update(value, "utf8"),
    cipher.final(),
  ]);
  return Buffer.concat([iv, cipher.getAuthTag(), encrypted]).toString(
    "base64url",
  );
}

export function unsealToken(value: string): string | null {
  try {
    const bytes = Buffer.from(value, "base64url");
    if (bytes.length < 29) return null;
    const decipher = createDecipheriv(
      "aes-256-gcm",
      key(),
      bytes.subarray(0, 12),
    );
    decipher.setAuthTag(bytes.subarray(12, 28));
    return Buffer.concat([
      decipher.update(bytes.subarray(28)),
      decipher.final(),
    ]).toString("utf8");
  } catch {
    return null;
  }
}

export function sealSessionToken(
  token: string,
  backendExpiresAt: string,
): string {
  const backendExpiry = Date.parse(backendExpiresAt);
  const now = Date.now();
  if (
    !(token.startsWith("whrctl_") || token.startsWith("whrsam_")) ||
    !Number.isFinite(backendExpiry) ||
    backendExpiry <= now
  ) {
    throw new Error("Invalid session token or expiration.");
  }
  return sealToken(
    JSON.stringify({
      version: 1,
      token,
      expiresAt: Math.min(backendExpiry, now + WEB_SESSION_LIFETIME_MS),
    }),
  );
}

export function unsealSessionToken(value: string): string | null {
  const plaintext = unsealToken(value);
  if (!plaintext) return null;
  try {
    const state = JSON.parse(plaintext) as {
      version?: unknown;
      token?: unknown;
      expiresAt?: unknown;
    };
    const expiresAt = state.expiresAt;
    return state.version === 1 &&
      typeof state.token === "string" &&
      (state.token.startsWith("whrctl_") || state.token.startsWith("whrsam_")) &&
      typeof expiresAt === "number" &&
      Number.isSafeInteger(expiresAt) &&
      expiresAt > Date.now() &&
      expiresAt <= Date.now() + WEB_SESSION_LIFETIME_MS
      ? state.token
      : null;
  } catch {
    // Legacy cookies had no authenticated expiry and must fail closed.
    return null;
  }
}

export async function sessionToken(): Promise<string | null> {
  const store = await cookies();
  const sealed = store.get(SESSION_COOKIE)?.value;
  return sealed ? unsealSessionToken(sealed) : null;
}

export function cookieOptions(expiresAt?: string) {
  const limit = WEB_SESSION_LIFETIME_MS / 1000;
  const secondsUntilBackendExpiry = expiresAt
    ? Math.floor((Date.parse(expiresAt) - Date.now()) / 1000)
    : limit;
  const remaining = Number.isFinite(secondsUntilBackendExpiry)
    ? secondsUntilBackendExpiry
    : 0;
  return {
    httpOnly: true as const,
    sameSite: "lax" as const,
    secure: process.env.NODE_ENV === "production",
    path: "/",
    maxAge: Math.max(0, Math.min(limit, remaining)),
  };
}

export function validRequestOrigin(request: Request): boolean {
  // Behind Next.js dev servers and reverse proxies, request.url may carry an
  // internal hostname. Compare the browser's Origin to the actual Host header.
  // Only browser-initiated same-origin mutations are supported by these routes.
  const origin = request.headers.get("origin");
  const host = request.headers.get("host");
  const fetchSite = request.headers.get("sec-fetch-site");
  // Refuse browser-reported cross-site/same-site-subdomain mutations.
  // Strict Origin/Host matching still protects older browser clients.
  if (fetchSite && fetchSite !== "same-origin" && fetchSite !== "none") {
    return false;
  }
  if (!origin || !host) return false;
  try {
    const parsed = new URL(origin);
    const validScheme =
      parsed.protocol === "https:" ||
      (process.env.NODE_ENV !== "production" && parsed.protocol === "http:");
    return (
      validScheme &&
      origin === parsed.origin &&
      parsed.host.toLowerCase() === host.toLowerCase()
    );
  } catch {
    return false;
  }
}

export type MFAProof = {
  challenge: string;
  enrollmentRequired: boolean;
  canSkip?: boolean;
};

export function sealPendingMfaProof(proof: MFAProof): string {
  return sealToken(
    JSON.stringify({
      ...proof,
      expiresAt: Date.now() + MFA_PENDING_LIFETIME_MS,
    }),
  );
}

export async function pendingMfaProof(): Promise<MFAProof | null> {
  const store = await cookies();
  const ciphertext = store.get(MFA_COOKIE)?.value;
  if (!ciphertext) return null;
  const value = unsealToken(ciphertext);
  if (!value) return null;
  try {
    const data = JSON.parse(value) as MFAProof & { expiresAt?: number };
    return typeof data.challenge === "string" &&
      data.challenge.length >= 32 &&
      typeof data.enrollmentRequired === "boolean" &&
      typeof data.expiresAt === "number" &&
      Number.isSafeInteger(data.expiresAt) &&
      data.expiresAt > Date.now() &&
      data.expiresAt <= Date.now() + MFA_PENDING_LIFETIME_MS
      ? {
          challenge: data.challenge,
          enrollmentRequired: data.enrollmentRequired,
          canSkip: data.canSkip === true,
        }
      : null;
  } catch {
    return null;
  }
}
