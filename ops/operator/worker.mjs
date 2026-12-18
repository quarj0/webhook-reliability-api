const HOST = "ops.hookstride.com";
const API = "https://api.hookstride.com";
const MARKER = "ops/last-verified-backup.json";
const ARCHIVE = /^\d{8}T\d{6}Z-[a-f0-9]{32}\.dump\.age$/;
const DAYS = new Set(["1", "7", "30"]);
const LEGACY_STATIC = new Set([
  "/",
  "/index.html",
  "/404.html",
  "/app.mjs",
  "/styles.css",
]);

const HEADERS = {
  "Cache-Control": "private, no-store, max-age=0",
  "Content-Security-Policy":
    "default-src 'none'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; font-src 'self' data:; connect-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'",
  "Cross-Origin-Resource-Policy": "same-origin",
  "Referrer-Policy": "no-referrer",
  "X-Content-Type-Options": "nosniff",
  "X-Robots-Tag": "noindex, nofollow",
};

const API_RULES = [
  {
    method: "GET",
    pattern: /^\/api\/delivery\/?$/,
    target: () => "/internal/operator/delivery/",
  },
  {
    method: "GET",
    pattern: /^\/api\/workspaces\/?$/,
    target: () => "/internal/operator/workspaces/",
  },
  {
    method: "POST",
    pattern: /^\/api\/workspaces\/([a-z0-9-]+)\/actions\/?$/,
    target: (m) => `/internal/operator/workspaces/${m[1]}/actions/`,
  },
  {
    method: "GET",
    pattern: /^\/api\/billing\/?$/,
    target: () => "/internal/operator/billing/",
  },
  {
    method: "PATCH",
    pattern: /^\/api\/billing\/refunds\/([A-Za-z0-9_-]+)\/?$/,
    target: (m) => `/internal/operator/billing/refunds/${m[1]}/`,
  },
  {
    method: "GET",
    pattern: /^\/api\/support\/?$/,
    target: () => "/internal/operator/support/",
  },
  {
    method: "GET",
    pattern: /^\/api\/support\/([A-Za-z0-9_-]+)\/?$/,
    target: (m) => `/internal/operator/support/${m[1]}/`,
  },
  {
    method: "PATCH",
    pattern: /^\/api\/support\/([A-Za-z0-9_-]+)\/?$/,
    target: (m) => `/internal/operator/support/${m[1]}/`,
  },
  {
    method: "POST",
    pattern: /^\/api\/support\/([A-Za-z0-9_-]+)\/reply\/?$/,
    target: (m) => `/internal/operator/support/${m[1]}/reply/`,
  },
  {
    method: "GET",
    pattern: /^\/api\/incidents\/?$/,
    target: () => "/internal/operator/incidents/",
  },
  {
    method: "POST",
    pattern: /^\/api\/incidents\/?$/,
    target: () => "/internal/operator/incidents/",
  },
  {
    method: "PATCH",
    pattern: /^\/api\/incidents\/([A-Za-z0-9_-]+)\/?$/,
    target: (m) => `/internal/operator/incidents/${m[1]}/`,
  },
  {
    method: "GET",
    pattern: /^\/api\/maintenance\/?$/,
    target: () => "/internal/operator/maintenance/",
  },
  {
    method: "POST",
    pattern: /^\/api\/maintenance\/?$/,
    target: () => "/internal/operator/maintenance/",
  },
  {
    method: "PATCH",
    pattern: /^\/api\/maintenance\/([A-Za-z0-9_-]+)\/?$/,
    target: (m) => `/internal/operator/maintenance/${m[1]}/`,
  },
  {
    method: "GET",
    pattern: /^\/api\/audit\/?$/,
    target: () => "/internal/operator/audit/",
  },
];

function reply(data, status = 200) {
  return Response.json(data, { status, headers: HEADERS });
}

function isAllowedAssetPath(pathname) {
  if (LEGACY_STATIC.has(pathname)) return true;
  if (
    pathname.startsWith("/_next/static/") &&
    !pathname.includes("..") &&
    !pathname.includes("\\")
  ) {
    return true;
  }
  return false;
}

