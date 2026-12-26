const HOST = "ops.hookstride.com";
const API = "https://api.hookstride.com";
const MARKER = "ops/last-verified-backup.json";
const ARCHIVE = /^\d{8}T\d{6}Z-[a-f0-9]{32}\.dump\.age$/;
// Daily midnight backups plus a three-hour completion grace period.
const BACKUP_OVERDUE_MS = 27 * 60 * 60 * 1000;
const DAYS = new Set(["1", "7", "30"]);
const STATIC = new Map([["/legacy", "/legacy/desk.html"], ["/overview", "/legacy/index.html"], ["/legacy/overview", "/legacy/index.html"], ["/app.mjs", "/legacy/app.mjs"], ["/desk.mjs", "/legacy/desk.mjs"], ["/styles.css", "/legacy/styles.css"]]);
const NEXT_ASSET = /^\/_next\/static\/(?:[A-Za-z0-9_-][A-Za-z0-9._-]*\/)*[A-Za-z0-9_-][A-Za-z0-9._-]*\.(?:js|css|woff2|woff|png|svg|webp)$/;

// Produced from the actual compiled HTML by the static build. Do not grant
// arbitrary inline scripts: the same-origin entry has only these exact hashes.
import { NEXT_SCRIPT_HASHES } from "./web/.next/operator-csp.generated.mjs";
const NEXT_CSP = "default-src 'none'; script-src 'self' " + NEXT_SCRIPT_HASHES.join(" ") + "; style-src 'self' 'unsafe-inline'; img-src 'self' data:; font-src 'self'; connect-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'";
const UUID = "[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}";
const DESK = new RegExp("^/api/(?:tickets(?:/" + UUID + ")?|customers(?:/" + UUID + ")?|projects/" + UUID + "(?:/events/" + UUID + ")?|audit|support-reports|announcements)$");
const SLUG = "[A-Za-z0-9_-]{1,80}";
const TICKET_WRITE = new RegExp("^/api/tickets/" + UUID + "$");
// Explicit allowlist for the new dashboard's same-origin API paths.
const REDESIGN_DESK = new RegExp("^/internal/operator/(?:support(?:/" + UUID + "(?:/reply)?)?|audit|workspaces(?:/" + SLUG + "/actions)?|billing(?:/refunds/" + UUID + ")?|delivery(?:/destinations/" + UUID + "/pause)?|incidents(?:/" + UUID + "(?:/publish)?|/provider(?:/[1-9][0-9]{0,19})?)?|maintenance(?:/" + UUID + "(?:/publish)?)?)/$");
const REDESIGN_WRITE = new RegExp("^/internal/operator/(?:support/" + UUID + "(?:/reply)?|workspaces/" + SLUG + "/actions|billing/refunds/" + UUID + "|delivery/destinations/" + UUID + "/pause|incidents(?:/" + UUID + "(?:/publish)?)?|maintenance(?:/" + UUID + "(?:/publish)?)?)/$");
const REDESIGN_REPLY = new RegExp("^/internal/operator/support/" + UUID + "/reply/$");


async function boundedBody(request) {
  if (!request.body) return null;
  const reader = request.body.getReader();
  const chunks = [];
  let size = 0;
  try {
    while (true) {
      const { done, value } = await reader.read();
      if (done) break;
      size += value.byteLength;
      if (size > 24000) { await reader.cancel(); return null; }
      chunks.push(value);
    }
    const body = new Uint8Array(size);
    let offset = 0;
    for (const chunk of chunks) { body.set(chunk, offset); offset += chunk.byteLength; }
    return body;
  } finally {
    reader.releaseLock();
  }
}

const DESTINATION_HOLD = new RegExp("^/internal/operator/delivery/destinations/" + UUID + "/pause/$");

const WORKSPACE_ACTION = new RegExp("^/internal/operator/workspaces/" + SLUG + "/actions/$");

