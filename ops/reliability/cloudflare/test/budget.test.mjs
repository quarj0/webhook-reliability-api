import assert from "node:assert/strict";
import { test } from "node:test";
import { fileURLToPath } from "node:url";
import { convertV4MiniflareOptions, Miniflare } from "miniflare";

test("90-day storage keeps report reads bounded, caches repeated reads and makes freshness cheap", async (t) => {
  const runtime = new Miniflare(convertV4MiniflareOptions({
    name: "test-budget",
    modules: ["test/budget-worker.mjs", "worker.mjs", "store.mjs", "probe.mjs", "freshness.mjs"].map(name => ({
      type: "ESModule", path: fileURLToPath(new URL("../" + name, import.meta.url)),
    })),
    compatibilityDate: "2026-11-10",
    durableObjects: { BUDGET: { className: "BudgetMonitor", useSQLite: true } },
  }));
  try {
    const worker = await runtime.getWorker();
    const result = await (await worker.fetch("https://test/budget")).json();
    t.diagnostic(JSON.stringify(result));
    assert.ok(result.reports < 12_000, JSON.stringify(result));
    assert.equal(result.repeatedReports, 0, JSON.stringify(result));
    assert.ok(result.freshness <= 100, JSON.stringify(result));
    for (const method of ["GET", "HEAD"]) {
      const response = await worker.fetch("https://test/unavailable", { method });
      assert.equal(response.status, 503);
      assert.equal(response.headers.get("Cache-Control"), "no-store");
      if (method === "GET") assert.deepEqual(await response.json(), { status: "unavailable" });
      else assert.equal(await response.text(), "");
    }
  } finally { await runtime.dispose(); }
});
