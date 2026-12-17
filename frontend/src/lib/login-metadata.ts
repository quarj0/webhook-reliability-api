import "server-only";

import { djangoFetch } from "@/lib/backend";
import { buildLoginMetadataAttestation } from "@/lib/login-metadata-contract";

// Only call after a verified sign-in or authenticator session replacement.
// A metadata outage must never invalidate an otherwise successful login.
export async function recordLoginMetadata(request: Request, token: string) {
  try {
    const attestation = buildLoginMetadataAttestation(
      request, token,
      process.env.HOOKSTRIDE_LOGIN_METADATA_SECRET || "",
      process.env.HOOKSTRIDE_PUBLIC_SITE_ORIGIN || "",
    );
    if (!attestation) return;
    await djangoFetch("/control/v2/security/sessions/metadata/", {
      method: "POST",
      headers: { "X-Hookstride-Login-Metadata-Signature": attestation.signature },
      body: attestation.body,
      signal: AbortSignal.timeout(2000),
    }, token);
  } catch {
    // Do not log personal metadata, token, signature or raw upstream errors.
  }
}