async function proxyDesk(request, url, assertion) {
  const headers = { "X-Hookstride-Operator-Assertion": assertion, Accept: "application/json" };
  let body;
  if (request.method === "POST") {
    if (!TICKET_WRITE.test(url.pathname) && !REDESIGN_WRITE.test(url.pathname) &&
        url.pathname !== "/api/announcements") return reply({ error: "method_not_allowed" }, 405);
    if (request.headers.get("Origin") !== url.origin ||
        request.headers.get("Content-Type")?.split(";")[0].trim().toLowerCase() !== "application/json") {
      return reply({ error: "invalid_origin_or_content_type" }, 403);
    }
    if (url.search) return reply({ error: "invalid_request" }, 400);
    try {
      body = await boundedBody(request);
    } catch {
      return reply({ error: "invalid_body" }, 400);
    }
    if (!body) return reply({ error: "invalid_body" }, 413);
    headers["Content-Type"] = "application/json";
  }
  if (url.search.length > 1500) return reply({ error: "invalid_query" }, 400);
  try {
    const path = REDESIGN_DESK.test(url.pathname)
      ? url.pathname
      : "/internal/operator/" + url.pathname.slice(5) + "/";
    const upstream = await fetch(API + path + url.search, {
      method: request.method, headers, body, redirect: "manual", cache: "no-store",
      signal: AbortSignal.timeout(12000),
    });
    if ([401, 403].includes(upstream.status)) return reply({ error: "operator_access_required" }, 403);
    if (upstream.status === 202 && request.method === "POST") {
      if (DESTINATION_HOLD.test(path)) return reply(await upstream.json(), 202);
      if (WORKSPACE_ACTION.test(path)) {
        const data = await upstream.json();
        if (["suspend_workspace", "restore_workspace"].includes(data.action) && data.runtime === "cross_runtime" &&
            data.applied === false && ["pending", "unconfirmed"].includes(data.status)) {
          return reply(data, 202);
        }
      }
    }
    if (![200, 400, 404, 409, 429].includes(upstream.status)) return reply({ error: "desk_unavailable" }, 503);
    if (!upstream.ok) {
      const conflict = REDESIGN_DESK.test(url.pathname) ? "stale_resource" : "stale_ticket";
      return reply({ error: {400:"invalid_request",404:"not_found",409:conflict,429:"rate_limited"}[upstream.status] }, upstream.status);
    }
    return reply(await upstream.json());
  } catch {
    return reply({ error: "desk_unavailable" }, 503);
  }
}
const HEADERS = {
  "Cache-Control": "private, no-store, max-age=0",
  "Content-Security-Policy": "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'",
  "Cross-Origin-Resource-Policy": "same-origin",
  "Referrer-Policy": "no-referrer",
  "X-Content-Type-Options": "nosniff",
  "X-Robots-Tag": "noindex, nofollow",
};

function reply(data, status = 200) {
  return Response.json(data, { status, headers: HEADERS });
}

async function readBackup(bucket, now) {
  try {
    const marker = await bucket.get(MARKER);
    if (!marker) return { state: "unknown", verified_at: null };
    if (marker.size > 1024) throw new Error("Invalid backup marker");
    const { archive, bytes, completed_at: verifiedAt } = await marker.json();
    const age = now - Date.parse(verifiedAt);
    if (!ARCHIVE.test(archive) || !Number.isSafeInteger(bytes) || bytes <= 0 ||
        !Number.isFinite(age) || age < 0) throw new Error("Invalid backup marker");
    const object = await bucket.head("postgres/" + archive);
    if (object?.size !== bytes) throw new Error("Verified archive missing or changed");
    return { state: age > BACKUP_OVERDUE_MS ? "overdue" : "verified", verified_at: verifiedAt };
  } catch {
    return { state: "unavailable", verified_at: null };
  }
}