async function readBackup(bucket, now) {
  try {
    const marker = await bucket.get(MARKER);
    if (!marker) return { state: "unknown", verified_at: null };
    if (marker.size > 1024) throw new Error("Invalid backup marker");
    const { archive, bytes, completed_at: verifiedAt } = await marker.json();
    const age = now - Date.parse(verifiedAt);
    if (
      !ARCHIVE.test(archive) ||
      !Number.isSafeInteger(bytes) ||
      bytes <= 0 ||
      !Number.isFinite(age) ||
      age < 0
    )
      throw new Error("Invalid backup marker");
    const object = await bucket.head("postgres/" + archive);
    if (object?.size !== bytes)
      throw new Error("Verified archive missing or changed");
    return {
      state: age > 3 * 60 * 60 * 1000 ? "overdue" : "verified",
      verified_at: verifiedAt,
    };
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
    if (response.status >= 300 && response.status < 400)
      throw new Error("Status redirected");
    const data = await response.json();
    const checks = Object.fromEntries(
      ["database", "cache", "delivery_pipeline"].map((name) => [
        name,
        typeof data?.checks?.[name] === "boolean" ? data.checks[name] : null,
      ]),
    );
    const state = Object.values(checks).some((value) => value === null)
      ? "unavailable"
      : response.ok && Object.values(checks).every(Boolean)
        ? "operational"
        : "degraded";
    return { state, checks };
  } catch {
    return { state: "unavailable", checks: {} };
  }
}

async function proxyOperatorApi(request, url, assertion) {
  const isMutation = request.method === "POST" || request.method === "PATCH";
  if (isMutation && request.headers.get("Origin") !== `https://${HOST}`) {
    return reply({ error: "invalid_origin" }, 403);
  }

  let matched = null;
  let pathMatchedOtherMethod = false;
  for (const rule of API_RULES) {
    const m = url.pathname.match(rule.pattern);
    if (!m) continue;
    if (rule.method === request.method) {
      matched = { rule, m };
      break;
    }
    pathMatchedOtherMethod = true;
  }

  if (!matched) {
    return pathMatchedOtherMethod
      ? reply({ error: "method_not_allowed" }, 405)
      : reply({ error: "not_found" }, 404);
  }

  const upstreamUrl = API + matched.rule.target(matched.m) + url.search;
  const headers = {
    "X-Hookstride-Operator-Assertion": assertion,
    Accept: "application/json",
  };
  const init = {
    method: request.method,
    headers,
    redirect: "manual",
    cache: "no-store",
    signal: AbortSignal.timeout(12000),
  };

  if (isMutation) {
    headers["Content-Type"] = "application/json";
    init.body = await request.text();
  }

  try {
    const upstream = await fetch(upstreamUrl, init);
    if (upstream.status === 403) {
      return reply({ error: "operator_access_required" }, 403);
    }
    const text = await upstream.text();
    const outHeaders = new Headers(HEADERS);
    outHeaders.set(
      "Content-Type",
      upstream.headers.get("Content-Type") || "application/json",
    );
    return new Response(text, { status: upstream.status, headers: outHeaders });
  } catch {
    return reply({ error: "upstream_unavailable" }, 503);
  }
}

export default {
  async fetch(request, env) {
    const url = new URL(request.url);
    if (url.hostname !== HOST) return reply({ error: "not_found" }, 404);

    const assertion = request.headers.get("Cf-Access-Jwt-Assertion");
    if (!assertion) return reply({ error: "operator_access_required" }, 403);

    if (url.pathname === "/api/overview") {
      if (request.method !== "GET") {
        return reply({ error: "method_not_allowed" }, 405);
      }
      const days = url.searchParams.get("days") ?? "7";
      if (!DAYS.has(days) || url.searchParams.getAll("days").length > 1) {
        return reply({ error: "invalid_period" }, 400);
      }
      try {
        const result = await fetch(
          API + "/internal/operator/overview/?days=" + days,
          {
            headers: {
              "X-Hookstride-Operator-Assertion": assertion,
              Accept: "application/json",
            },
            redirect: "manual",
            cache: "no-store",
            signal: AbortSignal.timeout(12000),
          },
        );
        if (!result.ok) {
          return result.status === 403
            ? reply({ error: "operator_access_required" }, 403)
            : reply({ error: "report_unavailable" }, 503);
        }
        const overview = await result.json();
        const [service, backup] = await Promise.all([
          readService(),
          readBackup(env.BACKUPS, Date.now()),
        ]);
        return reply({ ...overview, operations: { service, backup } });
      } catch {
        return reply({ error: "report_unavailable" }, 503);
      }
    }

    if (url.pathname.startsWith("/api/")) {
      return proxyOperatorApi(request, url, assertion);
    }

    if (request.method !== "GET") {
      return reply({ error: "method_not_allowed" }, 405);
    }

    if (url.pathname === "/favicon.ico") {
      return new Response(null, { status: 204, headers: HEADERS });
    }

    if (!isAllowedAssetPath(url.pathname)) {
      return reply({ error: "not_found" }, 404);
    }

    const asset = await env.ASSETS.fetch(
      new Request(url.origin + url.pathname),
    );
    const headers = new Headers(asset.headers);
    for (const [name, value] of Object.entries(HEADERS)) {
      headers.set(name, value);
    }
    return new Response(asset.body, { status: asset.status, headers });
  },
};
