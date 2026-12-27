import { BlockList, isIP } from "node:net";

const reserved = new BlockList();
for (const [network, prefix] of [
  ["0.0.0.0", 8], ["10.0.0.0", 8], ["100.64.0.0", 10], ["127.0.0.0", 8],
  ["169.254.0.0", 16], ["172.16.0.0", 12], ["192.0.0.0", 24], ["192.0.2.0", 24],
  ["192.88.99.0", 24], ["192.168.0.0", 16], ["198.18.0.0", 15],
  ["198.51.100.0", 24], ["203.0.113.0", 24], ["224.0.0.0", 3],
] as const) reserved.addSubnet(network, prefix, "ipv4");
const globalV6 = new BlockList();
globalV6.addSubnet("2000::", 3, "ipv6");
for (const [network, prefix] of [
  ["2001::", 23], ["2001:db8::", 32], ["2002::", 16], ["3fff::", 20],
  // Cloudflare's cross-zone Worker subrequest address isn't a browser visitor.
  ["2a06:98c0:3600::103", 128],
] as const) reserved.addSubnet(network, prefix, "ipv6");

// Conservative metadata display; the backend independently normalizes and
// validates public addresses. Never use these advisory values for authentication.
export function publicSessionIp(value: unknown, source: unknown): string | null {
  if (source !== "frontend_edge" || typeof value !== "string" ||
      value.length > 45 || value.includes("%")) return null;
  try {
    const family = isIP(value);
    if (family === 4 && !reserved.check(value, "ipv4")) return value;
    if (family === 6 && globalV6.check(value, "ipv6") && !reserved.check(value, "ipv6")) return value;
  } catch { /* fail closed */ }
  return null;
}

export function observedUserAgent(headers: Headers): string | null {
  const candidate = headers.get("user-agent");
  return candidate && candidate.length <= 512 && /^[\x20-\x7e]+$/.test(candidate)
    ? candidate : null;
}

export function browserLoginHeaders(request: Request, extra: HeadersInit = {}): Headers {
  // Only an advisory browser/OS hint is passed to the backend login route.
  // Never relay X-Forwarded-For, X-Real-IP or client-selected visitor headers.
  const headers = new Headers(extra);
  const ua = observedUserAgent(request.headers);
  if (ua) headers.set("User-Agent", ua);
  return headers;
}

export function cloudflareVisitorIp(
  request: Pick<Request, "url" | "headers">,
  edge: string | undefined,
  configuredOrigin: string | undefined,
): string | null {
  // The flag exists only on the deployed Worker. A local Next server or
  // arbitrary public gateway cannot make its user-provided CF header trusted.
  if (edge !== "cloudflare" || !configuredOrigin || request.headers.has("cf-worker")) return null;
  try {
    const origin = new URL(configuredOrigin);
    if (origin.protocol !== "https:" || origin.origin !== configuredOrigin ||
        new URL(request.url).origin !== origin.origin ||
        request.headers.get("host")?.toLowerCase() !== origin.host.toLowerCase()) return null;
  } catch { return null; }
  return publicSessionIp(request.headers.get("cf-connecting-ip"), "frontend_edge");
}
