import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import vm from "node:vm";
import ts from "typescript";
const m = { exports: {} };
vm.runInNewContext(ts.transpileModule(readFileSync(new URL("../../src/lib/incoming-route-capabilities.ts", import.meta.url), "utf8"), {
  compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.CommonJS },
}).outputText, { exports: m.exports, module: m });
const { advancedRouteAvailable, parseRouteConditions, routeConditionsMatch, routeFields } = m.exports;
test("managed Shopify exposes typed predicates only when advertised by the source", () => {
  const source = { provider: "shopify", runtime: "go", routing: "rules" };
  assert.equal(advancedRouteAvailable(source), false);
  assert.equal(advancedRouteAvailable({ ...source, advanced_conditions: true }), true);
  assert.equal(advancedRouteAvailable({ ...source, routing: "reference", advanced_conditions: true }), false);
  assert.equal(routeFields(source, "orders/create", "", ""), null);
  assert.equal(routeFields(source, "shopify.event", "topic", "orders/create").match_path, "");
});

test("advanced predicates are confirmed structurally, independent of rule order", () => {
  const rule = { path: "data.paid", op: "eq", value: true };
  const exists = { path: "data.id", op: "exists" };
  const expected = { mode: "all", rules: [rule, exists] };
  assert.equal(routeConditionsMatch(expected, { mode: "all", rules: [exists, { value: true, op: "eq", path: "data.paid" }] }), true);
  for (const value of [null, {}, { mode: "any", rules: [rule, exists] }, { mode: "all", rules: [{ ...rule, value: 1 }, exists] }, { mode: "all", rules: [rule, rule] }]) assert.equal(routeConditionsMatch(expected, value), false);
  assert.equal(parseRouteConditions(JSON.stringify({ mode: "all", rules: [{ path: "__proto__", op: "exists" }] })), null);
});
