import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";
import { test } from "node:test";
import vm from "node:vm";
import ts from "typescript";
const require = createRequire(import.meta.url);
const source = readFileSync(new URL("../../src/lib/incoming-route-capabilities.ts", import.meta.url), "utf8");
const compiled = ts.transpileModule(source, { compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.CommonJS } }).outputText;
const m = { exports: {} };
vm.runInNewContext(compiled, { exports: m.exports, module: m, require });
const { advancedRouteAvailable, parseRouteConditions, routeConditionsMatch, routeSubmission, canEditRouteConditions, editRouteSubmission } = m.exports;

test("typed conditions require explicit capability on a supported Django rule source", () => {
  const base = { provider: "custom", routing: "rules" };
  assert.equal(advancedRouteAvailable(base), false);
  assert.equal(advancedRouteAvailable({ ...base, advanced_conditions: false }), false);
  assert.equal(advancedRouteAvailable({ ...base, advanced_conditions: true }), true);
  assert.equal(advancedRouteAvailable({ ...base, advanced_conditions: true, runtime: "go" }), false);
  assert.equal(advancedRouteAvailable({ ...base, advanced_conditions: true, provider: "shopify" }), false);
  assert.equal(advancedRouteAvailable({ ...base, advanced_conditions: true, routing: "reference" }), false);
});

test("typed submissions go only to the typed route and reject invalid JSON instead of widening a match", () => {
  const base = { source: "s", endpoint: "d", event_pattern: "orders.*" };
  const text = '{"mode":"all","rules":[{"path":"status","op":"eq","value":"paid"}]}';
  const typed = routeSubmission(base, text, "legacy.path", "legacy value");
  assert.equal(typed.path, "condition-routes");
  assert.equal(JSON.stringify(typed.payload), JSON.stringify({ ...base, conditions: JSON.parse(text) }));
  assert.equal(routeSubmission(base, '{', "", ""), null);
  const legacy = routeSubmission(base, null, "data.status", "paid");
  assert.equal(legacy.path, "routes");
  assert.equal(JSON.stringify(legacy.payload), JSON.stringify({ ...base, match_path: "data.status", match_value: "paid" }));
});

test("a typed create must confirm the same conditions; malformed or widened responses are not acknowledged", () => {
  const expected = parseRouteConditions('{"mode":"all","rules":[{"path":"status","op":"eq","value":"paid"},{"path":"order_id","op":"exists"}]}');
  assert.equal(routeConditionsMatch(expected, { ...expected, rules: [...expected.rules].reverse() }), true);
  assert.equal(routeConditionsMatch(expected, { ...expected, mode: "any" }), false);
  assert.equal(routeConditionsMatch(expected, {}), false);
  assert.equal(routeConditionsMatch(expected, undefined), false);
  assert.equal(parseRouteConditions('{"mode":"all","rules":[{"path":"__proto__.x","op":"exists"}]}'), null);
});

test("editing requires explicit production capability and a currently typed active route", () => {
  const conditions = { mode: "all", rules: [{ path: "status", op: "eq", value: "paid" }] };
  const source = { id: "source", provider: "custom", routing: "rules", advanced_conditions: true, edit_advanced_conditions: true };
  const route = { id: "route", source: source.id, is_active: true, conditions };
  assert.equal(canEditRouteConditions(true, source, route), true);
  assert.equal(canEditRouteConditions(false, source, route), false);
  assert.equal(canEditRouteConditions(true, { ...source, edit_advanced_conditions: undefined }, route), false);
  assert.equal(canEditRouteConditions(true, { ...source, advanced_conditions: false }, route), false);
  assert.equal(canEditRouteConditions(true, { ...source, runtime: "go" }, route), false);
  assert.equal(canEditRouteConditions(true, { ...source, id: "other" }, route), false);
  assert.equal(canEditRouteConditions(true, source, { ...route, conditions: {} }), false);
  assert.equal(canEditRouteConditions(true, source, { ...route, is_active: false }), false);
  assert.equal(editRouteSubmission(true, source, route, "{}"), null);
  assert.equal(editRouteSubmission(true, source, route, '{"mode":"any","rules":[]}'), null);
  const request = editRouteSubmission(true, source, route, JSON.stringify(conditions));
  assert.equal(request.path, "condition-routes/route");
  assert.equal(JSON.stringify(request.conditions), JSON.stringify(conditions));
});
