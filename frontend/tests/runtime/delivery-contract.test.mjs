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
const { parseDeliveryContract, needsReceiverCredential, mappingMatches } = load("../../src/lib/delivery-contract.ts");
const bounded = load("../../src/lib/bounded-backend-read.ts");
const { readTestResponse } = load("../../src/lib/destination-test-response.ts", { "@/lib/bounded-backend-read": bounded });
const id = "00000000-0000-0000-0000-000000000001";
const fixture = { endpoint: id, payload_format: "envelope", auth_mode: "signed", field_map: {}, credential_configured: false };
test("read only known settings for the selected destination", () => {
  const value = parseDeliveryContract({ ...fixture, credential: "fixture" }, id);
  assert.equal(value.payload_format, "envelope");
  assert.equal(Object.hasOwn(value, "credential"), false);
  for (const data of [null, { ...fixture, endpoint: "other" }, { ...fixture, payload_format: "other" }, { ...fixture, field_map: [] }]) assert.equal(parseDeliveryContract(data, id), null);
});
test("changing receiver authentication requires its own credential", () => {
  assert.equal(needsReceiverCredential("signed", "bearer", true), false);
  assert.equal(needsReceiverCredential("bearer", "bearer", true), false);
  assert.equal(needsReceiverCredential("api_key", "bearer", true), true);
  assert.equal(needsReceiverCredential("bearer", "signed", false), true);
});

test("confirmed field maps must equal the requested mapping independent of key order", () => {
  const map = { id: "event.id", source: { const: "hookstride" }, active: { const: true } };
  assert.equal(mappingMatches({ active: { const: true }, source: { const: "hookstride" }, id: "event.id" }, map), true);
  assert.equal(mappingMatches({ ...map, id: "event.type" }, map), false);
  assert.equal(mappingMatches({ ...map, active: { const: false } }, map), false);
  assert.equal(mappingMatches({ ...map, extra: "payload.extra" }, map), false);
});

test("test response preserves explicit Go fallback without changing ordinary read behavior", async () => {
  const response = () => Response.json({ code: "GO_DELIVERY_REQUIRED" }, { status: 409 });
  const result = await readTestResponse(async () => response(), 1000);
  assert.equal(result.status, 409);
  assert.equal(result.ok, false);
  assert.equal(result.data.code, "GO_DELIVERY_REQUIRED");
  const standard = await bounded.boundedBackendRead(async () => response(), () => { throw Error("must not parse"); });
  assert.equal(standard.status, 409);
  assert.equal(standard.data, null);
});
test("test response deadlines bound headers and even non-success bodies", async () => {
  let signal;
  assert.equal(await readTestResponse(s => { signal = s; return new Promise(() => {}); }, 15), null);
  assert.equal(signal.aborted, true);
  assert.equal(await readTestResponse(async s => { signal = s; return { ok: false, status: 503, headers: new Headers(), json: () => new Promise(() => {}) }; }, 15), null);
  assert.equal(signal.aborted, true);
});
test("malformed responses cannot confirm test admission", async () => {
  for (const value of [null, [], "ok", 42]) {
    assert.equal(await readTestResponse(async () => Response.json(value), 1000), null);
  }
  assert.equal(await readTestResponse(async () => new Response("broken"), 1000), null);
  const result = await readTestResponse(async () => Response.json({ id }, { status: 202 }), 1000);
  assert.equal(result.status, 202);
  assert.equal(result.data.id, id);
});

test("atomic creation is capability-gated and does not skip confirmation on legacy response", () => {
  const form = readFileSync(new URL("../../src/components/destination-create-form.tsx", import.meta.url), "utf8");
  const manager = readFileSync(new URL("../../src/components/destination-manager.tsx", import.meta.url), "utf8");
  assert.match(form, /const atomic = atomicContractAvailable && configureNow/);
  assert.match(form, /mappingMatches\(saved.field_map, contract.field_map\)/);
  assert.match(manager, /if \(contractReady\) setTesting\(destination\);\s*else setConfiguring\(destination\)/);
});


test("confirmed coalesce paths preserve their order and scalar fallback", () => {
  const map = { id: { coalesce: ["payload.primary", "payload.secondary"], default: false } };
  assert.equal(mappingMatches({ id: { default: false, coalesce: ["payload.primary", "payload.secondary"] } }, map), true);
  assert.equal(mappingMatches({ id: { coalesce: ["payload.secondary", "payload.primary"], default: false } }, map), false);
  assert.equal(mappingMatches({ id: { coalesce: ["payload.primary", "payload.secondary"] } }, map), false);
  assert.equal(mappingMatches({ id: { ...map.id, default: true } }, map), false);
});
