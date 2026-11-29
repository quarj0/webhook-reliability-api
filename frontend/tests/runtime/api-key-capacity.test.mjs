import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";
import { test } from "node:test";
import vm from "node:vm";
import ts from "typescript";
const require = createRequire(import.meta.url);
const source = readFileSync(new URL("../../src/lib/api-key-capacity.ts", import.meta.url), "utf8");
const compiled = ts.transpileModule(source, { compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.CommonJS } }).outputText;
const m = { exports: {} };
vm.runInNewContext(compiled, { exports: m.exports, module: m, require });
const { parseActiveApiKeyLimit, keyIsActive, keyCapacity } = m.exports;
const now = Date.parse("2026-11-29T20:00:00Z");
const key = { is_active: true, revoked_at: null, expires_at: null };
test("only explicit nonnegative safe integer header values enable capacity", () => {
  for (const value of [null, "", "01", "-1", "2.5", "1e3", "NaN", " 2", "9007199254740992"]) assert.equal(parseActiveApiKeyLimit(value), null);
  assert.equal(parseActiveApiKeyLimit("0"), 0);
  assert.equal(parseActiveApiKeyLimit("10"), 10);
});
test("expired and revoked keys never occupy slots; above-limit count never goes negative", () => {
  const rows = [key, { ...key, expires_at: "2026-11-29T20:00:00Z" },
    { ...key, is_active: false }, { ...key, revoked_at: "2026-11-29T19:00:00Z" },
    { ...key, expires_at: "2026-11-29T20:01:00Z" }];
  assert.equal(keyCapacity(rows, 1, now).active, 2);
  assert.equal(keyCapacity(rows, 1, now).remaining, 0);
  assert.equal(keyCapacity(rows, 1, now).atLimit, true);
  assert.equal(keyCapacity(rows, null, now).atLimit, false);
  assert.equal(keyIsActive({ ...key, expires_at: "invalid" }, now), false);
});
