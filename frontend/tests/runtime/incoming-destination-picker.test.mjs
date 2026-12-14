import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";
import { test } from "node:test";
import vm from "node:vm";
import ts from "typescript";
const require = createRequire(import.meta.url);
function load(path) {
  const source = readFileSync(new URL(path, import.meta.url), "utf8");
  const compiled = ts.transpileModule(source, { compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.CommonJS } }).outputText;
  const m = { exports: {} };
  vm.runInNewContext(compiled, { exports: m.exports, module: m, require });
  return m.exports;
}
const { activePickerOptions, singleDestination } = load("../../src/lib/incoming-destination-picker.ts");
const { parseDestinationPage } = load("../../src/lib/destination-pages.ts");
const row = (n, active = true) => ({id: "00000000-0000-0000-0000-" + String(n).padStart(12, "0"), name: "Receiver " + n, url: "https://example.net", is_active: active, created_at: "2026-11-29T00:00:00Z", updated_at: "2026-11-29T00:00:00Z"});
test("an incomplete page never supplies an implicit routing default", () => {
  const one = row(1);
  assert.equal(singleDestination({ count: 101, results: [one] }), undefined);
  assert.equal(singleDestination({ count: 1, results: [one] }).id, one.id);
  assert.equal(singleDestination({ count: 1, results: [row(1, false)] }), undefined);
});
test("page 3 can be selected and retained while returning to page 1", () => {
  const first = Array.from({ length: 50 }, (_, i) => row(i + 1));
  const last = parseDestinationPage({ count: 101, next: null, previous: "ignored", results: [row(101)] }, 3);
  const selected = activePickerOptions(last.results, undefined)[0];
  const options = activePickerOptions(first, selected);
  assert.equal(options.length, 51);
  assert.equal(options[0].id, selected.id);
  assert.equal(activePickerOptions([row(101, false)], selected).length, 0);
  assert.equal(activePickerOptions([row(101)], selected).length, 1);
});
test("project destination page projection removes private extra fields", () => {
  const result = parseDestinationPage({ count: 51, next: null, previous: "ignored", results: [{ ...row(51), signing_secret: "not copied" }] }, 2);
  assert.equal(result.results[0].id, row(51).id);
  assert.equal(Object.hasOwn(result.results[0], "signing_secret"), false);
  assert.equal(parseDestinationPage({ count: 51, next: null, previous: null, results: [row(51)] }, 3), null);
});
