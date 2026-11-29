import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import vm from "node:vm";
import ts from "typescript";
const source = readFileSync(new URL("../../src/lib/project-allowance.ts", import.meta.url), "utf8");
const compiled = ts.transpileModule(source, { compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.CommonJS } }).outputText;
const m = { exports: {} };
vm.runInNewContext(compiled, { exports: m.exports, module: m });
const { parseProjectAllowance, projectAllowanceText } = m.exports;
test("workspace slots reflect authoritative backend values", () => {
  const valid = { plan: "team", active_projects: 3, active_project_limit: 5, remaining_project_slots: 2 };
  assert.equal(projectAllowanceText(parseProjectAllowance(valid)), "3 of 5 active projects · 2 slots remaining");
  assert.match(projectAllowanceText(parseProjectAllowance({...valid, active_projects: 6, remaining_project_slots: 0})), /Above current limit/);
  assert.equal(projectAllowanceText(parseProjectAllowance({...valid, active_project_limit:null, remaining_project_slots:null})), "3 active projects");
});
test("legacy and contradictory data never invent a limit", () => {
  for (const v of [undefined, null, {}, {plan:"free",active_projects:0,active_project_limit:5,remaining_project_slots:5}, {plan:"team",active_projects:5,active_project_limit:5,remaining_project_slots:1}]) assert.equal(parseProjectAllowance(v),null);
});
