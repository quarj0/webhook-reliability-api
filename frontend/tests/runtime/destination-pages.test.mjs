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
const { destinationPageNumber, destinationPageCount, parseDestinationPage, showDestinationNavigation, parseDestinationCapacity } = m.exports;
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
  assert.match(manager, /interactionLocked=\{navigationLocked \|\| createUnconfirmed\}/);
  assert.match(manager, /navigationLocked = workflowLocked \|\| anyPending \|\| hasDrafts/);
  assert.match(manager, /workflowLocked = creating \|\| Boolean\(secret \|\| testing \|\| configuring\)/);
  assert.match(manager, /if \(createPending\.current \|\| pendingRows\.current\.size \|\| navigationLocked \|\| createUnconfirmed\) return false/);
  assert.match(manager, /pendingRows\.current\.has\(id\)/);
  assert.match(manager, /onCreated=\{\(destination, signingSecret, contractReady\) => \{[\s\S]*?setDrafts\(\{\}\);[\s\S]*?setConfiguring\(destination\)/);
  assert.match(form, /busy \|\| interactionLocked \|\|/);
});

test("destination capacity is optional and validates both counts without clamping over-cap projects", () => {
  const headers = (active, limit) => ({
    get: name => name.endsWith("Count") ? active : limit,
  });
  const parsed = parseDestinationCapacity(headers("7", "3"));
  assert.equal(parsed.active, 7);
  assert.equal(parsed.limit, 3);
  assert.equal(parseDestinationCapacity(headers("0", "0")).limit, 0);
  for (const pair of [[null, "3"], ["3", null], ["", "1"], ["-1", "2"], ["1.2", "3"], ["9007199254740992", "3"]]) {
    assert.equal(parseDestinationCapacity(headers(...pair)), null);
  }
});

test("incoming capacity snapshots validate nonnegative safe integers without hiding over-cap state", () => {
  const input = readFileSync(new URL("../../src/lib/ingress-capacity.ts", import.meta.url), "utf8");
  const compiled = ts.transpileModule(input, { compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.CommonJS } }).outputText;
  const m = { exports: {} };
  vm.runInNewContext(compiled, { exports: m.exports, module: m, require });
  const { readIngressCapacity } = m.exports;
  const over = readIngressCapacity({ capacity: { active: 5, limit: 2, ignored: "private" } });
  assert.equal(over.active, 5);
  assert.equal(over.limit, 2);
  assert.equal(Object.hasOwn(over, "ignored"), false);
  assert.equal(readIngressCapacity({ capacity: { active: 0, limit: 0 } }).limit, 0);
  for (const invalid of [null, {}, { capacity: null }, { capacity: { active: "1", limit: 2 } }, { capacity: { active: -1, limit: 2 } }, { capacity: { active: 1, limit: Number.MAX_SAFE_INTEGER + 1 } }]) {
    assert.equal(readIngressCapacity(invalid), null);
  }
});

test("reference capacity is refreshed after confirmed mutations without duplicating binding rows", () => {
  const manager = readFileSync(new URL("../../src/components/incoming-manager.tsx", import.meta.url), "utf8");
  assert.match(manager, /read\("bindings"\), read\("registration-keys"\)/);
  assert.match(manager, /old\.some\(item => item\.id === result\.id\) \? old/);
  assert.match(manager, /if \(registrationCapacityKnown\) void refreshCapacity\(\)/);
});
