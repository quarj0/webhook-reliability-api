import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import vm from "node:vm";
import ts from "typescript";
const m = { exports: {} };
vm.runInNewContext(ts.transpileModule(readFileSync(new URL("../../src/lib/incoming-route-capabilities.ts", import.meta.url), "utf8"), {
  compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.CommonJS },
}).outputText, { exports: m.exports, module: m });
const { parseRouteConditions, routeConditionsMatch } = m.exports;
test("advanced predicates are confirmed structurally, independent of rule order", () => {
  const rule = { path: "data.paid", op: "eq", value: true };
  const exists = { path: "data.id", op: "exists" };
  const expected = { mode: "all", rules: [rule, exists] };
  assert.equal(routeConditionsMatch(expected, { mode: "all", rules: [exists, { value: true, op: "eq", path: "data.paid" }] }), true);
  for (const value of [null, {}, { mode: "any", rules: [rule, exists] }, { mode: "all", rules: [{ ...rule, value: 1 }, exists] }, { mode: "all", rules: [rule, rule] }]) assert.equal(routeConditionsMatch(expected, value), false);
  assert.equal(parseRouteConditions(JSON.stringify({ mode: "all", rules: [{ path: "__proto__", op: "exists" }] })), null);
});