async function readService() {
  try {
    const response = await fetch(API + "/status/", {
      redirect: "manual",
      cache: "no-store",
      signal: AbortSignal.timeout(3000),
    });
    if (response.status >= 300 && response.status < 400) throw new Error("Status redirected");
    const data = await response.json();
    const checks = Object.fromEntries(
      ["database", "cache", "delivery_pipeline"].map(name => [
        name, typeof data?.checks?.[name] === "boolean" ? data.checks[name] : null,
      ]),
    );
    const state = Object.values(checks).some(value => value === null) ? "unavailable" :
      response.ok && Object.values(checks).every(Boolean) ? "operational" : "degraded";
    return { state, checks };
  } catch {
    return { state: "unavailable", checks: {} };
  }
}

export default {
  async fetch(request, env) {
    const url = new URL(request.url);
    if (url.hostname !== HOST) return reply({ error: "not_found" }, 404);
    if (!["GET", "POST"].includes(request.method)) return reply({ error: "method_not_allowed" }, 405);
    const assertion = request.headers.get("Cf-Access-Jwt-Assertion");
    if (!assertion) return reply({ error: "operator_access_required" }, 403);

    if (DESK.test(url.pathname) || REDESIGN_DESK.test(url.pathname)) {
      if (REDESIGN_REPLY.test(url.pathname) && request.method !== "POST") {
        return reply({ error: "method_not_allowed" }, 405);
      }
      return proxyDesk(request, url, assertion);
    }
    if (request.method !== "GET") return reply({ error: "method_not_allowed" }, 405);

    if (url.pathname === "/api/health") {
      try {
        const result = await fetch(API + "/internal/operator/overview/?scope=health", {
          headers: { "X-Hookstride-Operator-Assertion": assertion, Accept: "application/json" },
          redirect: "manual", cache: "no-store", signal: AbortSignal.timeout(5000),
        });
        if ([401, 403].includes(result.status)) return reply({ error: "operator_access_required" }, 403);
        if (!result.ok || (await result.json())?.authorized !== true) {
          return reply({ error: "health_unavailable" }, 503);
        }
        const [service, backup] = await Promise.all([readService(), readBackup(env.BACKUPS, Date.now())]);
        return reply({ as_of: new Date().toISOString(), service, backup });
      } catch {
        return reply({ error: "health_unavailable" }, 503);
      }
    }

    if (url.pathname === "/api/overview") {
      const days = url.searchParams.get("days") ?? "7";
      const includeOperations = url.searchParams.get("include_operations") ?? "1";
      if (!DAYS.has(days) || url.searchParams.getAll("days").length > 1 || !["0", "1"].includes(includeOperations) || url.searchParams.getAll("include_operations").length > 1) {
        return reply({ error: "invalid_period" }, 400);
      }
      try {
        const result = await fetch(API + "/internal/operator/overview/?days=" + days, {
          headers: { "X-Hookstride-Operator-Assertion": assertion, Accept: "application/json" },
          redirect: "manual",
          cache: "no-store",
          signal: AbortSignal.timeout(12000),
        });
        if (!result.ok) {
          return [401, 403].includes(result.status) ? reply({ error: "operator_access_required" }, 403) :
            reply({ error: "report_unavailable" }, 503);
        }
        const overview = await result.json();
        if (includeOperations === "0") return reply(overview);
        const [service, backup] = await Promise.all([
          readService(),
          readBackup(env.BACKUPS, Date.now()),
        ]);
        return reply({ ...overview, operations: { service, backup } });
      } catch {
        return reply({ error: "report_unavailable" }, 503);
      }
    }

    const shell = url.pathname === "/";
    const assetPath = shell ? "/index.html" : (STATIC.get(url.pathname) || (NEXT_ASSET.test(url.pathname) ? url.pathname : null));
    if (!assetPath) return reply({ error: "not_found" }, 404);
    const asset = await env.ASSETS.fetch(new Request(url.origin + assetPath));
    const headers = new Headers(asset.headers);
    for (const [name, value] of Object.entries(HEADERS)) headers.set(name, value);
    if (shell && asset.ok) headers.set("Content-Security-Policy", NEXT_CSP);
    return new Response(asset.body, { status: asset.status, headers });
  },
};
