import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";
import { test } from "node:test";
import vm from "node:vm";
import ts from "typescript";
const require = createRequire(import.meta.url);
const source = readFileSync(new URL("../../src/lib/inspector-destination-filter.ts", import.meta.url), "utf8");
const compiled = ts.transpileModule(source, { compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.CommonJS } }).outputText;
const m = { exports: {} };
vm.runInNewContext(compiled, { exports: m.exports, module: m, require, AbortController, setTimeout, clearTimeout });
const { exactDestinationID, destinationFilterOptions, boundedInspectorJSON } = m.exports;
const id = n => "00000000-0000-0000-0000-" + String(n).padStart(12, "0");
test("destination outside first page can be entered by exact identity", () => {
  const options = destinationFilterOptions({ count: 101, results: Array.from({ length: 50 }, (_, i) => ({ id: id(i+1), name: "Receiver " + i })) });
  assert.equal(options.options.length, 50);
  assert.match(options.hint, /first 50/);
  assert.ok(!options.options.some(o => o.value === id(101)));
  assert.equal(exactDestinationID(id(101)), id(101));
  for (const value of ["", "123", id(1) + "&endpoint=other", id(1) + "\n"]) assert.equal(exactDestinationID(value), null);
});
test("missing or malformed suggestions do not masquerade as complete lists", () => {
  for (const raw of [null, { count: 1, results: [] }, { count: 1, results: [{ id: ["bad"], name: "bad" }] }]) {
    const result = destinationFilterOptions(raw);
    assert.equal(result.options.length, 0);
    assert.match(result.hint, /UUID/);
  }
  assert.match(destinationFilterOptions({ count: 0, results: [] }).hint, /Choose a destination/);
});
test("optional filter metadata has a deadline even if body or fetch stalls", async () => {
  let signal;
  assert.equal(await boundedInspectorJSON(s => { signal=s; return new Promise(() => {}); }, 15), null);
  assert.equal(signal.aborted, true);
  assert.equal(await boundedInspectorJSON(async s => { signal=s; return { ok: true, json: () => new Promise(() => {}) }; }, 15), null);
  assert.equal(signal.aborted, true);
  assert.equal((await boundedInspectorJSON(async () => Response.json({ count: 0 }), 1000)).count, 0);
});
