import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";
import { test } from "node:test";
import vm from "node:vm";
import ts from "typescript";
import React from "react";
import { renderToStaticMarkup } from "react-dom/server";
const require = createRequire(import.meta.url);
function load(path, overrides = {}) {
  const source = readFileSync(new URL(path, import.meta.url), "utf8");
  const compiled = ts.transpileModule(source, { compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.CommonJS, jsx: ts.JsxEmit.ReactJSX, esModuleInterop: true } }).outputText;
  const testModule = { exports: {} };
  vm.runInNewContext(compiled, { exports: testModule.exports, module: testModule, require: name => overrides[name] || require(name) });
  return testModule.exports;
}
const lib = load("../../src/lib/delivery-metrics.ts");
const { DeliveryHealth } = load("../../src/components/delivery-health.tsx", {
  "@/lib/delivery-metrics": lib,
  "next/link": { __esModule: true, default: props => React.createElement("a", props) },
});
function metrics(queue = {}) {
  return { window: { days: 1, start: "2026-11-10T00:00:00Z", end: "2026-11-11T00:00:00Z" },
    events: { total: 3, delivered: 2, failed: 0, pending: 1, recovered_after_retry: 1, terminal_success_rate: 100 },
    attempts: { total: 3, succeeded: 2, mean_duration_ms: 10 },
    queue: { pending: 0, due_pending: 0, scheduled_pending: 0, delivering: 0, active_leases: 0, expired_leases: 0,
      oldest_pending_age_seconds: null, oldest_due_wait_seconds: null, oldest_expired_lease_age_seconds: null, ...queue } };
}
const render = (data, stale = false) => renderToStaticMarkup(React.createElement(DeliveryHealth, { metrics: data, stale, projectId: "owned-project" }));
test("queue health distinguishes clear, delayed, interrupted, unavailable and stale observations", () => {
  assert.match(render(metrics()), /Queue clear/);
  assert.match(render(metrics({ oldest_due_wait_seconds: 61 })), /Needs attention/);
  const interrupted = render(metrics({ delivering: 30, active_leases: 0, expired_leases: 30 }));
  assert.match(interrupted, /In progress<\/dt><dd>0<\/dd>/);
  assert.match(interrupted, /30 interrupted attempts are awaiting automatic recovery/);
  assert.doesNotMatch(interrupted, /Contact Hookstride Support/);
  assert.match(render(metrics({ blocked_credentials: 1 })), /destination credentials are unavailable/);
  assert.match(render(metrics(), true), /Updates unavailable/);
  assert.match(render(null), /measurements are unavailable/);
  assert.doesNotMatch(render(null), /Queue clear/);
  assert.match(render(metrics()), /not service uptime/);
});
test("malformed metrics cannot masquerade as healthy queue observations", async () => {
  assert.equal((await lib.readDeliveryMetrics(Response.json(metrics()))).events.delivered, 2);
  assert.equal(await lib.readDeliveryMetrics(Response.json(metrics({ due_pending: "bad" }))), null);
  assert.equal(await lib.readDeliveryMetrics(Response.json(metrics({ blocked_credentials: {} }))), null);
  assert.equal(await lib.readDeliveryMetrics(new Response("bad")), null);
  assert.equal(await lib.readDeliveryMetrics(null), null);
});
