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
const { advancedRouteAvailable, parseRouteConditions, routeConditionsMatch, routeSubmission } = m.exports;

test("typed conditions require an explicit capability on the correct Django or Go rule source", () => {
  const base = { provider: "custom", routing: "rules" };
  assert.equal(advancedRouteAvailable(base), false);
  assert.equal(advancedRouteAvailable({ ...base, advanced_conditions: false }), false);
  assert.equal(advancedRouteAvailable({ ...base, advanced_conditions: true }), true);
  assert.equal(advancedRouteAvailable({ ...base, advanced_conditions: true, runtime: "go" }), true);
  assert.equal(advancedRouteAvailable({ ...base, advanced_conditions: true, provider: "shopify" }), false);
  assert.equal(advancedRouteAvailable({ ...base, advanced_conditions: true, provider: "shopify", runtime: "go" }), true);
  assert.equal(advancedRouteAvailable({ ...base, advanced_conditions: false, provider: "shopify", runtime: "go" }), false);
  assert.equal(advancedRouteAvailable({ ...base, advanced_conditions: true, routing: "reference" }), false);
});

test("typed submissions go only to the typed route and reject invalid JSON instead of widening a match", () => {
  const base = { source: "s", endpoint: "d", event_pattern: "orders.*" };
  const text = '{"mode":"all","rules":[{"path":"status","op":"eq","value":"paid"}]}';
  const typed = routeSubmission(base, text, "legacy.path", "legacy value");
  assert.equal(typed.path, "condition-routes");
  assert.equal(JSON.stringify(typed.payload), JSON.stringify({ ...base, conditions: JSON.parse(text) }));
  assert.equal(routeSubmission(base, '{', "", ""), null);
  const go = routeSubmission(base, text, "", "", "go");
  assert.equal(go.path, "routes");
  assert.equal(JSON.stringify(go.payload), JSON.stringify({ ...base, conditions: JSON.parse(text) }));
  assert.equal(routeSubmission(base, '{', "", "", "go"), null);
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

const { sourceRouteMode, routeFields } = m.exports;
test("routing form matches the selected source contract", () => {
  const legacy = { provider: "custom", routing: "rules" };
  const go = { ...legacy, runtime: "go" };
  const shopify = { ...legacy, provider: "shopify", runtime: "go" };
  assert.equal(sourceRouteMode(legacy), "conditional");
  assert.equal(routeFields(legacy, "order.*", "data.status", "paid").match_value, "paid");
  assert.equal(routeFields(legacy, "order.*", "data.status", ""), null);
  assert.equal(sourceRouteMode(go), "event");
  assert.equal(routeFields(go, "order.*", "data.status", "paid").match_path, "");
  assert.equal(sourceRouteMode(shopify), "shopify");
  assert.equal(routeFields(shopify, "order.*", "", ""), null);
  assert.equal(routeFields(shopify, "shopify.event", "data.status", "paid").match_value, "");
  assert.equal(routeFields({ ...legacy, routing: "reference" }, "*", "", ""), null);
  assert.equal(routeFields({ ...legacy, provider: "unknown" }, "*", "", ""), null);
});
