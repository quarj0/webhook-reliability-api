import "server-only";

import { createHash, createHmac } from "node:crypto";
import { djangoFetch } from "@/lib/backend";
import { cloudflareVisitorIp, observedUserAgent } from "@/lib/login-metadata-values";

// Attach metadata to the newly issued bearer only. It is optional for login;
// a failed or uncommissioned metadata service must never lock out the user.
export async function attestLoginMetadata(request: Request, token: string): Promise<void> {
  try {
    const secret = process.env.HOOKSTRIDE_LOGIN_METADATA_SECRET;
    if (!secret || secret.length < 32 || !/^(whrctl|whrsam)_[^\s]+$/.test(token)) return;
    const ip = cloudflareVisitorIp(
      request, process.env.HOOKSTRIDE_LOGIN_METADATA_EDGE, process.env.HOOKSTRIDE_PUBLIC_SITE_ORIGIN,
    );
    const userAgent = observedUserAgent(request.headers);
    if (!ip && !userAgent) return;
    const body = JSON.stringify({ timestamp: Math.floor(Date.now() / 1000), ip, user_agent: userAgent });
    const digest = createHash("sha256").update(token, "utf8").digest("hex");
    const signature = createHmac("sha256", secret)
      .update(`hookstride-login-metadata:v1\n${digest}\n`, "utf8")
      .update(body, "utf8").digest("hex");
    await djangoFetch("/control/v2/security/sessions/metadata/", {
      method: "POST", body,
      headers: { "X-Hookstride-Login-Metadata-Signature": signature },
      signal: AbortSignal.timeout(2000),
    }, token);
  } catch { /* login and existing authentication behavior remain unchanged */ }
}
