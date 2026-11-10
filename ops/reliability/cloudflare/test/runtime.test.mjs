import assert from "node:assert/strict";
import { test } from "node:test";
import { fileURLToPath } from "node:url";
import { convertV4MiniflareOptions, Miniflare } from "miniflare";

test("real Worker runtime persists scheduled observations and refuses public writes", async () => {
  let requests = 0;
  const runtime = new Miniflare(convertV4MiniflareOptions({
    name: "test-monitor",
    modules: ["worker.mjs", "store.mjs", "probe.mjs"].map(name => ({
      type: "ESModule", path: fileURLToPath(new URL("../" + name, import.meta.url)),
    })),
    compatibilityDate: "2026-11-10",
    durableObjects: { MONITOR: { className: "ReliabilityMonitor", useSQLite: true } },
    bindings: { FRONTEND_ORIGIN: "https://site.example", API_ORIGIN: "https://api.example", PROBE_REGION: "test-runtime" },
    outboundService: request => {
      requests++;
      const path = new URL(request.url).pathname;
      return Response.json({ status: path === "/health/" ? "ok" : path === "/ready/" ? "ready" : "operational" });
    },
  }));
  try {
    const worker = await runtime.getWorker();
    const empty = await (await worker.fetch("https://monitor.example/report.json")).json();
    assert.equal(empty.services.api.current, "unknown");
    await worker.scheduled({ scheduledTime: Date.now(), cron: "*/5 * * * *" });
    const report = await (await worker.fetch("https://monitor.example/report.json")).json();
    assert.equal(report.services.api.current, "up");
    assert.equal(report.services.frontend.current, "up");
    assert.equal(report.services.delivery.availability_percent, null);
    assert.equal(report.probe_region, "test-runtime");
    assert.equal(requests, 4);
    await worker.scheduled({ scheduledTime: Date.now(), cron: "*/5 * * * *" });
    assert.equal(requests, 4, "a repeated scheduler event must not repeat the same slot");
    assert.equal((await worker.fetch("https://monitor.example/collect", { method: "POST" })).status, 405);
    assert.equal((await worker.fetch("https://monitor.example/collect")).status, 404);
    const oneDay = await (await worker.fetch("https://monitor.example/reports/1.json")).json();
    assert.equal(oneDay.services.api.expected, 288);
  } finally { await runtime.dispose(); }
});
