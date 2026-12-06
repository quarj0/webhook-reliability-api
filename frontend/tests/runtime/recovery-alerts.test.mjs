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
  const m = { exports: {} };
  vm.runInNewContext(compiled, { exports: m.exports, module: m, require: name => overrides[name] || require(name), AbortController, setTimeout, clearTimeout });
  return m.exports;
}
const lib = load("../../src/lib/recovery-alerts.ts");
const { RecoveryAlertSettings, RecoveryAlertUnavailable } = load("../../src/components/recovery-alert-settings.tsx", {
  "@/lib/recovery-alerts": lib,
  "react-hot-toast": { __esModule: true, default: {} },
});
const valid = { enabled: false, recipient_email: "owner@example.net", history_gap: false };
test("optional recovery feature distinguishes unsupported, unavailable and actual disabled", async () => {
  assert.equal((await lib.readRecoveryAlerts(new Response(null, { status: 404 }))).kind, "unsupported");
  for (const response of [null, new Response(null, { status: 403 }), new Response(null, { status: 503 }), new Response("broken"), Response.json({ ...valid, enabled: "false" })]) {
    assert.equal((await lib.readRecoveryAlerts(response)).kind, "unavailable");
  }
  const result = await lib.readRecoveryAlerts(Response.json({ ...valid, unexpected_secret: "never-copy" }));
  assert.equal(result.kind, "ready");
  assert.equal(result.state.enabled, false);
  assert.equal(Object.keys(result.state).length, 3);
  assert.equal(lib.parseRecoveryAlerts({ ...valid, history_gap: null }), null);
  assert.equal(lib.parseRecoveryAlerts({ ...valid, recipient_email: "not email" }), null);
});
const render = initial => renderToStaticMarkup(React.createElement(RecoveryAlertSettings, { projectId: "owned", initial }));
test("recovery settings never claim delivery completion or enable an unconfirmed preference", () => {
  assert.match(render(valid), /role="switch" aria-label="Recovery alerts" aria-checked="false"/);
  assert.match(render({ ...valid, enabled: true }), /role="switch" aria-label="Recovery alerts" aria-checked="true"/);
  assert.match(render({ ...valid, enabled: true, history_gap: true }), /earlier observations are unavailable/);
  assert.match(render({ ...valid, enabled: true }), /Other deliveries may still be queued/);
  assert.doesNotMatch(render({ ...valid, history_gap: true }), /earlier observations|About recovery alerts|owner@example/);
  assert.doesNotMatch(render(null), /<button|role="switch"/);
  assert.match(render(null), /Refresh to check your recovery alert preference/);
});

test("optional recovery deadline covers stalled headers and body consumption", async () => {
  let signal;
  const headers = await lib.loadRecoveryAlerts(s => {
    signal = s;
    return new Promise(() => {});
  }, 15);
  assert.equal(headers.kind, "unavailable");
  assert.equal(signal.aborted, true);
  let bodyStarted = false;
  const body = await lib.loadRecoveryAlerts(async s => {
    signal = s;
    return { ok: true, status: 200, json: () => {
      bodyStarted = true;
      return new Promise(() => {});
    } };
  }, 15);
  assert.equal(bodyStarted, true);
  assert.equal(body.kind, "unavailable");
  assert.equal(signal.aborted, true);
  const loaded = await lib.loadRecoveryAlerts(async () => Response.json(valid), 1000);
  assert.equal(loaded.kind, "ready");
  const missing = await lib.loadRecoveryAlerts(async () => new Response(null, { status: 404 }), 1000);
  assert.equal(missing.kind, "unsupported");
});

test("the alerts page distinguishes an unavailable project from an unconfirmed setting", () => {
  const renderUnavailable = unconfirmed => renderToStaticMarkup(
    React.createElement(RecoveryAlertUnavailable, { unconfirmed }),
  );
  const unavailable = renderUnavailable(false);
  assert.match(unavailable, /Unavailable/);
  assert.match(unavailable, /doesn’t report destination outages and recovery/);
  assert.match(unavailable, /You can still use failure alerts/);
  const unconfirmed = renderUnavailable(true);
  assert.match(unconfirmed, /Unconfirmed/);
  assert.match(unconfirmed, /Refresh to try again/);
  assert.doesNotMatch(unconfirmed, /doesn’t report destination outages/);
  for (const state of [unavailable, unconfirmed]) {
    assert.doesNotMatch(state, /<button|role="switch"/);
  }
});
