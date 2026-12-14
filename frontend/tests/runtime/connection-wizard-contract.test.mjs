import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import { runInNewContext } from "node:vm";
import ts from "typescript";

const code = readFileSync(new URL("../../src/lib/connection-wizard-contract.ts", import.meta.url), "utf8");
const compiled = ts.transpileModule(code, {
  compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.CommonJS },
}).outputText;
const bindings = { exports: {}, URL };
runInNewContext(compiled, bindings);
const { safeIngestOrigin, readWizardSource, knownCreationRejection } = bindings.exports;
const source = "aaaaaaaa-aaaa-4aaa-aaaa-aaaaaaaaaaaa";
const endpoint = "bbbbbbbb-bbbb-4bbb-bbbb-bbbbbbbbbbbb";
const route = {
  id: "cccccccc-cccc-4ccc-accc-cccccccccccc", source, endpoint,
  event_pattern: "*", match_path: "", match_value: "", is_active: true,
};
const response = {
  id: source, name: "A source", provider: "custom", is_active: true, routing: "rules",
  created_at: "2026-12-10T00:00:00Z", runtime: "go",
  ingest_origin: "https://incoming.example.test/go/", default_route: route,
  signing_secret: "example-only",
};

test("only use a confirmed HTTPS origin with its supported optional Go prefix", () => {
  assert.equal(safeIngestOrigin("https://incoming.example.test/go/"), "https://incoming.example.test/go");
  assert.equal(safeIngestOrigin("https://incoming.example.test/"), "https://incoming.example.test");
  assert.equal(safeIngestOrigin("http://incoming.example.test"), undefined);
  assert.equal(safeIngestOrigin("https://other.test@incoming.example.test/go"), undefined);
  assert.equal(safeIngestOrigin("https://incoming.example.test:8000/go"), undefined);
  assert.equal(safeIngestOrigin("https://127.0.0.1:8766/", true), "https://127.0.0.1:8766");
  assert.equal(safeIngestOrigin("https://127.0.0.1:8766/wrong", true), undefined);
  assert.equal(safeIngestOrigin("https://incoming.example.test/random/path"), undefined);
  assert.equal(safeIngestOrigin("https://incoming.example.test/go?token=example"), undefined);
});

test("a source id alone never confirms that the right active default route was saved", () => {
  assert.equal(readWizardSource(response, "custom", endpoint).route.id, route.id);
  assert.equal(readWizardSource(response, "custom", endpoint).sourceSecret, "example-only");
  assert.equal(readWizardSource({ ...response, default_route: undefined }, "custom", endpoint).route, undefined);
  assert.equal(readWizardSource({ ...response, default_route: { ...route, is_active: false } }, "custom", endpoint).route, undefined);
  assert.equal(readWizardSource({ ...response, default_route: { ...route, endpoint: source } }, "custom", endpoint).route, undefined);
  assert.equal(readWizardSource({ ...response, default_route: { ...route, event_pattern: "other.*" } }, "custom", endpoint).route, undefined);
  assert.equal(readWizardSource({ ...response, provider: "stripe", is_active: false }, "stripe", endpoint).sourceSecret, "");
  assert.equal(readWizardSource({ ...response, id: "invalid" }, "custom", endpoint), undefined);
});

test("timeout, rate limit, and proxy errors never permit a blind repeat", () => {
  for (const status of [200, 408, 409, 429, 500, 502, 503, 504]) assert.equal(knownCreationRejection(status), false);
  for (const status of [400, 401, 403, 404, 422]) assert.equal(knownCreationRejection(status), true);
});
