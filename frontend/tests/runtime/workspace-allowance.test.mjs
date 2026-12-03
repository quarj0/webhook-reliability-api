import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";
import { test } from "node:test";
import vm from "node:vm";
import ts from "typescript";
const require = createRequire(import.meta.url);
const source = readFileSync(new URL("../../src/lib/workspace-allowance.ts", import.meta.url), "utf8");
const compiled = ts.transpileModule(source, { compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.CommonJS } }).outputText;
const m = { exports: {} };
vm.runInNewContext(compiled, { exports: m.exports, module: m, require, AbortController, setTimeout, clearTimeout });
const { parseWorkspaceAllowance, loadBillingAllowance, nextUtcMonth, formatAllowanceCountdown } = m.exports;
const legacy = { allowance_type: "monthly", effective_plan: "team", event_quota: 1000, events_remaining: 600, flex_credits_remaining: null };
const current = { ...legacy, workspace_events_accepted: 200, workspace_go_events_reconciled: 80, workspace_go_events_reserved: 200 };
test("reserved units are not counted as confirmed acceptance or subtracted twice", () => {
  const parsed = parseWorkspaceAllowance(current);
  assert.equal(parsed.events_remaining, 600);
  assert.equal(parsed.workspace_events_accepted, 200);
  assert.equal(parsed.workspace_go_events_reserved, 200);
  assert.equal(parsed.workspace_go_events_reconciled, 80);
  assert.equal(parseWorkspaceAllowance(legacy).workspace_go_events_reserved, undefined);
  for (const bad of [{ ...current, workspace_go_events_reserved: -1 }, { ...current, workspace_go_events_reconciled: 201 }, { ...current, workspace_go_events_reserved: undefined }, { ...current, events_remaining: "600" }]) assert.equal(parseWorkspaceAllowance(bad), undefined);
});
test("billing response is authoritative and never performs redundant usage request", async () => {
  let calls = 0;
  const fallback = async () => { calls++; return Response.json({ allowance: legacy }); };
  assert.equal((await loadBillingAllowance({ workspace_allowance: current }, fallback)).events_remaining, 600);
  assert.equal(await loadBillingAllowance({ workspace_allowance: null }, fallback), undefined);
  assert.equal(calls, 0);
  assert.equal((await loadBillingAllowance({}, fallback)).events_remaining, 600);
  assert.equal(calls, 1);
});
test("legacy optional allowance fallback cannot indefinitely block billing", async () => {
  let signal;
  assert.equal(await loadBillingAllowance({}, s => { signal = s; return new Promise(() => {}); }, 15), undefined);
  assert.equal(signal.aborted, true);
  assert.equal(await loadBillingAllowance({}, async s => { signal = s; return { ok: true, json: () => new Promise(() => {}) }; }, 15), undefined);
  assert.equal(signal.aborted, true);
});

test("reset deadline is the same instant across time zones and calendar years", () => {
  const utc = Date.parse("2026-11-30T23:55:00Z");
  const ghana = Date.parse("2026-11-30T23:55:00+00:00");
  const india = Date.parse("2026-12-01T05:25:00+05:30");
  const california = Date.parse("2026-11-30T15:55:00-08:00");
  for (const now of [utc, ghana, india, california]) {
    assert.equal(nextUtcMonth(now), Date.parse("2026-12-01T00:00:00Z"));
    assert.equal(formatAllowanceCountdown(nextUtcMonth(now), now), "in 5 mins");
  }
  assert.equal(nextUtcMonth(Date.parse("2026-12-31T23:59:00Z")), Date.parse("2027-01-01T00:00:00Z"));
});
test("countdown uses compact units and never displays negative durations", () => {
  const now = Date.parse("2026-11-01T00:00:00Z");
  const minutes = 60_000;
  for (const [remaining, expected] of [[14400, "in 10 days"], [1800, "in 1 day 6 hrs"], [375, "in 6 hrs 15 mins"], [1, "in 1 min"], [5, "in 5 mins"], [0.5, "in less than a minute"], [0, "due now"], [-1, "due now"]]) {
    assert.equal(formatAllowanceCountdown(now + remaining * minutes, now), expected);
  }
});
