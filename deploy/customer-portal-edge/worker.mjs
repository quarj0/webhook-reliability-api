// Review-only, dedicated customer portal API edge. No dashboard, login,
// merchant, arbitrary upstream or wildcard proxy routes are provided.
const UUID = "[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}";
const routes = [
  [/^\/control\/v2\/portal\/session\/$/, ["GET"]],
  [/^\/control\/v2\/portal\/destination\/$/, ["GET", "PATCH"]],
  [/^\/control\/v2\/portal\/subscriptions\/$/, ["PUT"]],
  [/^\/control\/v2\/portal\/test\/$/, ["POST"]],
  [/^\/control\/v2\/portal\/events\/$/, ["GET"]],
  [new RegExp("^/control/v2/portal/events/" + UUID + "/$"), ["GET"]],
  [new RegExp("^/control/v2/portal/events/" + UUID + "/replay/$"), ["POST"]],
  [new RegExp("^/control/v2/portal/logo/" + UUID + "/$"), ["GET"]],
];
const bytes = new TextEncoder();
const BODY_LIMIT = 32768;
const hex = (input) => [...new Uint8Array(input)].map((v) => v.toString(16).padStart(2, "0")).join("");
const digest = async (value) => hex(await crypto.subtle.digest("SHA-256", value));

const denied = (status = 404) =>
  new Response("Portal unavailable", {
    status, headers: { "Cache-Control": "private, no-store", "Referrer-Policy": "no-referrer" },
  });

async function boundedBody(request) {
  if (!request.body) return new Uint8Array();
  const reader = request.body.getReader();
  const chunks = [];
  let count = 0;
  while (true) {
    const { done, value } = await reader.read();
    if (done) break;
    count += value.length;
    if (count > BODY_LIMIT) {
      await reader.cancel();
      return null;
    }
    chunks.push(value);
  }
  const output = new Uint8Array(count);
  let offset = 0;
  for (const chunk of chunks) {
    output.set(chunk, offset);
    offset += chunk.length;
  }
  return output;
}

export async function handlePortalRequest(request, env, forward = fetch) {
  const url = new URL(request.url);
  const host = url.hostname;
  const origin = "https://" + host;
  const labelPattern = /^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$/;
  if (
    url.protocol !== "https:" || url.port || url.username || url.password ||
    host.length > 253 || host.split(".").length < 3 ||
    host.split(".").some((label) => !labelPattern.test(label)) ||
    ["hookstride.com", "workers.dev", "pages.dev"].some((suffix) =>
      host === suffix || host.endsWith("." + suffix))
  ) return denied();
  const route = routes.find(([regex]) => regex.test(url.pathname));
  if (!route || !route[1].includes(request.method)) return denied();
  if (url.search && !/^\?offset=\d{1,6}$/.test(url.search)) return denied(400);
  const suppliedOrigin = request.headers.get("Origin");
  if ((suppliedOrigin && suppliedOrigin !== origin) || (!suppliedOrigin && request.method !== "GET")) {
    return denied(403);
  }
  const bearer = request.headers.get("Authorization") || "";
  if (!/^Bearer whpor_[A-Za-z0-9_-]{43}$/.test(bearer)) return denied(401);
  const key = env.PORTAL_EDGE_HMAC_KEY || "";
  const api = env.PORTAL_API_ORIGIN;
  if (
    !/^[0-9a-fA-F]{64}$/.test(key) ||
    !["https://api.hookstride.com", "https://api-dev.hookstride.com"].includes(api)
  ) return denied(503);
  // Never read arbitrarily large customer bodies before enforcing a bound.
  const body = await boundedBody(request);
  if (!body) return denied(413);
  if (request.method === "GET" && body.length) return denied(400);
  if (request.method !== "GET" && request.headers.get("Content-Type") !== "application/json") {
    return denied(415);
  }
  const timestamp = String(Math.floor(Date.now() / 1000));
  const target = url.pathname + url.search;
  const signed = JSON.stringify([
    "portal-edge-v1", host, request.method, target, timestamp,
    await digest(bytes.encode(bearer)), await digest(body),
  ]);
  const macKey = await crypto.subtle.importKey(
    "raw", Uint8Array.from(key.match(/../g).map((value) => parseInt(value, 16))),
    { name: "HMAC", hash: "SHA-256" }, false, ["sign"],
  );
  const mac = hex(await crypto.subtle.sign("HMAC", macKey, bytes.encode(signed)));
  const headers = new Headers({
    Authorization: bearer,
    Origin: origin,
    "X-Hookstride-Portal-Host": host,
    "X-Hookstride-Portal-Time": timestamp,
    "X-Hookstride-Portal-Signature": mac,
  });
  if (request.method !== "GET") headers.set("Content-Type", "application/json");
  // Rebuild the upstream request: no cookies, forwarded Host, or client
  // supplied assertion headers. Never follow a redirected backend response.
  let upstream;
  try {
    upstream = await forward(api + target, {
      method: request.method, headers, redirect: "manual",
      ...(request.method === "GET" ? {} : { body }),
    });
  } catch {
    return denied(503);
  }
  if (upstream.status >= 300 && upstream.status < 400) return denied(502);
  const responseHeaders = new Headers({
    "Cache-Control": "private, no-store",
    "Referrer-Policy": "no-referrer",
    "X-Content-Type-Options": "nosniff",
  });
  for (const name of ["Content-Type", "Retry-After"]) {
    if (upstream.headers.has(name)) responseHeaders.set(name, upstream.headers.get(name));
  }
  return new Response(upstream.body, { status: upstream.status, headers: responseHeaders });
}

export default { fetch(request, env) { return handlePortalRequest(request, env); } };
