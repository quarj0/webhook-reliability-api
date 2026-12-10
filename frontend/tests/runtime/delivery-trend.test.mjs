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
    "next/link": { __esModule: true, default: (props) => React.createElement("a", props) },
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
    "@/components/delivery-trend": chart,
    "@/lib/delivery-metrics": lib,
  });
  const html = renderToStaticMarkup(await page({
    params: Promise.resolve({ projectId: project }), searchParams: Promise.resolve({ days: "1" }),
  }));
  assert.match(html, /Delivery activity for Free project/);
  assert.match(html, /Accepted, delivered and failed events over time/);
  assert.doesNotMatch(html, /\?days=30/);
  assert.ok(calls.includes(`/control/v1/projects/${project}/delivery-metrics/?days=1`));
});

const djangoProducerFixture = process.env.HOOKSTRIDE_DJANGO_ANALYTICS_CONTRACT_FILE;
const goProducerFixture = process.env.HOOKSTRIDE_GO_ANALYTICS_CONTRACT_FILE;

test("real Django and Go producer output renders UTC analytics and the accessible table", {
  skip: !djangoProducerFixture && !goProducerFixture && "requires paired producer-run fixtures",
}, async () => {
  assert.ok(djangoProducerFixture, "Django producer fixture must be present");
  assert.ok(goProducerFixture, "Go producer fixture must be present");
  for (const [producer, fixtureFile, totals] of [
    ["Django", djangoProducerFixture, { total: 1, delivered: 1, failed: 0, pending: 0 }],
    ["Go", goProducerFixture, { total: 6, delivered: 1, failed: 1, pending: 4 }],
  ]) {
    const fixture = JSON.parse(readFileSync(fixtureFile, "utf8"));
    for (const days of [1, 7]) {
      const parsed = await lib.readDeliveryMetrics(Response.json(fixture[days]));
      const label = `${producer} ${days}-day producer response`;
      assert.equal(parsed?.trend?.interval, days === 1 ? "hour" : "day", label);
      assert.equal(parsed.window.days, days, label);
      for (const [field, expected] of Object.entries(totals)) {
        assert.equal(parsed.events[field], expected, `${label}: ${field}`);
        assert.equal(parsed.trend.buckets.reduce((sum, row) => sum + row[field], 0), expected, label);
      }
      assert.equal(parsed.events.recovered_after_retry, 1, label);
      const html = render(parsed.trend);
      assert.equal((html.match(/<polyline/g) ?? []).length, 3, label);
      assert.match(html, /View trend as a table/, label);
      assert.match(html, /Event counts by acceptance time \(UTC\)/, label);
      for (const row of parsed.trend.buckets) {
        assert.ok(html.includes(`<td>${row.total}</td><td>${row.delivered}</td><td>${row.failed}</td>`), label);
      }
    }
  }
});
