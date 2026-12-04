import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";
import { test } from "node:test";
import vm from "node:vm";
import ts from "typescript";
const require = createRequire(import.meta.url);
const source = readFileSync(new URL("../../src/lib/alert-allowance.ts", import.meta.url), "utf8");
const compiled = ts.transpileModule(source, { compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.CommonJS } }).outputText;
const m = { exports: {} };
vm.runInNewContext(compiled, { exports: m.exports, module: m, require });
const { includedAlertLimit, alertLimitConfirmed, parseWorkspaceNotificationBudget } = m.exports;
test("only an explicit supported integer limit enables the new setting", () => {
  for (const value of [undefined, null, "1", true, 0, 6, 1.5]) assert.equal(includedAlertLimit(value, 5), null);
  for (let value = 1; value <= 5; value++) assert.equal(includedAlertLimit(value, 5), value);
  assert.equal(includedAlertLimit(2, 10), null);
});
test("a write must confirm the exact requested allowance", () => {
  assert.equal(alertLimitConfirmed({ alerts_per_hour: 2, max_alerts_per_hour: 5 }, 2), true);
  for (const data of [null, {}, { alerts_per_hour: 1, max_alerts_per_hour: 5 }, { alerts_per_hour: "2", max_alerts_per_hour: 5 }]) assert.equal(alertLimitConfirmed(data, 2), false);
});

test("alert navigation is grouped with owner actions, and notifications use the shared panel stack", () => {
  const sidebar = readFileSync(new URL("../../src/components/dashboard-sidebar.tsx", import.meta.url), "utf8");
  const page = readFileSync(new URL("../../src/app/dashboard/projects/[projectId]/alerts/page.tsx", import.meta.url), "utf8");
  const css = readFileSync(new URL("../../src/styles/console.css", import.meta.url), "utf8");
  assert.match(sidebar,
    /projectBase\s*&&\s*role\s*===\s*"owner"\s*\?\s*\[\s*\{\s*label:\s*"Alerts",(?:(?!\blabel:\s*")[\s\S]){0,180}?href:\s*projectBase\s*\+\s*"\/alerts"/,
  );
  assert.match(page, /className="workspace-panels">\s*<FailureAlertSettings[\s\S]*?<RecoveryAlertSettings/);
  assert.match(css, /\.console-shell \.workspace-panels > \.integration-card \{\s*margin-block: 0;/);
});

test("workspace notification budget supports optional caps and over-limit snapshots", () => {
  const value = { hour_limit: 5, hour_reserved: 7, month_limit: 100, month_reserved: 25,
    hour_start: "2026-11-29T20:00:00+00:00", month_start: "2026-11-01T00:00:00+00:00" };
  assert.equal(parseWorkspaceNotificationBudget(value).hour_reserved, 7);
  assert.equal(parseWorkspaceNotificationBudget({...value, hour_limit: null}).hour_limit, null);
  assert.equal(parseWorkspaceNotificationBudget({...value, hour_limit: 0}).hour_limit, 0);
  for (const bad of [undefined, {}, {...value, hour_reserved: -1}, {...value, month_reserved: 1}, {...value, hour_limit: "5"}, {...value, hour_start: "unknown"}])
    assert.equal(parseWorkspaceNotificationBudget(bad), null);
});
