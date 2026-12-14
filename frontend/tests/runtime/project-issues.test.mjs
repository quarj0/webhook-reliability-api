import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import vm from "node:vm";
import ts from "typescript";

const source = readFileSync(new URL("../../src/lib/project-issues.ts", import.meta.url), "utf8");
const compiled = ts.transpileModule(source, { compilerOptions: {
  target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.CommonJS,
} }).outputText;
const exports = {};
vm.runInNewContext(compiled, { exports });
const { groupProjectIssues, issueWindowStart } = exports;
const id = n => "00000000-0000-0000-0000-" + String(n).padStart(12,"0");
const event = (n, endpoint, last_error, created_at = "2026-12-10T01:00:00Z") => ({
  id: id(n), endpoint: id(endpoint), last_error, created_at, status: "failed", destination_name: "Receiver",
});

test("only matching destination and full normalized error are grouped", () => {
  const long = "a".repeat(300);
  const rows = groupProjectIssues([
    event(1, 1, "a   b"), event(2, 1, "a b", "2026-12-10T08:00:00Z"), event(3, 2, "a b"),
    event(4, 1, long + " X"), event(5, 1, long + " Y"),
  ]);
  assert.equal(rows.length, 4);
  assert.equal(rows[0].id, id(2));
  assert.equal(rows[0].occurrences, 2);
});

test("invalid or nonfailed rows cannot produce an empty or false-success group", () => {
  assert.equal(groupProjectIssues([]).length, 0);
  assert.equal(groupProjectIssues([{ ...event(1, 1, "a"), status: "pending" }]), null);
  assert.equal(groupProjectIssues([{ ...event(1, 1, "a"), endpoint: "invalid" }]), null);
});

test("calendar filtering spans UTC month boundaries", () => {
  assert.equal(issueWindowStart(new Date("2027-01-03T01:00:00-03:00")), "2026-12-28");
});
