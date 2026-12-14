import assert from "node:assert/strict";
import { readFileSync, realpathSync } from "node:fs";
import { createRequire } from "node:module";
import { test } from "node:test";
import { fileURLToPath } from "node:url";
import ts from "typescript";

// Use the same pinned workerd/Miniflare as the Cloudflare Vite plugin.
const require = createRequire(realpathSync(fileURLToPath(import.meta.resolve("@cloudflare/vite-plugin"))));
const { Miniflare, convertV4MiniflareOptions } = require("miniflare");
function compile(path) {
  return ts.transpileModule(readFileSync(new URL(path, import.meta.url), "utf8"), {
    compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.ESNext },
  }).outputText;
}
const route = compile("../../src/app/api/public-status/route.ts")
  .replace('"next/server"', '"./response.js"')
  .replace('"@/lib/status-origin"', '"./origin.js"');
const modules = [
  { type: "ESModule", path: "entry.js", contents: 'import { GET } from "./route.js"; export default { fetch: GET };' },
  { type: "ESModule", path: "route.js", contents: route },
  { type: "ESModule", path: "origin.js", contents: compile("../../src/lib/status-origin.ts") },
  // Only Next's response serialization is substituted. The actual route,
  // resolver, fetch, timeout, cache and redirect handling run inside workerd.
  { type: "ESModule", path: "response.js", contents: "export const NextResponse = Response;" },
];
const cases = [
  { name: "healthy", http: 200, body: { status: "operational" }, status: "operational" },
  { name: "sampled", http: 200, body: { status: "operational",
    database_probe: { mode: "sampled", interval_seconds: 21600, checked_at: new Date(Date.now() - 600_000).toISOString() } },
    status: "operational" },
  { name: "stale-sample", http: 200, body: { status: "operational",
    database_probe: { mode: "sampled", interval_seconds: 21600, checked_at: new Date(Date.now() - 25_200_000).toISOString() } },
    reason: "backend_response_invalid" },
  { name: "missing-sample", http: 200, body: { status: "operational",
    database_probe: { mode: "sampled", checked_at: null } }, reason: "backend_response_invalid" },
  { name: "degraded", http: 503, body: { status: "degraded" }, status: "degraded" },
  { name: "not-ready", http: 503, body: { status: "not_ready" }, status: "degraded" },
  { name: "failed-health", http: 503, body: { status: "operational" }, reason: "backend_unexpected_status" },
  { name: "invalid-json", raw: "not json", reason: "backend_response_invalid" },
  { name: "html", raw: "<html>error</html>", type: "text/html", reason: "backend_response_invalid" },
  { name: "oversized", raw: "x".repeat(2049), reason: "backend_response_invalid" },
  ...[301, 302, 303, 307, 308].map(http => ({
    name: "redirect-" + http, http, body: { status: "degraded" }, reason: "backend_unexpected_status",
  })),
  { name: "timeout", timeout: true, reason: "backend_request_failed" },
];

test("public status works in Cloudflare and fails closed without following redirects", async t => {
  const calls = new Map();
  const mf = new Miniflare(convertV4MiniflareOptions({
    workers: cases.map(c => ({
      name: c.name,
      // The locked workerd supports dates through 2026-10-26. These request
      // semantics also apply at production's 2026-11-04 compatibility date.
      compatibilityDate: "2026-10-26",
      compatibilityFlags: ["nodejs_compat"],
      modules,
      outboundService: async request => {
        calls.set(c.name, (calls.get(c.name) || 0) + 1);
        assert.equal(request.url, "https://api.hookstride.com/status/");
        if (c.timeout) await new Promise(resolve => setTimeout(resolve, 4500));
        return new Response(c.raw ?? JSON.stringify(c.body), {
          status: c.http ?? 200,
          headers: {
            "content-type": c.type ?? "application/json",
            ...(c.name.startsWith("redirect-") ? { location: "https://unapproved.example/status/" } : {}),
          },
        });
      },
    })),
  }));
  try {
    for (const c of cases) await t.test(c.name, async () => {
      const worker = await mf.getWorker(c.name);
      const response = await worker.fetch("https://hookstride.com/api/public-status");
      assert.equal(response.status, 200);
      assert.equal(response.headers.get("x-hookstride-status-route-version"), "4");
      const result = await response.json();
      assert.equal(result.status, c.status ?? "unavailable");
      assert.equal(result.reason, c.reason);
      assert.ok(Number.isFinite(Date.parse(result.checked_at)));
      if (c.name === "sampled") assert.equal(result.checked_at, c.body.database_probe.checked_at);
      assert.deepEqual(Object.keys(result).sort(), c.reason ? ["checked_at", "reason", "status"] : ["checked_at", "status"]);
      assert.equal(calls.get(c.name), 1, "probe contacts only the approved backend once");
      const cached = await worker.fetch("https://hookstride.com/api/public-status");
      assert.deepEqual(await cached.json(), result);
      assert.equal(calls.get(c.name), 1, "cached snapshots do not refetch");
    });
  } finally {
    await mf.dispose();
  }
});
