import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import { test } from "node:test";
import { convertV4MiniflareOptions, Miniflare } from "miniflare";

test("operator Worker handles upstream responses without forwarding JWTs through redirects", async () => {
  const source = await readFile(new URL("../../../operator/worker.mjs", import.meta.url), "utf-8");
  const csp = await readFile(new URL("../../../operator/web/.next/operator-csp.generated.mjs", import.meta.url), "utf-8");
  const requests = [];
  let mode = "allowed";
  const runtime = new Miniflare(convertV4MiniflareOptions({
    name: "operator-runtime-test",
    modules: [
      { type: "ESModule", path: "worker.mjs", contents: source },
      { type: "ESModule", path: "web/.next/operator-csp.generated.mjs", contents: csp },
    ],
    compatibilityDate: "2026-11-10",
    r2Buckets: ["BACKUPS"],
    outboundService: request => {
      requests.push(request.url);
      if (request.url.endsWith("/status/")) {
        assert.equal(request.headers.get("X-Hookstride-Operator-Assertion"), null);
        return Response.json({ checks: { database: true, cache: true, delivery_pipeline: true } });
      }
      assert.equal(request.headers.get("X-Hookstride-Operator-Assertion"), "local-fixture");
      if (mode === "redirect") return Response.redirect("https://untrusted.example/");
      return Response.json({ days: 7 });
    },
  }));
  try {
    const worker = await runtime.getWorker();
    const url = "https://ops.hookstride.com/api/overview?days=7";
    const headers = { "Cf-Access-Jwt-Assertion": "local-fixture" };
    assert.equal((await worker.fetch(url)).status, 403);
    assert.equal(requests.length, 0);
    const response = await worker.fetch(url, { headers });
    assert.equal(response.status, 200);
    assert.equal((await response.json()).operations.service.state, "operational");
    mode = "redirect";
    assert.equal((await worker.fetch(url, { headers })).status, 503);
    assert.deepEqual(requests, [
      "https://api.hookstride.com/internal/operator/overview/?days=7",
      "https://api.hookstride.com/status/",
      "https://api.hookstride.com/internal/operator/overview/?days=7",
    ]);
  } finally {
    await runtime.dispose();
  }
});
