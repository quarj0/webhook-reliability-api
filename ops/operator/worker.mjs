const HOST = "ops.hookstride.com";
const API = "https://api.hookstride.com";
const MARKER = "ops/last-verified-backup.json";
const ARCHIVE = /^\d{8}T\d{6}Z-[a-f0-9]{32}\.dump\.age$/;
// Daily midnight backups plus a three-hour completion grace period.
const BACKUP_OVERDUE_MS = 27 * 60 * 60 * 1000;
const DAYS = new Set(["1", "7", "30"]);
const STATIC = new Set(["/", "/app.mjs", "/styles.css"]);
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
    if (request.method !== "GET") return reply({ error: "method_not_allowed" }, 405);
    const assertion = request.headers.get("Cf-Access-Jwt-Assertion");
    if (!assertion) return reply({ error: "operator_access_required" }, 403);

    if (url.pathname === "/api/health") {
      try {
        const result = await fetch(API + "/internal/operator/overview/?scope=health", {
          headers: { "X-Hookstride-Operator-Assertion": assertion, Accept: "application/json" },
          redirect: "manual", cache: "no-store", signal: AbortSignal.timeout(5000),
        });
        if (result.status === 403) return reply({ error: "operator_access_required" }, 403);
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
          return result.status === 403 ? reply({ error: "operator_access_required" }, 403) :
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

    if (!STATIC.has(url.pathname)) return reply({ error: "not_found" }, 404);
    const asset = await env.ASSETS.fetch(new Request(url.origin + url.pathname));
    const headers = new Headers(asset.headers);
    for (const [name, value] of Object.entries(HEADERS)) headers.set(name, value);
    return new Response(asset.body, { status: asset.status, headers });
  },
};
