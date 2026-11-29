import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";
import { test } from "node:test";
import vm from "node:vm";
import ts from "typescript";
const require = createRequire(import.meta.url);
const source = readFileSync(new URL("../../src/lib/destination-pages.ts", import.meta.url), "utf8");
const compiled = ts.transpileModule(source, { compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.CommonJS } }).outputText;
const m = { exports: {} };
vm.runInNewContext(compiled, { exports: m.exports, module: m, require });
const { destinationPageNumber, destinationPageCount, parseDestinationPage, showDestinationNavigation } = m.exports;
const row = { id: "00000000-0000-0000-0000-000000000001", name: "Receiver", url: "https://example.net", is_active: true, created_at: "2026-11-29T00:00:00Z", updated_at: "2026-11-29T00:00:00Z" };
const fixture = { count: 101, next: "https://foreign.example/ignored", previous: null, results: [row] };
test("page numbers are bounded and never derived from external URLs", () => {
  assert.equal(destinationPageNumber("3"), 3);
  for (const value of [undefined, ["2"], "0", "-1", "1.5", "1&scope=foreign", "100000"]) assert.equal(destinationPageNumber(value), 1);
  assert.equal(destinationPageCount(0), 1);
  assert.equal(destinationPageCount(101), 3);
  assert.equal(parseDestinationPage(fixture, 1).next, "2");
  assert.equal(parseDestinationPage(fixture, 3).previous, "2");
  assert.equal(parseDestinationPage(fixture, 4), null);
});
test("malformed lists cannot appear as healthy empty destinations", () => {
  for (const data of [null, { ...fixture, count: -1 }, { ...fixture, count: "101" }, { ...fixture, results: null }, { ...fixture, results: [row, row] }, { ...fixture, results: [{ ...row, is_active: "true" }] }, { ...fixture, results: [{ ...row, id: "foreign" }] }]) assert.equal(parseDestinationPage(data, 1), null);
  const parsed = parseDestinationPage({ ...fixture, results: [{ ...row, signing_secret: "never-copy" }] }, 1);
  assert.equal(Object.hasOwn(parsed.results[0], "signing_secret"), false);
});

test("refresh remains reachable when deleting one of 51 destinations from page one", () => {
  assert.equal(showDestinationNavigation(1, 51, 50), true);
  assert.equal(showDestinationNavigation(1, 50, 49), true);
  assert.equal(showDestinationNavigation(1, 50, 50), false);
  assert.equal(showDestinationNavigation(2, 50, 0), true);
  assert.equal(showDestinationNavigation(1, 0, 0), false);
});

test("creation and editing cannot strand an evicted destination row", () => {
  const manager = readFileSync(new URL("../../src/components/destination-manager.tsx", import.meta.url), "utf8");
  const form = readFileSync(new URL("../../src/components/destination-create-form.tsx", import.meta.url), "utf8");
  assert.match(manager, /interactionLocked=\{Boolean\(editingId \|\| busy \|\| secret \|\| testing \|\| configuring\)\}/);
  assert.match(manager, /if \(creating \|\| busy \|\| secret \|\| testing \|\| configuring\) return/);
  assert.match(manager, /onCreated=\{\(destination, signingSecret, contractReady\) => \{[\s\S]*?setEditingId\(null\);[\s\S]*?setConfiguring\(destination\)/);
  assert.match(form, /busy \|\| interactionLocked \|\|/);
});
