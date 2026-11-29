import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";
import { test } from "node:test";
import vm from "node:vm";
import ts from "typescript";
const require = createRequire(import.meta.url);
const source = readFileSync(new URL("../../src/lib/delivery-contract.ts", import.meta.url), "utf8");
const compiled = ts.transpileModule(source, { compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.CommonJS } }).outputText;
const m = { exports: {} };
vm.runInNewContext(compiled, { exports: m.exports, module: m, require });
const { parseDeliveryContract, needsReceiverCredential } = m.exports;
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
