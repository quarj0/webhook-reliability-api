import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";
import { test } from "node:test";
import vm from "node:vm";
import ts from "typescript";
const require = createRequire(import.meta.url);
function load(path, overrides = {}) {
  const source = readFileSync(new URL(path, import.meta.url), "utf8");
  const compiled = ts.transpileModule(source, { compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.CommonJS } }).outputText;
  const m = { exports: {} };
  vm.runInNewContext(compiled, { exports: m.exports, module: m, require: name => overrides[name] || require(name), AbortController, setTimeout, clearTimeout });
  return m.exports;
}
const shared = load("../../src/lib/bounded-backend-read.ts");
const { exactDestinationID, destinationFilterOptions, boundedInspectorJSON } = load("../../src/lib/inspector-destination-filter.ts", { "@/lib/bounded-backend-read": shared });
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

test("shared backend reader preserves authentication failures without parsing error bodies", async () => {
  for (const status of [401,403,404,429]) {
    const result = await shared.boundedBackendRead(async () => new Response(null, { status }), () => { throw new Error("must not parse error"); });
    assert.equal(result.status, status);
    assert.equal(result.data, null);
    assert.equal(result.ok, false);
  }
});
test("a stalled metrics parse does not discard healthy parallel overview reads", async () => {
  let signal;
  const [usage, events, metrics] = await Promise.all([
    shared.boundedBackendRead(async () => Response.json({ current: { events_ingested: 8 } }), r => r.json(), 1000),
    shared.boundedBackendRead(async () => Response.json({ results: [{ id: "event" }] }), r => r.json(), 1000),
    shared.boundedBackendRead(async s => { signal = s; return new Response(); }, () => new Promise(() => {}), 15),
  ]);
  assert.equal(usage.data.current.events_ingested, 8);
  assert.equal(events.data.results.length, 1);
  assert.equal(metrics, null);
  assert.equal(signal.aborted, true);
});
test("parse exceptions and network errors fail closed", async () => {
  assert.equal(await shared.boundedBackendRead(async () => new Response("broken"), r => r.json()), null);
  assert.equal(await shared.boundedBackendRead(async () => { throw new Error("network"); }, r => r.json()), null);
});

test("correlation filters preserve long exact keys without widening general search", () => {
  const { inspectorFilterValueAllowed: allowed } = load("../../src/lib/inspector-search.ts");
  assert.equal(allowed("idempotency_key", "x".repeat(255)), true);
  assert.equal(allowed("idempotency_key", "x".repeat(256)), false);
  assert.equal(allowed("q", "x".repeat(121)), false);
  assert.equal(allowed("q", id(101)), true);
  assert.equal(allowed("idempotency_key", "key\u0000value"), false);
});
