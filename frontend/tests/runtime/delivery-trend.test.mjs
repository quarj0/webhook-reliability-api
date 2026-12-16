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
  const compiled = ts.transpileModule(source, {
    compilerOptions: {
      target: ts.ScriptTarget.ES2022,
      module: ts.ModuleKind.CommonJS,
      jsx: ts.JsxEmit.ReactJSX,
      esModuleInterop: true,
    },
  }).outputText;
  const module = { exports: {} };
  vm.runInNewContext(compiled, {
    exports: module.exports, module,
    require: (name) => overrides[name] ?? require(name),
  });
  return module.exports;
}

const lib = load("../../src/lib/delivery-metrics.ts");
const chart = load("../../src/components/delivery-trend.tsx", {
  "./delivery-trend.module.css": {},
});
const { DeliveryTrendChart } = chart;
const Link = { __esModule: true, default: (props) => React.createElement("a", props) };
const frame = load("../../src/components/dashboard-frame.tsx", { "next/link": Link });
const telemetry = load("../../src/components/dashboard-telemetry.tsx", { "./dashboard-frame": frame });
const analytics = load("../../src/components/dashboard-analytics.tsx", {
  "next/link": Link, "./dashboard-telemetry": telemetry,
});
const render = (trend) => renderToStaticMarkup(React.createElement(DeliveryTrendChart, { trend }));

function metrics() {
  const hour = 3_600_000;
  const start = Date.UTC(2026, 11, 1);
  return {
    window: { days: 1, start: new Date(start + 1000).toISOString(), end: new Date(start + 24 * hour + 1000).toISOString() },
    events: { total: 3, delivered: 2, failed: 1, pending: 0, recovered_after_retry: 0, terminal_success_rate: 66.67 },
    attempts: { total: 3, succeeded: 2, mean_duration_ms: 10 },
    trend: {
      interval: "hour",
      buckets: Array.from({ length: 25 }, (_, i) => ({
        start: new Date(start + i * hour).toISOString(),
        total: i === 8 ? 3 : 0,
        delivered: i === 8 ? 2 : 0,
        failed: i === 8 ? 1 : 0,
        pending: 0,
      })),
    },
  };
}

test("valid series renders three lines and a table with explicit UTC cohort semantics", async () => {
  const data = await lib.readDeliveryMetrics(Response.json(metrics()));
  const html = render(data.trend);
  assert.equal((html.match(/<polyline/g) ?? []).length, 3);
  assert.match(html, /View trend as a table/);
  assert.match(html, /Event counts by acceptance time \(UTC\)/);
  assert.match(html, /08:00<\/time><\/th><td>3<\/td><td>2<\/td><td>1<\/td>/);
  assert.match(html, /reflect their current outcome/);
});

test("old or malformed series do not fabricate graph points or hide summaries", async () => {
  for (const revise of [
    (data) => delete data.trend,
    (data) => { data.trend.buckets[0].start = data.trend.buckets[1].start; },
    (data) => { data.trend.buckets[8].failed = 0; },
    (data) => { data.trend.buckets[7].total = 0.5; },
    (data) => { data.trend.interval = "day"; },
  ]) {
    const data = metrics();
    revise(data);
    const parsed = await lib.readDeliveryMetrics(Response.json(data));
    assert.equal(parsed.events.total, 3);
    assert.equal(parsed.trend, undefined);
    assert.match(render(parsed.trend), /Delivery trend is unavailable/);
  }
});

test("the project analytics route renders the same graph for an eligible Free project", async () => {
  const calls = [];
  const project = "a1111111-1111-1111-1111-111111111111";
  const { default: page } = load("../../src/app/dashboard/projects/[projectId]/analytics/page.tsx", {
    "next/link": Link,
    "next/navigation": {
      notFound: () => { throw new Error("unexpected 404"); },
      redirect: () => { throw new Error("unexpected redirect"); },
    },
    "@/lib/bounded-backend-read": {
      boundedBackendRead: async (fetcher, parser) => {
        const response = await fetcher(undefined);
        return { ok: response.ok, status: response.status, data: await parser(response) };
      },
    },
    "@/lib/backend": { djangoFetch: async (path) => {
      calls.push(path);
      if (path.endsWith("delivery-metrics/?days=1")) return Response.json(metrics());
      if (path.endsWith("delivery-stats/")) return Response.json({ events: metrics().events });
      return Response.json({ name: "Free project", workspace_plan_features: { included: { advanced_analytics: false } } });
    } },
    "@/lib/session": { sessionToken: async () => "test" },
    "@/components/delivery-timing": { DeliveryTiming: () => null },
    "@/components/dashboard-analytics": analytics,
    "@/lib/delivery-metrics": lib,
  });
  const html = renderToStaticMarkup(await page({
    params: Promise.resolve({ projectId: project }), searchParams: Promise.resolve({ days: "1" }),
  }));
  assert.match(html, /Delivery activity for Free project/);
  assert.match(html, /Delivered, pending and failed events by acceptance time/);
  assert.match(html, /View trend as a table/);
  assert.match(html, /<th scope="row">08:00–11:00 UTC<\/th><td>2<\/td><td>0<\/td><td>1<\/td>/);
  assert.match(html, /disabled="" aria-label="30 days"/);
  assert.doesNotMatch(html, /\?days=30/);
  assert.ok(calls.includes(`/control/v2/projects/${project}/delivery-metrics/?days=1`));
});
