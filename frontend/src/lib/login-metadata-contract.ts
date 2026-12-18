import { createHash, createHmac } from "node:crypto";
import { isIP } from "node:net";

// This helper is used only by server routes. Metadata is informational:
// user-agent is self-reported and IP is the address observed by the edge.
export function buildLoginMetadataAttestation(
  request: Pick<Request, "url" | "headers">,
  token: string,
  secret: string,
  publicOrigin: string,
  timestamp = Math.floor(Date.now() / 1000),
): { body: string; signature: string } | null {
  if (secret.length < 32 || !publicOrigin || !token.startsWith("whrctl_")) return null;
  try {
    if (new URL(request.url).origin !== new URL(publicOrigin).origin) return null;
  } catch {
    return null;
  }
  // This key is provisioned only into the matching trusted Cloudflare Worker.
  // Do not read forwarded-for, X-Real-IP or the API's own Cloudflare header.
  const candidate = request.headers.get("cf-connecting-ip") || "";
  const workerSubrequest =
    request.headers.has("cf-worker") || candidate.toLowerCase() === "2a06:98c0:3600::103";
  const ip =
    request.headers.has("cf-ray") && !workerSubrequest &&
    !candidate.includes("%") && isIP(candidate)
      ? candidate
      : null;
  const ua = request.headers.get("user-agent") || "";
  const user_agent = ua.length > 0 && ua.length <= 512 && /^[\x20-\x7e]+$/.test(ua)
    ? ua : null;
  const body = JSON.stringify({ timestamp, ip, user_agent });
  const digest = createHash("sha256").update(token, "utf8").digest("hex");
  const signature = createHmac("sha256", secret)
    .update("hookstride-login-metadata:v1\n" + digest + "\n" + body, "utf8")
    .digest("hex");
  return { body, signature };
}
