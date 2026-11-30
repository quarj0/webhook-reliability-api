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

const { DeliveryTiming } = load("../../src/components/delivery-timing.tsx", {
  "@/lib/delivery-metrics": lib,
  "next/link": { __esModule: true, default: props => React.createElement("a", props) },
});
const renderTiming = data => renderToStaticMarkup(React.createElement(DeliveryTiming, { metrics: data }));
test("delivery timing uses only measured stages and supports older API responses", () => {
  const data = metrics();
  assert.match(renderTiming(data), /Detailed timing measurements are not available/);
  assert.match(renderTiming(null), /Detailed timing measurements are not available/);
  Object.assign(data.attempts, {
    mean_due_wait_ms: 4.25, with_due_wait: 3,
    mean_internal_pre_dispatch_ms: 2,
    mean_receiver_response_ms: 89.5, with_receiver_response: 2,
  });
  const result = renderTiming(data);
  assert.match(result, /4\.25 ms/);
  assert.match(result, /89\.5 ms/);
  assert.match(result, /2 measured attempts/);
  assert.match(result, /Do not add the averages/);
  data.attempts.with_receiver_response = 0;
  assert.doesNotMatch(renderTiming(data), /89\.5 ms/);
  data.attempts.with_due_wait = 4;
  assert.doesNotMatch(renderTiming(data), /4\.25 ms/);
  data.attempts.mean_internal_pre_dispatch_ms = "5";
  assert.match(renderTiming(data), /Detailed timing measurements are not available/);
});

const { DestinationRecoveryHealth, parseRecoverySnapshot } = load("../../src/components/destination-recovery-health.tsx", {});
test("destination recovery shows observed data, pause precedence and bounded count", () => {
  const snapshot = {
    project: "p", destination: "d", active: false, circuit_state: "open",
    observed_at: "2026-11-29T00:00:00Z", queued_count: 10000, queued_count_capped: true,
    consecutive_failures: 5, dispatch_concurrency: 1, circuit_open_until: null,
    probe_until: null, dispatch_blocked_until: null, earliest_queue_availability_at: null,
  };
  const render = value => renderToStaticMarkup(React.createElement(DestinationRecoveryHealth, { snapshot: value }));
  assert.match(render(snapshot), /Paused/);
  assert.match(render(snapshot), /More than 10,000/);
  assert.doesNotMatch(render(snapshot), /Temporarily unavailable/);
  assert.match(render({...snapshot, active: true}), /Temporarily unavailable/);
  assert.match(render({...snapshot, active: true, circuit_state: "not_observed"}), /Not yet observed/);
  assert.match(render(null), /currently unavailable/);
});

test("recovery response fails closed for foreign, malformed or inconsistent measurements", () => {
  const valid = {
    project: "p", destination: "d", active: true, circuit_state: "open",
    observed_at: "2026-11-29T00:00:00Z", queued_count: 10000, queued_count_capped: true,
    consecutive_failures: 5, dispatch_concurrency: 1, circuit_open_until: null,
    probe_until: null, dispatch_blocked_until: null,
    earliest_queue_availability_at: "2026-11-29T00:01:00Z",
  };
  assert.ok(parseRecoverySnapshot(valid, "p", "d"));
  assert.ok(parseRecoverySnapshot({...valid, queued_count: 0, queued_count_capped: false, earliest_queue_availability_at: null}, "p", "d"));
  for (const malformed of [
    null, [], {...valid, project: "foreign"}, {...valid, destination: "foreign"},
    {...valid, active: "false"}, {...valid, circuit_state: "unknown"},
    {...valid, circuit_state: "constructor"}, {...valid, queued_count: 10001},
    {...valid, queued_count: 5}, {...valid, queued_count_capped: "false"},
    {...valid, dispatch_concurrency: 9}, {...valid, consecutive_failures: -1},
    {...valid, observed_at: "not-a-date"}, {...valid, observed_at: "2026-11-29T00:00:00"},
    {...valid, earliest_queue_availability_at: null}, {...valid, probe_until: undefined},
    {...valid, dispatch_blocked_until: {}},
  ]) {
    assert.equal(parseRecoverySnapshot(malformed, "p", "d"), null);
  }
});
