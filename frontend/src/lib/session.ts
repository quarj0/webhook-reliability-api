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

export async function sessionToken(): Promise<string | null> {
  const store = await cookies();
  const sealed = store.get(SESSION_COOKIE)?.value;
  return sealed ? unsealToken(sealed) : null;
}

export function cookieOptions(expiresAt?: string) {
  const limit = 60 * 60 * 12;
  const remaining = expiresAt
    ? Math.floor((new Date(expiresAt).getTime() - Date.now()) / 1000)
    : limit;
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

export type MFAProof = { challenge: string; enrollmentRequired: boolean };

export async function pendingMfaProof(): Promise<MFAProof | null> {
  const store = await cookies();
  const ciphertext = store.get(MFA_COOKIE)?.value;
  if (!ciphertext) return null;
  const value = unsealToken(ciphertext);
  if (!value) return null;
  try {
    const data = JSON.parse(value) as MFAProof;
    return typeof data.challenge === "string" &&
      data.challenge.length >= 32 &&
      typeof data.enrollmentRequired === "boolean"
      ? data
      : null;
  } catch {
    return null;
  }
}
