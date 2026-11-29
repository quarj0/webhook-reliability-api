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
const { parseWorkspaceAllowance, loadBillingAllowance } = m.exports;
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
